import json

from typer.testing import CliRunner

from formpilot import store, wizard
from formpilot.cli import app

runner = CliRunner()


class FakeQuestionary:
    """Stands in for questionary: building real prompts needs a console."""

    def __getattr__(self, name):
        return lambda *a, **k: None


FakeQuestionary = FakeQuestionary()


def test_wizard_without_console_explains(monkeypatch):
    class NoConsoleScreenBufferError(Exception):
        pass

    def boom():
        raise NoConsoleScreenBufferError("Found xterm-256color")

    monkeypatch.setattr(wizard, "_run_wizard", boom)
    try:
        wizard.run_wizard()
    except SystemExit as e:
        assert e.code == 1
    else:
        raise AssertionError("expected SystemExit")


def _schema(tmp_path, demo_all):
    p = tmp_path / "form.json"
    store.save_form(demo_all, p)
    return str(p)


def test_wizard_random_file_then_dry_run(tmp_path, demo_all, monkeypatch):
    monkeypatch.setenv("FORMPILOT_HOME", str(tmp_path / ".fp"))
    monkeypatch.chdir(tmp_path)
    form_ref = _schema(tmp_path, demo_all)
    out = str(tmp_path / "r.json")
    answers = iter([
        form_ref,                       # link
        wizard.RANDOM_FILE, "3", out,   # save 3 random answers
        wizard.SUBMIT, "A data file (JSON / CSV / YAML)", out, False, "Dry run (send nothing, just check)",
        wizard.QUIT,
    ])
    monkeypatch.setattr(wizard, "_ask", lambda q: next(answers))
    monkeypatch.setattr(wizard, "questionary", FakeQuestionary)  # no real terminal needed (CI, Windows)
    wizard.run_wizard()
    assert len(json.load(open(out, encoding="utf-8"))["responses"]) == 3
    assert next(answers, None) is None  # every scripted answer was used


def test_cli_generate_validate_submit_dry_run(tmp_path, demo_all, monkeypatch):
    monkeypatch.setenv("FORMPILOT_HOME", str(tmp_path / ".fp"))
    form_ref = _schema(tmp_path, demo_all)
    data = str(tmp_path / "d.csv")
    r = runner.invoke(app, ["generate", form_ref, "-n", "4", "-o", data, "--seed", "1"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["validate", form_ref, data])
    assert r.exit_code == 0 and "4/4" in r.output, r.output
    r = runner.invoke(app, ["submit", form_ref, "--data", data, "--dry-run", "--limit", "2"])
    assert r.exit_code == 0 and "2 response(s) ready" in r.output, r.output
    r = runner.invoke(app, ["template", form_ref, "-o", str(tmp_path / "t.json")])
    assert r.exit_code == 0
    t = json.load(open(tmp_path / "t.json", encoding="utf-8"))
    assert "where" in t["_fields"] and t["responses"][0]["place"] == []
    r = runner.invoke(app, ["links", form_ref, "--random", "-n", "2"])
    assert r.exit_code == 0 and r.output.count("usp=pp_url") == 2
