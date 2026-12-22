"""Load API keys and settings from ``.env`` files.

Read in this order, first value wins:

1. variables already set in the environment
2. ``./.env`` (the folder you run formpilot from)
3. ``~/.formpilot/.env`` (your personal defaults)

Format: ``KEY=value`` per line; ``export KEY=value``, quotes and ``#``
comments are fine.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")

_QUOTED = re.compile(r"""^(?:"((?:[^"\\]|\\.)*)"|'([^']*)')\s*(?:#.*)?$""")  # "value"  # comment


def default_paths() -> List[Path]:
    return [Path.cwd() / ".env", Path.home() / ".formpilot" / ".env"]


def parse(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        quoted = _QUOTED.match(val)
        if quoted:
            val = quoted.group(1) if quoted.group(1) is not None else quoted.group(2)
            if quoted.group(1) is not None:
                val = val.replace("\\n", "\n").replace('\\"', '"')
        else:
            val = re.split(r"(?:^|\s)#", val, maxsplit=1)[0].strip()
        out[key] = val
    return out


def load(paths: Optional[Sequence[Path]] = None) -> List[Path]:
    """Set variables that aren't set yet. Returns the files that were read."""
    loaded = []
    for p in paths if paths is not None else default_paths():
        try:
            if not p.is_file():
                continue
            values = parse(p.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            continue
        for k, v in values.items():
            os.environ.setdefault(k, v)
        loaded.append(p)
    return loaded
