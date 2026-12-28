import pytest
from conftest import choice_q, make_form, text_q
from typer.testing import CliRunner

from formpilot import cli, presets, store

FORM = make_form(text_q(1, "Name"), choice_q(2, "Status", ["Done", "Open"]), text_q(3, "Phone", required=0))


@pytest.fixture
def fp(tmp_path, monkeypatch):
    monkeypatch.setenv("FORMPILOT_PRESETS", str(tmp_path / "presets"))
    monkeypatch.setenv("FORMPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FORMPILOT_PROFILE", str(tmp_path / "none.yaml"))
    monkeypatch.chdir(tmp_path)
    store.save_form(FORM, tmp_path / "form.json")

    def call(*args, code=0):
        r = CliRunner().invoke(cli.app, list(args))
        assert r.exit_code == code, r.output
        return r.output
    return call


def test_save_run_and_override(fp, tmp_path, monkeypatch):
    out = fp("preset", "save", "daily", "form.json", "--random", "-n", "3", "--set", "Status=Done", "--set", "Phone=0123", "--delay", "2-6")
    assert "saved daily" in out
    saved = presets.load("daily")
    assert (saved.random, saved.n, saved.set, saved.delay) == (True, 3, {"Status": "Done", "Phone": "0123"}, "2-6")
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")  # like cron: the files are found from any folder
    out = fp("run", "daily", "--dry-run")
    assert "3 response(s) ready" in out and "0123" in out
    out = fp("run", "daily", "--dry-run", "-n", "1", "--set", "Status=Open")
    assert "1 response(s) ready" in out and "Open" in out
    assert presets.load("daily").set["Status"] == "Done"


def test_list_show_delete(fp):
    assert "no presets yet" in fp("preset", "list")
    fp("preset", "save", "a", "form.json", "--random")
    assert "random x1" in fp("preset", "list")
    assert "random: true" in fp("preset", "show", "a")
    fp("preset", "delete", "a")
    assert "no preset called 'a'" in fp("run", "a", code=1)


def test_mistakes_are_found_when_saving(fp):
    assert "say where answers come from" in fp("preset", "save", "x", "form.json", code=1)
    assert "bad delay" in fp("preset", "save", "x", "form.json", "--random", "--delay", "soon", code=1)
    assert "letters, digits" in fp("preset", "save", "../x", "form.json", "--random", code=1)
    assert presets.names() == []


def test_a_preset_is_not_replaced_by_accident(fp):
    fp("preset", "save", "a", "form.json", "--random", "-n", "2")
    assert "--force" in fp("preset", "save", "a", "form.json", "--random", "-n", "9", code=1)
    assert presets.load("a").n == 2
    fp("preset", "save", "a", "form.json", "--random", "-n", "9", "--force")
    assert presets.load("a").n == 9


@pytest.mark.parametrize("text, message", [("n: 3\n", "at least a form"), ("form: x\nranodm: true\n", "unknown setting 'ranodm'"),
                                           ("form: x\nn: many\n", "n can't be 'many'"), ("form: x\nn: 0\n", "start at 1"),
                                           ("form: [x\n", "not valid YAML")])
def test_hand_edited_presets_are_checked(fp, text, message):
    presets.folder().mkdir()
    presets.path_for("bad").write_text(text, encoding="utf-8")
    assert message in " ".join(fp("run", "bad", code=1).split())
    assert "can't be read" in " ".join(fp("preset", "list").split())


def test_set_wins_however_the_question_is_named(fp, tmp_path):
    (tmp_path / "a.csv").write_text("name,Status\nAsha,Done\nRavi,Done\n", encoding="utf-8")
    out = fp("submit", "form.json", "--data", "a.csv", "--set", "status=Open", "--dry-run")
    assert "Open" in out and "Done" not in out and "2 response(s) ready" in out
    fp("preset", "save", "daily", "form.json", "--set", "Name=Asha", "--set", "status=Done")
    out = fp("run", "daily", "--set", "Status=Open", "--dry-run")
    assert "Open" in out and "Done" not in out


def test_fix_never_drops_rows_from_the_file_itself(fp, tmp_path):
    data = tmp_path / "a.csv"
    data.write_text("name,status\nAsha,done\nRavi,Maybe\n", encoding="utf-8")
    before = data.read_bytes()
    assert "would be lost" in fp("validate", "form.json", "a.csv", "--fix", "a.csv", code=1)
    assert data.read_bytes() == before
    fp("validate", "form.json", "a.csv", "--fix", "clean.csv")
    data.write_text("name,status\nRavi,Maybe\n", encoding="utf-8")
    assert "no valid rows" in fp("validate", "form.json", "a.csv", "--fix", "clean.csv", code=1)
    assert "Asha" in (tmp_path / "clean.csv").read_text(encoding="utf-8")


def test_n_with_a_data_file_means_the_first_rows(fp, tmp_path):
    (tmp_path / "a.csv").write_text("name,status\n" + "".join(f"P{i},Done\n" for i in range(5)), encoding="utf-8")
    assert "2 response(s) ready" in fp("submit", "form.json", "--data", "a.csv", "-n", "2", "--dry-run")
    assert "1 response(s) ready" in fp("submit", "form.json", "--data", "a.csv", "-n", "2", "--limit", "1", "--dry-run")
    assert fp("links", "form.json", "--data", "a.csv", "-n", "2").count("usp=pp_url") == 2
    fp("preset", "save", "all", "form.json", "--data", "a.csv")
    assert "5 response(s) ready" in fp("run", "all", "--dry-run")
    assert "2 response(s) ready" in fp("run", "all", "-n", "2", "--dry-run")


def test_limit_and_resume_send_the_next_rows(fp, tmp_path, monkeypatch):
    from formpilot import submitter

    sent = []
    monkeypatch.setattr(submitter, "submit_body", lambda http, form, body: sent.append(body["entry.101"]) or submitter.Reply("ok", 200, "ok"))
    (tmp_path / "a.csv").write_text("name,status\n" + "".join(f"P{i},Done\n" for i in range(5)), encoding="utf-8")
    for expected in (["P0", "P1"], ["P2", "P3"], ["P4"], []):
        fp("submit", "form.json", "--data", "a.csv", "--limit", "2", "--resume", "--yes", "--delay", "0")
        assert sent == expected
        sent.clear()


def test_a_bad_preset_file_does_not_hide_the_others(fp, tmp_path):
    fp("preset", "save", "good", "form.json", "--random")
    (tmp_path / "presets" / "my report.yaml").write_text("form: https://forms.gle/x\n", encoding="utf-8")
    (tmp_path / "presets" / "broken.yaml").write_text("form: [\n", encoding="utf-8")
    out = fp("preset", "list")
    assert "random x1" in out and out.count("can't be read") == 2
