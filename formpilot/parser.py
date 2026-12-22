"""Turn the raw ``FB_PUBLIC_LOAD_DATA_`` array into a :class:`Form`.

Layout of the array (as far as anyone outside Google knows it)::

    data[1][0]   form description
    data[1][1]   items
    data[1][8]   form title
    data[1][10][6]  collect email: 1 off, 2 verified, 3 responder input
    data[3]      file name
    data[14]     "e/<form id>"

    item = [item_id, title, description, type, subs, goto(sections only), _, _, grid rule, ...]
    sub  = [entry_id, options, required, labels/row, validation, _, time_flags,
            date_flags, _, _, _, grid_flags]
    option = [text, _, goto, _, is_other]

Section items (type 8) start a new page. The ``goto`` stored on a section
header says where to go after the page *before* it (Apps Script's
PageBreakItem.getGoToPage). Goto values: positive = header id of the target
page, -2 = next section, -3 = submit.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, List, Optional

from .keys import KeyMaker
from .schema import SUBMIT, Field, Form, Option, Page, QType, Validation

GOTO_NEXT = -2
GOTO_SUBMIT = -3

STATIC_TYPES = {QType.TEXT_ITEM, QType.IMAGE, QType.VIDEO}

_NUMBER_OPS = {1: "gt", 2: "ge", 3: "lt", 4: "le", 5: "eq", 6: "ne", 7: "between", 8: "not_between",
               9: "is_number", 10: "is_integer"}
_TEXT_OPS = {100: "contains", 101: "not_contains", 102: "url", 103: "email"}
_LENGTH_OPS = {202: "max_chars", 203: "min_chars"}
_REGEX_OPS = {299: "regex_contains", 300: "regex_not_contains", 301: "matches", 302: "not_matches"}
_CHECKBOX_OPS = {200: "at_least", 201: "at_most", 204: "exactly"}
_ONE_PER_COLUMN = 205  # grid rule "limit to one response per column", stored on the item itself
_KINDS = {1: ("number", _NUMBER_OPS), 2: ("text", _TEXT_OPS), 6: ("length", _LENGTH_OPS),
          4: ("regex", _REGEX_OPS), 7: ("checkbox", _CHECKBOX_OPS)}


def _get(seq: Any, *idx: int, default: Any = None) -> Any:
    """Safe nested indexing: _get(x, 1, 10, 6)."""
    cur = seq
    for i in idx:
        if not isinstance(cur, list) or i >= len(cur) or i < -len(cur):
            return default
        cur = cur[i]
    return default if cur is None else cur


def _num(x: Any) -> Any:
    try:
        f = float(x)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return x


def parse_validation(raw: Any) -> Optional[Validation]:
    rule = _get(raw, 0)
    if not isinstance(rule, list) or not rule:
        return None
    kind_id, op_id = _get(rule, 0), _get(rule, 1)
    kind, ops = _KINDS.get(kind_id, ("unknown", {}))
    op = ops.get(op_id, f"op{op_id}")
    args = _get(rule, 2, default=[]) or []
    if kind in ("number", "length", "checkbox"):
        args = [_num(a) for a in args]
    msg = _get(rule, 3)
    return Validation(kind=kind, op=op, args=list(args), message=msg if isinstance(msg, str) else None)


def split_pages(items: List[list]) -> List[List[list]]:
    """Page 0 is everything before the first section header (it may be empty)."""
    pages: List[List[list]] = [[]]
    for item in items:
        if _get(item, 3) == QType.SECTION:
            pages.append([item])
        else:
            pages[-1].append(item)
    return pages


def parse_form(raw: Any, url: str = "", fbzx: Optional[str] = None) -> Form:
    items = _get(raw, 1, 1, default=[]) or []
    raw_pages = split_pages(items)

    header_to_page: Dict[int, int] = {}
    for i, page in enumerate(raw_pages):
        if page and _get(page[0], 3) == QType.SECTION:
            header_to_page[page[0][0]] = i
    count = len(raw_pages)

    def resolve(goto: Any, page_index: int) -> Optional[int]:
        if goto is None:
            return None
        if goto == GOTO_SUBMIT:
            return SUBMIT
        if isinstance(goto, int) and goto > 0:
            return header_to_page.get(goto)
        # GOTO_NEXT and anything unknown: continue in order
        return page_index + 1 if page_index + 1 < count else SUBMIT

    km = KeyMaker()
    pages: List[Page] = []

    collect_email = _get(raw, 1, 10, 6, default=1)
    if not isinstance(collect_email, int):
        collect_email = 1

    for pi, raw_page in enumerate(raw_pages):
        page = Page(index=pi)
        body = raw_page
        if raw_page and _get(raw_page[0], 3) == QType.SECTION:
            head = raw_page[0]
            page.header_id = head[0]
            page.title = _get(head, 1)
            page.description = _get(head, 2)
            body = raw_page[1:]
            # this header's goto belongs to the previous page
            if pi > 0:
                nav = resolve(_get(head, 5), pi - 1)
                if _get(head, 5) is not None and _get(head, 5) != GOTO_NEXT:
                    pages[pi - 1].next_page = nav

        if pi == 0 and collect_email in (2, 3):
            page.fields.append(Field(key=km.make("email"), entry_id="emailAddress", title="Email address",
                                     type=QType.EMAIL, required=True, page=0))

        for item in body:
            page.fields.extend(_parse_item(item, pi, km, resolve, page))
        pages.append(page)

    form_id = _get(raw, 14) or ""
    if not form_id and url:
        from .fetcher import form_id_from_url

        form_id = form_id_from_url(url) or ""
    title = _get(raw, 1, 8) or _get(raw, 3) or "Untitled form"
    return Form(
        form_id=form_id,
        url=url or (f"https://docs.google.com/forms/d/{form_id}/viewform" if form_id else ""),
        title=title,
        description=_get(raw, 1, 0),
        pages=pages,
        collect_email=collect_email,
        fbzx=fbzx,
        fetched_at=_dt.datetime.now().isoformat(timespec="seconds"),
    )


def _parse_item(item: list, page_index: int, km: KeyMaker, resolve, page: Page) -> List[Field]:
    try:
        qtype = QType(_get(item, 3))
    except ValueError:
        page.static_items.append(f"(unknown item type {_get(item, 3)}) {_get(item, 1) or ''}".strip())
        return []
    title = _get(item, 1) or ""
    desc = _get(item, 2)

    if qtype in STATIC_TYPES:
        page.static_items.append(f"{qtype.label}: {title}".rstrip(": "))
        return []

    subs = _get(item, 4, default=[]) or []
    fields: List[Field] = []
    for sub in subs:
        entry_id = _get(sub, 0)
        raw_opts = _get(sub, 1, default=[]) or []
        options = [
            Option(
                value=str(_get(o, 0, default="")),
                is_other=_get(o, 4) == 1,
                goto=resolve(_get(o, 2), page_index),
            )
            for o in raw_opts
            if isinstance(o, list)
        ]
        f = Field(
            key="",
            entry_id=entry_id,
            title=title or (page.title if qtype == QType.GRID and page.title else f"Question {entry_id}"),
            type=qtype,
            required=_get(sub, 2) == 1,
            page=page_index,
            description=desc,
            options=options,
        )
        labels = _get(sub, 3)
        if qtype == QType.GRID:
            f.row = (labels or [None])[0] or f"Row {len(fields) + 1}"
            f.multi = _get(sub, 11, 0) == 1
            if _get(item, 8, 0, 1) == _ONE_PER_COLUMN:
                f.column_group = _get(item, 0)
        elif qtype == QType.LINEAR_SCALE and labels:
            f.scale_labels = [str(x) for x in labels]
        elif qtype == QType.CHECKBOX:
            f.multi = True
        elif qtype == QType.RATING and not options:
            f.options = [Option(str(i)) for i in range(1, 6)]
        elif qtype == QType.DATE:
            flags = _get(sub, 7, default=[0, 1])
            f.date_has_time = _get(flags, 0) == 1
            f.date_has_year = _get(flags, 1, default=1) == 1
        elif qtype == QType.TIME:
            f.time_is_duration = _get(sub, 6, 0) == 1
        elif qtype == QType.FILE_UPLOAD:
            f.supported = False

        if qtype in (QType.SHORT, QType.PARAGRAPH, QType.CHECKBOX):
            f.validation = parse_validation(_get(sub, 4))

        if qtype == QType.GRID and not title:
            f.key = km.make(f.row, fallback=f"q{entry_id}")  # untitled grid: key by row only
        else:
            f.key = km.make(title, f.row, fallback=f"q{entry_id}")
        fields.append(f)
    return fields


def fetch_form(url: str, http=None) -> Form:
    from .fetcher import fetch_raw

    raw, fbzx, final = fetch_raw(url, http)
    return parse_form(raw, final, fbzx)
