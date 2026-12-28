import json

import httpx
import pytest

from formpilot.gen.ai_api import AIConfig, AIError, AIStopped, generate, resolve_config
from formpilot.gen.ai_prompt import build_prompt, extract_rows


def test_prompt_lists_keys_rules_and_branching(synth):
    p = build_prompt(synth, 5, persona="college students", instructions="Use Indian names.")
    assert "exactly 5" in p and "college students" in p and "Use Indian names." in p
    assert "`full_name` (required)" in p and "at most 20 characters" in p
    assert '"Yes" → page 3 "Section B"' in p and '"No" → submit' in p
    assert "Respect branching" in p
    assert "`resume`" not in p  # file upload can't be filled


def test_extract_rows_variants():
    rows = [{"a": 1}, {"a": 2}]
    assert extract_rows(json.dumps({"responses": rows})) == rows
    assert extract_rows("Sure! Here you go:\n```json\n" + json.dumps(rows) + "\n```\nEnjoy") == rows
    assert extract_rows('Here: {"responses": [{"a": 1}]} hope it helps') == [{"a": 1}]
    assert extract_rows('{"a": 1}\n{"a": 2}\n') == rows
    with pytest.raises(ValueError):
        extract_rows("no json here")


def test_resolve_config(monkeypatch):
    for k in ("FORMPILOT_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "FORMPILOT_MODEL", "FORMPILOT_BASE_URL",
              "FORMPILOT_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(AIError):
        resolve_config("groq")
    monkeypatch.setenv("GROQ_API_KEY", "k")
    cfg = resolve_config("groq")
    assert cfg.base_url.startswith("https://api.groq.com") and cfg.api_key == "k"
    cfg = resolve_config("ollama")
    assert cfg.api_key is None and "11434" in cfg.base_url
    cfg = resolve_config(base_url="http://localhost:1234/v1/", model="m")
    assert cfg.base_url == "http://localhost:1234/v1"


def test_generate_batches_validates_and_dedupes(synth):
    good = {"email": "a@b.co", "full_name": "Ann", "age": 25, "do_you_code": "No"}
    replies = [
        httpx.Response(400, text='{"error": "response_format not supported"}'),
        httpx.Response(200, json={"choices": [{"message": {"content": "```json\n" + json.dumps(
            {"responses": [good, good, {"email": "x", "do_you_code": "No"}]}) + "\n```"}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
            {"responses": [{**good, "full_name": "Bo"}]})}}]}),
    ]
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        return replies[len(calls) - 1]

    http = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = AIConfig(base_url="http://x/v1", model="m", api_key="k")
    valid, rejected = generate(synth, 2, cfg, batch_size=3, http=http)
    assert [r.answers["full_name"] for r in valid] == ["Ann", "Bo"]
    assert rejected == 2  # one duplicate, one invalid
    assert "response_format" in calls[0] and "response_format" not in calls[1]
    assert '"Ann"' in calls[2]["messages"][1]["content"]  # asks to avoid earlier answers


GOOD = {"email": "a@b.co", "age": 25, "do_you_code": "No"}


def reply(name):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
        {"responses": [{**GOOD, "full_name": name}]})}}]})


def mock_http(replies):
    calls = []

    def handler(req):
        calls.append(req)
        r = replies[len(calls) - 1]
        return r(req) if callable(r) else r

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


@pytest.fixture
def waits(monkeypatch):
    slept = []
    monkeypatch.setattr("formpilot.gen.ai_api.time.sleep", slept.append)
    return slept


def test_rate_limits_and_server_errors_are_retried(synth, waits):
    def dropped(req):
        raise httpx.RemoteProtocolError("server disconnected", request=req)

    http, calls = mock_http([
        httpx.Response(429, headers={"Retry-After": "7"}, text="slow down"),
        httpx.Response(503, text="busy"),
        dropped,
        reply("Ann"),
    ])
    notes = []
    cfg = AIConfig(base_url="http://x/v1", model="m", api_key="k")
    valid, _ = generate(synth, 1, cfg, http=http, on_retry=notes.append)
    assert [r.answers["full_name"] for r in valid] == ["Ann"]
    assert waits == [7.0, 4.0, 8.0]            # Retry-After, then back-off
    assert "rate limited" in notes[0] and "server error 503" in notes[1] and "connection dropped" in notes[2]


def test_out_of_credits_is_not_retried(synth, waits):
    http, calls = mock_http([httpx.Response(429, text='{"error": {"code": "insufficient_quota"}}')])
    cfg = AIConfig(base_url="http://x/v1", model="m", api_key="k")
    with pytest.raises(AIError, match="out of credits"):
        generate(synth, 1, cfg, http=http)
    assert len(calls) == 1 and waits == []


def test_responses_collected_before_a_failure_are_kept(synth, waits):
    http, _ = mock_http([reply("Ann"), reply("Bo"), httpx.Response(401, text="bad key")])
    cfg = AIConfig(base_url="http://x/v1", model="m", api_key="k", json_mode=False)
    with pytest.raises(AIStopped, match="check the API key") as stop:
        generate(synth, 5, cfg, batch_size=1, http=http)
    assert [r.answers["full_name"] for r in stop.value.results] == ["Ann", "Bo"]


def test_cli_saves_partial_ai_results(tmp_path, synth, monkeypatch):
    from typer.testing import CliRunner

    from formpilot import cli
    from formpilot.store import save_form
    from formpilot.validator import validate_rows

    schema = tmp_path / "form.json"
    save_form(synth, schema)
    kept = validate_rows(synth, [{**GOOD, "full_name": "Ann"}])

    def stops(*a, **k):
        raise AIStopped("API error 401 (check the API key): bad key", kept, 0)

    monkeypatch.setattr(cli, "ai_generate", stops)
    out = tmp_path / "ai.json"
    r = CliRunner().invoke(cli.app, ["generate", str(schema), "--mode", "ai", "-n", "5", "-o", str(out),
                                     "--base-url", "http://localhost:1/v1", "--model", "m"],
                           env={"COLUMNS": "300"})
    assert r.exit_code == 1 and "stopped after 1 of 5" in r.output, r.output
    assert json.loads(out.read_text(encoding="utf-8"))["responses"][0]["full_name"] == "Ann"


def test_an_ai_that_gives_nothing_usable_keeps_the_old_file(tmp_path, synth, monkeypatch):
    from typer.testing import CliRunner

    from formpilot import cli
    from formpilot.gen import ai_api
    from formpilot.store import save_form

    schema, out = tmp_path / "form.json", tmp_path / "ai.json"
    save_form(synth, schema)
    out.write_text("my earlier answers", encoding="utf-8")
    monkeypatch.setattr(ai_api, "chat", lambda *a, **k: "Sorry, I can't help with that.")
    r = CliRunner().invoke(cli.app, ["generate", str(schema), "--mode", "ai", "-n", "3", "-o", str(out),
                                     "--base-url", "http://localhost:1/v1", "--model", "m"], env={"COLUMNS": "300"})
    assert r.exit_code == 1 and "try another model" in r.output, r.output
    assert out.read_text(encoding="utf-8") == "my earlier answers"
