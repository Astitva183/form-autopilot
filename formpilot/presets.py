"""Saved submit commands: ``formpilot run NAME`` instead of a long line.

One YAML file per preset in ``~/.formpilot/presets/`` (or ``$FORMPILOT_PRESETS``)::

    form: https://docs.google.com/forms/d/e/.../viewform
    data: /home/asha/reports/daily.yaml
    set:
      Status: Done
    delay: 2-6
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Optional

from .data_io import DataError, load_yaml, read_text


@dataclass
class SubmitOptions:
    """What `submit` needs to know. A preset is one of these, saved."""
    form: str
    data: Optional[str] = None
    random: bool = False
    n: int = 1
    set: Dict[str, str] = field(default_factory=dict)
    profile: bool = False
    fill_random: bool = False
    weights: Optional[str] = None
    seed: Optional[int] = None
    locale: Optional[str] = None
    skip_optional: float = 0.25
    delay: str = "1-3"
    limit: Optional[int] = None
    browser: bool = False
    headless: bool = False


_TYPES: Dict[str, tuple] = {
    "form": (str,), "data": (str,), "random": (bool,), "n": (int,), "set": (dict,), "profile": (bool,),
    "fill_random": (bool,), "weights": (str,), "seed": (int,), "locale": (str,), "skip_optional": (int, float),
    "delay": (str, int, float), "limit": (int,), "browser": (bool,), "headless": (bool,),
}


def folder() -> Path:
    env = os.environ.get("FORMPILOT_PRESETS")
    return Path(env).expanduser() if env else Path.home() / ".formpilot" / "presets"


def path_for(name: str) -> Path:
    if not re.fullmatch(r"\w[\w-]*", name):
        raise ValueError(f"preset name {name!r}: use letters, digits, - and _ only")
    return folder() / f"{name}.yaml"


def names() -> List[str]:
    return sorted(p.stem for p in folder().glob("*.yaml")) if folder().is_dir() else []


def save(name: str, opts: SubmitOptions) -> Path:
    """Write the options that differ from the defaults. Files are stored with their
    full path, so that the preset works from any folder (cron, Task Scheduler)."""
    import yaml

    out: Dict[str, Any] = {}
    for f in fields(opts):
        value = getattr(opts, f.name)
        if f.name != "form" and value == getattr(SubmitOptions(form=""), f.name):
            continue
        is_file = f.name in ("data", "weights") or (f.name == "form" and not is_link(value))
        out[f.name] = str(Path(value).expanduser().resolve()) if is_file else value
    p = path_for(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(out, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return p


def is_link(ref: str) -> bool:  # else: a schema file saved by `fetch --json`
    return not Path(ref).expanduser().is_file()


def load(name: str) -> SubmitOptions:
    p = path_for(name)
    if not p.is_file():
        have = names()
        raise DataError(f"no preset called {name!r}; " + (f"you have: {', '.join(have)}" if have else
                        "save one with: formpilot preset save NAME FORM ..."))
    raw = load_yaml(read_text(p), str(p))
    if not isinstance(raw, dict) or not raw.get("form"):
        raise DataError(f"{p}: a preset needs at least a form: link")
    raw = {k: v for k, v in raw.items() if v is not None}
    for key, value in raw.items():
        types = _TYPES.get(str(key))
        if types is None:
            raise DataError(f"{p}: unknown setting {key!r}; use {', '.join(_TYPES)}")
        if not isinstance(value, types) or (isinstance(value, bool) and bool not in types):
            raise DataError(f"{p}: {key} can't be {value!r}")
    if raw.get("n", 1) < 1 or raw.get("limit", 1) < 1 or not 0 <= raw.get("skip_optional", 0) <= 1:
        raise DataError(f"{p}: n and limit start at 1, skip_optional goes from 0 to 1")
    raw["set"] = {str(k): v for k, v in raw.get("set", {}).items()}
    raw["delay"] = str(raw.get("delay", "1-3"))
    return SubmitOptions(**raw)


def delete(name: str) -> None:
    load_path = path_for(name)
    if not load_path.is_file():
        raise DataError(f"no preset called {name!r}")
    load_path.unlink()
