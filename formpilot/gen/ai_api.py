"""Generate responses through any OpenAI-compatible chat completions API:
OpenAI, Gemini (OpenAI endpoint), Groq, OpenRouter, DeepSeek, Ollama, LM Studio, vLLM...
"""

from __future__ import annotations

import ipaddress
import json
import os
import random
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

from ..schema import Form, QType
from ..validator import RowResult, validate_rows
from .ai_prompt import SYSTEM, build_prompt, extract_rows

# name: (base URL, suggested model, API key env var). Checked in December 2026. Models change often:
# pass --model or set FORMPILOT_MODEL when a default is retired.
PROVIDERS: Dict[str, Tuple[str, str, Optional[str]]] = {
    "openai": ("https://api.openai.com/v1", "gpt-6-luna", "OPENAI_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.8-flash", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-6-luna", "OPENROUTER_API_KEY"),
    "deepseek": ("https://api.deepseek.com", "deepseek-flash", "DEEPSEEK_API_KEY"),
    "ollama": ("http://localhost:11434/v1", "llama3.1", None),
}


class AIError(Exception):
    pass


class AIStopped(AIError):
    """The API failed partway through; ``results`` holds the valid responses collected before."""

    def __init__(self, message: str, results: List[RowResult], rejected: int):
        super().__init__(message)
        self.results = results
        self.rejected = rejected


RETRY_STATUS = (429, 500, 502, 503, 504)
# the connection dropped mid-request; worth another try (unlike "can't connect" or a timeout)
RETRY_ERRORS = (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError)
MAX_WAIT = 60.0


def _wait_time(r: Optional[httpx.Response], attempt: int) -> float:
    if r is not None and r.status_code == 429:
        try:
            return min(MAX_WAIT, max(0.0, float(r.headers.get("retry-after", ""))))
        except ValueError:
            return min(MAX_WAIT, 10.0 * (attempt + 1))  # per-minute limits: 10s, 20s, 30s
    return 2.0 * 2 ** attempt  # server or connection hiccup: 2s, 4s, 8s


@dataclass
class AIConfig:
    base_url: str
    model: str
    api_key: Optional[str] = None
    temperature: Optional[float] = None  # None: the model's own default
    json_mode: bool = True
    timeout: float = 180.0


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def is_local(url: str) -> bool:
    """This computer or the local network: such servers rarely need a key."""
    host = _host(url)
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def pick_settings(provider: Optional[str] = None, base_url: Optional[str] = None) -> Tuple[Optional[str], str, Optional[str], Optional[str]]:
    """(provider, base URL, default model, API key) for the given choice.

    FORMPILOT_PROVIDER, _BASE_URL, _MODEL and _API_KEY describe one setup. They
    are left out when the command line picks a different one, so a model name or
    key never ends up at a server it does not belong to.
    """
    env = {k: os.environ.get(f"FORMPILOT_{k}") or None for k in ("PROVIDER", "BASE_URL", "MODEL", "API_KEY")}
    for name in (provider, None if provider or base_url else env["PROVIDER"]):
        if name and name not in PROVIDERS:
            raise AIError(f"unknown provider {name!r}; choose from {', '.join(PROVIDERS)} or pass --base-url")
    if provider or base_url:
        ours = ((provider or None) == env["PROVIDER"] and not base_url) or (base_url is not None and base_url == env["BASE_URL"]) \
            or not (env["PROVIDER"] or env["BASE_URL"])
    else:
        ours, provider = True, env["PROVIDER"]
    base = base_url or (env["BASE_URL"] if ours else None) or PROVIDERS[provider or "openai"][0]
    if not base.startswith(("http://", "https://")):
        raise AIError(f"base URL {base!r} should start with http:// or https://")
    if not provider:  # recognise a built-in provider by its address
        provider = next((name for name, (url, _, _) in PROVIDERS.items() if _host(url) == _host(base) and not is_local(url)), None)
    _, p_model, p_env = PROVIDERS.get(provider or "", (None, None, None))
    key = (os.environ.get(p_env) if p_env else None) or (env["API_KEY"] if ours else None)
    return provider, base.rstrip("/"), (env["MODEL"] if ours else None) or p_model, key


def resolve_config(provider: Optional[str] = None, base_url: Optional[str] = None, model: Optional[str] = None,
                   api_key: Optional[str] = None, temperature: Optional[float] = None) -> AIConfig:
    provider, base, default_model, key = pick_settings(provider, base_url)
    model, key = model or default_model, api_key or key
    if not model:
        raise AIError("no model given: pass --model or set FORMPILOT_MODEL")
    p_env = PROVIDERS[provider][2] if provider else None
    if not key and provider != "ollama" and not is_local(base):
        raise AIError(f"no API key: set {f'{p_env} (or FORMPILOT_API_KEY)' if p_env else 'FORMPILOT_API_KEY'}, or pass --api-key")
    return AIConfig(base_url=base, model=model, api_key=key, temperature=temperature)


def _post(http: httpx.Client, url: str, body: Dict[str, Any], headers: Dict[str, str], retries: int,
          on_retry: Optional[Callable[[str], None]]) -> httpx.Response:
    """POST, retrying rate limits, server errors and dropped connections."""
    for attempt in range(retries + 1):
        r: Optional[httpx.Response] = None
        try:
            r = http.post(url, json=body, headers=headers)
        except RETRY_ERRORS as e:
            problem = f"connection dropped ({e.__class__.__name__})"
            if attempt == retries:
                raise AIError(f"could not reach {url}: {problem}") from e
        except httpx.HTTPError as e:
            raise AIError(f"could not reach {url}: {e}") from e
        else:
            if r.status_code not in RETRY_STATUS or attempt == retries:
                return r
            if r.status_code == 429 and "insufficient_quota" in r.text:
                return r  # out of credits: waiting won't help
            problem = "rate limited" if r.status_code == 429 else f"server error {r.status_code}"
        wait = _wait_time(r, attempt)
        if on_retry:
            on_retry(f"{problem}; retrying in {wait:g}s ({attempt + 1}/{retries})")
        time.sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover


def chat(cfg: AIConfig, messages: List[Dict[str, str]], http: Optional[httpx.Client] = None, *,
         retries: int = 3, on_retry: Optional[Callable[[str], None]] = None) -> str:
    own = http is None
    http = http or httpx.Client(timeout=cfg.timeout)
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    try:
        for _ in range(3):
            body: Dict[str, Any] = {"model": cfg.model, "messages": messages}
            if cfg.json_mode:
                body["response_format"] = {"type": "json_object"}
            if cfg.temperature is not None:
                body["temperature"] = cfg.temperature
            r = _post(http, f"{cfg.base_url}/chat/completions", body, headers, retries, on_retry)
            # leave out what this server or model does not support, for this and later requests
            if r.status_code in (400, 422) and cfg.json_mode and "response_format" in r.text:
                cfg.json_mode = False
                continue
            if r.status_code in (400, 422) and cfg.temperature is not None and "temperature" in r.text:
                cfg.temperature = None
                continue
            if r.status_code >= 400:
                detail = r.text[:400].replace("\n", " ")
                hint = {400: " (check --model)", 404: " (check --model)", 401: " (check the API key)",
                        403: " (check the API key)"}.get(r.status_code, "")
                if r.status_code == 429:
                    hint = (" (out of credits: check billing)" if "insufficient_quota" in r.text
                            else " (rate limited: try again later or use a smaller -n)")
                raise AIError(f"API error {r.status_code}{hint}: {detail}")
            try:
                return r.json()["choices"][0]["message"]["content"] or ""
            except (ValueError, KeyError, IndexError, TypeError) as e:
                raise AIError(f"unexpected API reply: {r.text[:300]}") from e
        raise AIError("API refused the request")
    finally:
        if own:
            http.close()


def _sample_answers(form: Form, rows: List[Dict[str, Any]], rng: random.Random, k: int = 20) -> List[str]:
    keys = [f.key for f in form.fields if f.type == QType.SHORT]
    seen = sorted({str(r[key]) for r in rows for key in keys if key in r and len(str(r[key])) < 60})
    return rng.sample(seen, min(k, len(seen)))


def _has_free_text(form: Form, answers: Dict[str, Any]) -> bool:
    return any(form.get_field(k).type in (QType.SHORT, QType.PARAGRAPH, QType.EMAIL) for k in answers)


def generate(form: Form, n: int, cfg: AIConfig, *, persona: Optional[str] = None,
             instructions: Optional[str] = None, batch_size: int = 10, skip_optional: float = 0.25,
             max_rounds: Optional[int] = None, http: Optional[httpx.Client] = None,
             on_batch: Optional[Callable[[int, int, int], None]] = None,
             on_retry: Optional[Callable[[str], None]] = None) -> Tuple[List[RowResult], int]:
    """Ask the model for n responses in batches. Returns (valid results, rejected count).

    Rows that fail validation are dropped and asked for again in later batches.
    on_batch(batch number, valid so far, rejected so far) reports progress;
    on_retry(message) says when a request is retried. If the API fails after
    some responses were collected, AIStopped carries them.
    """
    own = http is None
    http = http or httpx.Client(timeout=cfg.timeout)  # one connection for every batch
    try:
        return _generate(form, n, cfg, persona, instructions, batch_size, skip_optional, max_rounds, http,
                         on_batch, on_retry)
    finally:
        if own:
            http.close()


def _generate(form: Form, n: int, cfg: AIConfig, persona: Optional[str], instructions: Optional[str],
              batch_size: int, skip_optional: float, max_rounds: Optional[int], http: httpx.Client,
              on_batch: Optional[Callable[[int, int, int], None]],
              on_retry: Optional[Callable[[str], None]]) -> Tuple[List[RowResult], int]:
    rng = random.Random()
    max_rounds = max_rounds or (-(-n // batch_size) + 3)
    valid: List[RowResult] = []
    rows_ok: List[Dict[str, Any]] = []
    seen = set()
    rejected = 0
    for round_no in range(1, max_rounds + 1):
        need = n - len(valid)
        if need <= 0:
            break
        k = min(batch_size, need)
        prompt = build_prompt(form, k, persona, instructions, skip_optional,
                              avoid=_sample_answers(form, rows_ok, rng))
        try:
            text = chat(cfg, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], http,
                        on_retry=on_retry)
        except (AIError, KeyboardInterrupt) as e:
            if valid:
                raise AIStopped(str(e) or "stopped by you", valid, rejected) from e
            raise
        try:
            rows = extract_rows(text)
        except ValueError:
            rejected += k
            if on_batch:
                on_batch(round_no, len(valid), rejected)
            continue
        for res in validate_rows(form, rows):
            sig = json.dumps(res.answers, sort_keys=True, ensure_ascii=False)
            # two people can tick the same boxes, but not write the same text
            if not res.ok or (sig in seen and _has_free_text(form, res.answers)):
                rejected += 1
                continue
            seen.add(sig)
            res.index = len(valid)
            valid.append(res)
            rows_ok.append(res.answers)
            if len(valid) >= n:
                break
        if on_batch:
            on_batch(round_no, len(valid), rejected)
    if not valid:  # an error, so that no file gets replaced by an empty one
        raise AIError(f"none of the {rejected} responses the AI wrote fits the form; try another model")
    return valid, rejected
