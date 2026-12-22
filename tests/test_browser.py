"""Browser mode. The first tests need no browser; the others run a real one
against a stand-in for Google's pages (nothing leaves the computer)."""
import html
import http.server
import json
import os
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import choice_q, make_form, text_q
from typer.testing import CliRunner

from formpilot import browser, cli, store
from formpilot.browser import check_prefilled, foreign_draft, split_answers
from formpilot.payload import build_body, prefill_link
from formpilot.validator import validate_row, validate_rows

SECTION = [900, "Page two", None, 8, None, None]
FORM = make_form(text_q(1, "Name"), choice_q(2, "Topics", ["A", "B"], kind=4, other=True), SECTION, text_q(3, "Comment", required=0),
                 [4, "Day", None, 9, [[104, None, 1, None, None, None, None, [0, 1]]]])
ONE_PAGE = make_form(text_q(1, "Name"))
UPLOAD = make_form(text_q(1, "Name"), [2, "Your CV", None, 13, [[102, None, 1]]])
ROW = {"name": "Ann & Bob", "topics": ["A", "My own"], "comment": "two\nlines", "day": "2026-12-17"}


def partial(form, link):
    """What Google puts into the page for a pre-filled link."""
    q = parse_qs(urlsplit(link).query)
    answers = []
    for f in form.fields:
        values = [v for v in q.get(f.param, []) if v != "__other_option__"] + q.get(f"{f.param}.other_option_response", [])
        if values and f.param.startswith("entry."):
            answers.append([None, f.entry_id, values, 0])
    return [answers or None, "-123"]


def as_page(data):
    return f'<input type="hidden" name="partialResponse" value="{html.escape(json.dumps(data), quote=True)}">'


# -- without a browser --------------------------------------------------------
def test_prefilled_answers_are_compared():
    res = validate_row(FORM, ROW)
    link, typed = split_answers(FORM, res)
    good = partial(FORM, link)
    assert typed == {} and check_prefilled(FORM, res, as_page(good), typed) is None
    wrong = json.loads(json.dumps(good))
    wrong[0][0][2] = ["Someone else"]
    assert "instead of 'Ann & Bob'" in check_prefilled(FORM, res, as_page(wrong), typed)
    missing = json.loads(json.dumps(good))
    missing[0].pop()
    assert "'Day'" in check_prefilled(FORM, res, as_page(missing), typed)
    assert "can't be checked" in check_prefilled(FORM, res, "<html>new design</html>", typed)


def test_an_old_draft_is_not_sent_along():
    res = validate_row(FORM, {**ROW, "comment": None})
    data = partial(FORM, split_answers(FORM, res)[0])
    data[0].append([None, 103, ["written last week"], 0])
    assert "already holds other answers (Comment)" in check_prefilled(FORM, res, as_page(data), {})


def saved_draft(*entries):
    """data-draft-response as Google writes it (copied from a real form)."""
    data = [1797959230716, 1797959238505, None, "-89017", None, list(entries), "me@example.com", None, False]
    return html.escape('%.@."me@example.com",' + json.dumps(data)[1:], quote=True)


def text_entry(entry, *values):
    return [None, None, list(values), False, None, None, entry]


def file_entry(entry, name):
    return [None, None, None, False, [[["1eDZRQ", name, "text/plain"]]], None, entry]


def test_only_our_own_draft_may_be_replaced(tmp_path):
    cv = tmp_path / "cv.pdf"
    cv.write_text("x")
    res = validate_row(UPLOAD, {"name": "Ann", "your_cv": str(cv)}, browser=True)
    ours = [saved_draft(), saved_draft(text_entry(101, "Ann")), saved_draft(text_entry(101, "Ann"), file_entry(102, "cv.pdf"))]
    assert [foreign_draft(UPLOAD, res, d) for d in ours] == [None] * 3
    for entry, title in [(text_entry(101, "Typed by hand"), "Name"), (file_entry(102, "other.pdf"), "Your CV")]:
        assert f"“{title}”" in foreign_draft(UPLOAD, res, saved_draft(entry))
    assert "unfinished draft" in foreign_draft(UPLOAD, res, saved_draft(text_entry(999, "deleted question")))
    assert "unfinished draft" in foreign_draft(UPLOAD, res, "a new format")
    assert foreign_draft(FORM, validate_row(FORM, ROW), saved_draft(text_entry(102, "My own", "A"), text_entry(104, "2026-12-17"))) is None


def test_long_texts_are_left_for_typing():
    res = validate_row(FORM, {**ROW, "comment": "नमस्ते " * 500})
    link, typed = split_answers(FORM, res)
    assert list(typed) == ["comment"] and len(link) < browser.LINK_LIMIT and "comment" in res.answers


def test_files_only_count_in_browser_mode(tmp_path):
    cv = tmp_path / "cv; final.pdf"
    cv.write_text("x")
    assert "--browser" in validate_row(UPLOAD, {"name": "a", "your_cv": str(cv)}).errors[0].message
    res = validate_row(UPLOAD, {"name": "a", "your_cv": str(cv)}, browser=True)
    assert res.ok and res.answers["your_cv"] == [str(cv.resolve())]
    assert "102" not in json.dumps(build_body(UPLOAD, res)) + prefill_link(UPLOAD, res)
    assert "file not found" in validate_row(UPLOAD, {"name": "a", "your_cv": "no.pdf"}, browser=True).errors[0].message


def test_verified_email_comes_from_the_account():
    form = make_form(text_q(1, "Name"))
    form.collect_email = 2
    form.pages[0].fields.insert(0, type(form.fields[0])(key="email", entry_id="emailAddress", title="Email address",
                                                       type=browser.QType.EMAIL, required=True))
    assert not validate_row(form, {"name": "a"}).ok
    assert validate_row(form, {"name": "a"}, browser=True).ok


def test_private_form_uses_the_saved_copy(tmp_path, monkeypatch):
    monkeypatch.setenv("FORMPILOT_HOME", str(tmp_path))
    link = "https://docs.google.com/forms/d/e/T/viewform"

    def login(ref):
        raise store.LoginRequired("needs an account; add --browser")
    monkeypatch.setattr("formpilot.parser.fetch_form", login)
    with pytest.raises(store.LoginRequired):
        store.load_form(link)
    store.save_form(FORM)
    assert store.load_form(link)[2] == "saved"
    with pytest.raises(store.LoginRequired):  # sending it over HTTP can't work, so don't pretend
        store.load_form(link, saved_ok=False)


def test_without_the_extra_there_is_a_hint(monkeypatch, tmp_path):
    monkeypatch.setenv("FORMPILOT_BROWSER_PROFILE", str(tmp_path / "profile"))
    monkeypatch.setitem(__import__("sys").modules, "playwright.sync_api", None)
    r = CliRunner().invoke(cli.app, ["auth", "login"])
    assert r.exit_code == 1 and "formpilot[browser]" in r.output and not (tmp_path / "profile").exists()


def test_logout_only_deletes_its_own_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("FORMPILOT_BROWSER_PROFILE", str(tmp_path))
    (tmp_path / "mine.txt").write_text("not formpilot's")
    assert "no saved session" in CliRunner().invoke(cli.app, ["auth", "logout"]).output
    assert (tmp_path / "mine.txt").exists()


# -- with a browser -----------------------------------------------------------
def no_browser(why):
    (pytest.fail if os.environ.get("FORMPILOT_NEED_BROWSER") else pytest.skip)(f"no browser to test with: {why}")


def need_playwright():
    try:
        import playwright  # noqa: F401
    except ImportError as e:
        no_browser(e)


# Has to stay above the tests that share one browser: Playwright allows one at a time.
def test_session_from_the_sign_in_window_is_kept(tmp_path, monkeypatch):
    """The browser that people sign in with and the one that sends share their cookies."""
    need_playwright()
    monkeypatch.setenv("FORMPILOT_BROWSER_PROFILE", str(tmp_path / "profile"))
    visited = threading.Event()

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Set-Cookie", "SID=secret; Max-Age=86400")
            self.end_headers()
            self.wfile.write(b"hello")
            visited.set()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        try:
            window = browser.start_sign_in(url, ("--headless=new",))
        except browser.BrowserError as e:
            no_browser(e)
        assert visited.wait(20)
        window_open = window.poll() is None
        if browser.os.name == "nt":
            window.kill()  # headless: there is no window to close
        browser.finish_sign_in(window, print)
        assert window_open and browser.has_profile()
        with browser.session(headless=True) as s:
            cookies = {c["name"]: c["value"] for c in s.context.cookies(url)}
            assert not s.signed_in()  # a cookie of another site is not a Google session
        assert browser.os.name == "nt" or cookies == {"SID": "secret"}
        assert browser.sign_out() and not (tmp_path / "profile").exists()
    finally:
        server.shutdown()


class FakeGoogle:
    """Answers docs.google.com requests of one browser."""

    def __init__(self, form):
        self.form, self.sent, self.steps = form, [], 0
        self.change = lambda data: data
        self.redirect = self.on_submit = self.alert = self.extra = self.draft = None

    def __call__(self, route):
        url, post = urlsplit(route.request.url), route.request.post_data
        if url.path.endswith("/slow.png"):
            return None  # never answered, like a stalled connection
        if url.path.endswith("/picker"):
            return route.fulfill(content_type="text/html", body="<input type=file multiple onchange=\"parent.added(this.files.length)\">")
        if self.redirect:  # Playwright doesn't hand redirects back to us, so change the address in the page
            return route.fulfill(content_type="text/html",
                                 body=f"<script>history.replaceState(null, '', '/forms/d/e/T{self.redirect}')</script>blocked")
        if post is None:
            if "srd=true" in url.query:
                self.draft = None
            if self.draft:  # Google ignores the link's answers then
                return self.show(route, 0, "0", [None, None, "-123"])
            if url.path.endswith("/viewform"):
                return self.show(route, 0, "0", self.change(partial(self.form, route.request.url)))
            return route.fulfill(status=404, body="unexpected request")
        body = {k: v[0] for k, v in parse_qs(post, keep_blank_values=True).items()}
        if body.get("continue") == "1":
            self.steps += 1
            if self.alert:
                return self.show(route, 0, "0", [None], alert=self.alert)
            return self.show(route, 1, "0,1", json.loads(body["partialResponse"]))
        self.sent.append(body)
        if self.on_submit:
            return self.on_submit(route)
        route.fulfill(content_type="text/html", body='<div class="vHW8K">Thanks!</div>')

    def show(self, route, number, history, data, alert=""):
        page, last = self.form.pages[number], number == len(self.form.pages) - 1
        rows = "".join(f'<div data-params="%.@.[{f.entry_id - 100},&quot;{f.title}&quot;,null,1,[[{f.entry_id},null,true]]]">'
                       f'<textarea name="typed.{f.entry_id}"></textarea>'
                       + (f"<b id=t{f.entry_id}>{f.title}</b><div role=button aria-label='Add File' aria-labelledby=t{f.entry_id} onclick=\"document.body.insertAdjacentHTML('beforeend','<iframe src=/picker></iframe>')\">Add file</div>"
                          "<span id=files></span>" if f.type == 13 else "") + "</div>" for f in page.fields)
        script = f"var FB_PUBLIC_LOAD_DATA_ = {json.dumps([None, ['d', []], '/f', 'T'])};</script>"
        route.fulfill(content_type="text/html; charset=utf-8", body=f"""<!doctype html><script>{script}
          <script>function added(n){{ files.innerHTML = '<button type=button aria-label="Remove file">x</button>'.repeat(n) }}
          function go(next){{ const f = document.forms[0]; if (next) f.insertAdjacentHTML('beforeend','<input name=continue value=1>'); f.submit() }}</script>
          <form method=post action="/forms/d/e/T/formResponse?hl=en" data-draft-response="{self.draft or ''}">{rows}{as_page(data)}
          <input type=hidden name=pageHistory value="{history}"></form>
          <div role=button onclick="go({int(not last)})">{'Submit' if last else 'Next'}</div>
          {f'<div role=alert>{alert}</div>' if alert else ''}{self.extra or ''}""")


@pytest.fixture(scope="module")
def shared_session(tmp_path_factory):
    need_playwright()
    mp = pytest.MonkeyPatch()
    mp.setenv("FORMPILOT_BROWSER_PROFILE", str(tmp_path_factory.mktemp("profile")))
    try:
        with browser.session(headless=True, say=print) as s:
            yield s
    except browser.BrowserError as e:
        no_browser(e)
    finally:
        mp.undo()


@pytest.fixture
def google(shared_session, monkeypatch):
    monkeypatch.setattr(browser, "PAGE_WAIT", 5.0)

    def start(form=FORM):
        shared_session.started.clear()
        fake = FakeGoogle(form)
        shared_session.context.unroute_all()
        shared_session.context.route("https://docs.google.com/**", fake)
        return fake, lambda row=ROW: shared_session.submit(form, validate_row(form, row, browser=True))
    return start


def test_fills_and_sends_every_page(google):
    fake, submit = google()
    reply = submit()
    assert (reply.status, reply.message) == ("ok", "Thanks!")
    assert fake.steps == 1 and len(fake.sent) == 1
    assert fake.sent[0]["pageHistory"] == "0,1" and "Ann & Bob" in fake.sent[0]["partialResponse"]


def test_nothing_is_clicked_when_an_answer_differs(google):
    fake, submit = google()
    fake.change = lambda data: [[[None, 101, ["Someone else"], 0]], "x"]
    reply = submit()
    assert reply.status == "failed" and reply.stop and fake.steps == 0 and fake.sent == []


@pytest.mark.parametrize("path, message", [("/alreadyresponded", "already responded"), ("/closedform", "no longer accepting"),
                                           ("/formrestricted", "not allowed")])
def test_blocked_accounts_stop_the_run(google, path, message):
    fake, submit = google()
    fake.redirect = path
    reply = submit()
    assert reply.stop and message in reply.message and fake.sent == []


def test_a_refused_page_is_reported(google):
    fake, submit = google()
    fake.alert = "This is a required question"
    reply = submit()
    assert reply.status == "failed" and "required question" in reply.message and fake.sent == []


def test_lost_connection_after_submit_is_unsure(google):
    fake, submit = google()
    fake.on_submit = lambda route: route.abort()
    reply = submit()
    assert reply.status == "unsure" and not reply.retry and len(fake.sent) == 1


def test_long_text_is_typed_into_its_question(google):
    fake, submit = google()
    text = "नमस्ते " * 500
    assert submit({**ROW, "comment": text}).status == "ok"
    assert fake.sent[0]["typed.103"].strip() == text.strip()


def test_a_file_is_added(google, tmp_path):
    cv = tmp_path / "cv.pdf"
    cv.write_text("x")
    fake, submit = google(UPLOAD)
    assert submit({"name": "Ann", "your_cv": str(cv)}).status == "ok" and len(fake.sent) == 1


def test_an_interrupted_attempt_can_be_repeated(google):
    fake, submit = google()
    fake.draft = saved_draft(text_entry(101, ROW["name"]))
    assert submit().status == "ok" and "Ann & Bob" in fake.sent[0]["partialResponse"]


def test_a_draft_typed_by_hand_is_kept(google):
    fake, submit = google()
    fake.draft = mine = saved_draft(text_entry(101, "Typed by hand"))
    reply = submit()
    assert reply.stop and "“Name”" in reply.message and fake.sent == [] and fake.draft == mine


def test_a_failed_row_does_not_block_the_next_one(google):
    fake, submit = google()
    fake.alert = "This is a required question"
    assert submit().status == "failed"
    fake.alert, fake.draft = None, saved_draft(text_entry(101, ROW["name"]))
    assert submit({**ROW, "name": "Zoe"}).status == "ok" and "Zoe" in fake.sent[0]["partialResponse"]


def test_captcha_is_left_to_a_person(google):
    fake, submit = google()
    fake.extra = '<iframe src="https://docs.google.com/recaptcha/challenge" height=400></iframe>'
    reply = submit()
    assert reply.stop and "CAPTCHA" in reply.message and fake.sent == []


def test_closing_the_window_stops_the_run(google, shared_session):
    fake, submit = google()
    page = shared_session.page
    try:
        fake.on_submit = lambda route: page.close()
        reply = submit()
        assert (reply.status, reply.stop) == ("unsure", True)
        reply = submit()
        assert (reply.status, reply.stop, reply.message) == ("failed", True, "the browser window was closed")
    finally:
        shared_session.page = shared_session.context.new_page()


def test_a_submit_button_that_does_nothing_is_not_unsure(google):
    fake, submit = google(ONE_PAGE)
    fake.extra = "<script>go = () => {}</script>"
    reply = submit({"name": "Ann"})
    assert reply.status == "failed" and "did not react" in reply.message and fake.sent == []


def test_reading_a_form_does_not_wait_for_images(google, shared_session):
    fake, _ = google()
    fake.extra = "<img src=/slow.png>"
    data, _, final = shared_session.read("https://docs.google.com/forms/d/e/T/viewform")
    assert data[0] is None and final == "https://docs.google.com/forms/d/e/T/viewform"


def test_submit_command(google, shared_session, tmp_path, monkeypatch):
    import contextlib

    fake, _ = google()
    monkeypatch.setenv("FORMPILOT_HOME", str(tmp_path))
    monkeypatch.setattr(browser, "session", lambda headless, say: contextlib.nullcontext(shared_session))
    store.save_form(FORM, tmp_path / "form.json")
    (tmp_path / "rows.json").write_text(json.dumps([ROW, {**ROW, "name": "Zoe"}]), encoding="utf-8")
    r = CliRunner().invoke(cli.app, ["submit", str(tmp_path / "form.json"), "--data", str(tmp_path / "rows.json"), "--browser", "--yes", "--delay", "0"])
    assert r.exit_code == 0 and "2 sent" in r.output and len(fake.sent) == 2, r.output
