"""Readable, stable keys for form fields (``full_name``, ``rate_us__speed``...)."""

from __future__ import annotations

import re
import unicodedata
from typing import Optional, Set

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


def normalize_label(text: str) -> str:
    """Loose form of a label for matching: lower case, letters and digits only."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
