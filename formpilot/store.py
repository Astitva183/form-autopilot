"""Local cache of form schemas and submission logs (``./.formpilot/``)."""

from __future__ import annotations

import contextlib
import json
import os
import re
from pathlib import Path
from typing import Any, List, Optional, Tuple

from .data_io import read_text
from .fetcher import FormError, LoginRequired, NetworkError
from .schema import Form


def home() -> Path:
    return Path(os.environ.get("FORMPILOT_HOME", ".formpilot"))


def _safe(form_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", form_id.replace("e/", ""))[-24:] or "form"


def cache_path(form_id: str) -> Path:
    return home() / "forms" / f"{_safe(form_id)}.json"


def save_form(form: Form, path: Optional[Path] = None) -> Path:
    p = path or cache_path(form.form_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(form.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def load_form_file(path: str) -> Form:
    hint = "save one with: formpilot fetch FORM_LINK --json form.json"
    try:
        data = json.loads(read_text(Path(path)))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise FormError(f"{path} is not a form schema ({hint})") from None
    if not isinstance(data, dict) or "form_id" not in data or "pages" not in data:
        raise FormError(f"{path} is not a form schema; it looks like a different kind of file ({hint})")
    try:
        return Form.from_dict(data)
    except (KeyError, TypeError, ValueError, IndexError) as e:
        raise FormError(f"{path}: damaged form schema ({e}); {hint}") from None


def load_cached(form_id: str) -> Optional[Form]:
    p = cache_path(form_id)
    if not p.exists():
        return None
    try:
        return load_form_file(str(p))
    except FormError:  # damaged cache: ignore it, the next fetch rewrites it
        return None


def run_log_path(form: Form, label: str) -> Path:
    label = re.sub(r"[^A-Za-z0-9_.-]", "_", label) or "run"
    return home() / "runs" / f"{_safe(form.form_id)}-{label}.csv"


def diff_forms(old: Form, new: Form) -> List[str]:
    """Human-readable list of changes between two versions of a form."""
    changes: List[str] = []
    if old.title != new.title:
        changes.append(f"title: {old.title!r} -> {new.title!r}")
    if len(old.pages) != len(new.pages):
        changes.append(f"pages: {len(old.pages)} -> {len(new.pages)}")
    o = {f.param: f for f in old.fields}
    n = {f.param: f for f in new.fields}
    for p in (p for p in n if p not in o):
        changes.append(f"added: {n[p].display_title} ({n[p].type.label}, key {n[p].key})")
    for p in (p for p in o if p not in n):
        changes.append(f"removed: {o[p].display_title} (key {o[p].key})")
    old_heads, new_heads = ([pg.header_id for pg in form.pages] for form in (old, new))

    def target(goto: Optional[int], heads: List[Optional[int]]) -> Any:
        """Where a jump leads, independent of page numbers (they shift when a page is added)."""
        return goto if goto is None or goto < 0 or goto >= len(heads) else (heads[goto] or "first page")

    for p in (p for p in n if p in o):
        a, b = o[p], n[p]
        if a.display_title != b.display_title:
            changes.append(f"renamed: {a.display_title!r} -> {b.display_title!r}")
        if a.type != b.type:
            changes.append(f"{b.display_title}: type {a.type.label} -> {b.type.label}")
        if a.required != b.required:
            changes.append(f"{b.display_title}: {'now required' if b.required else 'no longer required'}")
        if a.choices != b.choices:
            gone = [c for c in a.choices if c not in b.choices]
            new_ = [c for c in b.choices if c not in a.choices]
            bits = ([f"-{gone}"] if gone else []) + ([f"+{new_}"] if new_ else []) or ["reordered"]
            changes.append(f"{b.display_title}: options {' '.join(bits)}")
        elif [target(x.goto, old_heads) for x in a.options] != [target(x.goto, new_heads) for x in b.options]:
            changes.append(f"{b.display_title}: answers lead to different pages")
        if a.has_other != b.has_other:
            changes.append(f"{b.display_title}: 'Other' {'added' if b.has_other else 'removed'}")
        rule_a, rule_b = (x.validation.describe() if x.validation else "none" for x in (a, b))
        if rule_a != rule_b:
            changes.append(f"{b.display_title}: rule {rule_a} -> {rule_b}")
    return changes


def load_form(ref: str, *, use_cache_on_error: bool = True, browser: Any = None,
              saved_ok: bool = True) -> Tuple[Form, Optional[List[str]], str]:
    """Load a form from a URL (live) or a saved schema JSON file.

    ``browser``: a BrowserSession to read it with, for forms that need an
    account. Without one, such a form comes from the cache if ``saved_ok``.
    Returns (form, changes since the cached copy or None, source) where source
    is "file", "live", "cache" (offline) or "saved" (needs an account).
    """
    from .fetcher import form_id_from_url
    from .parser import fetch_form, parse_form

    is_link = ref.startswith(("http://", "https://"))
    if not is_link and Path(ref).is_file():
        return load_form_file(ref), None, "file"
    if not is_link:
        if not any(host in ref for host in ("forms.gle/", "docs.google.com/")):
            raise FormError(f"{ref!r} is not a form link, and there is no such file")
        ref = "https://" + ref  # link pasted without https://
    try:
        if browser is not None:
            raw, fbzx, final = browser.read(ref)
            form = parse_form(raw, final, fbzx)
        else:
            form = fetch_form(ref)
    except (NetworkError, LoginRequired) as e:
        private = isinstance(e, LoginRequired)
        fid = form_id_from_url(ref)
        cached = load_cached(fid) if fid and (saved_ok if private else use_cache_on_error) else None
        if cached is None:
            raise
        return cached, None, "saved" if private else "cache"
    old = load_cached(form.form_id)
    changes = diff_forms(old, form) if old else None
    with contextlib.suppress(OSError):  # a read-only folder is no reason to stop: this is only a cache
        save_form(form)
    return form, changes, "live"
