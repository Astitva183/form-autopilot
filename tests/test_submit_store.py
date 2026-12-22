import copy

import httpx
import pytest

from formpilot import store
from formpilot.submitter import already_sent, parse_delay, run
from formpilot.validator import validate_rows

ROWS = [
    {"email": "a@b.co", "full_name": "A", "age": 20, "do_you_code": "No"},
    {"email": "bad", "full_name": "B", "age": 20, "do_you_code": "No"},
    {"email": "c@b.co", "full_name": "C", "age": 30, "do_you_code": "No"},
]


def mock_client(responses, seen):
    it = iter(responses)

    def handler(request):
        seen.append(request)
        code, text = next(it)
        return httpx.Response(code, text=text)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_run_submits_valid_rows_and_logs(synth, tmp_path):
    seen, sleeps = [], []
    results = validate_rows(synth, ROWS)
    http = mock_client([(429, ""), (200, '<div class="vHW8K">Thanks!</div>'), (200, "")], seen)
    log = tmp_path / "log.csv"
    out = run(synth, results, http=http, log_path=log, sleep=sleeps.append, delay=(1, 1))
    assert [r.status for r in out] == ["ok", "invalid", "ok"]
    assert out[0].message == "Thanks!"
    assert len(seen) == 3  # one retry after 429
    assert seen[0].url.path.endswith("/formResponse")
    assert b"entry.101=A" in seen[0].content
    assert sleeps == [10, 1.0]  # back-off, then pause between rows
    # resume skips rows already logged as ok
    out2 = run(synth, results, http=mock_client([], seen), log_path=log, skip=already_sent(results, log), sleep=sleeps.append)
    assert [r.status for r in out2] == ["skipped", "invalid", "skipped"]


def test_dry_run_sends_nothing(synth):
    out = run(synth, validate_rows(synth, ROWS[:1]), dry_run=True)
    assert out[0].status == "dry-run"


def test_parse_delay():
    assert parse_delay("2-6") == (2.0, 6.0)
    assert parse_delay("3") == (3.0, 3.0)
    with pytest.raises(ValueError):
        parse_delay("5-1")


def test_cache_and_diff(synth, tmp_path, monkeypatch):
    monkeypatch.setenv("FORMPILOT_HOME", str(tmp_path))
    store.save_form(synth)
    assert store.load_cached(synth.form_id).to_dict() == synth.to_dict()
    changed = copy.deepcopy(synth)
    changed.pages[1].fields[0].options.append(type(changed.pages[1].fields[0].options[0])("Cherry"))
    changed.pages[0].fields[1].required = False
    changed.pages[2].fields.pop()
    diff = store.diff_forms(synth, changed)
    assert any("Cherry" in d for d in diff)
    assert any("no longer required" in d for d in diff)
    assert any(d.startswith("removed: Website") for d in diff)
    assert store.diff_forms(synth, synth) == []
