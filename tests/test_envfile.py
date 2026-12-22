import os

from typer.testing import CliRunner

from formpilot import envfile
from formpilot.cli import app
from formpilot.gen.ai_api import PROVIDERS, resolve_config

TEXT = """
# keys
export GROQ_API_KEY=gsk_123
DEEPSEEK_API_KEY = "sk-ds # not a comment"
FORMPILOT_MODEL='m1'   
PLAIN=value # trailing comment
EMPTY=
not a line
"""


import pytest

KEYS = ("DEEPSEEK_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "FORMPILOT_API_KEY", "FORMPILOT_MODEL", "PLAIN", "EMPTY")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Unset these keys and make sure monkeypatch restores them afterwards,
    even when envfile.load() sets them during a test."""
    for k in KEYS:
        monkeypatch.setenv(k, "x")
        monkeypatch.delenv(k)


def test_parse():
    assert envfile.parse(TEXT) == {"GROQ_API_KEY": "gsk_123", "DEEPSEEK_API_KEY": "sk-ds # not a comment",
                                   "FORMPILOT_MODEL": "m1", "PLAIN": "value", "EMPTY": ""}


def test_load_order_and_no_override(tmp_path, monkeypatch):
    local, home = tmp_path / "local.env", tmp_path / "home.env"
    local.write_text("DEEPSEEK_API_KEY=local\n")
    home.write_text("DEEPSEEK_API_KEY=home\nGROQ_API_KEY=home-groq\nOPENAI_API_KEY=home-openai\n")
    monkeypatch.setenv("OPENAI_API_KEY", "real")
    loaded = envfile.load([local, tmp_path / "missing.env", home])
    assert loaded == [local, home]
    assert os.environ["DEEPSEEK_API_KEY"] == "local"      # ./.env beats ~/.formpilot/.env
    assert os.environ["GROQ_API_KEY"] == "home-groq"
    assert os.environ["OPENAI_API_KEY"] == "real"         # real environment wins
    cfg = resolve_config("deepseek")
    assert cfg.base_url == "https://api.deepseek.com" and cfg.model == PROVIDERS["deepseek"][1] and cfg.api_key == "local"


def test_cli_reads_dotenv_in_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=from-dotenv\n")
    r = CliRunner().invoke(app, ["providers"], env={"COLUMNS": "200"})
    assert r.exit_code == 0, r.output
    line = next(ln for ln in r.output.splitlines() if "deepseek" in ln)
    assert "yes" in line
