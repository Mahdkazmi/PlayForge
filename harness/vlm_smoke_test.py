"""Smoke test: let Gemini (a vision-language model) take one shot on level 1.

    python harness/vlm_smoke_test.py [--model NAME] [--seed 12345]

Needs the google-genai package (pip install -r harness/requirements.txt) and the
GEMINI_API_KEY environment variable (the key is only read from the environment,
never written anywhere). The model is --model, else the GEMINI_MODEL environment
variable, else DEFAULT_MODEL below; Gemini model names change often, so override
rather than edit. Starts GolfEnv with
rendering, sends the screenshot and the game state to the model, asks for one shot
as JSON, validates it (retrying once), fires it, and reports the result.
"""

import argparse
import json
import math
import os
import re
import sys
import time

import httpx
from google import genai
from google.genai import errors, types

from golf_env import GolfEnv

PROMPT = """You are playing a 2D mini-golf game, viewed from above. Choose ONE shot.

Coordinates are game pixels: x grows to the right, y grows DOWNWARD. The screenshot is
scaled to {img_w}x{img_h}; game coordinates are 1920x1080, so multiply image pixels by
{scale:.3f} to get game pixels.

- Ball (small white circle): ({bx:.1f}, {by:.1f})
- Hole (dark circle): ({hx:.1f}, {hy:.1f}); distance from ball {dist:.1f} px
- Course: the ball stays inside walls at x {left:.0f}-{right:.0f}, y {top:.0f}-{bottom:.0f}.
  Shapes inside the course (see the screenshot) are solid obstacles; the ball bounces off
  walls and obstacles almost without losing speed.

Shot:
- angle_degrees: the direction the ball travels. 0 = right (+x), 90 = down (+y),
  180 or -180 = left, -90 = up.
- power: 0.0 to 1.0. Power 1.0 launches the ball at {shot_power:.0f} px/s; it slows by
  friction and travels roughly {per_power:.0f} x power pixels in a straight line if
  nothing is in the way. Near the hole it is pulled in if it is slow enough.

Reply with JSON only: {{"angle_degrees": float, "power": float, "reasoning": string}}
Keep reasoning to one or two sentences."""

SCHEMA = {
    "type": "object",
    "properties": {
        "angle_degrees": {"type": "number"},
        "power": {"type": "number"},
        "reasoning": {"type": "string"},
    },
    "required": ["angle_degrees", "power", "reasoning"],
}

DEFAULT_MODEL = "gemini-3.8-flash"  # gemini-2.5-flash is closed to new API users
TRANSIENT = {429, 500, 503}  # rate limit / temporary server overload
MAX_TRANSIENT_RETRIES = 6
CALL_TIMEOUT_S = 90  # one request; a timed-out call is retried like a 503


class InvalidShot(ValueError):
    pass


def png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


def retry_delay(err: errors.APIError, attempt: int) -> float:
    """Server-suggested delay (RetryInfo, e.g. "17s") if present, else exponential backoff."""
    text = json.dumps(getattr(err, "details", None) or {})
    m = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', text)
    return float(m.group(1)) + 1 if m else min(60.0, 5.0 * 2 ** attempt)


def call_model(client: genai.Client, model: str, png: bytes, prompt: str, stats: dict) -> str:
    """One generate_content call, retrying rate limits and overloads. Returns the text."""
    config = types.GenerateContentConfig(
        response_mime_type="application/json", response_json_schema=SCHEMA, temperature=0.2)
    contents = [types.Part.from_bytes(data=png, mime_type="image/png"), prompt]
    for attempt in range(MAX_TRANSIENT_RETRIES + 1):
        t0 = time.perf_counter()
        try:
            resp = client.models.generate_content(model=model, contents=contents, config=config)
            stats["api_seconds"].append(time.perf_counter() - t0)
            return resp.text or ""
        except (errors.APIError, httpx.TimeoutException) as e:
            stats["api_seconds"].append(time.perf_counter() - t0)
            code = getattr(e, "code", None)
            if (code not in TRANSIENT and not isinstance(e, httpx.TimeoutException)) or attempt == MAX_TRANSIENT_RETRIES:
                raise
            wait = retry_delay(e, attempt) if code else min(60.0, 5.0 * 2 ** attempt)
            stats["rate_limit_waits"].append(wait)
            why = {429: "rate limited", None: f"no reply within {CALL_TIMEOUT_S} s"}.get(code, "server busy")
            print(f"  API error {code or 'timeout'} ({why}); retrying in {wait:.0f} s", flush=True)
            time.sleep(wait)
    raise AssertionError("unreachable")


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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL,
                    help=f"Gemini model (default: $GEMINI_MODEL, else {DEFAULT_MODEL})")
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        sys.exit("GEMINI_API_KEY is not set in this environment.")
    # The SDK's own silent retries are switched off so every retry above is visible,
    # and each request gets a timeout instead of waiting forever.
    client = genai.Client(api_key=key, http_options=types.HttpOptions(
        timeout=CALL_TIMEOUT_S * 1000, retry_options=types.HttpRetryOptions(attempts=1)))
    stats = {"api_seconds": [], "rate_limit_waits": []}

    with GolfEnv(godot=args.godot, render=True) as env:
        obs = env.reset(seed=args.seed, level="level_01")
        info = env.level_info
        png = env.screenshot()
        img_w, img_h = png_size(png)
        (bx, by), (hx, hy) = obs["ball_position"], info["hole"]
        dist_before = math.dist((bx, by), (hx, hy))
        c = info["course"]
        prompt = PROMPT.format(
            img_w=img_w, img_h=img_h, scale=1920 / img_w, bx=bx, by=by, hx=hx, hy=hy, dist=dist_before,
            left=c["left"], right=c["right"], top=c["top"], bottom=c["bottom"],
            shot_power=info["shot_power"], per_power=info["shot_power"] / info["linear_damp"])

        shot, problem = None, None
        for attempt in (1, 2):
            try:
                text = call_model(client, args.model, png, prompt if attempt == 1 else
                                  prompt + f"\n\nYour previous reply was rejected: {problem}. Reply again with "
                                           f"valid JSON only.", stats)
            except errors.APIError as e:
                sys.exit(f"FAILED: Gemini API error {e.code} {e.status}: {e.message}")
            except httpx.TimeoutException:
                sys.exit(f"FAILED: Gemini did not reply within {CALL_TIMEOUT_S} s, "
                         f"{MAX_TRANSIENT_RETRIES + 1} times in a row")
            try:
                shot = parse_shot(text)
                break
            except InvalidShot as e:
                problem = str(e)
                print(f"  invalid reply (attempt {attempt}): {problem}", flush=True)
        if shot is None:
            sys.exit(f"FAILED: the model gave no valid shot after 2 attempts. Last problem: {problem}")

        env.step({"type": "shoot", "angle": shot["angle_degrees"], "power": shot["power"]})
        obs, _ = env.wait_until_rest()
        fx, fy = obs["ball_position"]
        dist_after = math.dist((fx, fy), (hx, hy))

    print(f"model:          {args.model}")
    print(f"reasoning:      {shot['reasoning']}")
    print(f"shot:           angle {shot['angle_degrees']:.2f} deg, power {shot['power']:.3f}")
    print(f"ball:           ({bx:.1f}, {by:.1f}) -> ({fx:.1f}, {fy:.1f}){'  IN THE HOLE' if obs['in_hole'] else ''}")
    print(f"distance:       {dist_before:.1f} px before -> {dist_after:.1f} px after "
          f"({dist_before - dist_after:+.1f})")
    waits = (f", plus {sum(stats['rate_limit_waits']):.0f} s waiting before retries"
             if stats["rate_limit_waits"] else "")
    print(f"API time:       {sum(stats['api_seconds']):.2f} s over {len(stats['api_seconds'])} call(s){waits}")
    print(f"trace:          {env.trace_path}")


if __name__ == "__main__":
    main()
