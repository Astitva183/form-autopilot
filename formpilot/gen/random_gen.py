"""Random answers that respect each question's type, options and validation.

Text answers are guessed from the question title (a "Phone" question gets a
phone number, "City" a city, ...). Choice answers can be biased with a
weights file::

    # weights.yaml
    _skip_optional: 0.3          # chance to leave an optional question empty
    _scales: positive            # bias for every scale / rating / grid
    how_did_you_hear:            # key or question title
      Instagram: 5
      Friend: 3
      Other: 0
    satisfaction: positive       # positive | negative | neutral | extreme | uniform
    languages: {Python: 4, Go: 1, _other: 1}   # _other lets it type an "Other" answer
    year: [1st year, 2nd year]   # only these options, equally likely
    city: [Delhi, Pune, Mumbai]  # text question: pick from a list
    country: India               # always this answer
    age: {min: 18, max: 30}      # a number (or a date, or scale points) in this range
    nickname: {_skip: 0.8}       # or `nickname: skip` to never answer it
    _rules:                      # cross-field rules, see rules.py
      - when: {role: Student}
        then: {income: {No income: 5, Under 25k: 1}}
"""

from __future__ import annotations

import datetime as dt
import random
import re
import string
from typing import Any, Callable, Dict, List, Optional, Sequence

from ..keys import normalize_label
from ..schema import Field, Form, QType
from ..validator import Resolver, check_validation
from .rules import Rule, as_date, as_number, find_option, parse_rules, yaml_spellings

PRESETS = ("positive", "negative", "neutral", "extreme", "uniform")
SKIP = "skip"  # weights value: leave this (optional) question empty


def preset_weights(n: int, preset: str) -> List[float]:
    if n <= 1 or preset == "uniform":
        return [1.0] * n
    pos = [i / (n - 1) for i in range(n)]  # 0 .. 1 from first to last option
    if preset == "positive":
        return [0.2 + 3 * p ** 2 for p in pos]
    if preset == "negative":
        return [0.2 + 3 * (1 - p) ** 2 for p in pos]
    if preset == "neutral":
        return [0.2 + 3 * (1 - abs(p - 0.5) * 2) ** 2 for p in pos]
    if preset == "extreme":
        return [0.2 + 3 * (abs(p - 0.5) * 2) ** 2 for p in pos]
    raise ValueError(f"unknown preset {preset!r}; use one of {', '.join(PRESETS)}")


class RandomFiller:
    def __init__(self, form: Optional[Form] = None, weights: Optional[Dict[str, Any]] = None,
                 skip_optional: float = 0.25, seed: Optional[int] = None, locale: Optional[str] = None,
                 fill_blanks: bool = True):
        """fill_blanks=False: only answer cells that say {{random}}, leave blanks alone."""
        from faker import Faker

        self.fill_blanks = fill_blanks

        self.rng = random.Random(seed)
        self.faker = Faker(locale) if locale else Faker()
        if seed is not None:
            self.faker.seed_instance(seed)
        weights = dict(weights or {})
        self.skip_optional = float(weights.pop("_skip_optional", skip_optional))
        self.scale_preset = weights.pop("_scales", None)
        raw_rules = weights.pop("_rules", None)
        self.weights: Dict[str, Any] = {}
        # (field key, id of its weights value) -> (option weights, "Other" weight). Weights
        # values never change after loading, so each one is matched to options only once.
        self._option_cache: Dict[tuple, tuple] = {}
        resolver = Resolver(form) if form else None
        for k, v in weights.items():
            key = resolver.resolve(str(k)) if resolver else k
            if resolver and key is None:
                raise ValueError(f"weights: no question matches {k!r}")
            self.weights[key or k] = v

        self.rules: List[Rule] = []
        self._rules_for: Dict[str, List[Rule]] = {}
        if raw_rules is not None:
            if form is None:
                raise ValueError("_rules need the form")
            self.rules = parse_rules(form, raw_rules, resolver)
            for rule in self.rules:
                for key in rule.then:
                    self._rules_for.setdefault(key, []).append(rule)
        if form is not None:  # report mistakes now, not halfway through a run
            for key, spec in self.weights.items():
                self._check(form.get_field(key), spec, f"weights for {key}")
            for rule in self.rules:
                for key, spec in rule.then.items():
                    self._check(form.get_field(key), spec, f"_rules rule {rule.number} then {key}")

    # -- filler protocol ----------------------------------------------------
    def spec_for(self, f: Field, answers: Optional[Dict[str, Any]] = None) -> Any:
        """The weights for this question, after any rule that matches the answers so far."""
        spec = self.weights.get(f.key)
        if answers:
            for rule in self._rules_for.get(f.key, ()):
                if rule.matches(answers):
                    spec = rule.then[f.key]
        return spec

    def wants(self, f: Field, answers: Optional[Dict[str, Any]] = None) -> bool:
        if f.required:
            return True
        spec = self.spec_for(f, answers)
        if _is_skip(spec):
            return False
        skip = spec.get("_skip", self.skip_optional) if isinstance(spec, dict) else self.skip_optional
        return self.rng.random() >= float(skip)

    def value(self, f: Field, answers: Optional[Dict[str, Any]] = None) -> Any:
        spec = self.spec_for(f, answers)
        if _is_skip(spec):
            return None
        if f.multi:
            return self._multi(f, spec)
        if f.is_choice:
            return self._single(f, spec)
        bounds = _range_of(spec)
        if bounds is not None:
            return self._date_in(f, *bounds) if f.type == QType.DATE else self._number_in(f, *bounds)
        given = self._given_value(spec)
        if given is not None:
            return given
        if f.type == QType.EMAIL:
            return self.faker.email()
        if f.type == QType.DATE:
            return self._date(f)
        if f.type == QType.TIME:
            return self._time(f)
        if f.type in (QType.SHORT, QType.PARAGRAPH):
            return self._text(f)
        return None

    # -- checking a weights value -------------------------------------------
    def _check(self, f: Field, spec: Any, where: str) -> None:
        if _is_skip(spec):
            if f.required:
                raise ValueError(f"{where}: {f.display_title!r} is required, so it can't be skipped")
            return
        bounds = _range_of(spec)
        if bounds is not None and not (f.multi or f.is_choice):
            lo, hi = bounds
            if lo is None and hi is None:
                raise ValueError(f"{where}: give min, max or both")
            if f.type == QType.DATE:
                conv, kind = as_date, "dates (YYYY-MM-DD)"
            elif f.type in (QType.SHORT, QType.PARAGRAPH):
                conv, kind = as_number, "numbers"
            else:
                raise ValueError(f"{where}: min/max works for number answers, number options and dates, "
                                 f"not {f.type.label} questions")
            try:
                lo_v, hi_v = (None if x is None else conv(x) for x in (lo, hi))
            except ValueError:
                raise ValueError(f"{where}: min and max must be {kind}") from None
            if lo_v is not None and hi_v is not None and lo_v > hi_v:
                raise ValueError(f"{where}: min is bigger than max")
            return
        if f.multi or f.is_choice:
            self._option_weights(f, spec, where)
            return
        if isinstance(spec, list) and not spec:
            raise ValueError(f"{where}: empty list")
        if isinstance(spec, dict):
            values = {k: v for k, v in spec.items() if not str(k).startswith("_")}
            for k, v in values.items():
                if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
                    raise ValueError(f"{where}: weight for {k!r} should be a number, got {v!r}")
            if values and not any(values.values()):
                raise ValueError(f"{where}: all weights are 0")

    def _given_value(self, spec: Any) -> Optional[str]:
        """A fixed answer, a pick from a list, or a weighted pick for a non-choice question."""
        if spec is None or isinstance(spec, dict) and not any(not str(k).startswith("_") for k in spec):
            return None
        if isinstance(spec, list):
            return _text_of(self.rng.choice(spec))
        if isinstance(spec, dict):
            items = [(k, float(w)) for k, w in spec.items() if not str(k).startswith("_")]
            return _text_of(self.rng.choices([k for k, _ in items], weights=[w for _, w in items], k=1)[0])
        return _text_of(spec)

    # -- choices ------------------------------------------------------------
    def _option_weights(self, f: Field, spec: Any, where: str = "") -> List[float]:
        choices = f.choices
        where = where or f"weights for {f.key}"
        if isinstance(spec, str) and spec in PRESETS:
            return preset_weights(len(choices), spec)
        bounds = _range_of(spec)
        if bounds is not None:  # scale points / number options in a range
            return self._options_in(f, *bounds, where=where)
        if isinstance(spec, list):  # only these options, equally likely
            if not spec:
                raise ValueError(f"{where}: empty list")
            spec = {name: 1 for name in spec}
        elif spec is not None and not isinstance(spec, dict):  # one fixed option
            spec = {spec: 1}
        if isinstance(spec, dict):
            w = [0.0] * len(choices)
            unknown = []
            for name, weight in spec.items():
                if str(name).startswith("_"):
                    continue
                opt = find_option(f, name)
                if opt is None:
                    if str(name).lower() == "other" and f.has_other:
                        continue
                    unknown.append(str(name))
                    continue
                if not isinstance(weight, (int, float)) or isinstance(weight, bool) or weight < 0:
                    raise ValueError(f"{where}: weight for {name!r} should be a number, got {weight!r}")
                w[choices.index(opt)] = float(weight)
            if unknown:
                hint = f"; presets: {', '.join(PRESETS)}" if f.type in (QType.LINEAR_SCALE, QType.RATING, QType.GRID) else ""
                raise ValueError(f"{where}: {', '.join(map(repr, unknown))} not in options "
                                 f"({', '.join(choices)}){hint}")
            if not any(w) and not self._other_weight(f, spec):  # only _skip etc. given
                w = [1.0] * len(choices)
            return w
        if self.scale_preset and f.type in (QType.LINEAR_SCALE, QType.RATING, QType.GRID):
            return preset_weights(len(choices), self.scale_preset)
        return [1.0] * len(choices)

    def _options_in(self, f: Field, lo: Any, hi: Any, where: str) -> List[float]:
        try:
            lo_v, hi_v = (None if x is None else as_number(x) for x in (lo, hi))
        except ValueError:
            raise ValueError(f"{where}: min and max must be numbers") from None
        if lo_v is None and hi_v is None:
            raise ValueError(f"{where}: give min, max or both")
        w = []
        for c in f.choices:
            try:
                v = as_number(c)
            except ValueError:
                w.append(0.0)
                continue
            w.append(1.0 if (lo_v is None or v >= lo_v) and (hi_v is None or v <= hi_v) else 0.0)
        if not any(w):
            raise ValueError(f"{where}: no option of {f.display_title!r} is between "
                             f"{lo if lo is not None else '-'} and {hi if hi is not None else '-'} "
                             f"(options: {', '.join(f.choices)}); for text options list them instead")
        return w

    def _other_weight(self, f: Field, spec: Any) -> float:
        if not f.has_other or not isinstance(spec, dict):
            return 0.0
        for name in ("_other", "Other", "other"):
            if name in spec and find_option(f, name) is None:
                return float(spec[name])
        return 0.0

    def _other_text(self) -> str:
        return self.faker.word().capitalize()

    def _weights_and_other(self, f: Field, spec: Any) -> tuple:
        key = (f.key, id(spec))
        hit = self._option_cache.get(key)
        if hit is None:
            hit = self._option_cache[key] = (self._option_weights(f, spec), self._other_weight(f, spec))
        return hit

    def _single(self, f: Field, spec: Any) -> Any:
        choices = f.choices
        w, ow = self._weights_and_other(f, spec)
        if not choices or (ow and self.rng.random() < ow / (ow + sum(w))):
            return self._other_text()
        return self.rng.choices(choices, weights=w, k=1)[0]

    def _multi(self, f: Field, spec: Any) -> List[str]:
        choices = f.choices
        w, ow = self._weights_and_other(f, spec)
        lo, hi = 1, max(1, len(choices))
        v = f.validation
        if v and v.kind == "checkbox" and v.args:
            n = int(v.args[0])
            lo, hi = {"at_least": (n, max(n, hi)), "at_most": (1, n), "exactly": (n, n)}.get(v.op, (lo, hi))
        k = self.rng.randint(lo, min(hi, len(choices))) if choices else 0
        picked = self._weighted_sample(choices, w, k)
        if ow and self.rng.random() < 0.3:
            picked.append(self._other_text())
        return [c for c in choices if c in picked] + [p for p in picked if p not in choices]

    def _weighted_sample(self, items: Sequence[str], weights: Sequence[float], k: int) -> List[str]:
        pool = [(i, w) for i, w in zip(items, weights) if w > 0] or list(zip(items, [1.0] * len(items)))
        out = []
        for _ in range(min(k, len(pool))):
            pick = self.rng.choices(range(len(pool)), weights=[w for _, w in pool], k=1)[0]
            out.append(pool.pop(pick)[0])
        return out

    # -- dates & times --------------------------------------------------------
    def _date(self, f: Field) -> str:
        today = dt.date.today()
        title = normalize_label(f.title)
        if re.search(r"\b(birth|dob|born)\b", title):
            d = today - dt.timedelta(days=self.rng.randint(18 * 365, 45 * 365))
        else:
            d = today + dt.timedelta(days=self.rng.randint(-180, 180))
        return self._with_time(f, d)

    def _date_in(self, f: Field, lo: Any, hi: Any) -> str:
        """A day between min and max (one side missing: a year from the other)."""
        lo_d = as_date(lo) if lo is not None else None
        hi_d = as_date(hi) if hi is not None else None
        lo_d = lo_d or hi_d - dt.timedelta(days=365)
        hi_d = hi_d or lo_d + dt.timedelta(days=365)
        return self._with_time(f, lo_d + dt.timedelta(days=self.rng.randint(0, (hi_d - lo_d).days)))

    def _with_time(self, f: Field, d: dt.date) -> str:
        out = d.isoformat()
        if f.date_has_time:
            out += f" {self.rng.randint(8, 20):02d}:{self.rng.choice([0, 15, 30, 45]):02d}"
        return out

    def _time(self, f: Field) -> str:
        if f.time_is_duration:
            secs = self.rng.randint(10 * 60, 3 * 3600)
            return f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
        return f"{self.rng.randint(8, 20):02d}:{self.rng.choice([0, 10, 15, 20, 30, 40, 45, 50]):02d}"

    # -- text -----------------------------------------------------------------
    def _text(self, f: Field) -> str:
        v = f.validation
        if v and v.kind == "number":
            return self._number(f)
        if v and v.kind == "text" and v.op == "email":
            return self.faker.email()
        if v and v.kind == "text" and v.op == "url":
            return self.faker.url()
        candidate = ""
        for _ in range(12):
            candidate = self._guess_text(f)
            if v and v.kind == "text" and v.op == "contains" and v.args:
                candidate = f"{v.args[0]} {candidate}"
            if v and v.kind == "length" and v.args:
                n = int(v.args[0])
                if v.op == "max_chars":
                    candidate = candidate[:n].strip() or candidate[:n]
                elif v.op == "min_chars":
                    while len(candidate) < n:
                        candidate += " " + self.faker.sentence()
            if not check_validation(v, candidate):
                return candidate
        return candidate  # regex rules we could not satisfy: the validator will say so

    def _number(self, f: Field) -> str:
        return self._pick_number(*self._number_range(f))

    def _number_in(self, f: Field, lo: Any, hi: Any) -> str:
        """A number between min and max; a missing side comes from the question's rule."""
        d_lo, d_hi = self._number_range(f)
        lo = as_number(lo) if lo is not None else None
        hi = as_number(hi) if hi is not None else None
        if lo is None:
            lo = d_lo if d_lo <= hi else hi - 50
        if hi is None:
            hi = d_hi if d_hi >= lo else lo + 50
        return self._pick_number(lo, hi)

    def _pick_number(self, lo: float, hi: float) -> str:
        if float(lo).is_integer() and float(hi).is_integer():
            return str(self.rng.randint(int(lo), int(max(lo, hi))))
        return f"{self.rng.uniform(lo, hi):.2f}"

    def _number_range(self, f: Field) -> tuple:
        """The usual (min, max) for a number answer, from its validation or its title."""
        v = f.validation
        is_age = bool(re.search(r"\bage\b", normalize_label(f.title)))
        lo, hi = (18, 60) if is_age else (1, 100)
        if not v or v.kind != "number":
            return lo, hi
        a = [x for x in v.args if isinstance(x, (int, float))]
        op = v.op
        if op == "between" and len(a) >= 2:
            lo, hi = a[0], a[1]
        elif op == "not_between" and len(a) >= 2:
            lo, hi = a[1] + 1, a[1] + 20
        elif op in ("gt", "ge") and a:
            lo = a[0] + (1 if op == "gt" else 0)
            hi = max(hi, lo + 50)
        elif op in ("lt", "le") and a:
            hi = a[0] - (1 if op == "lt" else 0)
            lo = min(lo, hi - 50)
        elif op == "eq" and a:
            lo = hi = a[0]
        elif op == "ne" and a:
            lo, hi = a[0] + 1, a[0] + 50
        return lo, hi

    def _guess_text(self, f: Field) -> str:
        t = normalize_label(f.title)
        fk = self.faker
        for pattern, make in self._rules():
            if re.search(pattern, t):
                return str(make())
        if f.type == QType.PARAGRAPH:
            return fk.paragraph(nb_sentences=self.rng.randint(2, 4))
        return fk.sentence(nb_words=self.rng.randint(2, 6)).rstrip(".")

    def _rules(self) -> List[tuple]:
        fk, r = self.faker, self.rng

        def safe(name: str, fallback: Callable[[], str]) -> Callable[[], str]:
            fn = getattr(fk, name, None)
            return fn if callable(fn) else fallback

        return [
            (r"\b(e ?mail|mail id|gmail)\b", fk.email),
            (r"\bfirst name\b|\bgiven name\b", fk.first_name),
            (r"\b(last name|surname|family name)\b", fk.last_name),
            (r"\b(company|organi[sz]ation|employer|firm)\b", fk.company),
            (r"\b(college|university|institute|school)\b",
             lambda: f"{fk.last_name()} {r.choice(['University', 'College', 'Institute of Technology'])}"),
            (r"\bname\b", fk.name),
            (r"\b(phone|mobile|contact|whatsapp|cell)\b", lambda: fk.numerify("9#########")),
            (r"\bage\b", lambda: str(r.randint(18, 60))),
            (r"\b(roll|enrol?ment|registration|student id|employee id|usn|prn|id number)\b",
             lambda: fk.bothify("??####").upper()),
            (r"\b(city|town)\b", fk.city),
            (r"\bcountry\b", fk.country),
            (r"\bstate\b", safe("state", fk.city)),
            (r"\b(zip|pin ?code|postal|postcode)\b", fk.postcode),
            (r"\baddress\b", lambda: fk.address().replace("\n", ", ")),
            (r"\b(job|role|designation|occupation|profession|position)\b", fk.job),
            (r"\b(website|url|link|portfolio|linkedin|github)\b", fk.url),
            (r"\b(dob|birth)\b", lambda: fk.date_of_birth(minimum_age=18, maximum_age=45).isoformat()),
            (r"\byear\b", lambda: str(r.randint(2018, dt.date.today().year))),
            (r"\b(how many|number of|count|quantity|amount)\b", lambda: str(r.randint(1, 20))),
            (r"\b(feedback|comment|suggestion|why|describe|explain|opinion|thoughts|anything else|reason)\b",
             lambda: fk.sentence(nb_words=r.randint(6, 16))),
            (r"\bpassword\b", lambda: "".join(r.choices(string.ascii_letters + string.digits, k=10))),
        ]


def _range_of(spec: Any) -> Optional[tuple]:
    """(min, max) when the weights value is {min: .., max: ..}, else None."""
    if isinstance(spec, dict):
        keys = {str(k) for k in spec if not str(k).startswith("_")}
        if keys and keys <= {"min", "max"}:
            return spec.get("min"), spec.get("max")
    return None


def _is_skip(spec: Any) -> bool:
    return isinstance(spec, str) and spec.strip().lower() == SKIP


def _text_of(v: Any) -> str:
    return yaml_spellings(v)[0]


def random_rows(form: Form, n: int, filler: RandomFiller) -> List[Dict[str, Any]]:
    """Generate n complete rows (branch-aware) using validate_row's page walk."""
    from ..templating import Context
    from ..validator import validate_row

    resolver = Resolver(form)  # built once, not once per row
    rows = []
    for i in range(n):
        ctx = Context(index=i, rng=filler.rng, faker=filler.faker)
        rows.append(validate_row(form, {}, i, filler=filler, ctx=ctx, resolver=resolver).answers)
    return rows
