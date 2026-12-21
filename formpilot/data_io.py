"""Read and write answer files: JSON, JSONL, YAML and CSV/TSV.

A file holds a list of responses. Each response maps a column to a value.
Columns can be a field key (``full_name``), the question title
("Full name"), ``entry.123`` or ``123``. Keys that start with ``_`` are notes
and are ignored.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .schema import Form

Row = Dict[str, Any]


class DataError(Exception):
    pass


def load_yaml(text: str, src: str) -> Any:
    """yaml.safe_load, with a one-line error that names the file and line."""
    import yaml

    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" line {mark.line + 1}" if mark is not None else ""
        what = getattr(e, "problem", None) or str(e).splitlines()[0]
        raise DataError(f"{src}{where}: not valid YAML ({what})") from None


def _rows_from_obj(obj: Any, src: str) -> List[Row]:
    if isinstance(obj, dict) and "responses" in obj:
        obj = obj["responses"]
    if isinstance(obj, dict):
        obj = [obj]
    if not isinstance(obj, list) or not all(isinstance(r, dict) for r in obj):
        raise DataError(f"{src}: expected a list of objects or {{\"responses\": [...]}}")
    return obj


def parse_text(text: str, fmt: str = "json", src: str = "<text>") -> List[Row]:
    fmt = fmt.lower().lstrip(".")
    if fmt == "json":
        try:
            return _rows_from_obj(json.loads(text), src)
        except json.JSONDecodeError as e:
            raise DataError(f"{src}: invalid JSON ({e})") from e
    if fmt == "jsonl":
        rows = []
        for n, line in enumerate(text.splitlines(), 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise DataError(f"{src}:{n}: invalid JSON ({e})") from e
        return _rows_from_obj(rows, src)
    if fmt in ("yaml", "yml"):
        return _rows_from_obj(load_yaml(text, src), src)
    if fmt in ("csv", "tsv"):
        delim = "\t" if fmt == "tsv" else ","
        header = text.split("\n", 1)[0]
        if fmt == "csv" and "," not in header and ";" in header:
            delim = ";"  # Excel in many European locales
        # read from a stream, not a list of lines: a quoted cell can span lines (Alt+Enter in Excel)
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delim)
        return [{k.strip(): (v if v != "" else None) for k, v in r.items() if k} for r in reader]
    raise DataError(f"{src}: unsupported format {fmt!r} (use .json, .jsonl, .yaml, .csv or .tsv)")


def load_rows(path: str) -> List[Row]:
    p = Path(path)
    if not p.exists():
        raise DataError(f"file not found: {path}")
    if p.is_dir():
        raise DataError(f"{path} is a folder; give the answers file inside it")
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Excel on Windows saves "CSV (Comma delimited)" in the ANSI code page
        text = raw.decode("cp1252", errors="replace")
    return parse_text(text, p.suffix or "json", str(p))


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return "; ".join(str(x) for x in v)
    return str(v)


def save_rows(path: str, rows: List[Row], form: Optional[Form] = None) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fmt = (p.suffix or ".json").lower().lstrip(".")
    if fmt == "json":
        p.write_text(json.dumps({"responses": rows}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    elif fmt == "jsonl":
        p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    elif fmt in ("yaml", "yml"):
        import yaml

        p.write_text(yaml.safe_dump({"responses": rows}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    elif fmt in ("csv", "tsv"):
        cols = columns_for(rows, form)
        with p.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t" if fmt == "tsv" else ",")
            w.writerow(cols)
            for r in rows:
                w.writerow([_cell(r.get(c)) for c in cols])
    else:
        raise DataError(f"unsupported output format {fmt!r}")


def columns_for(rows: Iterable[Row], form: Optional[Form]) -> List[str]:
    cols: List[str] = [f.key for f in form.fillable] if form else []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols
