"""Vision-language model backends for agents that choose golf shots from a screenshot.

    shooter = make_shooter("local")            # or "gemini"
    shot = shooter.choose(png_bytes, prompt)   # {"target", "target_game_xy", "power", "reasoning"}
    angle = aim_angle(ball_game_xy, shot["target_game_xy"])
    pick = shooter.pick(png_bytes, prompt, n)  # {"choice": 1..n, "reasoning"}: choose from a numbered list

Backends (no automatic switching; pick one with --llm):
- local (default): Ollama at $OLLAMA_URL (default http://localhost:11434), model
  $OLLAMA_MODEL (default qwen3-vl:4b). JSON mode with thinking off. Ollama treats
  qwen3-vl:4b as a thinking model and since 0.40 ignores think=false: the model then
  thinks for ~2,600 tokens, fills the 4,096-token context and never answers. So the
  request ends with an assistant message holding an empty thinking block
  ("<think>\n\n</think>\n\n"), which the model continues straight into the JSON
  answer (~55 tokens). The answer is read from message.content, or message.thinking
  where Ollama 0.32 put it. The model is loaded once at start and kept loaded (keep_alive),
  because the first call after loading takes ~90 s. After that, a call with a new
  screenshot takes ~14 s on a GTX 1660 SUPER (~12.7 s encoding the image, ~1.5 s
  answering); Ollama caches image encodings, so resending the same image takes ~2 s.
- gemini: Google Gemini, model $GEMINI_MODEL (default gemini-3.8-flash), key only
  from $GEMINI_API_KEY (never written anywhere). Visible retries for 429/500/503 and
  timeouts; a used-up quota (server asks to wait > max_wait_s) raises QuotaExhausted.

Aiming by target: the model does not give an angle. It replies
{"target": [x, y], "power": 0..1, "reasoning": "..."}: the ball is shot in a straight
line from where it is toward the target (which may be a point on a wall, to set up
a bank shot), and the code computes the angle from the ball to the target in game
pixels (aim_angle). Small models are good at locating things in the image but bad
at turning positions into angles, which is why the angle is left to the code.

Coordinates: each shooter has a `frame`. Qwen-VL works on a 0-1000 grid over the
image whatever the image size, so the local backend's frame is that grid: every
position put in a prompt is converted to it with frame.pt(), and the target the
model returns is converted back with frame.to_game(). Gemini's frame is plain game
pixels. The grid is stretched (1 unit = 1.92 px across, 1.08 px down), which does
not matter for targets because the angle is computed in game pixels.

The target must be two finite numbers inside the image and not on the ball; power
must be in 0..1. An invalid reply is retried once with the problem explained, then
ShotError. Every invalid reply is kept in shooter.invalid_replies for the run log.

Sampling: the temperature comes from harness/configs/model.json (model_settings()),
shared by every agent. Each shooter can be given a seed key such as
"explorer/12346"; model_seed() turns it into an integer seed sent with every request
(Ollama options.seed, Gemini GenerateContentConfig.seed), so a run is reproducible
while different runs and agents sample differently.
"""

import base64
import hashlib
import json
import math
import os
import re
import socket
import time
import urllib.error
import urllib.request

GAME_W, GAME_H = 1920, 1080  # the screenshot shows the whole 1920x1080 game view
LLM_CHOICES = ("local", "gemini")
DEFAULT_LLM = "local"
DEFAULT_MODEL = "gemini-3.8-flash"  # Gemini; gemini-2.5-flash is closed to new API users
DEFAULT_OLLAMA_MODEL = "qwen3-vl:4b"
DEFAULT_OLLAMA_URL = "http://localhost:11434"
OLLAMA_KEEP_ALIVE = "30m"
# Continued by the model so it answers without thinking (think=false is ignored for
# qwen3-vl:4b since Ollama 0.40).
OLLAMA_NO_THINK_PREFILL = {"role": "assistant", "content": "<think>\n\n</think>\n\n"}
TRANSIENT = {429, 500, 503}
MODEL_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "configs", "model.json")


def model_settings() -> dict:
    """Shared model settings (temperature) from harness/configs/model.json."""
    with open(MODEL_CONFIG, encoding="utf-8") as f:
        return json.load(f)


def model_seed(key: str) -> int:
    """Stable integer model seed from a key like "explorer/12346" (Python's hash() is salted per process)."""
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:4], "big") & 0x7FFFFFFF

SHOT_SCHEMA = {
    "type": "object",
    "properties": {
        "target": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
        "power": {"type": "number"},
        "reasoning": {"type": "string"},
    },
    "required": ["target", "power", "reasoning"],
}

CHOICE_SCHEMA = {
    "type": "object",
    "properties": {"choice": {"type": "integer"}, "reasoning": {"type": "string"}},
    "required": ["choice", "reasoning"],
}


class ShotError(RuntimeError):
    """No usable shot: a non-retryable API error, too many retries, or invalid replies."""


class QuotaExhausted(ShotError):
    """The API asked for a wait longer than max_wait_s: a quota is used up."""


class InvalidShot(ValueError):
    pass


# --- Coordinate frames ---

class PixelFrame:
    """Game pixels, 1920x1080, x right, y down."""
    name = "game pixels"
    limits = (GAME_W, GAME_H)

    def pt(self, x: float, y: float) -> str:
        return f"({x:.0f}, {y:.0f})"

    def to_game(self, x: float, y: float) -> tuple[float, float]:
        return x, y

    def describe(self) -> str:
        return (f"Positions are game pixels: the view is {GAME_W}x{GAME_H}, x grows to the right, y grows "
                f"DOWNWARD. The screenshot shows the whole view, possibly scaled.")


class GridFrame:
    """Qwen-VL's 0-1000 grid over the image: (0, 0) top-left, (1000, 1000) bottom-right."""
    name = "0-1000 image grid"
    limits = (1000, 1000)

    def pt(self, x: float, y: float) -> str:
        return f"({x / GAME_W * 1000:.0f}, {y / GAME_H * 1000:.0f})"

    def to_game(self, x: float, y: float) -> tuple[float, float]:
        return x / 1000 * GAME_W, y / 1000 * GAME_H

    def describe(self) -> str:
        return ("Positions are on a 0-1000 grid over the screenshot: (0, 0) is the top-left corner, "
                "(1000, 1000) the bottom-right; x grows to the right, y grows DOWNWARD. Give your target "
                "on the same grid.")


def direction(frm: tuple[float, float], to: tuple[float, float]) -> tuple[float, float]:
    """(angle in game degrees, distance in game pixels) from one game-pixel point to another."""
    return math.degrees(math.atan2(to[1] - frm[1], to[0] - frm[0])), math.dist(frm, to)


def aim_angle(ball: tuple[float, float], target_game: tuple[float, float]) -> float:
    """Shot angle in game degrees (0 = right, 90 = down) from the ball toward a target."""
    return direction(ball, target_game)[0]


# --- Reply parsing ---

def _json_object(text: str) -> dict:
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise InvalidShot(f"reply is not JSON ({e}): {text[:200]!r}")
    if not isinstance(d, dict):
        raise InvalidShot(f"reply is not a JSON object: {text[:200]!r}")
    return d


def parse_choice(text: str, n: int) -> dict:
    """{"choice": 1..n, "reasoning"}; raises InvalidShot."""
    d = _json_object(text)
    if "choice" not in d or "reasoning" not in d:
        raise InvalidShot(f"reply needs 'choice' and 'reasoning': {text[:200]!r}")
    try:
        choice = int(str(d["choice"]).strip().lstrip("#"))
    except ValueError:
        raise InvalidShot(f"choice must be a number: {text[:200]!r}")
    if not 1 <= choice <= n:
        raise InvalidShot(f"choice {choice} is not one of the options 1-{n}")
    return {"choice": choice, "reasoning": str(d["reasoning"])}


def parse_shot(text: str, frame) -> dict:
    """{"target": [x, y] in the frame, "power", "reasoning"}; raises InvalidShot."""
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise InvalidShot(f"reply is not JSON ({e}): {text[:200]!r}")
    if not isinstance(d, dict):
        raise InvalidShot(f"reply is not a JSON object: {text[:200]!r}")
    missing = [k for k in ("target", "power", "reasoning") if k not in d]
    if missing:
        raise InvalidShot(f"missing keys {missing}: {text[:200]!r}")
    t = d["target"]
    if isinstance(t, dict):
        t = [t.get("x"), t.get("y")]
    try:
        tx, ty = float(t[0]), float(t[1])
        power = float(d["power"])
    except (TypeError, ValueError, IndexError, KeyError):
        raise InvalidShot(f"target must be [x, y] and power a number: {text[:200]!r}")
    w, h = frame.limits
    if not (math.isfinite(tx) and math.isfinite(ty) and -0.02 * w <= tx <= 1.02 * w and -0.02 * h <= ty <= 1.02 * h):
        raise InvalidShot(f"target {[tx, ty]} is outside the image (x 0-{w}, y 0-{h})")
    if not (math.isfinite(power) and 0.0 <= power <= 1.0):
        raise InvalidShot(f"power {power} is outside 0..1")
    return {"target": [tx, ty], "power": power, "reasoning": str(d["reasoning"])}


# --- Backends ---

class Shooter:
    backend = "?"
    frame = PixelFrame()
    server_version: str | None = None  # e.g. the Ollama version, logged with each run

    def __init__(self, model: str, temperature: float, timeout_s: float, max_retries: int, log,
                 seed_key: str | None = None):
        self.model = model
        self.temperature = temperature
        self.seed_key = seed_key
        self.seed = model_seed(seed_key) if seed_key else None
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.log = log
        self.call_seconds: list[float] = []  # every request, including failed ones
        self.retry_waits: list[float] = []
        self.questions = 0                    # ask() calls
        self.invalid_replies: list[dict] = []  # every rejected reply: question no., attempt, problem, reply

    def ask(self, png: bytes, prompt: str, parse, schema: dict) -> dict:
        """Send screenshot + prompt; parse(text) validates the JSON reply (raising InvalidShot).
        An invalid reply is retried once with the problem explained, then ShotError."""
        self.questions += 1
        problem = None
        for attempt in (1, 2):
            text = self._generate(png, prompt if attempt == 1 else
                                  prompt + f"\n\nYour previous reply was rejected: {problem}. "
                                           f"Reply again with valid JSON only.", schema)
            try:
                return parse(text)
            except InvalidShot as e:
                problem = str(e)
                self.invalid_replies.append({"question": self.questions, "attempt": attempt, "problem": problem,
                                             "reply": text[:300]})
                self.log(f"  invalid reply (attempt {attempt}): {problem}")
        raise ShotError(f"no valid reply after 2 attempts; last problem: {problem}")

    def sampling(self) -> dict:
        """What to record in a run log about this shooter's sampling and reply quality."""
        return {"temperature": self.temperature, "model_seed": self.seed, "model_seed_key": self.seed_key,
                "questions": self.questions, "invalid_replies": len(self.invalid_replies),
                "invalid_reply_log": self.invalid_replies,
                "failed_questions": sum(1 for r in self.invalid_replies if r["attempt"] == 2)}

    def choose(self, png: bytes, prompt: str, ball: tuple[float, float] | None = None) -> dict:
        """Ask for one shot. Returns {"target" (model's frame), "target_game_xy" (game pixels),
        "power", "reasoning"}. If ball (game pixels) is given, a target on the ball is rejected."""
        def parse(text):
            shot = parse_shot(text, self.frame)
            shot["target_game_xy"] = [round(v, 1) for v in self.frame.to_game(*shot["target"])]
            if ball is not None and math.dist(ball, shot["target_game_xy"]) < 5:
                raise InvalidShot("the target is on the ball itself, so it gives no direction")
            return shot
        return self.ask(png, prompt, parse, SHOT_SCHEMA)

    def pick(self, png: bytes, prompt: str, n: int) -> dict:
        """Ask the model to choose one of n numbered options: {"choice": 1..n, "reasoning"}."""
        return self.ask(png, prompt, lambda text: parse_choice(text, n), CHOICE_SCHEMA)

    def _generate(self, png: bytes, prompt: str, schema: dict) -> str:
        raise NotImplementedError

    def _backoff(self, attempt: int, why: str, wait: float | None = None) -> None:
        if attempt == self.max_retries:
            raise ShotError(f"{self.backend} ({self.model}) still failing after {self.max_retries + 1} attempts: {why}")
        wait = wait if wait is not None else min(60.0, 5.0 * 2 ** attempt)
        self.retry_waits.append(wait)
        self.log(f"  {why}; retrying in {wait:.0f} s")
        time.sleep(wait)


class OllamaShooter(Shooter):
    backend = "local"
    frame = GridFrame()

    def __init__(self, model: str | None = None, temperature: float = 0.0, timeout_s: float = 60.0,
                 max_retries: int = 3, url: str | None = None, load_timeout_s: float = 600.0, log=print,
                 seed_key: str | None = None):
        super().__init__(model or os.environ.get("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL,
                         temperature, timeout_s, max_retries, log, seed_key)
        self.url = (url or os.environ.get("OLLAMA_URL") or DEFAULT_OLLAMA_URL).rstrip("/")
        # Load the model now and keep it loaded, so the slow first load is not a shot's call.
        t0 = time.perf_counter()
        try:
            self._post("/api/generate", {"model": self.model, "keep_alive": OLLAMA_KEEP_ALIVE}, load_timeout_s)
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200]
            hint = f" (try: ollama pull {self.model})" if e.code == 404 else ""
            raise ShotError(f"Ollama could not load {self.model}: HTTP {e.code} {detail}{hint}")
        except (urllib.error.URLError, OSError) as e:
            raise ShotError(f"cannot reach Ollama at {self.url}: {e}. Is it running?")
        self.load_seconds = time.perf_counter() - t0
        try:
            with urllib.request.urlopen(self.url + "/api/version", timeout=10) as r:
                self.server_version = json.loads(r.read()).get("version")
        except (urllib.error.URLError, OSError, ValueError):
            self.server_version = "unknown"
        log(f"Ollama {self.server_version}: {self.model} loaded in {self.load_seconds:.1f} s "
            f"(kept loaded for {OLLAMA_KEEP_ALIVE})")

    def _post(self, path: str, body: dict, timeout: float) -> dict:
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def _generate(self, png: bytes, prompt: str, schema: dict) -> str:
        options = {"temperature": self.temperature}
        if self.seed is not None:
            options["seed"] = self.seed
        body = {"model": self.model, "stream": False, "format": "json", "think": False,
                "keep_alive": OLLAMA_KEEP_ALIVE, "options": options,
                "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(png).decode()]},
                             OLLAMA_NO_THINK_PREFILL]}
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                resp = self._post("/api/chat", body, self.timeout_s)
                self.call_seconds.append(time.perf_counter() - t0)
                msg = resp.get("message") or {}
                text = msg.get("content") or msg.get("thinking") or ""
                return re.sub(r"</?think>", "", text).strip()
            except urllib.error.HTTPError as e:
                self.call_seconds.append(time.perf_counter() - t0)
                detail = e.read().decode(errors="replace")[:200]
                if e.code < 500:
                    raise ShotError(f"Ollama error {e.code}: {detail}")
                self._backoff(attempt, f"Ollama error {e.code}")
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
                self.call_seconds.append(time.perf_counter() - t0)
                timed_out = isinstance(e, (socket.timeout, TimeoutError)) or "timed out" in str(e)
                self._backoff(attempt, f"no reply within {self.timeout_s:.0f} s" if timed_out
                              else f"cannot reach Ollama ({e})")
        raise AssertionError("unreachable")


class GeminiShooter(Shooter):
    backend = "gemini"
    frame = PixelFrame()

    def __init__(self, model: str | None = None, temperature: float = 0.0, timeout_s: float = 60.0,
                 max_retries: int = 6, max_wait_s: float = 300.0, log=print, seed_key: str | None = None):
        import httpx  # imported here so the local backend works without the Gemini packages
        from google import genai
        from google.genai import errors, types
        self._httpx, self._errors = httpx, errors
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise ShotError("GEMINI_API_KEY is not set in this environment.")
        super().__init__(resolve_model(model), temperature, timeout_s, max_retries, log, seed_key)
        self.max_wait_s = max_wait_s
        self._types = types
        self.server_version = f"google-genai {getattr(__import__('google.genai', fromlist=['x']), '__version__', '?')}"
        self._client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=int(timeout_s * 1000), retry_options=types.HttpRetryOptions(attempts=1)))

    def _generate(self, png: bytes, prompt: str, schema: dict) -> str:
        config = self._types.GenerateContentConfig(
            response_mime_type="application/json", response_json_schema=schema, temperature=self.temperature,
            seed=self.seed)  # Gemini documents the seed as best-effort: same seed usually, not always, same reply
        contents = [self._types.Part.from_bytes(data=png, mime_type="image/png"), prompt]
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                resp = self._client.models.generate_content(model=self.model, contents=contents, config=config)
                self.call_seconds.append(time.perf_counter() - t0)
                return resp.text or ""
            except (self._errors.APIError, self._httpx.TimeoutException) as e:
                self.call_seconds.append(time.perf_counter() - t0)
                code = getattr(e, "code", None)
                if code is not None and code not in TRANSIENT:
                    raise ShotError(f"Gemini API error {code} {getattr(e, 'status', '')}: {getattr(e, 'message', e)}")
                wait = _retry_delay(e, attempt) if code else None
                if wait is not None and wait > self.max_wait_s:
                    raise QuotaExhausted(f"{self.model}: quota used up ({_quota_text(e)}); the API says to retry "
                                         f"in {wait / 3600:.1f} h. Wait for the reset, enable billing, or set "
                                         f"GEMINI_MODEL to another model (each model has its own quota).")
                why = {429: "rate limited", None: f"no reply within {self.timeout_s:.0f} s"}.get(code, "server busy")
                self._backoff(attempt, f"API error {code or 'timeout'} ({why})", wait)
        raise AssertionError("unreachable")


def make_shooter(llm: str = DEFAULT_LLM, model: str | None = None, temperature: float | None = None,
                 timeout_s: float = 60.0, log=print, seed_key: str | None = None) -> Shooter:
    """Build the chosen backend. No automatic fallback to the other one. temperature None = the
    shared setting in configs/model.json; seed_key (e.g. "explorer/12346") sets the model seed."""
    if temperature is None:
        temperature = float(model_settings()["temperature"])
    if llm == "local":
        return OllamaShooter(model=model, temperature=temperature, timeout_s=timeout_s, log=log, seed_key=seed_key)
    if llm == "gemini":
        return GeminiShooter(model=model, temperature=temperature, timeout_s=timeout_s, log=log, seed_key=seed_key)
    raise ShotError(f"unknown --llm {llm!r}; choose one of {', '.join(LLM_CHOICES)}")


def resolve_model(model: str | None = None) -> str:
    """Gemini model name: argument, else $GEMINI_MODEL, else DEFAULT_MODEL."""
    return model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL


def _quota_text(err) -> str:
    """e.g. 'GenerateRequestsPerDayPerProjectPerModel-FreeTier, limit 20'."""
    for d in ((getattr(err, "details", None) or {}).get("error") or {}).get("details", []):
        for v in d.get("violations", []):
            if v.get("quotaId"):
                return f"{v['quotaId']}, limit {v.get('quotaValue', '?')}"
    return f"{getattr(err, 'code', '')} {getattr(err, 'status', '')}".strip()


def _retry_delay(err, attempt: int) -> float:
    """Server-suggested delay (RetryInfo, e.g. "17s") if present, else exponential backoff."""
    text = json.dumps(getattr(err, "details", None) or {})
    m = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', text)
    return float(m.group(1)) + 1 if m else min(60.0, 5.0 * 2 ** attempt)
