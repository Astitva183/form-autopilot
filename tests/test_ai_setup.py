"""Which server, model and key an AI request uses, and reading what comes back."""
import json

import httpx
import pytest
from conftest import choice_q, make_form, text_q

from formpilot.gen.ai_api import PROVIDERS, AIConfig, AIError, AIStopped, generate, resolve_config
from formpilot.gen.ai_prompt import build_prompt, extract_rows


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ["FORMPILOT_PROVIDER", "FORMPILOT_BASE_URL", "FORMPILOT_MODEL", "FORMPILOT_API_KEY"] + [p[2] for p in PROVIDERS.values() if p[2]]:
        monkeypatch.delenv(name, raising=False)


def used(cfg):
    return cfg.base_url, cfg.model, cfg.api_key


def test_a_provider_key_never_goes_to_another_server(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    with pytest.raises(AIError, match="FORMPILOT_API_KEY"):
        resolve_config(base_url="https://other.example/v1", model="m")
    assert resolve_config(base_url="https://api.openai.com/v1").api_key == "sk-openai"
    assert resolve_config().api_key == "sk-openai"


def test_the_command_line_beats_the_env_file(monkeypatch):
    for name, value in [("PROVIDER", "ollama"), ("BASE_URL", "http://10.0.0.5:11434/v1"), ("MODEL", "llama3.1"), ("API_KEY", "local-key")]:
        monkeypatch.setenv(f"FORMPILOT_{name}", value)
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")
    assert used(resolve_config()) == ("http://10.0.0.5:11434/v1", "llama3.1", "local-key")
    assert used(resolve_config("groq")) == ("https://api.groq.com/openai/v1", PROVIDERS["groq"][1], "groq-key")
    with pytest.raises(AIError, match="OPENAI_API_KEY"):
        resolve_config("openai")


def test_shared_settings_apply_to_any_provider(monkeypatch):
    monkeypatch.setenv("FORMPILOT_MODEL", "my-model")
    monkeypatch.setenv("FORMPILOT_API_KEY", "shared")
    assert used(resolve_config("gemini")) == (PROVIDERS["gemini"][0], "my-model", "shared")


def test_local_servers_need_no_key_and_urls_are_checked():
    assert resolve_config(base_url="http://192.168.1.20:1234/v1", model="m").api_key is None
    with pytest.raises(AIError, match="should start with http"):
        resolve_config(base_url="localhost:1234/v1", model="m")


def server(replies, bodies):
    def handler(request):
        bodies.append(json.loads(request.content))
        r = replies(bodies[-1], len(bodies))
        return r if isinstance(r, httpx.Response) else httpx.Response(200, json={"choices": [{"message": {"content": r}}]})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_temperature_is_only_sent_when_asked_for_and_dropped_when_refused():
    form, bodies = make_form(text_q(1, "Name")), []

    def replies(body, n):
        if "temperature" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'temperature'"}})
        return json.dumps({"responses": [{"name": f"n{n}"}]})

    assert len(generate(form, 1, AIConfig("http://x", "m"), http=server(replies, bodies))[0]) == 1
    assert "temperature" not in bodies[0]
    assert len(generate(form, 1, AIConfig("http://x", "m", temperature=0.5), http=server(replies, bodies))[0]) == 1
    assert ["temperature" in b for b in bodies[1:]] == [True, False]


def test_equal_answers_are_fine_without_free_text():
    row = json.dumps({"responses": [{"coming": "Yes"}] * 10})
    got, rejected = generate(make_form(choice_q(1, "Coming?", ["Yes", "No"])), 20, AIConfig("http://x", "m"), http=server(lambda b, n: row, []))
    assert (len(got), rejected) == (20, 0)


def test_ctrl_c_keeps_finished_batches():
    def replies(body, n):
        if n == 2:
            raise KeyboardInterrupt
        return json.dumps({"responses": [{"name": f"p{i}"} for i in range(10)]})
    with pytest.raises(AIStopped) as e:
        generate(make_form(text_q(1, "Name")), 20, AIConfig("http://x", "m"), http=server(replies, []))
    assert len(e.value.results) == 10


@pytest.mark.parametrize("text, expected", [
    ('{"responses": [{"a": 1}, {"a": 2}, {"a": 3, "b": "cu', [{"a": 1}, {"a": 2}]),  # cut off
    ('{"responses": [{"a": ["x", "y"]}, {"a": ["x", "y"], "b": "c', [{"a": ["x", "y"]}]),
    ('<think>maybe {"a": 0}?</think>{"responses": [{"a": 1}]}', [{"a": 1}]),
    ('For example {"a": 0}. Here:\n```json\n[{"a": 1}, {"a": 2}]\n```', [{"a": 1}, {"a": 2}]),
    ('{"data": [{"a": 1}, {"a": 2}]}', [{"a": 1}, {"a": 2}]),
    ('{"a": 1}\n{"a": 2}', [{"a": 1}, {"a": 2}]),
    ('{"langs": ["x"]}', [{"langs": ["x"]}]),
])
def test_reading_ai_replies(text, expected):
    assert extract_rows(text) == expected


def test_prompt_keeps_other_scripts_readable():
    form = make_form(choice_q(1, "आ रहे हैं?", ["हाँ", "नहीं"]))
    form.fields[0].options[0].goto = -1
    text = build_prompt(form, 2, avoid=["आशा"])
    assert "\\u" not in text and "आशा" in text
