"""Smoke test: let Gemini (a vision-language model) take one shot on level 1.

    python harness/vlm_smoke_test.py [--model NAME] [--seed 12345]

Needs the google-genai package (pip install -r harness/requirements.txt) and the
GEMINI_API_KEY environment variable (the key is only read from the environment,
never written anywhere). The model is --model, else the GEMINI_MODEL environment
variable, else llm.DEFAULT_MODEL; Gemini model names change often, so override
rather than edit. Starts GolfEnv with rendering, sends the screenshot and the game
state to the model, asks for one shot as JSON, validates it (retrying once), fires
it, and reports the result. API handling (timeouts, retries) is in llm.py.
"""

import argparse
import math
import sys

from golf_env import GolfEnv
from llm import DEFAULT_MODEL, GeminiShooter, ShotError, resolve_model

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


def png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=resolve_model(),
                    help=f"Gemini model (default: $GEMINI_MODEL, else {DEFAULT_MODEL})")
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    try:
        shooter = GeminiShooter(model=args.model, temperature=0.2, timeout_s=90)
    except ShotError as e:
        sys.exit(str(e))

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
        try:
            shot = shooter.choose(png, prompt)
        except ShotError as e:
            sys.exit(f"FAILED: {e}")

        env.step({"type": "shoot", "angle": shot["angle_degrees"], "power": shot["power"]})
        obs, _ = env.wait_until_rest()
        fx, fy = obs["ball_position"]
        dist_after = math.dist((fx, fy), (hx, hy))

    print(f"model:          {shooter.model}")
    print(f"reasoning:      {shot['reasoning']}")
    print(f"shot:           angle {shot['angle_degrees']:.2f} deg, power {shot['power']:.3f}")
    print(f"ball:           ({bx:.1f}, {by:.1f}) -> ({fx:.1f}, {fy:.1f}){'  IN THE HOLE' if obs['in_hole'] else ''}")
    print(f"distance:       {dist_before:.1f} px before -> {dist_after:.1f} px after "
          f"({dist_before - dist_after:+.1f})")
    waits = (f", plus {sum(shooter.retry_waits):.0f} s waiting before retries" if shooter.retry_waits else "")
    print(f"API time:       {sum(shooter.call_seconds):.2f} s over {len(shooter.call_seconds)} call(s){waits}")
    print(f"trace:          {env.trace_path}")


if __name__ == "__main__":
    main()
