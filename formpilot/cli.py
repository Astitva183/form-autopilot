"""Command-line interface. Run ``formpilot`` with no arguments for the wizard."""

import contextlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

import typer
from rich.markup import escape

from . import __version__, browser, envfile, presets, store
from .browser import BrowserError
from .data_io import DataError, load_rows, load_yaml, read_text, save_rows
from .display import console, err, form_markdown, form_overview, issues_table, show_answers, show_body
from .fetcher import FormError
from .gen.ai_api import PROVIDERS, AIError, AIStopped, generate as ai_generate, resolve_config
from .gen.ai_prompt import build_prompt
from .gen.random_gen import RandomFiller, random_results, random_rows
from .payload import prefill_link
from .presets import SubmitOptions
from .profile import load_profile, map_profile, profile_path, save_profile
from .schema import Form, QType
from .submitter import SubmitResult, already_sent, parse_delay, run as run_submit
from .templating import TemplateError
from .validator import Resolver, RowResult, validate_rows

app = typer.Typer(
    add_completion=False,
    rich_markup_mode="rich",
    help="Inspect a public Google Form, then fill it with random, preloaded or AI-generated answers.\n\n"
         "Run [bold]formpilot[/bold] with no arguments for an interactive wizard.",
)
profile_app = typer.Typer(help="Your saved details (name, email, phone…), matched to questions by title.")
app.add_typer(profile_app, name="profile")
preset_app = typer.Typer(help="Saved submit commands, started with `formpilot run NAME`.")
app.add_typer(preset_app, name="preset")
auth_app = typer.Typer(help="Your Google account, for forms that need signing in (`--browser`).")
app.add_typer(auth_app, name="auth")

FORM_HELP = "Form link (…/viewform, forms.gle/…) or a schema .json saved by `fetch --json`."


@contextlib.contextmanager
def errors() -> Iterator[None]:
    try:
        yield
    except (FormError, DataError, AIError, TemplateError, BrowserError, ValueError) as e:
        err.print(f"[red]error:[/red] {escape(str(e))}")
        raise typer.Exit(1)
    except OSError as e:  # missing folder for an output file, no permission, disk full...
        what = e.strerror or str(e)
        err.print(f"[red]error:[/red] {escape(what)}" + (f": {escape(str(e.filename))}" if e.filename else ""))
        raise typer.Exit(1)
    except KeyboardInterrupt:
        err.print("[yellow]cancelled[/yellow]")
        raise typer.Exit(130)


def get_form(ref: str, show: bool = False, session: Any = None, saved_ok: bool = True) -> Form:
    with err.status("Reading form…"):
        form, changes, source = store.load_form(ref, browser=session, saved_ok=saved_ok)
    if show:
        form_overview(form, changes, source)
    else:
        if source == "cache":
            err.print("[yellow]offline: using the cached copy of this form[/yellow]")
        if source == "saved":
            err.print("[dim]this form needs a Google account: using the copy from the last `fetch --browser`[/dim]")
        if changes:
            err.print(f"[yellow]! the form changed since it was last fetched ({len(changes)} change(s)); "
                      f"run `formpilot fetch` to see them[/yellow]")
    return form


def _quote(text: str) -> str:
    """For commands to copy: quote what a shell would split or treat specially."""
    return escape(text if re.fullmatch(r"[\w./:\\~=@%+,-]+", text) else f'"{text}"')


def open_browser(wanted: bool, headless: bool) -> Any:
    """A BrowserSession for a `with` block, or None when browser mode is off."""
    if not wanted:
        return contextlib.nullcontext()
    return browser.session(headless, say=lambda text: err.print(f"[yellow]{escape(text)}[/yellow]"))


def load_weights(path: Optional[str]) -> Dict[str, Any]:
    if not path:
        return {}
    p = Path(path)
    if not p.is_file():
        raise DataError(f"{path} is a folder, not a weights file" if p.is_dir() else f"weights file not found: {path}")
    data = load_yaml(read_text(p), path) or {}
    if not isinstance(data, dict):
        raise DataError(f"{path}: expected key: value pairs")
    return data


def parse_sets(sets: Optional[List[str]]) -> Dict[str, str]:
    out = {}
    for s in sets or []:
        if "=" not in s:
            raise ValueError(f"--set {s!r}: use KEY=VALUE (separate checkbox choices with ;)")
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def make_filler(form: Form, weights: Optional[str], seed: Optional[int], locale: Optional[str],
                skip_optional: float, fill_blanks: bool = True) -> RandomFiller:
    """fill_blanks=False still answers {{random}} cells, but leaves blank cells blank."""
    return RandomFiller(form, load_weights(weights), skip_optional=skip_optional, seed=seed, locale=locale,
                        fill_blanks=fill_blanks)


def apply_sets(form: Form, rows: List[Dict[str, Any]], sets: Dict[str, str]) -> List[Dict[str, Any]]:
    """Put the --set answers into every row. They win over the file's own answer, also
    when the two name the question differently ("Full name" / full_name); of two for the
    same question the last one counts, so `run --set` can change a preset's."""
    resolver = Resolver(form)
    by_key = {resolver.resolve(name) or name: value for name, value in sets.items()}
    columns = {col for row in rows for col in row}
    replaced = {col for col in columns if not str(col).startswith("_") and resolver.resolve(col) in by_key}
    return [{**{col: v for col, v in row.items() if col not in replaced}, **by_key} for row in rows]


def prepare(form: Form, rows: List[Dict[str, Any]], *, filler: Optional[RandomFiller] = None,
            use_profile: bool = False, sets: Optional[Dict[str, str]] = None, browser: bool = False) -> List[RowResult]:
    profile = load_profile()
    defaults = map_profile(form, profile) if use_profile else {}
    if use_profile and not profile:
        err.print(f"[yellow]profile is empty ({escape(str(profile_path()))}); add details with `formpilot profile set`[/yellow]")
    if sets:
        rows = apply_sets(form, rows, sets)
    return validate_rows(form, rows, filler=filler, profile=profile, defaults=defaults,
                         rng=filler.rng if filler else None, browser=browser)


def summary(results: List[RowResult]) -> None:
    ok = sum(r.ok for r in results)
    fixed = sum(1 for r in results for i in r.issues if i.level == "fixed")
    colour = "green" if ok == len(results) else "yellow"
    console.print(f"[{colour}]{ok}/{len(results)} response(s) valid[/]" + (f", {fixed} value(s) auto-fixed" if fixed else ""))


def warn_incomplete(results: List[RowResult]) -> None:
    """Say which questions random answers could not fill in."""
    problems = {i.key: i.message for r in results for i in r.errors}
    if problems:
        bad = sum(not r.ok for r in results)
        err.print(f"[yellow]{bad} of {len(results)} response(s) are not complete; random answers can't satisfy:[/yellow]")
        for key, message in problems.items():
            err.print(f"  {escape(key)}: {escape(message)}")


MARKS = {"ok": "[green]✓[/green]", "dry-run": "[cyan]·[/cyan]", "skipped": "[dim]↷[/dim]", "unsure": "[yellow]?[/yellow]"}


def send(form: Form, results: List[RowResult], *, dry_run: bool, delay: Tuple[float, float],
         log: Path, skip: Optional[Set[int]] = None, session: Any = None) -> bool:
    """Send rows with a line of output for each. True when everything got through."""
    done: List[SubmitResult] = []

    def report(r: SubmitResult) -> None:
        done.append(r)
        console.print(f"{MARKS.get(r.status, '[red]✗[/red]')} row {r.index + 1}: {r.status}"
                      + (f" — {escape(r.message)}" if r.message else ""))

    interrupted = False
    try:
        run_submit(form, results, dry_run=dry_run, delay=delay, log_path=None if dry_run else log, skip=skip, on_result=report,
                   sender=(lambda res: session.submit(form, res)) if session else None)
    except KeyboardInterrupt:
        interrupted = True
    count = {s: sum(r.status == s for r in done) for s in ("ok", "failed", "invalid", "unsure", "dry-run")}
    if dry_run:
        console.print(f"[cyan]dry run: {count['dry-run']} response(s) ready, nothing sent[/cyan]")
        return not interrupted
    failed = count["failed"] + count["invalid"]
    console.print(f"[green]{count['ok']} sent[/green], [red]{failed} failed/invalid[/red]"
                  + (f", [yellow]{count['unsure']} unsure[/yellow]" if count["unsure"] else "")
                  + f"  ·  log: {escape(str(log))}")
    left = len(results) - len(done)
    if interrupted:
        err.print("[yellow]stopped[/yellow]" + (f", {left} row(s) not sent yet" if left else ""))
    elif left:
        err.print(f"[yellow]stopped early: {left} row(s) not tried, they would have failed the same way[/yellow]")
    if left or count["failed"]:
        err.print("[dim]run the same `formpilot submit` command with --resume to send only what is missing[/dim]")
    if count["unsure"]:
        rows = ", ".join(str(r.index + 1) for r in done if r.status == "unsure")
        err.print(f"[yellow]check the form's responses for row {rows}: Google's reply got lost, so it may already be there. "
                  "--resume will not send it again; to do that use --start-row and --limit 1.[/yellow]")
    return not (failed or count["unsure"] or left)


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
@app.callback(invoke_without_command=True)
def _root(ctx: typer.Context,
          version: bool = typer.Option(False, "--version", "-V", help="Show the version and exit.")) -> None:
    if version:
        console.print(f"formpilot {__version__}")
        raise typer.Exit()
    envfile.load()  # ./.env, then ~/.formpilot/.env; real environment variables win
    if ctx.invoked_subcommand is None:
        from .wizard import run_wizard

        run_wizard()


@app.command()
def fetch(
    form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP),
    json_out: Optional[Path] = typer.Option(None, "--json", help="Save the parsed schema as JSON (reusable offline)."),
    md_out: Optional[Path] = typer.Option(None, "--md", help="Save a Markdown description of the form."),
    use_browser: bool = typer.Option(False, "--browser", "-b", help="Read a form that needs your Google account (see `auth login`)."),
) -> None:
    """Show everything in a form: pages, questions, keys, options, rules, branching."""
    with errors():
        with open_browser(use_browser, headless=True) as session:
            form = get_form(form_ref, show=True, session=session)
        if json_out:
            store.save_form(form, json_out)
            console.print(f"[green]schema saved to {escape(str(json_out))}[/green]", soft_wrap=True)
        if md_out:
            md_out.parent.mkdir(parents=True, exist_ok=True)
            md_out.write_text(form_markdown(form), encoding="utf-8")
            console.print(f"[green]markdown saved to {escape(str(md_out))}[/green]", soft_wrap=True)
        console.print("[dim]Next: `formpilot template FORM -o answers.json`, `formpilot prompt FORM`, "
                      "or `formpilot submit FORM --random --dry-run`[/dim]")


@app.command()
def template(
    form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP),
    out: Path = typer.Option(..., "-o", "--out", help="File to write: .json, .yaml, .csv, .tsv or .jsonl"),
    n: int = typer.Option(1, "-n", min=1, help="Number of rows."),
    example: bool = typer.Option(False, "--example", help="Fill rows with random example answers instead of blanks."),
    seed: Optional[int] = typer.Option(None, help="Random seed for --example."),
) -> None:
    """Write a data file with one column per question, for you (or an AI) to fill in."""
    with errors():
        write_template(get_form(form_ref), out, n, example, seed)


def write_template(form: Form, out: Path, n: int = 1, example: bool = False, seed: Optional[int] = None) -> None:
    if example:
        rows = random_rows(form, n, RandomFiller(form, seed=seed, skip_optional=0.0))
    else:
        rows = [{f.key: ([] if f.multi else "") for f in form.fillable} for _ in range(n)]
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".json":
        fields = {f.key: f"{f.display_title} | {f.type.label} | {'required' if f.required else 'optional'} | "
                         + (" / ".join(f.choices) if f.is_choice else f.value_hint())
                  for f in form.fillable}
        out.write_text(json.dumps({"_fields": fields, "responses": rows}, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
    else:
        save_rows(str(out), rows, form)
    console.print(f"[green]wrote {n} row(s) to {escape(str(out))}[/green]  ·  keys can also be question titles or entry ids; "
                  "use {{random}}, {{today}}, {{faker:name}}… inside values")


@app.command()
def prompt(
    form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP),
    n: int = typer.Option(20, "-n", min=1, help="How many responses to ask for."),
    persona: Optional[str] = typer.Option(None, "--persona", "-p", help='Who answers, e.g. "first-year students in Pune".'),
    instructions: Optional[str] = typer.Option(None, "--instructions", "-i", help="Extra instructions for the AI."),
    skip_optional: float = typer.Option(0.25, min=0, max=1, help="Rough share of optional questions left blank."),
    out: Optional[Path] = typer.Option(None, "-o", "--out", help="Save the prompt to a file."),
    copy: bool = typer.Option(False, "--copy", "-c", help="Copy the prompt to the clipboard."),
) -> None:
    """Make a ready prompt to paste into ChatGPT, Claude, Gemini… (no API key needed)."""
    with errors():
        form = get_form(form_ref)
        text = build_prompt(form, n, persona, instructions, skip_optional)
        if out:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            err.print(f"[green]prompt saved to {escape(str(out))}[/green]", soft_wrap=True)
        if copy:
            try:
                import pyperclip

                pyperclip.copy(text)
                err.print("[green]prompt copied to the clipboard[/green]")
            except Exception as e:  # pyperclip missing or no clipboard
                err.print(f"[yellow]could not copy ({escape(str(e))}). Needs `pip install pyperclip`; on Linux also "
                          f"xclip, xsel or wl-clipboard. Use -o prompt.md instead.[/yellow]")
        if not out and not copy:
            print(text)
        err.print("[dim]Paste it into any AI chat, save the JSON reply as responses.json, then run:\n"
                  f"  formpilot validate {_quote(form_ref)} responses.json\n"
                  f"  formpilot submit {_quote(form_ref)} --data responses.json --dry-run[/dim]", soft_wrap=True)


@app.command()
def generate(
    form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP),
    mode: str = typer.Option("random", "--mode", "-m", help="random | ai"),
    n: int = typer.Option(10, "-n", min=1, help="How many responses."),
    out: Path = typer.Option(Path("responses.json"), "-o", "--out", help="Output file (.json/.csv/.yaml/.jsonl)."),
    weights: Optional[str] = typer.Option(None, "--weights", "-w", help="Weights YAML for random mode."),
    seed: Optional[int] = typer.Option(None, help="Random seed (repeatable output)."),
    locale: Optional[str] = typer.Option(None, help="Faker locale for names etc., e.g. en_IN, de_DE."),
    skip_optional: float = typer.Option(0.25, min=0, max=1, help="Chance an optional question is left blank."),
    persona: Optional[str] = typer.Option(None, "--persona", "-p", help="AI mode: who answers."),
    instructions: Optional[str] = typer.Option(None, "--instructions", "-i", help="AI mode: extra instructions."),
    provider: Optional[str] = typer.Option(None, help=f"AI mode: {', '.join(PROVIDERS)}."),
    base_url: Optional[str] = typer.Option(None, help="AI mode: any OpenAI-compatible base URL."),
    model: Optional[str] = typer.Option(None, help="AI mode: model name."),
    api_key: Optional[str] = typer.Option(None, help="AI mode: API key (better: env var)."),
    batch_size: int = typer.Option(10, min=1, help="AI mode: responses per request."),
    temperature: Optional[float] = typer.Option(None, help="AI mode: sampling temperature (default: the model's own)."),
) -> None:
    """Generate a validated data file, with the random generator or an AI API."""
    with errors():
        form = get_form(form_ref)
        stopped = None
        if mode == "random":
            filler = make_filler(form, weights, seed, locale, skip_optional)
            results = random_results(form, n, filler)
            rows = [r.answers for r in results]
            warn_incomplete(results)
        elif mode == "ai":
            cfg = resolve_config(provider, base_url, model, api_key, temperature)
            err.print(f"[dim]model {escape(cfg.model)} at {escape(cfg.base_url)}[/dim]")
            with err.status("Asking the AI…") as status:
                def progress(batch: int, ok: int, bad: int) -> None:
                    status.update(f"Asking the AI… batch {batch}: {ok}/{n} valid, {bad} rejected")

                try:
                    results, rejected = ai_generate(
                        form, n, cfg, persona=persona, instructions=instructions, batch_size=batch_size,
                        skip_optional=skip_optional, on_batch=progress,
                        on_retry=lambda msg: status.update(f"Asking the AI… {escape(msg)}"))
                except AIStopped as e:  # keep what we got before the API gave up
                    results, rejected, stopped = e.results, e.rejected, e
            rows = [r.answers for r in results]
            if rejected:
                err.print(f"[yellow]{rejected} AI response(s) were invalid or duplicates and were dropped[/yellow]")
            if len(rows) < n:
                err.print(f"[yellow]only got {len(rows)} of {n} valid responses[/yellow]")
        else:
            raise ValueError("--mode must be random or ai")
        save_rows(str(out), rows, form)
        console.print(f"[green]{len(rows)} response(s) saved to {escape(str(out))}[/green]", soft_wrap=True)
        if stopped:
            err.print(f"[red]error:[/red] the API stopped after {len(rows)} of {n}: {escape(str(stopped))}")
            raise typer.Exit(1)
        console.print(f"[dim]Next: formpilot submit {_quote(form_ref)} --data {_quote(str(out))} --dry-run[/dim]", soft_wrap=True)


@app.command()
def validate(
    form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP),
    data: str = typer.Argument(..., help="Answers file (.json/.jsonl/.yaml/.csv/.tsv)."),
    fix_out: Optional[Path] = typer.Option(None, "--fix", "-o", help="Write cleaned, valid rows to this file."),
    fill_random: bool = typer.Option(False, "--fill-random", help="Fill blank answers with random ones."),
    use_profile: bool = typer.Option(False, "--profile", help="Fill blanks from your saved profile."),
    use_browser: bool = typer.Option(False, "--browser", "-b", help="Check for `submit --browser`: file paths are allowed."),
    weights: Optional[str] = typer.Option(None, "--weights", "-w"),
    seed: Optional[int] = typer.Option(None),
    quiet: bool = typer.Option(False, "-q", "--quiet", help="Hide auto-fixes."),
) -> None:
    """Check a data file against the form and explain every problem."""
    with errors():
        form = get_form(form_ref)
        rows = load_rows(data)
        filler = make_filler(form, weights, seed, None, 0.25, fill_blanks=fill_random)
        results = prepare(form, rows, filler=filler, use_profile=use_profile, browser=use_browser)
        bad = issues_table(results, show_fixed=not quiet)
        summary(results)
        if fix_out:
            good = [r.answers for r in results if r.ok]
            if not good:
                raise ValueError(f"no valid rows, so {fix_out} was not written")
            if bad and fix_out.exists() and fix_out.samefile(data):
                raise ValueError(f"{fix_out} is the file being checked, and its {bad} invalid row(s) would be lost; "
                                 "save the valid rows to another file")
            save_rows(str(fix_out), good, form)
            console.print(f"[green]{len(good)} clean row(s) written to {escape(str(fix_out))}[/green]"
                          + (f" ({bad} invalid row(s) left out)" if bad else ""))
        if bad and not fix_out:
            raise typer.Exit(1)


def _rows_for(form: Form, data: Optional[str], random_: bool, n: int, use_profile: bool,
              sets: Dict[str, str]) -> List[Dict[str, Any]]:
    if data:
        return load_rows(data)
    if random_ or use_profile or sets:
        return [{} for _ in range(n)]
    raise ValueError("say where answers come from: --data FILE, --random, --profile or --set KEY=VALUE")


# options that `submit` and `preset save` share
_DATA = typer.Option(None, "--data", "-d", help="Answers file, one response per row.")
_RANDOM = typer.Option(False, "--random", "-r", help="Use random answers.")
_N = typer.Option(None, "-n", min=1, help="How many responses (default 1); with --data: only the first N rows.")
_SETS = typer.Option(None, "--set", "-s", help="KEY=VALUE answer for every row (repeatable).")
_PROFILE = typer.Option(False, "--profile", help="Fill blanks from your saved profile.")
_FILL_RANDOM = typer.Option(False, "--fill-random", help="Fill blanks in --data rows with random answers.")
_WEIGHTS = typer.Option(None, "--weights", "-w", help="Weights YAML for random answers.")
_SEED = typer.Option(None, help="Random seed (repeatable answers).")
_LOCALE = typer.Option(None, help="Faker locale, e.g. en_IN.")
_SKIP_OPTIONAL = typer.Option(0.25, min=0, max=1, help="Chance an optional question is left blank (random).")
_DELAY = typer.Option("1-3", help="Seconds to wait between responses, e.g. 2 or 2-6.")
_LIMIT = typer.Option(None, min=1, help="Send at most this many rows. With --resume: the next ones.")
_BROWSER = typer.Option(False, "--browser", "-b", help="Send with a real browser and your Google account (see `auth login`).")
_HEADLESS = typer.Option(False, "--headless", help="With --browser: don't show the window.")
_DRY_RUN = typer.Option(False, "--dry-run", help="Validate and preview, send nothing.")
_RESUME = typer.Option(False, "--resume", help="Skip rows a previous run already sent (recognised by content).")
_YES = typer.Option(False, "--yes", "-y", help="Don't ask for confirmation.")


@app.command()
def submit(
    form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP),
    data: Optional[str] = _DATA,
    random_: bool = _RANDOM,
    n: Optional[int] = _N,
    sets: Optional[List[str]] = _SETS,
    use_profile: bool = _PROFILE,
    fill_random: bool = _FILL_RANDOM,
    weights: Optional[str] = _WEIGHTS,
    seed: Optional[int] = _SEED,
    locale: Optional[str] = _LOCALE,
    skip_optional: float = _SKIP_OPTIONAL,
    dry_run: bool = _DRY_RUN,
    delay: str = _DELAY,
    start_row: int = typer.Option(1, min=1, help="First row to send (1-based)."),
    limit: Optional[int] = _LIMIT,
    use_browser: bool = _BROWSER,
    headless: bool = _HEADLESS,
    resume: bool = _RESUME,
    yes: bool = _YES,
    show_body_: bool = typer.Option(False, "--show-body", help="Print the raw POST body of the first response."),
) -> None:
    """Submit responses: from a file, random, your profile, or --set values."""
    with errors():
        opts = SubmitOptions(form=form_ref, data=data, random=random_, set=parse_sets(sets), profile=use_profile,
                             fill_random=fill_random, weights=weights, seed=seed, locale=locale,
                             skip_optional=skip_optional, delay=delay, limit=limit,
                             browser=use_browser, headless=headless)
        set_count(opts, n)
        submit_with(opts, dry_run=dry_run, yes=yes, resume=resume, start_row=start_row, body=show_body_)


def set_count(opts: SubmitOptions, n: Optional[int]) -> None:
    """-n: how many responses. A data file already has its rows, so there it's a limit."""
    if n is not None and opts.data:
        opts.limit = min(n, opts.limit or n)
    elif n is not None:
        opts.n = n


def plan(opts: SubmitOptions, session: Any = None) -> Tuple[Form, List[RowResult]]:
    """The form and the checked rows that these options describe."""
    parse_delay(opts.delay)
    form = get_form(opts.form, session=session, saved_ok=False)
    rows = _rows_for(form, opts.data, opts.random, opts.n, opts.profile, opts.set)
    filler = make_filler(form, opts.weights, opts.seed, opts.locale, opts.skip_optional,
                         fill_blanks=opts.random or opts.fill_random)
    return form, prepare(form, rows, filler=filler, use_profile=opts.profile, sets=opts.set, browser=opts.browser)


def submit_with(opts: SubmitOptions, *, dry_run: bool, yes: bool, resume: bool, start_row: int = 1,
                body: bool = False, log_name: Optional[str] = None) -> None:
    with open_browser(opts.browser, opts.headless) as session:
        _submit_with(opts, session, dry_run, yes, resume, start_row, body, log_name)


def _submit_with(opts: SubmitOptions, session: Any, dry_run: bool, yes: bool, resume: bool, start_row: int,
                 body: bool, log_name: Optional[str]) -> None:
    form, results = plan(opts, session)
    pause = parse_delay(opts.delay)
    log = store.run_log_path(form, log_name or (Path(opts.data).stem if opts.data else "generated"))
    skip = already_sent(results, log) if resume else set()
    results = results[start_row - 1:]
    if not results:
        raise ValueError("no rows to send")

    todo = [r for r in results if r.index not in skip]
    if len(todo) < len(results):
        console.print(f"[dim]{len(results) - len(todo)} row(s) were already sent by an earlier run[/dim]")
    todo = todo[:opts.limit]  # after leaving out those: `--limit 10 --resume` sends the next 10
    if not todo:
        console.print("[green]nothing left to send[/green]")
        return
    bad = [r for r in todo if not r.ok]
    if bad:
        issues_table(bad, show_fixed=False)
        err.print(f"[yellow]{len(bad)} invalid row(s) will be skipped[/yellow]")
    first = next((r for r in todo if r.ok), None)
    if first is None:
        raise ValueError("no valid rows to send")
    if form.collect_email == 2 and not session and not dry_run:
        err.print("[yellow]this form records verified email addresses, so Google will probably ask for a sign-in "
                  "and refuse the responses; use --browser[/yellow]")
    show_answers(form, first)
    if body:
        from .payload import build_body

        show_body(build_body(form, first))

    to_send = len(todo) - len(bad)
    if not dry_run and not yes:
        secs = f", {pause[0]:g}-{pause[1]:g}s apart" if to_send > 1 else ""
        account = " with your Google account" if session and session.signed_in() else ""
        if not typer.confirm(f"Submit {to_send} response(s) to “{form.title}”{account}{secs}?"):
            raise typer.Exit(0)
    if not send(form, todo, dry_run=dry_run, delay=pause, log=log, session=session):
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# presets
# ---------------------------------------------------------------------------
@app.command()
def run(
    name: str = typer.Argument(..., help="A preset saved with `formpilot preset save`."),
    n: Optional[int] = typer.Option(None, "-n", min=1, help="How many responses, instead of the saved number."),
    sets: Optional[List[str]] = typer.Option(None, "--set", "-s", help="KEY=VALUE for this run only (repeatable)."),
    dry_run: bool = _DRY_RUN,
    resume: bool = _RESUME,
    yes: bool = _YES,
) -> None:
    """Submit with a saved preset, e.g. `formpilot run daily`."""
    with errors():
        opts = presets.load(name)
        set_count(opts, n)
        opts.set.update(parse_sets(sets))
        submit_with(opts, dry_run=dry_run, yes=yes, resume=resume, log_name=f"preset-{name}")


@preset_app.command("save")
def preset_save(
    name: str = typer.Argument(..., help="Short name: letters, digits, - and _."),
    form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP),
    data: Optional[str] = _DATA,
    random_: bool = _RANDOM,
    n: Optional[int] = _N,
    sets: Optional[List[str]] = _SETS,
    use_profile: bool = _PROFILE,
    fill_random: bool = _FILL_RANDOM,
    weights: Optional[str] = _WEIGHTS,
    seed: Optional[int] = _SEED,
    locale: Optional[str] = _LOCALE,
    skip_optional: float = _SKIP_OPTIONAL,
    delay: str = _DELAY,
    limit: Optional[int] = _LIMIT,
    use_browser: bool = _BROWSER,
    headless: bool = _HEADLESS,
    force: bool = typer.Option(False, "--force", "-f", help="Replace a preset with the same name."),
) -> None:
    """Save a form with its answers and options under a short name. Takes the same options as `submit`."""
    with errors():
        opts = SubmitOptions(form=form_ref, data=data, random=random_, set=parse_sets(sets), profile=use_profile,
                             fill_random=fill_random, weights=weights, seed=seed, locale=locale,
                             skip_optional=skip_optional, delay=delay, limit=limit,
                             browser=use_browser, headless=headless)
        set_count(opts, n)
        if presets.path_for(name).exists() and not force:
            raise ValueError(f"there already is a preset called {name!r}; replace it with --force")
        with open_browser(use_browser, headless=True) as session:
            form, results = plan(opts, session)  # find mistakes now, not when it runs from cron
        bad = [r for r in results if not r.ok]
        if bad:
            issues_table(bad, show_fixed=False)
            err.print("[yellow]saved anyway, but these rows would be skipped[/yellow]")
        saved = presets.save(name, opts)
        console.print(f"[green]saved {escape(name)}[/green] for “{escape(form.title)}” in {escape(str(saved))}", soft_wrap=True)
        console.print(f"[dim]Try it: formpilot run {escape(name)} --dry-run[/dim]")


@preset_app.command("list")
def preset_list() -> None:
    """List your presets."""
    with errors():
        if not presets.names():
            console.print("[dim]no presets yet. Save one: formpilot preset save NAME FORM --random -n 5[/dim]")
            return
        from rich.table import Table

        t = Table(title=escape(str(presets.folder())), title_justify="left")
        for col in ("name", "answers", "form"):
            t.add_column(col, overflow="fold")
        for name in presets.names():
            try:
                o = presets.load(name)
            except (DataError, ValueError, OSError) as e:  # one bad file must not hide the others
                t.add_row(escape(name), "[red]can't be read[/red]", escape(str(e)))
                continue
            source = o.data or (f"random x{o.n}" if o.random else f"profile x{o.n}" if o.profile else f"set values x{o.n}")
            t.add_row(f"[green]{escape(name)}[/green]", escape(source), escape(o.form))
        console.print(t)


@preset_app.command("show")
def preset_show(name: str) -> None:
    """Print a preset. It's a YAML file that you can also edit."""
    with errors():
        presets.load(name)
        p = presets.path_for(name)
        err.print(f"[dim]{escape(str(p))}[/dim]", soft_wrap=True)
        print(read_text(p), end="")


@preset_app.command("delete")
def preset_delete(name: str) -> None:
    """Delete a preset."""
    with errors():
        presets.delete(name)
        console.print(f"[green]deleted {escape(name)}[/green]")


@app.command()
def links(
    form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP),
    data: Optional[str] = typer.Option(None, "--data", "-d", help="Answers file."),
    random_: bool = typer.Option(False, "--random", "-r", help="Use random answers."),
    n: Optional[int] = typer.Option(None, "-n", min=1, help="How many links (default 1); with --data: only the first N rows."),
    sets: Optional[List[str]] = typer.Option(None, "--set", "-s", help="KEY=VALUE (repeatable)."),
    use_profile: bool = typer.Option(False, "--profile"),
    fill_random: bool = typer.Option(False, "--fill-random"),
    weights: Optional[str] = typer.Option(None, "--weights", "-w", help="Weights YAML for random answers."),
    seed: Optional[int] = typer.Option(None),
    locale: Optional[str] = typer.Option(None, help="Faker locale, e.g. en_IN."),
    skip_optional: float = typer.Option(0.25, min=0, max=1, help="Chance an optional question is left blank (random)."),
    out: Optional[Path] = typer.Option(None, "-o", "--out", help="Write the links to a file."),
) -> None:
    """Make pre-filled form links: open one, check it, press Submit yourself."""
    with errors():
        form = get_form(form_ref)
        set_values = parse_sets(sets)
        rows = _rows_for(form, data, random_, n or 1, use_profile, set_values)[:n]
        filler = make_filler(form, weights, seed, locale, skip_optional, fill_blanks=random_ or fill_random)
        results = prepare(form, rows, filler=filler, use_profile=use_profile, sets=set_values)
        if any(not r.ok for r in results):
            issues_table([r for r in results if not r.ok], show_fixed=False)
        urls = [prefill_link(form, r) for r in results if r.ok]
        if not urls:
            raise ValueError("no valid rows to make links from")
        if out:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("\n".join(urls) + "\n", encoding="utf-8")
            console.print(f"[green]{len(urls)} link(s) written to {escape(str(out))}[/green]", soft_wrap=True)
        else:
            for u in urls:
                print(u)
        multipage = len([p for p in form.pages if p.fields]) > 1
        if multipage:
            err.print("[dim]note: Google pre-fills every page, but the person still clicks Next through them[/dim]")


@app.command()
def providers() -> None:
    """List the built-in AI providers and whether an API key was found for each."""
    import os

    from rich.table import Table

    t = Table(title="AI providers (use with: generate --mode ai --provider NAME)", title_justify="left")
    for col in ("provider", "base URL", "default model", "key variable", "key found"):
        t.add_column(col)
    shared = os.environ.get("FORMPILOT_API_KEY")
    for name, (url, model, env) in PROVIDERS.items():
        if env is None:
            found = "[dim]not needed[/dim]"
        elif os.environ.get(env):
            found = "[green]yes[/green]"
        elif shared:
            found = "[green]via FORMPILOT_API_KEY[/green]"
        else:
            found = "[red]no[/red]"
        t.add_row(name, url.split("://", 1)[-1], model, env or "-", found)
    console.print(t)
    files = [str(p) for p in envfile.default_paths() if p.is_file()]
    console.print(f"[dim].env files read: {', '.join(files) if files else 'none'}"
                  f"  ·  override the model with --model or FORMPILOT_MODEL[/dim]")


# ---------------------------------------------------------------------------
# Google account for browser mode
# ---------------------------------------------------------------------------
@auth_app.command("login")
def auth_login() -> None:
    """Sign in to Google once, in your own Chrome or Edge."""
    with errors():
        window = browser.start_sign_in()
        console.print("A browser window opens with a separate profile, just for formpilot. Sign in to Google there.")
        typer.prompt("When you see Google Forms, press Enter here", default="", show_default=False)
        browser.finish_sign_in(window, console.print)
        with browser.session(headless=True) as session:
            if not session.signed_in():
                raise BrowserError("no Google session was saved; run `formpilot auth login` again and finish signing in")
        console.print(f"[green]signed in[/green]  ·  saved in {escape(str(browser.profile_dir()))}", soft_wrap=True)
        console.print("[dim]Next: formpilot submit FORM --data answers.json --browser[/dim]")


@auth_app.command("status")
def auth_status() -> None:
    """Show whether formpilot has a Google session."""
    with errors():
        signed_in = False
        if browser.has_profile():
            with browser.session(headless=True) as session:
                signed_in = session.signed_in()
        if not signed_in:
            console.print("[yellow]not signed in[/yellow]; run: formpilot auth login")
            raise typer.Exit(1)
        console.print(f"[green]signed in[/green]  ·  {escape(str(browser.profile_dir()))}", soft_wrap=True)


@auth_app.command("logout")
def auth_logout() -> None:
    """Delete the saved Google session from this computer."""
    with errors():
        console.print("[green]signed out[/green]" if browser.sign_out() else "[dim]there was no saved session[/dim]")


# ---------------------------------------------------------------------------
# profile
# ---------------------------------------------------------------------------
@profile_app.command("show")
def profile_show() -> None:
    """Show your saved profile."""
    with errors():
        prof = load_profile()
        if not prof:
            console.print(f"[dim]empty profile ({escape(str(profile_path()))}). Try: formpilot profile set name \"Your Name\"[/dim]")
            return
        from rich.table import Table

        t = Table(title=escape(str(profile_path())), title_justify="left")
        t.add_column("key", style="green")
        t.add_column("value")
        for k, v in prof.items():
            t.add_row(escape(str(k)), escape(str(v)))
        console.print(t)


@profile_app.command("set")
def profile_set(key: str, value: str) -> None:
    """Save a detail, e.g. `formpilot profile set email me@example.com`."""
    with errors():
        prof = load_profile()
        prof[key] = value
        console.print(f"[green]saved {escape(key)}[/green] to {escape(str(save_profile(prof)))}")


@profile_app.command("unset")
def profile_unset(key: str) -> None:
    """Remove a detail."""
    with errors():
        prof = load_profile()
        if prof.pop(key, None) is None:
            raise ValueError(f"profile has no {key!r}")
        save_profile(prof)
        console.print(f"[green]removed {escape(key)}[/green]")


@profile_app.command("match")
def profile_match(form_ref: str = typer.Argument(..., metavar="FORM", help=FORM_HELP)) -> None:
    """Show which questions of a form your profile would answer."""
    with errors():
        form = get_form(form_ref)
        mapping = map_profile(form, load_profile())
        if not mapping:
            console.print("[yellow]no question matched your profile[/yellow]")
            return
        for key, val in mapping.items():
            console.print(f"[green]{key}[/green] ({escape(form.get_field(key).display_title)}) ← {escape(str(val))}")
        missing = [f.key for f in form.fillable if f.required and f.key not in mapping and f.type != QType.EMAIL]
        if missing:
            console.print(f"[dim]still needed for required questions: {', '.join(missing)}[/dim]")


def _utf8_output() -> None:
    """Windows writes redirected output (`formpilot prompt URL > p.txt`) in the
    old ANSI code page, which can't encode most non-English form text."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if enc != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main() -> None:
    _utf8_output()
    app()
