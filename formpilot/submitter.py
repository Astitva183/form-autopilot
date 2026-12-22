"""Send responses to Google, one at a time, with pauses, retries and a log.

A response is only sent again when it certainly did not arrive the first time.
When the reply gets lost Google may have recorded it, so that row is logged as
"unsure" instead of risking a duplicate."""

from __future__ import annotations

import csv
import datetime as dt
import html
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

import httpx

from .fetcher import client
from .payload import build_body
from .schema import Form
from .validator import RowResult

_CONFIRM_RES = [
    re.compile(r'freebirdFormviewerViewResponseConfirmationMessage"[^>]*>(.*?)</div>', re.S),
    re.compile(r'class="vHW8K"[^>]*>(.*?)</div>', re.S),
]


@dataclass
class SubmitResult:
    index: int
    ok: bool
    status: str  # ok | failed | unsure | skipped | dry-run | invalid
    http: Optional[int] = None
    message: str = ""
    at: str = ""
    stop: bool = False  # the rest of the run would fail the same way, so it ended here


@dataclass
class Reply:
    status: str  # ok | failed | unsure
    http: Optional[int]
    message: str
    retry: bool = False  # certainly not recorded: safe to send again
    stop: bool = False  # no other response will get through either


def parse_delay(spec: str) -> Tuple[float, float]:
    """"2-6" -> (2, 6); "3" -> (3, 3)."""
    spec = str(spec).strip()
    try:
        lo, _, hi = spec.partition("-")
        lo_f = float(lo)
        hi_f = float(hi) if hi else lo_f
    except ValueError:
        lo_f, hi_f = -1.0, -1.0
    if lo_f < 0 or hi_f < lo_f:
        raise ValueError(f"bad delay {spec!r}: use SECONDS or MIN-MAX, e.g. 2 or 2-6")
    return lo_f, hi_f


def confirmation(text: str) -> Optional[str]:
    for rx in _CONFIRM_RES:
        m = rx.search(text)
        if m:
            msg = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))
            return " ".join(msg.split())[:200] or "submitted"
    return None


_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError, httpx.UnsupportedProtocol)
_FORM_AGAIN = re.compile(r'<input[^>]*name="pageHistory"')
UNSURE = "it may or may not have been recorded"


def submit_body(http: httpx.Client, form: Form, body: dict) -> Reply:
    try:
        r = http.post(form.response_url, data=body, headers={"Referer": form.view_url})
    except _NOT_SENT as e:
        return Reply("failed", None, f"network error: {e}", retry=True)
    except httpx.HTTPError as e:
        return Reply("unsure", None, f"no reply from Google ({e or type(e).__name__}); {UNSURE}")
    final, code = str(r.url), r.status_code
    if "accounts.google.com" in final or code == 401:
        return Reply("failed", code, "Google asked for sign-in; this form needs a Google account", stop=True)
    if "closedform" in final:
        return Reply("failed", code, "the form is no longer accepting responses", stop=True)
    if code in (404, 410):
        return Reply("failed", code, "the form no longer exists", stop=True)
    if code == 200:
        msg = confirmation(r.text)
        if msg is None and _FORM_AGAIN.search(r.text):
            return Reply("failed", 200, "Google showed the form again instead of accepting the response")
        return Reply("ok", 200, msg or "submitted")
    if code == 400:
        return Reply("failed", 400, "Google rejected the response (a required answer is missing or not accepted)")
    if code == 429:
        return Reply("failed", 429, "rate limited by Google", retry=True)
    if code == 503:
        return Reply("failed", 503, "Google Forms is unavailable (HTTP 503)", retry=True)
    if code >= 500:
        return Reply("unsure", code, f"Google had an error (HTTP {code}); {UNSURE}")
    return Reply("failed", code, f"HTTP {code}")


def already_sent(results: Iterable[RowResult], log_path: Path) -> Set[int]:
    """Indexes of the rows an earlier run sent, going by its log.

    Rows are recognised by their content, so the data file may be edited or
    reordered in between. Identical rows are counted: sent 2 of 5, 3 remain.
    """
    if not log_path.exists():
        return set()
    sent: Dict[str, List[int]] = {}  # row id -> row numbers it was sent as
    old_log: Set[int] = set()  # logs from before 1.2 only have row numbers
    with log_path.open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r.get("status") not in ("ok", "unsure") or not (r.get("row") or "").isdigit():
                continue
            rid = r.get("id") or (r.get(None) or [""])[0]  # an old log that a newer version added to
            if rid:
                sent.setdefault(rid, []).append(int(r["row"]))
            else:
                old_log.add(int(r["row"]))
    out: Set[int] = set()
    moved = []
    for res in results:
        rows = sent.get(res.source_id, [])
        if res.index in rows:
            rows.remove(res.index)
            out.add(res.index)
        elif res.index in old_log:
            out.add(res.index)
        elif rows:
            moved.append(res)
    for res in moved:
        if sent[res.source_id]:
            sent[res.source_id].pop()
            out.add(res.index)
    return out


def _log(log_path: Optional[Path], res: SubmitResult, source_id: str) -> None:
    if log_path is None:
        return
    log_path.parent.mkdir(parents=True, exist_ok=True)
    new = not log_path.exists()
    with log_path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["row", "time", "status", "http", "message", "id"])
        w.writerow([res.index, res.at, res.status, res.http or "", res.message, source_id])


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


GIVE_UP_AFTER = 3  # rows in a row that did not get through


def run(form: Form, results: Iterable[RowResult], *, dry_run: bool = False,
        delay: Tuple[float, float] = (1.0, 3.0), log_path: Optional[Path] = None,
        skip: Optional[Set[int]] = None, retries: int = 2,
        on_result: Optional[Callable[[SubmitResult], None]] = None,
        http: Optional[httpx.Client] = None, sender: Optional[Callable[[RowResult], Reply]] = None, sleep: Callable[[float], None] = time.sleep,
        rng: Optional[random.Random] = None) -> List[SubmitResult]:
    """Send the valid rows. ``skip``: row indexes to leave out, see already_sent().
    ``sender`` sends one row (browser mode); the default posts it over HTTP."""
    rng = rng or random.Random()
    skip = skip or set()
    own = http is None and sender is None and not dry_run
    if own:
        http = client()
    out: List[SubmitResult] = []
    first, troubles = True, 0

    def done(r: SubmitResult) -> None:
        out.append(r)
        if on_result:
            on_result(r)

    try:
        for res in results:
            if res.index in skip:
                done(SubmitResult(res.index, True, "skipped", message="already sent by an earlier run", at=_now()))
                continue
            if not res.ok:
                done(SubmitResult(res.index, False, "invalid", message="; ".join(i.message for i in res.errors), at=_now()))
                continue
            if dry_run:
                done(SubmitResult(res.index, True, "dry-run", message="not sent", at=_now()))
                continue
            if not first:
                sleep(rng.uniform(*delay))
            first = False
            for attempt in range(retries + 1):
                try:
                    reply = sender(res) if sender else submit_body(http, form, build_body(form, res))
                except KeyboardInterrupt:  # Ctrl+C while Google was answering
                    r = SubmitResult(res.index, False, "unsure", None, f"interrupted; {UNSURE}", _now())
                    _log(log_path, r, res.source_id)
                    done(r)
                    raise
                if not reply.retry or attempt == retries:
                    break
                sleep(10 * (attempt + 1) if reply.http == 429 else 2 * (attempt + 1))
            r = SubmitResult(res.index, reply.status == "ok", reply.status, reply.http, reply.message, _now(), reply.stop)
            troubles = troubles + 1 if (reply.retry or reply.status == "unsure") else 0
            if troubles >= GIVE_UP_AFTER:
                r.stop = True
            _log(log_path, r, res.source_id)
            done(r)
            if r.stop:
                break
    finally:
        if own and http is not None:
            http.close()
    return out
