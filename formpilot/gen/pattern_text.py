"""Make up a text that matches a regular expression ("roll number must match [A-Z]{2}\\d{4}")."""

from __future__ import annotations

import random
import string
from typing import Any, List, Optional

try:
    from re import _constants as C, _parser as P  # Python 3.11+
except ImportError:  # pragma: no cover - older Python
    import sre_constants as C  # type: ignore[no-redef]
    import sre_parse as P  # type: ignore[no-redef]

_PRINTABLE = string.ascii_letters + string.digits + " -_.,/#@+():;&"
_CATEGORY = {
    C.CATEGORY_DIGIT: str.isdigit,
    C.CATEGORY_NOT_DIGIT: lambda c: not c.isdigit(),
    C.CATEGORY_WORD: lambda c: c.isalnum() or c == "_",
    C.CATEGORY_NOT_WORD: lambda c: not (c.isalnum() or c == "_"),
    C.CATEGORY_SPACE: str.isspace,
    C.CATEGORY_NOT_SPACE: lambda c: not c.isspace(),
}


class _Cannot(Exception):
    pass


def text_matching(pattern: str, rng: random.Random) -> Optional[str]:
    """A random text for the pattern, or None when it uses something too special
    (look-aheads...). The caller still has to check the result."""
    try:
        return _sequence(P.parse(pattern), rng, {})
    except (_Cannot, P.error, IndexError, OverflowError, RecursionError):
        return None


def _in_set(items: List[Any], ch: str) -> bool:
    negate = bool(items) and items[0][0] is C.NEGATE
    hit = False
    for op, arg in items[1:] if negate else items:
        if op is C.LITERAL:
            hit = hit or ord(ch) == arg
        elif op is C.RANGE:
            hit = hit or arg[0] <= ord(ch) <= arg[1]
        elif op is C.CATEGORY:
            if arg not in _CATEGORY:
                raise _Cannot
            hit = hit or _CATEGORY[arg](ch)
        else:
            raise _Cannot
    return hit != negate


def _from_set(items: List[Any], rng: random.Random) -> str:
    pool = [c for c in _PRINTABLE if _in_set(items, c)]
    if not pool:  # another script: [\u0900-\u097f]
        pool = [chr(arg[0] if op is C.RANGE else arg) for op, arg in items if op in (C.RANGE, C.LITERAL)]
    return rng.choice(pool)


def _sequence(tokens: Any, rng: random.Random, groups: dict) -> str:
    out = []
    for op, arg in tokens:
        if op is C.LITERAL:
            out.append(chr(arg))
        elif op is C.NOT_LITERAL:
            out.append(rng.choice([c for c in string.ascii_letters if ord(c) != arg]))
        elif op is C.ANY:
            out.append(rng.choice(string.ascii_lowercase))
        elif op is C.IN:
            out.append(_from_set(list(arg), rng))
        elif op is C.BRANCH:
            out.append(_sequence(rng.choice(arg[1]), rng, groups))
        elif op is C.SUBPATTERN:
            text = _sequence(arg[-1], rng, groups)
            groups[arg[0]] = text
            out.append(text)
        elif op is C.GROUPREF:
            out.append(groups.get(arg, ""))
        elif op in (C.MAX_REPEAT, C.MIN_REPEAT):
            low, high, inner = arg
            if low > 1000:
                raise _Cannot
            for _ in range(rng.randint(low, min(high, max(low, 1) + 5))):
                out.append(_sequence(inner, rng, groups))
        elif op is not C.AT:  # ^ $ \b need no text; anything else (look-aheads) is beyond us
            raise _Cannot
    return "".join(out)
