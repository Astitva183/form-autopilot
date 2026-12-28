"""Read and write answer files: JSON, JSONL, YAML and CSV/TSV.

A file holds a list of responses. Each response maps a column to a value.
Columns can be a field key (``full_name``), the question title
("Full name"), ``entry.123`` or ``123``. Keys that start with ``_`` are notes
and are ignored.

Answers are kept exactly as typed. Plain YAML would turn ``+91987`` into 91987,
``0123`` into 83, ``14:05`` into 845 and ``Yes`` into true.
"""

from __future__ import annotations

import csv
import io
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .schema import Form

Row = Dict[str, Any]


class DataError(Exception):
    pass


@lru_cache(maxsize=None)
def _yaml_loader(as_text: bool) -> Any:
    import yaml

    class Loader(yaml.SafeLoader):
        yaml_implicit_resolvers: Dict[str, list] = {}

    Loader.add_implicit_resolver("tag:yaml.org,2002:null", re.compile(r"^(~|null|Null|NULL|)$"), ["~", "n", "N", ""])
    Loader.add_implicit_resolver("tag:yaml.org,2002:merge", re.compile(r"^<<$"), ["<"])
    if not as_text:  # settings need numbers, but only unmistakable ones
        digits = list("-0123456789")
        Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(true|True|TRUE|false|False|FALSE)$"), list("tTfF"))
        Loader.add_implicit_resolver("tag:yaml.org,2002:int", re.compile(r"^-?(0|[1-9][0-9]*)$"), digits)
        Loader.add_implicit_resolver("tag:yaml.org,2002:float", re.compile(r"^-?(0|[1-9][0-9]*)?\.[0-9]+$"), digits + ["."])
        Loader.add_implicit_resolver("tag:yaml.org,2002:timestamp", re.compile(r"^\d{4}-\d\d-\d\d$"), digits)
    return Loader


def load_yaml(text: str, src: str, as_text: bool = False) -> Any:
    """Read YAML, with a one-line error that names the file and line. as_text: keep every value as typed."""
    import yaml

    try:
        return yaml.load(text, Loader=_yaml_loader(as_text))  # noqa: S506 - built on SafeLoader
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" line {mark.line + 1}" if mark is not None else ""
        what = getattr(e, "problem", None) or str(e).splitlines()[0]
        raise DataError(f"{src}{where}: not valid YAML ({what})") from None


def _rows_from_obj(obj: Any, src: str) -> List[Row]:
    if isinstance(obj, dict) and "responses" in obj:
        obj = obj["responses"]
    if isinstance(obj, dict):
        inner = next(iter(obj.values())) if len(obj) == 1 else None
        if isinstance(inner, list) and inner and all(isinstance(r, dict) for r in inner):
            obj = inner  # {"data": [{...}, {...}]}
        else:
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
            fenced = _FENCE.search(text)  # an AI reply saved together with the text around it
            if fenced:
                return parse_text(fenced.group(1), "json", src)
            raise DataError(f"{src}: invalid JSON ({e})") from e
    if fmt == "jsonl":
        rows = []
        # not splitlines(): that also cuts at characters JSON allows inside a text (U+2028, U+0085)
        for n, line in enumerate(re.split(r"\r\n|\r|\n", text), 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise DataError(f"{src}:{n}: invalid JSON ({e})") from e
        return _rows_from_obj(rows, src)
    if fmt in ("yaml", "yml"):
        return _rows_from_obj(load_yaml(text, src, as_text=True), src)
    if fmt in ("csv", "tsv"):
        return _read_table(text, "\t" if fmt == "tsv" else ",", src)
    raise DataError(f"{src}: unsupported format {fmt!r} (use .json, .jsonl, .yaml, .csv or .tsv)")


_FENCE = re.compile(r"```[a-zA-Z]*\s*\n(.*?)```", re.S)


def _read_table(text: str, delim: str, src: str) -> List[Row]:
    told = re.match(r"\ufeff?sep=(.)\r?\n", text, re.I)  # a first line that tells Excel the separator
    if told:
        delim, text = told.group(1), text[told.end():]
    header = re.sub(r'"[^"]*"', "", text.split("\n", 1)[0])  # ignore separators inside quoted titles
    if not told and delim == "," and "," not in header and ";" in header:
        delim = ";"  # Excel in many European locales
    # read from a stream, not a list of lines: a quoted cell can span lines (Alt+Enter in Excel)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim)
    above = 1 if told else 0
    try:
        names = [c.strip() for c in next(reader, [])]
        rows = []
        for cells in reader:
            if not any(c.strip() for c in cells):
                continue  # empty line, or the ",,," that Excel leaves at the end
            if any(c.strip() for c in cells[len(names):]):
                raise DataError(f"{src} line {reader.line_num + above}: more cells than columns; "
                                f"put quotes around text that contains {delim!r}")
            row: Row = dict.fromkeys(n for n in names if n)
            for name, cell in zip(names, cells):
                if not name or not cell.strip():
                    continue
                if row[name] is not None:
                    raise DataError(f"{src} line {reader.line_num + above}: two columns are called {name!r}; "
                                    "use the question keys as column names to tell them apart")
                row[name] = cell
            rows.append(row)
        return rows
    except csv.Error as e:
        raise DataError(f"{src} line {reader.line_num + above}: {e}") from None


def load_rows(path: str) -> List[Row]:
    p = Path(path)
    if not p.exists():
        raise DataError(f"file not found: {path}")
    if p.is_dir():
        raise DataError(f"{path} is a folder; give the answers file inside it")
    return parse_text(read_text(p), p.suffix or "json", str(p))


def read_text(p: Path) -> str:
    raw = p.read_bytes()
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):  # Windows PowerShell: command > file
            return raw.decode("utf-16")
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Excel on Windows saves "CSV (Comma delimited)" in the ANSI code page
        return raw.decode("cp1252", errors="replace")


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
