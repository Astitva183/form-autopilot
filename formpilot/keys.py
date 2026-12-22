"""Readable, stable keys for form fields (``full_name``, ``rate_us__speed``...)."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import List, Optional, Set

MAX_LEN = 40


def slugify(text: Optional[str], fallback: str = "q") -> str:
    if not text:
        return fallback
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"<[^>]+>", " ", text)  # stray HTML in titles
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    if not text:
        return fallback
    if len(text) > MAX_LEN:
        text = text[:MAX_LEN].rstrip("_")
    if text[0].isdigit():
        text = "q_" + text
    return text


class KeyMaker:
    """Hands out unique keys: a second ``name`` becomes ``name_2``."""

    def __init__(self) -> None:
        self.used: Set[str] = set()

    def make(self, title: Optional[str], row: Optional[str] = None, fallback: str = "q") -> str:
        base = slugify(title, fallback)
        if row is not None:
            base = f"{base}__{slugify(row, 'row')}"
        key, n = base, 2
        while key in self.used:
            key = f"{base}_{n}"
            n += 1
        self.used.add(key)
        return key


# letters NFKD does not split into base letter + accent
_LETTERS = str.maketrans({"đ": "d", "ø": "o", "ł": "l", "ı": "i", "æ": "ae", "œ": "oe"})


def normalize_label(text: str) -> str:
    """Loose form of a label for matching: lower case, no accents or punctuation.
    Letters of every script are kept, so Hindi or Japanese titles can be matched too."""
    return _normalize(str(text))


@lru_cache(maxsize=4096)  # the same titles and options are compared over and over
def _normalize(text: str) -> str:
    out = []
    for ch in unicodedata.normalize("NFKD", text).casefold().translate(_LETTERS):
        if "\u0300" <= ch <= "\u036f":  # an accent
            continue
        out.append(ch if unicodedata.category(ch)[0] in "LNM" else " ")
    return " ".join("".join(out).split())


def signs(text: str) -> List[str]:
    """Symbols that change the meaning but vanish in normalize_label: O+ / O-ve, C / C# / C++, -1 / 1, < 5."""
    t = str(text).replace("\u2212", "-").strip()
    out = sorted(c for c in t if c in "+#<>")
    if re.match(r"-\s*\d", t):
        out.append("-")
    if re.search(r"-\s*(ve)?$", t, re.I):
        out.append("-")
    return out


_SMALL_WORDS = {"a", "an", "the", "of", "to", "in", "on", "at", "for", "is"}


def _words(text: str) -> List[str]:
    words = normalize_label(text).split()
    return [w for w in words[:-1] if w not in _SMALL_WORDS] + words[-1:]


def same_but_typo(a: str, b: str) -> bool:
    """True when two labels differ only by spelling slips inside words.

    Deliberately strict, because a wrong guess sends a wrong answer: numbers and
    short words must be equal and each word keeps its first letter, so "Tuesday"
    is not "Thursday", "Satisfied" is not "Unsatisfied", "10-20" is not "10-30".
    """
    if signs(a) != signs(b):
        return False
    x, y = _words(a), _words(b)
    if not x or not y:
        return False
    if len(x) != len(y):  # "Whats App" / "WhatsApp"
        return "".join(x) == "".join(y) and not any(c.isdigit() for c in "".join(x))
    return all(p == q or _slip(p, q) for p, q in zip(x, y))


def _slip(p: str, q: str) -> bool:
    """One missing, extra or swapped letter. A changed letter only counts in long
    words, since Ireland / Iceland and Black / Block are different answers."""
    short = min(len(p), len(q))
    if short < 4 or p[0] != q[0] or any(c.isdigit() for c in p + q) or _distance(p, q) > 1:
        return False
    return len(p) != len(q) or short >= 9 or sorted(p) == sorted(q)


def _distance(p: str, q: str) -> int:
    """Edit distance; swapping two neighbouring letters counts as one edit."""
    prev2: List[int] = []
    prev = list(range(len(q) + 1))
    for i, a in enumerate(p, 1):
        cur = [i]
        for j, b in enumerate(q, 1):
            best = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a != b))
            if i > 1 and j > 1 and a == q[j - 2] and p[i - 2] == b:
                best = min(best, prev2[j - 2] + 1)
            cur.append(best)
        prev2, prev = prev, cur
    return prev[-1]
