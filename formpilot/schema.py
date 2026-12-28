"""Data model for a parsed Google Form.

A form is a list of pages. Each page holds fields. A *field* is one thing that
gets submitted under its own ``entry.<id>`` name, so a grid question becomes
one field per row.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import IntEnum
from functools import cached_property
from typing import Any, Dict, List, Optional

SUBMIT = -1  # page "index" meaning: submit the form after this point


class QType(IntEnum):
    SHORT = 0
    PARAGRAPH = 1
    MULTIPLE_CHOICE = 2
    DROPDOWN = 3
    CHECKBOX = 4
    LINEAR_SCALE = 5
    TEXT_ITEM = 6
    GRID = 7
    SECTION = 8
    DATE = 9
    TIME = 10
    IMAGE = 11
    VIDEO = 12
    FILE_UPLOAD = 13
    RATING = 18
    EMAIL = 1000  # pseudo type: the form's "collect email addresses" box

    @property
    def label(self) -> str:
        return TYPE_LABELS.get(self, self.name.title())


TYPE_LABELS = {
    QType.SHORT: "Short answer",
    QType.PARAGRAPH: "Paragraph",
    QType.MULTIPLE_CHOICE: "Multiple choice",
    QType.DROPDOWN: "Dropdown",
    QType.CHECKBOX: "Checkboxes",
    QType.LINEAR_SCALE: "Linear scale",
    QType.TEXT_ITEM: "Text",
    QType.GRID: "Grid",
    QType.SECTION: "Section",
    QType.DATE: "Date",
    QType.TIME: "Time",
    QType.IMAGE: "Image",
    QType.VIDEO: "Video",
    QType.FILE_UPLOAD: "File upload",
    QType.RATING: "Rating",
    QType.EMAIL: "Email address",
}

CHOICE_TYPES = {QType.MULTIPLE_CHOICE, QType.DROPDOWN, QType.CHECKBOX, QType.LINEAR_SCALE, QType.GRID, QType.RATING}
TEXT_TYPES = {QType.SHORT, QType.PARAGRAPH}


@dataclass
class Option:
    value: str
    is_other: bool = False
    goto: Optional[int] = None  # page index to jump to, SUBMIT, or None (no branching)


@dataclass
class Validation:
    kind: str  # number | text | length | regex | checkbox | unknown
    op: str  # gt, ge, lt, le, eq, ne, between, not_between, is_number, is_integer,
    #          contains, not_contains, url, email, max_chars, min_chars,
    #          regex_contains, regex_not_contains, matches, not_matches,
    #          at_least, at_most, exactly
    args: List[Any] = field(default_factory=list)
    message: Optional[str] = None

    def describe(self) -> str:
        a = self.args
        txt = {
            "gt": f"number > {a[0] if a else '?'}",
            "ge": f"number >= {a[0] if a else '?'}",
            "lt": f"number < {a[0] if a else '?'}",
            "le": f"number <= {a[0] if a else '?'}",
            "eq": f"number = {a[0] if a else '?'}",
            "ne": f"number != {a[0] if a else '?'}",
            "between": f"number between {a[0] if a else '?'} and {a[1] if len(a) > 1 else '?'}",
            "not_between": f"number not between {a[0] if a else '?'} and {a[1] if len(a) > 1 else '?'}",
            "is_number": "must be a number",
            "is_integer": "must be a whole number",
            "contains": f"must contain {a[0]!r}" if a else "must contain text",
            "not_contains": f"must not contain {a[0]!r}" if a else "must not contain text",
            "url": "must be a URL",
            "email": "must be an email address",
            "max_chars": f"at most {a[0] if a else '?'} characters",
            "min_chars": f"at least {a[0] if a else '?'} characters",
            "regex_contains": f"must contain pattern {a[0]!r}" if a else "regex",
            "regex_not_contains": f"must not contain pattern {a[0]!r}" if a else "regex",
            "matches": f"must match pattern {a[0]!r}" if a else "regex",
            "not_matches": f"must not match pattern {a[0]!r}" if a else "regex",
            "at_least": f"select at least {a[0] if a else '?'}",
            "at_most": f"select at most {a[0] if a else '?'}",
            "exactly": f"select exactly {a[0] if a else '?'}",
        }.get(self.op, f"{self.kind}:{self.op} {a}")
        return txt


@dataclass
class Field:
    key: str
    entry_id: Any  # int, or "emailAddress" for the email pseudo field
    title: str
    type: QType
    required: bool = False
    page: int = 0
    description: Optional[str] = None
    row: Optional[str] = None  # grid row label
    options: List[Option] = field(default_factory=list)
    multi: bool = False  # checkboxes / checkbox grid
    validation: Optional[Validation] = None
    scale_labels: Optional[List[str]] = None
    date_has_time: bool = False
    date_has_year: bool = True
    time_is_duration: bool = False
    supported: bool = True
    column_group: Optional[int] = None  # rows of a grid where each column can be picked only once

    @property
    def param(self) -> str:
        if self.type == QType.EMAIL:
            return "emailAddress"
        return f"entry.{self.entry_id}"

    @property
    def display_title(self) -> str:
        return f"{self.title} [{self.row}]" if self.row else self.title

    @property
    def has_other(self) -> bool:
        return any(o.is_other for o in self.options)

    @property
    def choices(self) -> List[str]:
        """Selectable option texts, without the free-text "Other" option."""
        return [o.value for o in self.options if not o.is_other]

    @property
    def is_choice(self) -> bool:
        return self.type in CHOICE_TYPES

    @property
    def branches(self) -> bool:
        return any(o.goto is not None for o in self.options)

    def value_hint(self) -> str:
        t = self.type
        if t == QType.DATE:
            base = "YYYY-MM-DD" if self.date_has_year else "MM-DD"
            return base + (" HH:MM" if self.date_has_time else "")
        if t == QType.TIME:
            return "HH:MM:SS (duration)" if self.time_is_duration else "HH:MM (24h)"
        if t == QType.EMAIL:
            return "email address"
        if t == QType.FILE_UPLOAD:
            return "file path(s)"
        if self.multi:
            return "list of options"
        if self.is_choice:
            return "one option"
        return "text"


@dataclass
class Page:
    index: int
    title: Optional[str] = None
    description: Optional[str] = None
    header_id: Optional[int] = None
    next_page: Optional[int] = None  # None = continue to index+1; SUBMIT; or a page index
    fields: List[Field] = field(default_factory=list)
    static_items: List[str] = field(default_factory=list)

    def default_next(self, page_count: int) -> int:
        if self.next_page is not None:
            return self.next_page
        return self.index + 1 if self.index + 1 < page_count else SUBMIT


@dataclass
class Form:
    form_id: str
    url: str
    title: str
    description: Optional[str] = None
    pages: List[Page] = field(default_factory=list)
    collect_email: int = 1  # 1 = off, 2 = verified (needs sign-in), 3 = responder input
    fbzx: Optional[str] = None
    fetched_at: Optional[str] = None

    # ---- lookups ---------------------------------------------------------
    @property
    def fields(self) -> List[Field]:
        return [f for p in self.pages for f in p.fields]

    @property
    def fillable(self) -> List[Field]:
        return [f for f in self.fields if f.supported]

    @cached_property
    def _by_key(self) -> Dict[str, Field]:
        return {f.key: f for f in self.fields}

    def get_field(self, key: str) -> Field:
        return self._by_key[key]

    @property
    def unsupported(self) -> List[Field]:
        return [f for f in self.fields if not f.supported]

    @property
    def view_url(self) -> str:
        return f"https://docs.google.com/forms/d/{self.form_id}/viewform"

    @property
    def response_url(self) -> str:
        return f"https://docs.google.com/forms/d/{self.form_id}/formResponse"

    # ---- (de)serialisation -----------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        for p in d["pages"]:
            for f in p["fields"]:
                f["type"] = int(f["type"])
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Form":
        pages = []
        for p in d.get("pages", []):
            fields = []
            for f in p.get("fields", []):
                f = dict(f)
                f["type"] = QType(f["type"])
                f["options"] = [Option(**o) for o in f.get("options", [])]
                if f.get("validation"):
                    f["validation"] = Validation(**f["validation"])
                fields.append(Field(**f))
            pages.append(Page(**{**p, "fields": fields}))
        return cls(**{**d, "pages": pages})
