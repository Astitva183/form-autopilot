"""Download a public Google Form page and pull out its embedded data."""

from __future__ import annotations

import json
import re
from typing import Any, Optional, Tuple

import httpx

from . import __version__

USER_AGENT = f"Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) formpilot/{__version__}"
TIMEOUT = 20.0

_DATA_RE = re.compile(r"FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.*?\]);\s*</script>", re.S)
_FBZX_RE = re.compile(r'name="fbzx"\s+value="([^"]+)"')
_ID_RE = re.compile(r"/forms/(?:u/\d+/)?d/(e/[A-Za-z0-9_-]+)")
_EDIT_RE = re.compile(r"/forms/(?:u/\d+/)?d/([A-Za-z0-9_-]{20,})(?:/|$)")  # the form as its owner sees it


class FormError(Exception):
    """Something about the form stops us from reading or filling it."""


class LoginRequired(FormError):
    pass


class NetworkError(FormError):
    pass


def form_id_from_url(url: str) -> Optional[str]:
    m = _ID_RE.search(url)
    return m.group(1) if m else None


def view_url(url: str) -> str:
    """Turn any responder link (viewform, formResponse, prefill) into its viewform URL."""
    fid = form_id_from_url(url)
    if fid:
        return f"https://docs.google.com/forms/d/{fid}/viewform"
    own = _EDIT_RE.search(url)
    if own:  # Google redirects this to the public link when the form is published
        return f"https://docs.google.com/forms/d/{own.group(1)}/viewform"
    return url  # e.g. forms.gle short links: resolved by following redirects


def client(**kw: Any) -> httpx.Client:
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
    return httpx.Client(headers=headers, follow_redirects=True, timeout=TIMEOUT, **kw)


def extract(html: str) -> Tuple[Any, Optional[str]]:
    """Return (FB_PUBLIC_LOAD_DATA_ array, fbzx token) from a viewform page."""
    m = _DATA_RE.search(html)
    if not m:
        raise FormError("There is no readable Google Form at this link. Use the link people get to answer the form "
                        "(Send → link icon), it looks like docs.google.com/forms/d/e/.../viewform or forms.gle/...")
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError as e:  # pragma: no cover - Google always emits JSON today
        raise FormError(f"could not decode form data: {e}") from e
    fb = _FBZX_RE.search(html)
    return data, (fb.group(1) if fb else None)


def fetch_raw(url: str, http: Optional[httpx.Client] = None) -> Tuple[Any, Optional[str], str]:
    """GET the form. Returns (raw data, fbzx, final viewform URL)."""
    own = http is None
    http = http or client()
    try:
        resp = http.get(view_url(url))
    except (httpx.InvalidURL, httpx.UnsupportedProtocol) as e:
        raise FormError(f"{url!r} is not a valid link ({e})") from e
    except httpx.HTTPError as e:
        raise NetworkError(f"network error: {e or type(e).__name__}") from e
    finally:
        if own:
            http.close()

    final = str(resp.url)
    if "accounts.google.com" in final or "ServiceLogin" in final:
        raise LoginRequired(
            "This form requires signing in to a Google account (or restricts responses to an "
            "organisation). formpilot only works with forms that accept anonymous responses. "
            "If you own it, use the link from Send → link icon, not the address of the editor."
        )
    if "closedform" in final or "closedform" in resp.text[:5000]:
        raise FormError("This form is no longer accepting responses.")
    if resp.status_code == 404:
        raise FormError("Form not found (404). Check the link.")
    if resp.status_code == 429 or resp.status_code >= 500:
        raise NetworkError(f"Google is not answering right now (HTTP {resp.status_code}); try again later")
    if resp.status_code >= 400:
        raise FormError(f"Google returned HTTP {resp.status_code}")
    data, fbzx = extract(resp.text)
    return data, fbzx, view_url(final)
