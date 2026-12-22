"""Answer a form in a real browser window, as the Google account you signed in with.

For forms that plain HTTP can't answer: sign-in required, one response per
person, verified email addresses, file uploads. Needs ``formpilot[browser]``.

Signing in happens in your normal Chrome or Edge, without any automation, in a
separate browser profile (``~/.formpilot/browser``). That profile is used again
to send. Copying the session into a file instead would not last: Google ties
sessions to the browser that signed in.

A response is filled in with a pre-filled link, which Google itself puts into
the form on every page. What Google shows is compared with the answers before
anything is clicked, so a change on Google's side stops the run instead of
sending something wrong.
"""

from __future__ import annotations

import contextlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from .fetcher import FormError, check_page, extract, view_url
from .payload import prefill_link
from .schema import Field, Form, QType
from .submitter import UNSURE, Reply, confirmation
from .validator import RowResult

SIGN_IN_URL = "https://accounts.google.com/ServiceLogin?continue=https://docs.google.com/forms/"
LINK_LIMIT = 7000  # Google answers HTTP 400 above about 8,000 characters
PAGE_WAIT = 90.0  # Google's pages are heavy; slow connections need this
PERSON_WAIT = 300.0  # for things only you can do: a CAPTCHA, picking a file


class BrowserError(Exception):
    pass


# ---------------------------------------------------------------------------
# finding and starting a browser
# ---------------------------------------------------------------------------
def profile_dir() -> Path:
    env = os.environ.get("FORMPILOT_BROWSER_PROFILE")
    return Path(env).expanduser() if env else Path.home() / ".formpilot" / "browser"


def _sync_playwright() -> Any:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise BrowserError('browser mode is an optional extra. Install it with: uv tool install "formpilot[browser]" '
                           '(or: pip install "formpilot[browser]")') from None
    return sync_playwright


def installed_browser() -> Optional[str]:
    """Path of Chrome or Edge on this computer."""
    env = os.environ.get("FORMPILOT_BROWSER")
    if env:
        return env
    if sys.platform == "darwin":
        apps = ["Google Chrome.app/Contents/MacOS/Google Chrome", "Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
        found = [root / app for app in apps for root in (Path("/Applications"), Path.home() / "Applications")]
    elif os.name == "nt":
        roots = [os.environ[k] for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(k)]
        apps = [r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"]
        found = [Path(root) / app for app in apps for root in roots]
    else:
        commands = ("google-chrome", "google-chrome-stable", "microsoft-edge", "microsoft-edge-stable", "chromium", "chromium-browser")
        found = [Path(p) for p in map(shutil.which, commands) if p]
    return next((str(p) for p in found if p.exists()), None)


def _executable(p: Any) -> str:
    """The browser of the saved profile, else an installed one, else the one Playwright downloads."""
    note = profile_dir() / "formpilot-browser.txt"
    saved = note.read_text(encoding="utf-8").strip() if note.is_file() else None
    exe = saved if saved and Path(saved).exists() else installed_browser() or p.chromium.executable_path
    if not Path(exe).exists():
        raise BrowserError("no browser found: install Google Chrome or Microsoft Edge, or run\n"
                           f'  "{sys.executable}" -m playwright install chromium')
    return exe


def has_profile() -> bool:
    return (profile_dir() / "formpilot-browser.txt").is_file()


def start_sign_in(url: str = SIGN_IN_URL, extra_args: Tuple[str, ...] = ()) -> "subprocess.Popen[bytes]":
    """Open the browser as a normal program on formpilot's own profile."""
    with _sync_playwright()() as p:
        exe = _executable(p)
    folder = profile_dir()
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)  # it will hold a signed-in session
    (folder / "formpilot-browser.txt").write_text(exe, encoding="utf-8")
    return subprocess.Popen([exe, f"--user-data-dir={folder}", "--no-first-run", "--no-default-browser-check", *extra_args, url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def finish_sign_in(browser: "subprocess.Popen[bytes]", say: Callable[[str], None]) -> None:
    """Close the window that start_sign_in opened, in a way that saves the session."""
    if browser.poll() is None and os.name == "nt":
        say("Now close the browser window.")  # Windows has no gentle way to end a program
    elif browser.poll() is None:
        browser.terminate()
    try:
        browser.wait(PERSON_WAIT if os.name == "nt" else 20)
    except subprocess.TimeoutExpired:
        raise BrowserError("the sign-in window is still open; close it and run `formpilot auth status`") from None


def sign_out() -> bool:
    """Delete the saved profile. Only a folder that formpilot made is deleted."""
    if not has_profile():
        return False
    shutil.rmtree(profile_dir())
    return True


# ---------------------------------------------------------------------------
# a running browser
# ---------------------------------------------------------------------------
_STATE = """() => {
  const shown = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const history = document.querySelector('input[name="pageHistory"]');
  return {
    url: location.href,
    parsed: document.readyState !== 'loading',
    ready: document.readyState === 'complete',
    history: history ? history.value : null,
    alerts: [...document.querySelectorAll('[role="alert"]')].filter(shown).map(e => e.innerText.trim()).filter(Boolean),
    captcha: [...document.querySelectorAll('iframe[src*="recaptcha"]')].some(e => shown(e) && e.clientHeight > 200),
  };
}"""


@contextlib.contextmanager
def session(headless: bool = False, say: Callable[[str], None] = print) -> Iterator["BrowserSession"]:
    start = _sync_playwright()  # explains how to install it when it's missing
    from playwright.sync_api import Error

    with start() as p:
        folder = profile_dir()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            context = p.chromium.launch_persistent_context(
                str(folder), executable_path=_executable(p), headless=headless, locale="en-US",
                # keep cookies encrypted the way the browser itself does, or it can't read its own session
                ignore_default_args=["--use-mock-keychain", "--password-store=basic"])
        except Error as e:
            text = str(e)
            if "ProcessSingleton" in text or "existing browser session" in text:
                raise BrowserError("the browser window from signing in is still open; close it and try again") from None
            hint = "; there is no screen here, use --headless" if "headed browser without having a XServer" in text else ""
            raise BrowserError(f"the browser did not start{hint}: {text.strip().splitlines()[0]}") from None
        try:
            yield BrowserSession(context, headless, say)
        finally:
            with contextlib.suppress(Error):
                context.close()


class BrowserSession:
    def __init__(self, context: Any, headless: bool, say: Callable[[str], None]):
        self.context = context
        self.page = context.pages[0] if context.pages else context.new_page()
        self.headless = headless
        self.say = say
        self.started: Set[str] = set()  # forms filled in here; a draft of one of them is our own
        self.posted = False  # did the browser send the form since the last click?

        def watch(request: Any) -> None:
            if request.method == "POST" and urlsplit(request.url).path.endswith("/formResponse"):
                self.posted = True
        context.on("request", watch)

    def signed_in(self) -> bool:
        return any(c["name"] in ("SID", "__Secure-1PSID") for c in self.context.cookies("https://docs.google.com"))

    # -- reading a form -----------------------------------------------------
    def read(self, url: str) -> Tuple[Any, Optional[str], str]:
        """Like fetcher.fetch_raw(), with your account."""
        r = self._open(view_url(url), "commit")  # its data is in the HTML; scripts and images can wait
        final, text = self.page.url, r.text() if r else ""
        if "accounts.google.com" in final:
            raise FormError("This form needs a Google account. Sign in once with: formpilot auth login")
        blocked = _blocked(final)
        if blocked:
            raise FormError(blocked.message)
        check_page(final, r.status if r else 200, text)
        data, fbzx = extract(text)
        return data, fbzx, view_url(final)

    def _open(self, url: str, until: str = "load") -> Any:
        from playwright.sync_api import Error

        try:
            return self.page.goto(url, wait_until=until, timeout=PAGE_WAIT * 1000)
        except Error as e:
            raise BrowserError(f"could not open the form: {_first_line(e)}") from None

    # -- sending one response -------------------------------------------------
    def submit(self, form: Form, res: RowResult) -> Reply:
        from playwright.sync_api import Error

        link, typed = split_answers(form, res)
        try:
            r = self._open(link)
            draft = _DRAFT.search(r.text() if r else "")
            if draft:  # Google then ignores the link's answers
                problem = None if form.form_id in self.started else foreign_draft(form, res, draft.group(1))
                if problem:
                    return Reply("failed", r.status, problem, stop=True)
                r = self._open(link + "&srd=true")  # like "Continue" in Google's question: start again from the link
        except BrowserError as e:
            closed = self.page.is_closed()  # you closed the window: don't carry on
            return Reply("failed", None, "the browser window was closed" if closed else str(e), retry=not closed, stop=closed)
        blocked = _blocked(self.page.url)
        if blocked:
            return blocked
        problem = check_prefilled(form, res, r.text() if r else "", typed)
        if problem:
            return Reply("failed", r.status if r else None, problem, stop=True)

        self.started.add(form.form_id)
        clicked_submit = False
        try:
            for i, number in enumerate(res.page_history):
                self._finish_page(form, res, form.pages[number].fields, typed)
                if number == 0 and form.collect_email == 2:
                    self._agree_to_record_email()
                last = i == len(res.page_history) - 1
                button = self.page.get_by_role("button", name="Submit" if last else "Next", exact=True)
                if button.count() != 1:
                    return Reply("failed", None, f"found no {'Submit' if last else 'Next'} button on page {number + 1}; nothing was sent", stop=True)
                clicked_submit, self.posted = last, False
                button.click(timeout=PAGE_WAIT * 1000)
                reply = self._after_click(None if last else ",".join(map(str, res.page_history[:i + 2])))
                if reply:
                    return reply
            raise AssertionError("unreachable")  # pragma: no cover
        except (Error, BrowserError) as e:
            closed = self.page.is_closed()
            if clicked_submit and self.posted:
                return Reply("unsure", None, f"the browser stopped answering ({_first_line(e)}); {UNSURE}", stop=closed)
            return Reply("failed", None, f"{_first_line(e)}; nothing was sent", stop=closed)

    def _after_click(self, next_history: Optional[str]) -> Optional[Reply]:
        """Wait for Google's reaction. None: the next page is there."""
        from playwright.sync_api import Error

        submitting = next_history is None
        end, asked = time.monotonic() + PAGE_WAIT, False
        while time.monotonic() < end:
            self.page.wait_for_timeout(150)
            try:
                now = self.page.evaluate(_STATE)
            except Error:  # between two pages
                if self.page.is_closed():
                    raise
                continue
            blocked = _blocked(now["url"])
            if blocked:
                return blocked
            if now["url"].startswith("chrome-error:"):
                raise BrowserError("the connection was lost")
            if now["captcha"]:
                if self.headless:
                    return Reply("failed", None, "Google asks for a CAPTCHA; run without --headless and solve it in the window", stop=True)
                if not asked:
                    self.say("Google asks for a CAPTCHA: please solve it in the browser window.")
                    asked, end = True, time.monotonic() + PERSON_WAIT
                continue
            if submitting and now["parsed"] and now["history"] is None and urlsplit(now["url"]).path.endswith("/formResponse"):
                return Reply("ok", 200, confirmation(self.page.content()) or "submitted")
            # "ready": before Google's scripts have loaded, a click on the next button does nothing
            if not submitting and now["ready"] and now["history"] == next_history:
                return None
            if now["alerts"]:
                return Reply("failed", None, f"the form did not accept it: {' / '.join(dict.fromkeys(now['alerts']))[:200]}")
        if submitting and self.posted:
            return Reply("unsure", None, f"no confirmation from Google after {PAGE_WAIT:g}s; {UNSURE}")
        what = "the Submit button did not react" if submitting else "the next page did not open"
        return Reply("failed", None, f"{what} within {PAGE_WAIT:g}s; nothing was sent")

    # -- what a link can't fill in ---------------------------------------------
    def _question(self, f: Field) -> Any:
        return self.page.locator(f'div[data-params*="[{f.entry_id},"]').first

    def _finish_page(self, form: Form, res: RowResult, questions: List[Field], typed: Dict[str, str]) -> None:
        for f in questions:
            if f.key in typed:
                self._question(f).locator("textarea, input[type=text]").first.fill(typed[f.key])
            elif f.type == QType.FILE_UPLOAD and f.key in res.answers:
                self._upload(f, res.answers[f.key])

    def _agree_to_record_email(self) -> None:
        """Forms with verified addresses have a box "Record you@example.com as the email..."."""
        box = self.page.get_by_role("checkbox", name=re.compile(r"\bRecord\b.*@", re.I))
        if box.count() and box.first.get_attribute("aria-checked") != "true":
            box.first.click()

    def _upload(self, f: Field, files: List[str]) -> None:
        from playwright.sync_api import Error

        question = self._question(f)

        def attached() -> int:
            return int(question.get_by_role("button", name=re.compile("remove", re.I)).count())

        try:
            # not by role name: Google names this button after the question
            question.locator('[role="button"][aria-label="Add File" i]').click(timeout=10_000)
            self._pick_files(files)
            wait = 120.0
        except (Error, BrowserError):
            if self.headless:
                raise BrowserError(f"could not add the file for {f.title!r}; run without --headless and add it in the window") from None
            self.say(f"Please add the file for “{f.title}” in the browser window: {', '.join(files)}")
            wait = PERSON_WAIT
        end = time.monotonic() + wait
        while attached() < len(files):
            if time.monotonic() > end:
                raise BrowserError(f"the file for {f.title!r} was not added")
            self.page.wait_for_timeout(300)

    def _pick_files(self, files: List[str]) -> None:
        """Google's file picker is a frame; its file input may only appear after "Browse"."""
        end = time.monotonic() + 20
        while time.monotonic() < end:
            for frame in self.page.frames:
                if "picker" not in frame.url:
                    continue
                if frame.locator("input[type=file]").count():
                    frame.locator("input[type=file]").first.set_input_files(files)
                    return
                browse = frame.get_by_role("button", name=re.compile("^browse", re.I))
                if browse.count():
                    with self.page.expect_file_chooser(timeout=5_000) as chooser:
                        browse.first.click()
                    chooser.value.set_files(files)
                    return
            self.page.wait_for_timeout(300)
        raise BrowserError("the file picker did not open")


# ---------------------------------------------------------------------------
# helpers without a browser
# ---------------------------------------------------------------------------
def _first_line(e: Exception) -> str:
    return (str(e).strip().splitlines() or [type(e).__name__])[0][:200]


def _blocked(url: str) -> Optional[Reply]:
    """Pages Google sends you to when this account can't answer the form."""
    path = urlsplit(url).path
    if "accounts.google.com" in url:
        return Reply("failed", None, "not signed in, or the session has ended; run: formpilot auth login", stop=True)
    if path.endswith("/alreadyresponded"):
        return Reply("failed", None, "this account has already responded, and the form takes one response per person", stop=True)
    if path.endswith("/formrestricted"):
        return Reply("failed", None, "this account is not allowed to open the form", stop=True)
    if path.endswith("/closedform"):
        return Reply("failed", None, "the form is no longer accepting responses", stop=True)
    return None


def split_answers(form: Form, res: RowResult) -> Tuple[str, Dict[str, str]]:
    """(pre-filled link, long texts that did not fit into it and have to be typed)."""
    answers, typed = dict(res.answers), {}
    texts = [k for k in answers if form.get_field(k).type in (QType.SHORT, QType.PARAGRAPH)]
    while True:
        link = prefill_link(form, RowResult(res.index, answers)) + "&hl=en"  # English button names
        if len(link) <= LINK_LIMIT or not texts:
            return link, typed
        longest = max(texts, key=lambda k: len(answers[k].encode("utf-8")))
        texts.remove(longest)
        typed[longest] = answers.pop(longest)


_DRAFT = re.compile(r'data-draft-response="([^"]+)"')


def foreign_draft(form: Form, res: RowResult, raw: str) -> Optional[str]:
    """Google saves unfinished answers for signed-in people. Returns None if the
    draft only holds these same answers (an interrupted attempt), else a problem."""
    problem = ("Google holds an unfinished draft of this form for your account{}, and sending would replace it. Open the form in "
               "your browser, finish it or use “Clear form”, and try again. Nothing was sent")
    fields = {f.entry_id: f for f in form.fields}
    try:
        entries = json.loads("[" + html.unescape(raw).split("%.@.", 1)[1])[6] or []
        for e in entries:
            f, files = fields.get(e[6]), [str(x[0][1]) for x in e[4] or []] if len(e) > 4 else []
            answer = res.answers.get(f.key, []) if f else []
            want = answer if isinstance(answer, list) else [answer]
            same = sorted(files) == sorted(Path(w).name for w in want) if files else bool(f) and _same(f, want, e[2] or [])
            if not same:
                return problem.format(f" (with an answer to “{f.display_title}”)" if f else "")
    except (ValueError, TypeError, IndexError, KeyError):
        return problem.format("")
    return None


_PARTIAL = re.compile(r'name="partialResponse"\s+value="([^"]*)"')


def check_prefilled(form: Form, res: RowResult, page: str, typed: Dict[str, str]) -> Optional[str]:
    """Compare what Google filled in with the answers. Returns a problem, or None."""
    m = _PARTIAL.search(page)
    try:
        partial = json.loads(html.unescape(m.group(1))) if m else None
        shown = {int(e[1]): [str(v) for v in e[2]] for e in partial[0] or []}
        email = partial[6] if len(partial) > 6 else None
    except (ValueError, TypeError, IndexError, KeyError):
        return "Google's page looks different than expected, so the answers can't be checked; nothing was sent"
    for key, answer in res.answers.items():
        f = form.get_field(key)
        if f.type == QType.FILE_UPLOAD or key in typed:
            continue
        got = [email] if f.type == QType.EMAIL else shown.pop(f.entry_id, [])
        if not _same(f, answer if isinstance(answer, list) else [answer], got):
            return f"Google filled in {got} for {f.display_title!r} instead of {answer!r}; nothing was sent"
    if shown:  # e.g. a draft that Google saved for this account
        titles = [f.display_title for f in form.fields if f.entry_id in shown]
        return (f"the form already holds other answers ({', '.join(titles) or 'unknown questions'}); open it in the "
                "browser, use “Clear form”, and try again. Nothing was sent")
    return None


def _same(f: Field, want: List[str], got: List[Any]) -> bool:
    if f.type in (QType.DATE, QType.TIME):  # 9:05 = 09:05; a date without a year has fewer numbers
        a, b = ([int(n) for v in values for n in re.findall(r"\d+", str(v))] for values in (want, got))
        return bool(b) and a[len(a) - len(b):] == b if f.type == QType.DATE and not f.date_has_year else a == b
    return sorted(" ".join(str(v).split()) for v in want) == sorted(" ".join(str(v).split()) for v in got)
