"""Shared Gemini client for agents that choose golf shots from a screenshot + prompt.

    shooter = GeminiShooter(temperature=0.0, timeout_s=60)
    shot = shooter.choose(png_bytes, prompt)   # {"angle_degrees", "power", "reasoning"}

- Model: the `model` argument, else $GEMINI_MODEL, else DEFAULT_MODEL. Gemini model
  names change often, so override rather than edit.
- Key: only read from $GEMINI_API_KEY, never written anywhere.
- Each request times out after timeout_s. Rate limits (429), temporary server
  errors (500/503) and timeouts are retried with visible backoff (honouring the
  server's retry delay). The SDK's own silent retries are off, so every retry shows.
- If the server asks for a wait longer than max_wait_s, a quota is used up (e.g. the
  free tier's requests per day): QuotaExhausted is raised at once, naming the quota
  and when it resets, instead of sleeping for hours.
- The reply must be JSON with a finite angle in -360..360 and power in 0..1; an
  invalid reply is retried once with the problem explained, then ShotError.
"""

import json
import math
import os
import re
import time

import httpx
from google import genai
from google.genai import errors, types

DEFAULT_MODEL = "gemini-3.8-flash"  # gemini-2.5-flash is closed to new API users
TRANSIENT = {429, 500, 503}

SHOT_SCHEMA = {
    "type": "object",
    "properties": {
        "angle_degrees": {"type": "number"},
        "power": {"type": "number"},
        "reasoning": {"type": "string"},
    },
    "required": ["angle_degrees", "power", "reasoning"],
}


class ShotError(RuntimeError):
    """No usable shot: a non-retryable API error, too many retries, or invalid replies."""


class QuotaExhausted(ShotError):
    """The API asked for a wait longer than max_wait_s: a quota is used up."""


class InvalidShot(ValueError):
    pass


def resolve_model(model: str | None = None) -> str:
    return model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL


def parse_shot(text: str) -> dict:
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise InvalidShot(f"reply is not JSON ({e}): {text[:200]!r}")
    if not isinstance(d, dict):
        raise InvalidShot(f"reply is not a JSON object: {text[:200]!r}")
    missing = [k for k in ("angle_degrees", "power", "reasoning") if k not in d]
    if missing:
        raise InvalidShot(f"missing keys {missing}: {text[:200]!r}")
    try:
        angle, power = float(d["angle_degrees"]), float(d["power"])
    except (TypeError, ValueError):
        raise InvalidShot(f"angle/power are not numbers: {text[:200]!r}")
    if not (math.isfinite(angle) and -360.0 <= angle <= 360.0):
        raise InvalidShot(f"angle_degrees {angle} is outside -360..360")
    if not (math.isfinite(power) and 0.0 <= power <= 1.0):
        raise InvalidShot(f"power {power} is outside 0..1")
    return {"angle_degrees": angle, "power": power, "reasoning": str(d["reasoning"])}


class GeminiShooter:
    def __init__(self, model: str | None = None, temperature: float = 0.0, timeout_s: float = 60.0,
                 max_retries: int = 6, max_wait_s: float = 300.0, log=print):
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise ShotError("GEMINI_API_KEY is not set in this environment.")
        self.model = resolve_model(model)
        self.temperature = temperature
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.max_wait_s = max_wait_s
        self.log = log
        self.call_seconds: list[float] = []  # every request, including failed ones
        self.retry_waits: list[float] = []
        self._client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=int(timeout_s * 1000), retry_options=types.HttpRetryOptions(attempts=1)))
        self._config = types.GenerateContentConfig(
            response_mime_type="application/json", response_json_schema=SHOT_SCHEMA, temperature=temperature)

    def choose(self, png: bytes, prompt: str) -> dict:
        """Ask for one shot; returns {"angle_degrees", "power", "reasoning"}."""
        problem = None
        for attempt in (1, 2):
            text = self._generate(png, prompt if attempt == 1 else
                                  prompt + f"\n\nYour previous reply was rejected: {problem}. "
                                           f"Reply again with valid JSON only.")
            try:
                return parse_shot(text)
            except InvalidShot as e:
                problem = str(e)
                self.log(f"  invalid reply (attempt {attempt}): {problem}")
        raise ShotError(f"no valid shot after 2 attempts; last problem: {problem}")

    def _generate(self, png: bytes, prompt: str) -> str:
        contents = [types.Part.from_bytes(data=png, mime_type="image/png"), prompt]
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                resp = self._client.models.generate_content(model=self.model, contents=contents, config=self._config)
                self.call_seconds.append(time.perf_counter() - t0)
                return resp.text or ""
            except (errors.APIError, httpx.TimeoutException) as e:
                self.call_seconds.append(time.perf_counter() - t0)
                code = getattr(e, "code", None)
                retryable = code in TRANSIENT or isinstance(e, httpx.TimeoutException)
                if not retryable:
                    raise ShotError(f"Gemini API error {code} {getattr(e, 'status', '')}: {getattr(e, 'message', e)}")
                if attempt == self.max_retries:
                    raise ShotError(f"Gemini still failing after {self.max_retries + 1} attempts "
                                    f"({code or f'no reply within {self.timeout_s:.0f} s'})")
                wait = _retry_delay(e, attempt) if code else min(60.0, 5.0 * 2 ** attempt)
                if wait > self.max_wait_s:
                    raise QuotaExhausted(f"{self.model}: quota used up ({_quota_text(e)}); the API says to retry "
                                         f"in {wait / 3600:.1f} h. Wait for the reset, enable billing, or set "
                                         f"GEMINI_MODEL to another model (each model has its own quota).")
                self.retry_waits.append(wait)
                why = {429: "rate limited", None: f"no reply within {self.timeout_s:.0f} s"}.get(code, "server busy")
                self.log(f"  API error {code or 'timeout'} ({why}); retrying in {wait:.0f} s")
                time.sleep(wait)
        raise AssertionError("unreachable")


def _quota_text(err: errors.APIError) -> str:
    """e.g. 'GenerateRequestsPerDayPerProjectPerModel-FreeTier, limit 20'."""
    for d in ((getattr(err, "details", None) or {}).get("error") or {}).get("details", []):
        for v in d.get("violations", []):
            if v.get("quotaId"):
                return f"{v['quotaId']}, limit {v.get('quotaValue', '?')}"
    return f"{getattr(err, 'code', '')} {getattr(err, 'status', '')}".strip()


def _retry_delay(err: errors.APIError, attempt: int) -> float:
    """Server-suggested delay (RetryInfo, e.g. "17s") if present, else exponential backoff."""
    text = json.dumps(getattr(err, "details", None) or {})
    m = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', text)
    return float(m.group(1)) + 1 if m else min(60.0, 5.0 * 2 ** attempt)
