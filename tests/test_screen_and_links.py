"""What the user sees: form text shown as written, errors that say what is wrong."""
import copy
import io

import httpx
import pytest
from conftest import choice_q, make_form, text_q
from rich.console import Console
from typer.testing import CliRunner

from formpilot import cli, display, store, wizard
from formpilot.fetcher import FormError, NetworkError, fetch_raw
from formpilot.validator import validate_rows

run = CliRunner().invoke
TRICKY = make_form(text_q(1, "Phone [optional]"), choice_q(2, "Done [/b]", ["[red]", "a|b\nc"]), text_q(3, "Code", [[4, 301, ["[a-z]+"]]]))


def test_square_brackets_are_shown(monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr(display, "console", Console(file=out, width=200))
    display.form_overview(TRICKY, changes=["renamed: '[x]' -> '[/y]'"])
    display.issues_table(validate_rows(TRICKY, [{"code": "[/b]"}]))
    display.show_answers(TRICKY, validate_rows(TRICKY, [{"phone_optional": "[/i]", "done_b": "[red]", "code": "x"}])[0])
    for text in ("Phone [optional]", "Done [/b]", "[red]", "[a-z]+", "[/y]", "[/i]"):
        assert text in out.getvalue()


def test_markdown_table_rows_stay_on_one_line():
    row = next(line for line in display.form_markdown(TRICKY).splitlines() if "done_b" in line)
    assert row.endswith("|") and "a\\|b c" in row


@pytest.mark.parametrize("args", [["generate", "-n", "-5"], ["generate", "--batch-size", "0"], ["submit", "--random", "--limit", "-1"],
                                  ["submit", "--random", "--start-row", "0"], ["prompt", "-n", "0"], ["template", "-o", "x.csv", "-n", "0"],
                                  ["generate", "--skip-optional", "3"]])
def test_impossible_numbers_are_refused(args):
    r = run(cli.app, [args[0], "form.json", *args[1:]])
    assert r.exit_code == 2  # a usage error; exit code 1 would mean it went on to read the form


def test_errors_with_brackets_and_unknown_locale(tmp_path):
    form = tmp_path / "form.json"
    store.save_form(TRICKY, form)
    r = run(cli.app, ["submit", str(form), "--data", str(tmp_path / "no[/b].csv")])
    assert r.exit_code == 1 and "file not found" in r.output
    r = run(cli.app, ["generate", str(form), "--locale", "xx", "-o", str(tmp_path / "o.json")])
    assert r.exit_code == 1 and "unknown locale" in r.output


def test_output_folders_are_created(tmp_path):
    form = tmp_path / "form.json"
    store.save_form(TRICKY, form)
    for i, args in enumerate((["template"], ["prompt"])):
        out = tmp_path / f"new{i}" / "sub" / "file.json"
        assert run(cli.app, [args[0], str(form), "-o", str(out)]).exit_code == 0 and out.exists()


def page(status=200, url=None, text="<html></html>"):
    def handler(request):
        if url and str(request.url) != url:
            return httpx.Response(302, headers={"location": url})
        return httpx.Response(status, text=text)
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_link_problems_are_explained():
    with pytest.raises(FormError, match="no readable Google Form"):
        fetch_raw("https://docs.google.com/document/d/abc", page())
    with pytest.raises(FormError, match="not a valid link"):
        fetch_raw("https://forms.gle:abc/x", page())
    with pytest.raises(NetworkError, match="503"):  # lets load_form fall back to the cached copy
        fetch_raw("https://docs.google.com/forms/d/e/x/viewform", page(503))


def test_editor_link_is_turned_into_the_public_one():
    data = '<script>var FB_PUBLIC_LOAD_DATA_ = [1];</script>'
    public = "https://docs.google.com/forms/d/e/PUBLIC/viewform"
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, text=data) if str(request.url) == public else httpx.Response(302, headers={"location": public})
    http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    assert fetch_raw("https://docs.google.com/forms/d/1AbCdEfGhIjKlMnOpQrStUv/edit#responses", http)[2] == public
    assert seen[0] == "https://docs.google.com/forms/d/1AbCdEfGhIjKlMnOpQrStUv/viewform"


def test_diff_sees_rules_other_and_branches():
    old = make_form(text_q(1, "Age", [[1, 2, [18]]]), choice_q(2, "Next", ["a", "b"]), [900, "P2", None, 8, None, None], text_q(3, "End"))
    new = copy.deepcopy(old)
    new.pages[0].fields[0].validation.args = [21]
    new.pages[0].fields[1].options[0].goto = -1
    diff = store.diff_forms(old, new)
    assert diff == ["Age: rule number >= 18 -> number >= 21", "Next: answers lead to different pages"]


def test_an_unwritable_cache_folder_does_not_matter(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("FORMPILOT_HOME", str(tmp_path / "file"))  # a file where the folder should be
    monkeypatch.setattr("formpilot.parser.fetch_form", lambda ref: TRICKY)
    assert store.load_form("https://docs.google.com/forms/d/e/T/viewform")[0] is TRICKY


class Answers:
    """Stands in for questionary: replies from a list instead of asking."""
    def __init__(self, *replies):
        self.replies = list(replies)

    def __getattr__(self, kind):
        def question(*args, **kw):
            q = type("Q", (), {})()
            q.ask = lambda: self.replies.pop(0)
            return q
        return question


def test_wizard_survives_file_errors_and_refreshes_the_form(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    form = tmp_path / "form.json"
    store.save_form(TRICKY, form)
    (tmp_path / "taken").write_text("a file, not a folder")
    keep = tmp_path / "keep.json"
    keep.write_text("mine")
    monkeypatch.setattr(wizard, "questionary", Answers(
        str(form),
        wizard.RANDOM_FILE, "2", "taken/out.json",  # can't be written
        wizard.RANDOM_FILE, "2", str(keep), False, "new.json",  # don't replace keep.json
        wizard.SHOW, wizard.QUIT))
    out = io.StringIO()
    monkeypatch.setattr(wizard, "err", Console(file=out, width=200))
    wizard.run_wizard()
    assert "error:" in out.getvalue() and "real terminal" not in out.getvalue()
    assert keep.read_text() == "mine" and (tmp_path / "new.json").exists()
