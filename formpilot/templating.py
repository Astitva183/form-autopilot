"""``{{...}}`` placeholders inside answer values, rendered once per response.

    {{today}}            2026-12-17 (also {{today:%d/%m/%Y}})
    {{yesterday}} {{tomorrow}}
    {{now}}              14:05      (also {{now:%H:%M:%S}}; %-H drops the zero, on any OS)
    {{rand:1-10}}        random whole number in the range
    {{choice:A|B|C}}     one of the listed values
    {{faker:name}}       any Faker provider: name, email, city, phone_number, company...
    {{profile:email}}    a value from your saved profile
    {{n}}                1-based response number
    {{uuid}}             random id
    {{random}}           (whole value only) let the random filler pick a valid answer

Anything else in double braces is an error, so a typo is never sent as an answer.
"""

from __future__ import annotations

import datetime as dt
import random
import re
import uuid
from typing import Any, Dict, Optional

RANDOM = "{{random}}"
_TOKEN = re.compile(r"\{\{\s*([a-zA-Z_]+)\s*(?::([^}]*))?\}\}")
_BRACES = re.compile(r"\{\{[^{}]*\}\}")
_RANDOM_RE = re.compile(r"\s*\{\{\s*random\s*\}\}\s*", re.I)
_RANGE = re.compile(r"(-?\d+)\s*-\s*(-?\d+)")


class TemplateError(ValueError):
    pass


class Context:
    def __init__(self, index: int = 0, profile: Optional[Dict[str, Any]] = None,
                 faker: Any = None, rng: Optional[random.Random] = None,
                 now: Optional[dt.datetime] = None):
        self.index = index
        self.profile = profile or {}
        self._faker = faker
        self._rng = rng
        self.now = now or dt.datetime.now()

    @property
    def rng(self) -> random.Random:  # made on first use: most rows have no placeholders
        if self._rng is None:
            self._rng = random.Random()
        return self._rng

    @property
    def faker(self):
        if self._faker is None:
            from faker import Faker

            self._faker = Faker()
        return self._faker


_NOPAD = re.compile(r"%[-#]([a-zA-Z])")


def strftime(value: "dt.date", fmt: str) -> str:
    """strftime that understands %-d / %#d (no zero padding) on every OS.
    Windows only knows %#d and Linux/macOS only %-d, so do it ourselves."""
    def unpad(m: "re.Match[str]") -> str:
        out = value.strftime("%" + m.group(1))
        return out.lstrip("0") or "0"
    return value.strftime(_NOPAD.sub(lambda m: unpad(m).replace("%", "%%"), fmt))


def _sub(m: "re.Match[str]", ctx: Context) -> str:
    name, arg = m.group(1).lower(), (m.group(2) or "").strip()
    today = ctx.now.date()
    if name in ("today", "yesterday", "tomorrow"):
        d = today + dt.timedelta(days={"today": 0, "yesterday": -1, "tomorrow": 1}[name])
        return strftime(d, arg) if arg else d.isoformat()
    if name == "now":
        return strftime(ctx.now, arg or "%H:%M")
    if name == "rand":
        r = _RANGE.fullmatch(arg)
        if not r or int(r.group(1)) > int(r.group(2)):
            raise TemplateError(f"{{{{rand:{arg}}}}}: use {{{{rand:LOW-HIGH}}}}, e.g. {{{{rand:1-10}}}}")
        return str(ctx.rng.randint(int(r.group(1)), int(r.group(2))))
    if name == "choice":
        opts = [o.strip() for o in arg.split("|") if o.strip()]
        if not opts:
            raise TemplateError("{{choice:...}} needs options separated by |")
        return ctx.rng.choice(opts)
    if name == "faker":
        try:
            fn = None if arg.startswith(("_", "seed")) else getattr(ctx.faker, arg, None)
        except Exception:  # some Faker attributes refuse to be read
            fn = None
        if not callable(fn):
            raise TemplateError(f"unknown faker provider {arg!r}")
        try:
            return str(fn())
        except Exception as e:
            raise TemplateError(f"{{{{faker:{arg}}}}} can't be used here ({e})") from None
    if name == "profile":
        if arg not in ctx.profile:
            raise TemplateError(f"profile has no {arg!r} (run: formpilot profile set {arg} VALUE)")
        return str(ctx.profile[arg])
    if name == "n":
        return str(ctx.index + 1)
    if name == "uuid":
        return uuid.uuid4().hex[:12]
    if name == "random":
        raise TemplateError("{{random}} must be the whole value, not part of a text")
    raise TemplateError(f"unknown placeholder {{{{{name}}}}}")


def render(value: Any, ctx: Context) -> Any:
    if isinstance(value, list):
        if len(value) == 1:  # ["{{random}}"] in a checkbox answer
            only = render(value[0], ctx)
            return RANDOM if only == RANDOM else [only]
        out = [render(v, ctx) for v in value]
        if RANDOM in out:
            raise TemplateError("{{random}} must be the whole answer, not one item of a list")
        return out
    if not isinstance(value, str) or "{{" not in value:
        return value
    if _RANDOM_RE.fullmatch(value):
        return RANDOM
    for m in _BRACES.finditer(value):
        if not _TOKEN.fullmatch(m.group()):
            raise TemplateError(f"{m.group()} is not a placeholder; see the list in the README, e.g. {{{{faker:name}}}}")
    return _TOKEN.sub(lambda m: _sub(m, ctx), value)
