"""Check answer rows against a form, fix what can be fixed, and work out the
pages each response passes through (branching).

The result of :func:`validate_row` is what the payload builder, the prefill
link builder and the submitter consume.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Protocol, Set, Tuple

from .keys import normalize_label, same_but_typo, signs
from .schema import SUBMIT, Field, Form, QType, Validation
from .templating import RANDOM, Context, TemplateError, render

_NUMBER_RE = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")  # float() also takes "nan" and "1_000"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
URL_RE = re.compile(r"^(https?://)?[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?$", re.I)


class Filler(Protocol):  # implemented by gen.random_gen.RandomFiller
    # answers: what this response has answered so far (for cross-field rules)
    def wants(self, f: Field, answers: Optional[Dict[str, Any]] = None) -> bool: ...
    def value(self, f: Field, answers: Optional[Dict[str, Any]] = None) -> Any: ...


@dataclass
class Issue:
    level: str  # error | warning | fixed
    key: str
    message: str


@dataclass
class RowResult:
    index: int
    answers: Dict[str, Any] = field(default_factory=dict)
    page_history: List[int] = field(default_factory=lambda: [0])
    issues: List[Issue] = field(default_factory=list)
    source_id: str = ""  # identifies the input row, so that --resume can recognise it later

    @property
    def ok(self) -> bool:
        return not any(i.level == "error" for i in self.issues)

    @property
    def errors(self) -> List[Issue]:
        return [i for i in self.issues if i.level == "error"]


# ---------------------------------------------------------------------------
# column names -> field keys
# ---------------------------------------------------------------------------
@dataclass
class Columns:
    """How one set of data columns maps to questions."""
    keys: Dict[str, str]  # column -> field key
    unknown: List[str]
    duplicate: Dict[str, str]  # ignored column -> the column that already answers that question


class Resolver:
    """Finds the question a column (or a weights/profile key) refers to."""

    def __init__(self, form: Form):
        self.form = form
        self.exact: Dict[str, str] = {}
        titles: Dict[str, Set[str]] = {}
        keys: Dict[str, Set[str]] = {}
        rows: Dict[str, Set[str]] = {}

        def add(level: Dict[str, Set[str]], label: str, key: str) -> None:
            if label:  # a title made of emoji only has no label
                level.setdefault(label, set()).add(key)

        for f in form.fields:
            for name in (f.key, f.param, str(f.entry_id)):
                self.exact[name] = f.key
            add(keys, normalize_label(f.key), f.key)
            add(titles, normalize_label(f.display_title), f.key)
            if f.row:
                add(rows, normalize_label(f.row), f.key)
        if "email" in self.exact:
            add(titles, "email address", "email")
        # most specific first; a label shared by several questions is not a match
        self.levels = [{label: next(iter(k)) for label, k in level.items() if len(k) == 1}
                       for level in (titles, keys, rows)]
        self._columns: Dict[Tuple[str, ...], Columns] = {}

    def _loose(self, column: str) -> Optional[str]:
        n = normalize_label(column)
        return next((level[n] for level in self.levels if n in level), None)

    def _typo(self, column: str) -> Optional[str]:
        found = {key for level in self.levels[:2] for label, key in level.items() if same_but_typo(column, label)}
        return found.pop() if len(found) == 1 else None

    def resolve(self, column: str) -> Optional[str]:
        col = str(column).strip()
        return self.exact.get(col) or self._loose(col) or self._typo(col)

    def columns(self, names: Iterable[str]) -> Columns:
        """Map a whole row's columns. Better matches claim a question first."""
        names = tuple(str(n) for n in names)
        if names in self._columns:
            return self._columns[names]
        out = Columns({}, [], {})
        owner: Dict[str, str] = {}
        todo = [n for n in names if not n.startswith("_")]
        for find in (self.exact.get, self._loose, self._typo):
            left = []
            for n in todo:
                key = find(n.strip())
                if key is None:
                    left.append(n)
                elif key in owner:
                    out.duplicate[n] = owner[key]
                else:
                    owner[key] = n
                    out.keys[n] = key
            todo = left
        out.unknown = todo
        self._columns[names] = out
        return out


# ---------------------------------------------------------------------------
# per-type normalisation
# ---------------------------------------------------------------------------
def _as_text(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    return str(v).strip()


def match_option(f: Field, text: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (option, note). option None = no match. note says what was fixed."""
    choices = f.choices
    if text in choices:
        return text, None
    low = text.strip().casefold()
    for c in choices:
        if c.strip().casefold() == low:
            return c, None
    try:  # 4.0 -> "4" on scales
        num = float(text)
        if num.is_integer() and str(int(num)) in choices:
            return str(int(num)), None
    except (ValueError, OverflowError):
        pass
    n, s = normalize_label(text), signs(text)
    if n:
        same = [c for c in choices if normalize_label(c) == n and signs(c) == s]
        close = same or [c for c in choices if same_but_typo(text, c)]
        if len(close) == 1:  # two equally good candidates: don't guess
            return close[0], f"{text!r} -> {close[0]!r}"
    return None, None


_SEP = re.compile(r"[;|\n,]")


def split_choices(f: Field, text: str) -> List[str]:
    """Split a checkbox cell: "A; B", "A | B", one per line, or "A, B" as Google
    Sheets writes it. Options that contain a separator themselves stay whole."""
    pieces, seps, pos = [], [], 0
    for m in _SEP.finditer(text):
        pieces.append((pos, m.start()))
        seps.append(m.group())
        pos = m.end()
    pieces.append((pos, len(text)))

    def labels(part: str) -> List[str]:
        # Piece by piece, and symbols as they are: normalize_label() drops them, so "👍; Yes"
        # as a whole would pass for the option "Yes" and lose an answer.
        return [normalize_label(x) or x.strip() for x in _SEP.split(part)]

    options = [(c.strip().casefold(), labels(c), normalize_label(c), signs(c)) for c in f.choices]

    def is_option(part: str, whole: bool) -> bool:
        low, split, label, marks = part.casefold(), labels(part), normalize_label(part), signs(part)
        return any(low == text or (marks == s and (split == ps or (whole and label != "" and label == n)))
                   for text, ps, n, s in options)

    out: List[str] = []
    rest: List[Tuple[int, int]] = []  # pieces that are no option: typos or "Other" text

    def flush() -> None:
        # commas belong to the text ("Milk, no sugar"); ; | and line breaks separate
        group: List[Tuple[int, int]] = []
        for k, piece in enumerate(rest):
            group.append(piece)
            if k + 1 == len(rest) or text[piece[1]] != ",":
                parts = [text[a:b].strip() for a, b in group]
                known = all(match_option(f, p)[0] is not None for p in parts if p)
                out.extend(parts if known else [text[group[0][0]:group[-1][1]].strip()])
                group = []
        rest.clear()

    i = 0
    while i < len(pieces):
        for j in range(len(pieces), i, -1):  # longest first: "Yes, please" before "Yes"
            part = text[pieces[i][0]:pieces[j - 1][1]].strip()
            if part and is_option(part, whole=j == i + 1):
                flush()
                out.append(part)
                i = j
                break
        else:
            rest.append(pieces[i])
            i += 1
    flush()
    return [p for p in out if p]


def check_validation(v: Optional[Validation], text: str) -> Optional[str]:
    """Return an error message, or None when the text passes."""
    if v is None or text == "":
        return None
    a = v.args
    msg = v.message or v.describe()
    if v.kind == "number":
        if not _NUMBER_RE.fullmatch(text):
            return f"not a number ({msg})"
        num = float(text)
        ok = {
            "gt": lambda: num > a[0], "ge": lambda: num >= a[0], "lt": lambda: num < a[0],
            "le": lambda: num <= a[0], "eq": lambda: num == a[0], "ne": lambda: num != a[0],
            "between": lambda: a[0] <= num <= a[1], "not_between": lambda: not (a[0] <= num <= a[1]),
            "is_number": lambda: True, "is_integer": lambda: num.is_integer(),
        }.get(v.op, lambda: True)
        try:
            return None if ok() else msg
        except (IndexError, TypeError):
            return None
    if v.kind == "text":
        if v.op == "email":
            return None if EMAIL_RE.match(text) else msg
        if v.op == "url":
            return None if URL_RE.match(text) else msg
        if v.op == "contains" and a:
            return None if str(a[0]) in text else msg
        if v.op == "not_contains" and a:
            return None if str(a[0]) not in text else msg
    if v.kind == "length" and a:
        if v.op == "max_chars":
            return None if len(text) <= a[0] else msg
        if v.op == "min_chars":
            return None if len(text) >= a[0] else msg
    if v.kind == "regex" and a:
        try:
            pat = re.compile(str(a[0]))
        except re.error:
            return None
        res = {
            "regex_contains": lambda: bool(pat.search(text)),
            "regex_not_contains": lambda: not pat.search(text),
            "matches": lambda: bool(pat.fullmatch(text)),
            "not_matches": lambda: not pat.fullmatch(text),
        }.get(v.op, lambda: True)()
        return None if res else msg
    return None


def check_count(v: Optional[Validation], n: int) -> Optional[str]:
    if v is None or v.kind != "checkbox" or not v.args:
        return None
    want = v.args[0]
    ok = {"at_least": n >= want, "at_most": n <= want, "exactly": n == want}.get(v.op, True)
    return None if ok else (v.message or v.describe())


_DATE_PATTERNS = [
    (re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$"), ("y", "m", "d")),
    (re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$"), ("d", "m", "y")),
    (re.compile(r"^(\d{1,2})[-/.](\d{1,2})$"), ("m", "d")),
]
_TIME_RE = re.compile(r"^(\d{1,3}):(\d{2})(?::(\d{2}))?\s*([ap]\.?m\.?)?$", re.I)
_HOUR_ONLY_RE = re.compile(r"^(\d{1,2})\s*([ap]\.?m\.?)$", re.I)


def parse_time(text: str, duration: bool = False) -> Optional[Tuple[int, int, int]]:
    t = text.strip()
    m = _TIME_RE.match(t)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        ampm = m.group(4)
    else:
        m = _HOUR_ONLY_RE.match(t)
        if not m:
            return None
        h, mi, s, ampm = int(m.group(1)), 0, 0, m.group(2)
    if ampm:
        if h > 23:
            return None
        h = h % 12 + (12 if ampm.lower().startswith("p") else 0)
    if mi > 59 or s > 59 or (not duration and h > 23):
        return None
    return h, mi, s


def parse_date(text: str, default_year: int) -> Optional[Tuple[dt.date, Optional[Tuple[int, int, int]]]]:
    t = text.strip().replace("T", " ")
    time_part = None
    if " " in t:
        t, rest = t.split(" ", 1)
        time_part = parse_time(rest)
        if time_part is None:
            return None
    for pat, order in _DATE_PATTERNS:
        m = pat.match(t)
        if m:
            parts = dict(zip(order, (int(g) for g in m.groups())))
            try:
                return dt.date(parts.get("y", default_year), parts["m"], parts["d"]), time_part
            except ValueError:
                return None
    return None


def _file(name: str) -> Path:
    p = Path(name.strip())
    try:
        return p.expanduser()
    except RuntimeError:  # "~someone" who has no account here
        return p


def normalize(f: Field, raw: Any) -> Tuple[Any, List[Issue]]:
    """Return (normalized value or None, issues)."""
    issues: List[Issue] = []

    def err(msg: str) -> Tuple[Any, List[Issue]]:
        issues.append(Issue("error", f.key, msg))
        return None, issues

    t = f.type
    if isinstance(raw, dict):
        return err(f"expected {f.value_hint()}, got a group of values: {raw!r}")
    if isinstance(raw, bool) and f.is_choice:  # JSON true / false for a Yes / No question
        words = ("Yes", "True") if raw else ("No", "False")
        raw = next((opt for opt, _ in (match_option(f, w) for w in words) if opt), raw)
    if t == QType.EMAIL:
        s = _as_text(raw)
        return (s, issues) if EMAIL_RE.match(s) else err(f"{s!r} is not an email address")

    if t in (QType.SHORT, QType.PARAGRAPH):
        s = _as_text(raw)
        if t == QType.SHORT and "\n" in s:
            s = " ".join(s.split())
            issues.append(Issue("fixed", f.key, "line breaks removed (short answer)"))
        problem = check_validation(f.validation, s)
        return err(f"{s!r}: {problem}") if problem else (s, issues)

    if f.multi:
        if isinstance(raw, list):
            items = [_as_text(x) for x in raw if x is not None]
        else:
            items = split_choices(f, _as_text(raw))
        picked: List[str] = []
        other: List[str] = []
        for it in items:
            if not it:
                continue
            opt, note = match_option(f, it)
            if opt is None:
                if it not in other:
                    other.append(it)
            else:
                if note:
                    issues.append(Issue("fixed", f.key, note))
                if opt not in picked:
                    picked.append(opt)
        if other:
            if not f.has_other:
                return err(f"{', '.join(map(repr, other))} not in options {f.choices}")
            if len(other) > 1:
                return err(f"only one 'Other' answer allowed, got {other}")
            issues.append(Issue("warning", f.key, f"{other[0]!r} will be sent as 'Other'"))
            picked.append(other[0])
        if not picked:  # only blanks and separators
            return None, issues
        problem = check_count(f.validation, len(picked))
        return err(problem) if problem else (picked, issues)

    if f.is_choice:
        s = _as_text(raw)
        opt, note = match_option(f, s)
        if opt is not None:
            if note:
                issues.append(Issue("fixed", f.key, note))
            return opt, issues
        if f.has_other:
            issues.append(Issue("warning", f.key, f"{s!r} will be sent as 'Other'"))
            return s, issues
        return err(f"{s!r} not in options {f.choices}")

    if t == QType.DATE:
        if isinstance(raw, dt.datetime):
            d, tm = raw.date(), (raw.hour, raw.minute, 0)
        elif isinstance(raw, dt.date):
            d, tm = raw, None
        else:
            text = _as_text(raw)
            parsed = parse_date(text, dt.date.today().year)
            if not parsed and not f.date_has_year:
                parsed = parse_date(text, 2024)  # 29 February, asked for without a year
            if not parsed:
                return err(f"{raw!r} is not a date (use YYYY-MM-DD{' HH:MM' if f.date_has_time else ''})")
            d, tm = parsed
        out = d.isoformat()
        if f.date_has_time:
            if tm is None:
                return err(f"{raw!r} needs a time too (YYYY-MM-DD HH:MM)")
            out += f" {tm[0]:02d}:{tm[1]:02d}"
        return out, issues

    if t == QType.TIME:
        tm = parse_time(_as_text(raw), f.time_is_duration)
        if not tm:
            return err(f"{raw!r} is not a {'duration (H:MM:SS)' if f.time_is_duration else 'time (HH:MM)'}")
        if f.time_is_duration:
            return f"{tm[0]}:{tm[1]:02d}:{tm[2]:02d}", issues
        return f"{tm[0]:02d}:{tm[1]:02d}", issues

    if t == QType.FILE_UPLOAD:  # browser mode: paths of files on this computer
        names = [_as_text(x) for x in raw if not _blank(x)] if isinstance(raw, list) else [_as_text(raw)]
        if len(names) == 1 and not _file(names[0]).is_file():
            names = names[0].split(";")
        files = [_file(name) for name in names if name.strip()]
        missing = [str(p) for p in files if not p.is_file()]
        if missing:
            return err(f"file not found: {', '.join(missing)}")
        return [str(p.resolve()) for p in files] or None, issues

    return err(f"{t.label} questions can't be filled")


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "") or (isinstance(v, list) and all(map(_blank, v)))


def _branch_target(f: Field, value: Any) -> Optional[int]:
    if f.multi or not f.branches or value is None:
        return None
    for o in f.options:
        if not o.is_other and o.value == value:
            return o.goto
    for o in f.options:
        if o.is_other:
            return o.goto
    return None


def columns_taken(form: Form, f: Field, answers: Dict[str, Any]) -> Set[str]:
    """Columns that other rows of the same grid use, when each column can be picked only once."""
    if f.column_group is None:
        return set()
    out: Set[str] = set()
    for other in form.pages[f.page].fields:
        if other.column_group == f.column_group and other.key != f.key and other.key in answers:
            got = answers[other.key]
            out.update(got if isinstance(got, list) else [got])
    return out


# ---------------------------------------------------------------------------
# rows
# ---------------------------------------------------------------------------
def validate_row(form: Form, row: Dict[str, Any], index: int = 0, *,
                 filler: Optional[Filler] = None, ctx: Optional[Context] = None,
                 resolver: Optional[Resolver] = None, defaults: Optional[Dict[str, Any]] = None,
                 browser: bool = False) -> RowResult:
    """Validate one response. ``defaults`` (e.g. from your profile) fill blank
    answers; ``filler`` (a RandomFiller) fills what is still blank. ``browser``:
    it will be sent signed in, which allows files and verified email addresses."""
    res = RowResult(index=index, page_history=[])
    resolver = resolver or Resolver(form)
    ctx = ctx or Context(index=index)

    by_key: Dict[str, Any] = {}
    broken = set()  # questions whose placeholder failed; reported once
    cols = resolver.columns(row)
    for col, val in row.items():
        key = cols.keys.get(str(col))
        if key is None:
            continue
        try:
            by_key[key] = render(val, ctx)
        except TemplateError as e:
            res.issues.append(Issue("error", key, str(e)))
            broken.add(key)
    for col in cols.unknown:
        if not _blank(row.get(col)):
            res.issues.append(Issue("warning", col, "unknown column, ignored"))
    for col, winner in cols.duplicate.items():
        if not _blank(row.get(col)):
            res.issues.append(Issue("warning", col, f"ignored: {winner!r} already answers this question"))

    for key, val in (defaults or {}).items():
        if _blank(by_key.get(key)):
            by_key[key] = val

    used = set()
    page, seen = 0, set()
    n_pages = len(form.pages)
    while page != SUBMIT and 0 <= page < n_pages and page not in seen:
        seen.add(page)
        res.page_history.append(page)
        p = form.pages[page]
        nxt = p.default_next(n_pages)
        for f in p.fields:
            used.add(f.key)
            if f.key in broken:
                continue
            raw = by_key.get(f.key)
            if browser and f.type == QType.EMAIL and form.collect_email == 2:
                continue  # Google records the address of the signed-in account
            if not f.supported and not (browser and f.type == QType.FILE_UPLOAD):
                if f.required:
                    res.issues.append(Issue("error", f.key, f"required {f.type.label} can't be sent without signing in; "
                                                            "give a file path and use --browser"))
                continue
            fill_blank = filler is not None and getattr(filler, "fill_blanks", True)
            if raw == RANDOM or (_blank(raw) and fill_blank and filler.wants(f, res.answers)):
                if filler is None:
                    res.issues.append(Issue("error", f.key, "{{random}} used but no random filler available"))
                    continue
                raw = filler.value(f, res.answers)
            if _blank(raw):
                if f.required:
                    res.issues.append(Issue("error", f.key, "required, but no answer"))
                continue
            val, issues = normalize(f, raw)
            res.issues.extend(issues)
            if val is None and f.required and not any(i.level == "error" for i in issues):
                res.issues.append(Issue("error", f.key, "required, but no answer"))
            taken = columns_taken(form, f, res.answers)
            twice = [v for v in (val if isinstance(val, list) else [val]) if v in taken]
            if val is not None and twice:
                res.issues.append(Issue("error", f.key, f"{twice[0]!r} is already used in another row; "
                                                        "each column can be picked only once"))
            elif val is not None:
                res.answers[f.key] = val
                target = _branch_target(f, val)
                if target is not None:
                    nxt = target
        page = nxt
    if page in seen:
        res.issues.append(Issue("error", form.pages[page].title or f"page {page + 1}",
                                "these answers lead back to a page that was already filled in, so the form never ends"))

    for key, val in by_key.items():
        if key not in used and not _blank(val):
            pg = form.get_field(key).page
            res.issues.append(Issue("warning", key, f"on page {pg + 1}, which this response never reaches; ignored"))
    return res


def validate_rows(form: Form, rows: List[Dict[str, Any]], *, filler: Optional[Filler] = None,
                  profile: Optional[Dict[str, Any]] = None, defaults: Optional[Dict[str, Any]] = None,
                  rng=None, browser: bool = False) -> List[RowResult]:
    resolver = Resolver(form)
    out = []
    for i, row in enumerate(rows):
        ctx = Context(index=i, profile=profile, rng=rng or getattr(filler, "rng", None),
                      faker=getattr(filler, "faker", None))
        res = validate_row(form, row, i, filler=filler, ctx=ctx, resolver=resolver, defaults=defaults, browser=browser)
        res.source_id = row_id(row)
        out.append(res)
    return out


def row_id(row: Dict[str, Any]) -> str:
    """Short fingerprint of a row as written in the data file, before placeholders are filled in."""
    text = json.dumps({str(k): v for k, v in row.items() if not _blank(v)}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:12]
