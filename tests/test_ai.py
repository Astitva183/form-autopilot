import json

import httpx
import pytest

from formpilot.gen.ai_api import AIConfig, AIError, generate, resolve_config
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
