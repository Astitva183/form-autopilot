"""Generate responses through any OpenAI-compatible chat completions API:
OpenAI, Gemini (OpenAI endpoint), Groq, OpenRouter, DeepSeek, Ollama, LM Studio, vLLM...
"""

from __future__ import annotations

import json
import os
import random
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from ..schema import Form, QType
from ..validator import RowResult, validate_rows
from .ai_prompt import SYSTEM, build_prompt, extract_rows

# name: (base URL, suggested model, API key env var). Models change often:
# pass --model or set FORMPILOT_MODEL when a default is retired.
PROVIDERS: Dict[str, Tuple[str, str, Optional[str]]] = {
    "openai": ("https://api.openai.com/v1", "gpt-4.1-mini", "OPENAI_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4.1-mini", "OPENROUTER_API_KEY"),
    "deepseek": ("https://api.deepseek.com", "deepseek-chat", "DEEPSEEK_API_KEY"),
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
    temperature: float = 1.0
    json_mode: bool = True
    timeout: float = 180.0


def resolve_config(provider: Optional[str] = None, base_url: Optional[str] = None, model: Optional[str] = None,
                   api_key: Optional[str] = None, temperature: float = 1.0) -> AIConfig:
    env = os.environ
    provider = provider or env.get("FORMPILOT_PROVIDER")
    if provider and provider not in PROVIDERS:
        raise AIError(f"unknown provider {provider!r}; choose from {', '.join(PROVIDERS)} or pass --base-url")
    p_url, p_model, p_env = PROVIDERS.get(provider or "", (None, None, None))
    base = base_url or env.get("FORMPILOT_BASE_URL") or p_url or PROVIDERS["openai"][0]
    mdl = model or env.get("FORMPILOT_MODEL") or p_model
    if not mdl:
        if base == PROVIDERS["openai"][0]:
            mdl = PROVIDERS["openai"][1]
        else:
            raise AIError("no model given: pass --model or set FORMPILOT_MODEL")
    key = api_key or env.get("FORMPILOT_API_KEY") or (env.get(p_env) if p_env else None)
    if not key and not provider:
        key = env.get("OPENAI_API_KEY")
    if not key and provider != "ollama" and "localhost" not in base and "127.0.0.1" not in base:
        hint = p_env or "FORMPILOT_API_KEY"
        raise AIError(f"no API key: set {hint} (or FORMPILOT_API_KEY), or pass --api-key")
    return AIConfig(base_url=base.rstrip("/"), model=mdl, api_key=key, temperature=temperature)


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
    payload: Dict[str, Any] = {"model": cfg.model, "messages": messages, "temperature": cfg.temperature}
    try:
        for use_json in ([True, False] if cfg.json_mode else [False]):
            body = dict(payload, response_format={"type": "json_object"}) if use_json else payload
            r = _post(http, f"{cfg.base_url}/chat/completions", body, headers, retries, on_retry)
            if r.status_code == 400 and use_json and "response_format" in r.text:
                cfg.json_mode = False  # this server does not support JSON mode; ask plainly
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
        except AIError as e:
            if valid:
                raise AIStopped(str(e), valid, rejected) from e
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
            if not res.ok or sig in seen:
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
    return valid, rejected
