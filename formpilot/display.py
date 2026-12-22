"""Rich terminal output: form overview, issues, previews.

Form text goes through escape(): Rich would read "[optional]" in a title as markup."""

from __future__ import annotations

import json
from typing import Iterable, List, Optional

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .schema import SUBMIT, Field, Form, QType
from .validator import RowResult

console = Console()
err = Console(stderr=True)


def _page_label(form: Form, idx: Optional[int]) -> str:
    if idx is None:
        return ""
    if idx == SUBMIT:
        return "submit"
    t = form.pages[idx].title
    return f"p{idx + 1}" + (f" {t}" if t else "")


def _format_cell(f: Field) -> str:
    if f.is_choice:
        opts = f.choices
        shown = ", ".join(opts[:8]) + (f", … (+{len(opts) - 8})" if len(opts) > 8 else "")
        if f.has_other:
            shown += ", [Other: text]"
        prefix = "pick 1+: " if f.multi else ""
        return prefix + shown
    return f.value_hint()


def _notes(form: Form, f: Field) -> str:
    bits: List[str] = []
    if f.validation:
        bits.append(f.validation.describe())
    if f.type == QType.LINEAR_SCALE and f.scale_labels:
        bits.append(" → ".join(f.scale_labels))
    jumps = [f"{o.value or 'Other'}→{_page_label(form, o.goto)}" for o in f.options if o.goto is not None]
    if jumps:
        bits.append("branch: " + ", ".join(jumps))
    if f.column_group is not None:
        bits.append("each column only once")
    if not f.supported:
        bits.append("a file path, only with --browser")
    return "; ".join(bits)


def form_overview(form: Form, changes: Optional[List[str]] = None, source: str = "live") -> None:
    fields = form.fields
    req = sum(f.required for f in fields)
    email = {1: "no", 2: "verified (needs sign-in)", 3: "yes, typed by responder"}.get(form.collect_email, "?")
    head = Text()
    head.append(form.title, style="bold")
    if form.description:
        desc = " ".join(str(form.description).split())
        head.append("\n" + (desc[:300] + ("…" if len(desc) > 300 else "")), style="dim")
    head.append(f"\n\nid {form.form_id}  ·  {len(form.pages)} page(s)  ·  {len(fields)} field(s), {req} required"
                f"  ·  collects email: {email}")
    if source == "cache":
        head.append("\n(offline: showing the cached copy)", style="yellow")
    console.print(Panel(head, title="Google Form", border_style="cyan"))

    if changes:
        console.print(Panel("\n".join(f"• {escape(c)}" for c in changes), title="Changed since last fetch",
                            border_style="yellow"))

    n = len(form.pages)
    for p in form.pages:
        if not p.fields and not p.static_items:
            continue
        title = f"Page {p.index + 1}" + (f" · {p.title}" if p.title else "")
        nxt = p.default_next(n)
        if p.next_page is not None:
            title += f"  (then → {_page_label(form, nxt)})"
        t = Table(title=escape(title), title_justify="left", show_lines=False, expand=True)
        t.add_column("key", style="green", no_wrap=True)
        t.add_column("question", ratio=3)
        t.add_column("type", no_wrap=True)
        t.add_column("req", justify="center")
        t.add_column("answer format", ratio=3)
        t.add_column("notes", ratio=2, style="dim")
        for f in p.fields:
            t.add_row(escape(f.key), escape(f.display_title), f.type.label, "✱" if f.required else "",
                      escape(_format_cell(f)), escape(_notes(form, f)),
                      style=None if f.supported else "dim")
        console.print(t)
        for s in p.static_items:
            console.print(f"  [dim]{escape(s)}[/dim]")
    if form.unsupported:
        console.print(f"[yellow]! {len(form.unsupported)} field(s) need a file, which takes --browser "
                      f"(signed in): {escape(', '.join(f.key for f in form.unsupported))}[/yellow]")


def form_markdown(form: Form) -> str:
    lines = [f"# {form.title}", ""]
    if form.description:
        lines += [str(form.description), ""]
    lines += [f"Form id: `{form.form_id}`  ", f"Link: {form.view_url}", ""]
    for p in form.pages:
        if not p.fields:
            continue
        lines += [f"## Page {p.index + 1}" + (f": {p.title}" if p.title else ""), "",
                  "| key | question | type | required | answer format | notes |", "|---|---|---|---|---|---|"]
        for f in p.fields:
            cells = [f"`{f.key}`", f.display_title, f.type.label, "yes" if f.required else "",
                     _format_cell(f), _notes(form, f)]
            lines.append("| " + " | ".join(" ".join(c.split()).replace("|", "\\|") for c in cells) + " |")
        lines.append("")
    return "\n".join(lines)


def issues_table(results: Iterable[RowResult], show_fixed: bool = True, limit: int = 200) -> int:
    """Print issues; return number of rows with errors."""
    t = Table(title="Issues", title_justify="left")
    t.add_column("row", justify="right")
    t.add_column("level")
    t.add_column("field", style="green")
    t.add_column("message")
    style = {"error": "red", "warning": "yellow", "fixed": "cyan"}
    bad, count = 0, 0
    for r in results:
        bad += 0 if r.ok else 1
        for i in r.issues:
            if i.level == "fixed" and not show_fixed:
                continue
            count += 1
            if count <= limit:
                t.add_row(str(r.index + 1), f"[{style[i.level]}]{i.level}[/]", escape(i.key), escape(i.message))
    if count:
        console.print(t)
        if count > limit:
            console.print(f"[dim]… {count - limit} more[/dim]")
    return bad


def show_answers(form: Form, r: RowResult, title: str = "Preview") -> None:
    t = Table(title=f"{title} (response {r.index + 1}, pages {', '.join(str(p + 1) for p in r.page_history)})",
              title_justify="left")
    t.add_column("question")
    t.add_column("answer", style="bold")
    for key, val in r.answers.items():
        f = form.get_field(key)
        shown = ", ".join(val) if isinstance(val, list) else str(val)
        if f.is_choice and not f.multi and val not in f.choices:
            shown = f"Other: {shown}"
        t.add_row(escape(f.display_title), escape(shown))
    console.print(t)


def show_body(body: dict) -> None:
    console.print_json(json.dumps(body, ensure_ascii=False))
