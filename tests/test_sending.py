"""Sending: nothing is sent twice, nothing is called sent when it wasn't, --resume picks the right rows."""
import httpx
import pytest
from conftest import choice_q, make_form, text_q
from typer.testing import CliRunner

from formpilot import cli, store, submitter
from formpilot.submitter import already_sent, run
from formpilot.validator import validate_row, validate_rows

FORM = make_form(text_q(1, "Name"))


def rows(*names):
    return validate_rows(FORM, [{"name": n} for n in names])


def send(handler, results, **kw):
    posts = []

    def wrapped(request):
        if request.method == "POST":
            posts.append(request)
        return handler(request, len(posts))

    with httpx.Client(transport=httpx.MockTransport(wrapped), follow_redirects=True) as http:
        out = run(FORM, results, http=http, sleep=lambda s: None, **kw)
    return [r.status for r in out], len(posts), out


def ok(request, n):
    return httpx.Response(200, text="recorded")


def test_a_lost_reply_is_not_sent_again():
    def lost(request, n):
        if n == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return ok(request, n)
    assert send(lost, rows("a", "b"))[:2] == (["unsure", "ok"], 2)


def test_a_failed_connection_is_retried():
    def flaky(request, n):
        if n == 1:
            raise httpx.ConnectError("no route", request=request)
        return ok(request, n)
    assert send(flaky, rows("a"))[:2] == (["ok"], 2)


@pytest.mark.parametrize("target", ["https://docs.google.com/forms/d/e/T/closedform", "https://accounts.google.com/ServiceLogin"])
def test_a_closed_or_private_form_stops_the_run(target):
    def handler(request, n):
        if request.method == "POST" and n > 1:
            return httpx.Response(302, headers={"location": target})
        return ok(request, n)
    status, posts, out = send(handler, rows("a", "b", "c", "d"))
    assert (status, posts, out[-1].stop) == (["ok", "failed"], 2, True)


def test_the_form_page_shown_again_is_not_success():
    page = '<form><input type="hidden" name="pageHistory" value="0"></form>'
    assert send(lambda r, n: httpx.Response(200, text=page), rows("a"))[0] == ["failed"]


def test_gives_up_when_nothing_gets_through():
    def down(request, n):
        raise httpx.ConnectError("offline", request=request)
    status, posts, _ = send(down, rows(*"abcdefgh"))
    assert (status, posts) == (["failed"] * 3, 9)


def test_ctrl_c_while_sending_is_logged(tmp_path):
    def stop(request, n):
        if n == 2:
            raise KeyboardInterrupt
        return ok(request, n)
    log = tmp_path / "log.csv"
    with pytest.raises(KeyboardInterrupt):
        send(stop, rows("a", "b", "c"), log_path=log)
    assert already_sent(rows("a", "b", "c"), log) == {0, 1}


def test_resume_goes_by_content_not_by_row_number(tmp_path):
    log = tmp_path / "log.csv"
    send(ok, rows("a", "b"), log_path=log)
    assert already_sent(rows("x", "y"), log) == set()  # another file with the same name
    assert already_sent(rows("new", "a", "b", "c"), log) == {1, 2}  # a row was inserted on top
    assert already_sent(rows("a", "a", "a"), log) == {0}  # identical rows are counted


def test_resume_reads_logs_of_older_versions(tmp_path):
    log = tmp_path / "log.csv"
    log.write_text("row,time,status,http,message\n0,t,ok,200,submitted\n1,t,failed,400,no\n", encoding="utf-8")
    assert already_sent(rows("a", "b"), log) == {0}
    send(ok, rows("z"), log_path=log)  # a new version adds to the old log
    assert already_sent(rows("q", "z"), log) == {0, 1}


def test_submit_resume_command(tmp_path, monkeypatch):
    monkeypatch.setenv("FORMPILOT_HOME", str(tmp_path / "home"))
    form, data = tmp_path / "form.json", tmp_path / "data.csv"
    store.save_form(FORM, form)
    data.write_text("name\na\nb\nc\n", encoding="utf-8")
    names = []

    def handler(request):
        name = request.content.decode().split("entry.101=")[1][0]
        if name == "c" and names.count("c") == 0:
            names.append("c")
            return httpx.Response(302, headers={"location": "https://docs.google.com/forms/d/e/T/closedform"})
        names.append(name)
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(submitter, "client", lambda: httpx.Client(transport=httpx.MockTransport(
        lambda r: handler(r) if r.method == "POST" else httpx.Response(200, text="closed")), follow_redirects=True))
    args = ["submit", str(form), "--data", str(data), "--yes", "--delay", "0"]
    first = CliRunner().invoke(cli.app, args)
    assert first.exit_code == 1 and "no longer accepting" in first.output and "--resume" in first.output
    second = CliRunner().invoke(cli.app, args + ["--resume"])
    assert second.exit_code == 0, second.output
    assert names == ["a", "b", "c", "c"]
    third = CliRunner().invoke(cli.app, args + ["--resume"])
    assert third.exit_code == 0 and "nothing left to send" in third.output


def test_a_form_that_loops_forever_is_an_error():
    form = make_form(choice_q(1, "Again?", ["yes", "no"]), [900, "P2", None, 8, None, None], choice_q(2, "Q2", ["back"]))
    form.pages[1].fields[0].options[0].goto = 0
    res = validate_row(form, {"again": "yes", "q2": "back"})
    assert not res.ok and "never ends" in res.errors[0].message
