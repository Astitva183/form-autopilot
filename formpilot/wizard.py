"""Interactive wizard (``formpilot`` with no arguments)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

import questionary
from rich.markup import escape
from rich.panel import Panel

from . import store
from .cli import get_form, make_filler, prepare, send, summary, warn_incomplete, write_template
from .data_io import DataError, load_rows, save_rows
from .display import console, err, issues_table, show_answers
from .fetcher import FormError
from .gen.ai_api import PROVIDERS, AIError, AIStopped, generate as ai_generate, is_local, pick_settings, resolve_config
from .gen.ai_prompt import build_prompt
from .gen.random_gen import random_results
from .payload import prefill_link
from .schema import Form
from .submitter import parse_delay
from .templating import TemplateError
from .validator import RowResult, row_id

SUBMIT = "Submit responses"
RANDOM_FILE = "Save random answers to a file"
AI_API = "Generate answers with an AI API"
AI_PROMPT = "Get a prompt to paste into ChatGPT / Claude / Gemini (no key)"
TEMPLATE = "Write a blank template to fill in myself"
CHECK = "Check a data file"
LINKS = "Make pre-filled links"
SHOW = "Show the form again"
QUIT = "Quit"


class NoConsole(Exception):
    """There is no terminal to ask questions in (Git Bash, CI, pipes)."""


def _ask(q):
    try:
        ans = q.ask()
    except EOFError:  # Ctrl-D, or no input at all
        if not sys.stdin.isatty():
            raise NoConsole from None
        raise KeyboardInterrupt from None
    except OSError as e:
        raise NoConsole from e
    if ans is None:  # Ctrl-C
        raise KeyboardInterrupt
    return ans


def _int(prompt: str, default: int) -> int:
    return int(_ask(questionary.text(prompt, default=str(default),
                                     validate=lambda s: s.isdecimal() and int(s) > 0 or "enter a positive number")))


def _path(prompt: str, default: str = "", must_exist: bool = False) -> str:
    v = (lambda s: Path(s).expanduser().is_file() or "file not found") if must_exist else (lambda s: bool(s.strip()) or "required")
    return str(Path(_ask(questionary.path(prompt, default=default, validate=v))).expanduser())


def _save_path(default: str) -> str:
    while True:
        out = _path("Save to:", default)
        if not Path(out).exists() or _ask(questionary.confirm(f"{out} exists. Replace it?", default=False)):
            return out


def _free_name(name: str) -> Path:
    """name, or name-2, name-3... so that no file of yours is overwritten."""
    p, n = Path(name), 2
    while p.exists():
        p, n = Path(f"{Path(name).stem}-{n}{Path(name).suffix}"), n + 1
    return p


def _send(form: Form, results: List[RowResult], label: str) -> None:
    bad = [r for r in results if not r.ok]
    if bad:
        issues_table(bad, show_fixed=False)
        err.print(f"[yellow]{len(bad)} invalid row(s) will be skipped[/yellow]")
    good = [r for r in results if r.ok]
    if not good:
        err.print("[red]nothing valid to send[/red]")
        return
    show_answers(form, good[0])
    how = _ask(questionary.select(
        f"{len(good)} response(s) ready. What now?",
        choices=["Dry run (send nothing, just check)", f"Send {len(good)} now", "Cancel"]))
    if how == "Cancel":
        return
    dry = how.startswith("Dry")
    pause = (0.0, 0.0)
    if not dry and len(good) > 1:
        pause = parse_delay(_ask(questionary.text("Seconds between responses (e.g. 2 or 2-6):", default="1-3",
                                                  validate=lambda s: _valid_delay(s))))
    send(form, results, dry_run=dry, delay=pause, log=store.run_log_path(form, label))


def _valid_delay(s: str):
    try:
        parse_delay(s)
        return True
    except ValueError as e:
        return str(e)


def _valid_url(s: str):
    return s.strip().startswith(("http://", "https://")) or "it should start with http:// or https://"


def _ai_config():
    choice = _ask(questionary.select("Which API?", choices=list(PROVIDERS) + ["other (OpenAI-compatible URL)"]))
    provider, base_url = (None, _ask(questionary.text("Base URL (…/v1):", validate=_valid_url)).strip()) if choice.startswith("other") else (choice, None)
    known, url, default_model, key = pick_settings(provider, base_url)
    model = _ask(questionary.text("Model:", default=default_model or ""))
    env_name = PROVIDERS[known][2] if known else None
    if not key and known != "ollama" and not is_local(url):
        key = _ask(questionary.password(f"API key (or set {env_name or 'FORMPILOT_API_KEY'} next time):")) or None
    return resolve_config(provider, base_url, model or None, key)


def _flow(form: Form, action: str) -> None:
    if action == SUBMIT or action == LINKS:
        source = _ask(questionary.select("Where do the answers come from?", choices=[
            "Random answers", "A data file (JSON / CSV / YAML)", "My saved profile, random for the rest"]))
        if source.startswith("A data"):
            path = _path("Data file:", must_exist=True)
            rows = load_rows(path)
            fill = _ask(questionary.confirm("Fill blank answers with random ones?", default=False))
            results = prepare(form, rows, filler=make_filler(form, None, None, None, 0.25, fill_blanks=fill))
            label = Path(path).stem
        else:
            n = _int("How many responses?", 1)
            weights = None
            if _ask(questionary.confirm("Use a weights file to bias answers?", default=False)):
                weights = _path("Weights YAML:", must_exist=True)
            filler = make_filler(form, weights, None, None, 0.25)
            results = prepare(form, [{} for _ in range(n)], filler=filler, use_profile=source.startswith("My"))
            label = "generated"
        if action == LINKS:
            for r in results:
                if r.ok:
                    print(prefill_link(form, r))
            return
        _send(form, results, label)

    elif action == RANDOM_FILE:
        n = _int("How many responses?", 10)
        out = _save_path("responses.json")
        results = random_results(form, n, make_filler(form, None, None, None, 0.25))
        warn_incomplete(results)
        save_rows(out, [r.answers for r in results], form)
        console.print(f"[green]{n} response(s) saved to {escape(out)}[/green] — edit freely, then submit it from the menu")

    elif action == AI_API:
        cfg = _ai_config()
        n = _int("How many responses?", 10)
        persona = _ask(questionary.text("Who is answering? (optional, e.g. 'nurses in Kerala')")) or None
        extra = _ask(questionary.text("Extra instructions? (optional)")) or None
        out = _save_path("responses.json")
        stopped = None
        with err.status("Asking the AI…") as status:
            try:
                results, rejected = ai_generate(
                    form, n, cfg, persona=persona, instructions=extra,
                    on_batch=lambda b, ok, bad: status.update(f"Asking the AI… batch {b}: {ok}/{n} valid, {bad} rejected"),
                    on_retry=lambda msg: status.update(f"Asking the AI… {escape(msg)}"))
            except AIStopped as e:  # keep what we got before the API gave up
                results, rejected, stopped = e.results, e.rejected, e
        save_rows(out, [r.answers for r in results], form)
        for r in results:  # so that `submit --data OUT --resume` recognises what is sent from here
            r.source_id = row_id(r.answers)
        console.print(f"[green]{len(results)} response(s) saved to {escape(out)}[/green]"
                      + (f" ({rejected} rejected)" if rejected else ""))
        if stopped:
            err.print(f"[yellow]the API stopped after {len(results)} of {n}: {escape(str(stopped))}[/yellow]")
        if results and _ask(questionary.confirm("Submit them now?", default=False)):
            _send(form, results, Path(out).stem)

    elif action == AI_PROMPT:
        n = _int("How many responses should the AI write?", 20)
        persona = _ask(questionary.text("Who is answering? (optional)")) or None
        extra = _ask(questionary.text("Extra instructions? (optional)")) or None
        text = build_prompt(form, n, persona, extra)
        saved = _free_name("prompt.md")
        saved.write_text(text, encoding="utf-8")
        copied = False
        try:
            import pyperclip

            pyperclip.copy(text)
            copied = True
        except Exception:
            pass
        console.print(Panel(escape(text if len(text) < 4000 else text[:4000] + "\n…"), title="Prompt", border_style="magenta"))
        console.print(("[green]Copied to the clipboard[/green] and saved" if copied else "Saved") + f" to {saved}. "
                      "Paste it into an AI chat and save the reply (the JSON) to a file.")
        path = _ask(questionary.path("Path of the saved reply (leave blank to stop here):"))
        if path:
            results = prepare(form, load_rows(str(Path(path).expanduser())),
                              filler=make_filler(form, None, None, None, 0.25, fill_blanks=False))
            issues_table(results)
            summary(results)
            if any(r.ok for r in results) and _ask(questionary.confirm("Submit the valid ones?", default=False)):
                _send(form, results, Path(path).stem)

    elif action == TEMPLATE:
        console.print("[dim].json, .csv or .yaml[/dim]")
        out = _save_path("answers.json")
        write_template(form, Path(out))

    elif action == CHECK:
        path = _path("Data file:", must_exist=True)
        results = prepare(form, load_rows(path), filler=make_filler(form, None, None, None, 0.25, fill_blanks=False))
        issues_table(results)
        summary(results)


NO_CONSOLE_HELP = (
    "The interactive wizard needs a real terminal (Windows Terminal, PowerShell, cmd, or a macOS/Linux terminal).\n"
    "In Git Bash on Windows run `winpty formpilot`, or use the commands directly: `formpilot --help`."
)


def run_wizard() -> None:
    try:
        _run_wizard()
    except Exception as e:
        # prompt_toolkit has its own error for this on Windows, raised while a question is being built
        if not isinstance(e, NoConsole) and type(e).__name__ != "NoConsoleScreenBufferError":
            raise
        err.print(f"[red]{NO_CONSOLE_HELP}[/red]")
        raise SystemExit(1)


def _run_wizard() -> None:
    console.print(Panel("Fill Google Forms from random, preloaded or AI-generated answers.\n"
                        "[dim]Ctrl-C to quit at any time.[/dim]", title="formpilot", border_style="cyan"))
    try:
        form_ref = _ask(questionary.text("Google Form link:", validate=lambda s: bool(s.strip()) or "paste a link"))
        form: Optional[Form] = None
        while form is None:
            try:
                form = get_form(form_ref.strip(), show=True)
            except FormError as e:
                err.print(f"[red]{escape(str(e))}[/red]")
                form_ref = _ask(questionary.text("Try another link:", validate=lambda s: bool(s.strip()) or "paste a link"))
        while True:
            action = _ask(questionary.select("What next?", choices=[
                SUBMIT, RANDOM_FILE, AI_API, AI_PROMPT, TEMPLATE, CHECK, LINKS, SHOW, QUIT]))
            if action == QUIT:
                return
            try:
                if action == SHOW:
                    form = get_form(form_ref.strip(), show=True)
                else:
                    _flow(form, action)
            except (DataError, AIError, TemplateError, ValueError, FormError) as e:
                err.print(f"[red]error:[/red] {escape(str(e))}")
            except OSError as e:  # no permission, disk full...
                err.print(f"[red]error:[/red] {escape(e.strerror or str(e))}" + (f": {escape(str(e.filename))}" if e.filename else ""))
    except KeyboardInterrupt:
        err.print("\n[yellow]bye[/yellow]")
