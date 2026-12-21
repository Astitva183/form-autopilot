"""Send responses to Google, one at a time, with pauses, retries and a log."""

from __future__ import annotations

import csv
import datetime as dt
import html
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Set, Tuple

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
    status: str  # ok | failed | skipped | dry-run | invalid
    http: Optional[int] = None
    message: str = ""
    at: str = ""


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


def _confirmation(text: str) -> str:
    for rx in _CONFIRM_RES:
        m = rx.search(text)
        if m:
            msg = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))
            return " ".join(msg.split())[:200]
    return "submitted"


def submit_body(http: httpx.Client, form: Form, body: dict) -> Tuple[bool, int, str]:
    r = http.post(form.response_url, data=body, headers={"Referer": form.view_url})
    final = str(r.url)
    if "accounts.google.com" in final:
        return False, r.status_code, "Google asked for sign-in; this form needs a Google account"
    if r.status_code == 200:
        return True, 200, _confirmation(r.text)
    if r.status_code == 400:
        return False, 400, "Google rejected the response (a required answer is missing or not accepted)"
    if r.status_code == 429:
        return False, 429, "rate limited by Google"
    return False, r.status_code, f"HTTP {r.status_code}"


def done_rows(log_path: Path) -> Set[int]:
    if not log_path.exists():
        return set()
    with log_path.open(newline="", encoding="utf-8") as fh:
        return {int(r["row"]) for r in csv.DictReader(fh) if r.get("status") == "ok"}


def _log(log_path: Optional[Path], res: SubmitResult) -> None:
    if log_path is None:
        return
    log_path.parent.mkdir(parents=True, exist_ok=True)
    new = not log_path.exists()
    with log_path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["row", "time", "status", "http", "message"])
        w.writerow([res.index, res.at, res.status, res.http or "", res.message])


def run(form: Form, results: Iterable[RowResult], *, dry_run: bool = False,
        delay: Tuple[float, float] = (1.0, 3.0), log_path: Optional[Path] = None, resume: bool = False,
        retries: int = 2, on_result: Optional[Callable[[SubmitResult, dict], None]] = None,
        http: Optional[httpx.Client] = None, sleep: Callable[[float], None] = time.sleep,
        rng: Optional[random.Random] = None) -> List[SubmitResult]:
    rng = rng or random.Random()
    skip = done_rows(log_path) if (resume and log_path) else set()
    own = http is None and not dry_run
    if own:
        http = client()
    out: List[SubmitResult] = []
    first = True
    try:
        for res in results:
            now = dt.datetime.now().isoformat(timespec="seconds")
            body = build_body(form, res)
            if res.index in skip:
                r = SubmitResult(res.index, True, "skipped", message="already submitted (resume)", at=now)
            elif not res.ok:
                r = SubmitResult(res.index, False, "invalid", message="; ".join(i.message for i in res.errors), at=now)
            elif dry_run:
                r = SubmitResult(res.index, True, "dry-run", message="not sent", at=now)
            else:
                if not first:
                    sleep(rng.uniform(*delay))
                first = False
                ok, code, msg = False, None, ""
                for attempt in range(retries + 1):
                    try:
                        ok, code, msg = submit_body(http, form, body)
                    except httpx.HTTPError as e:
                        ok, code, msg = False, None, f"network error: {e}"
                    if ok or code not in (None, 429, 500, 502, 503, 504) or attempt == retries:
                        break
                    sleep(10 * (attempt + 1) if code == 429 else 2 * (attempt + 1))
                r = SubmitResult(res.index, ok, "ok" if ok else "failed", code, msg,
                                 dt.datetime.now().isoformat(timespec="seconds"))
                _log(log_path, r)
            out.append(r)
            if on_result:
                on_result(r, body)
    finally:
        if own and http is not None:
            http.close()
    return out
