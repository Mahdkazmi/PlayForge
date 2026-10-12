"""Smoke test: let a vision-language model take one shot on level 1.

    python harness/vlm_smoke_test.py [--llm local|gemini] [--model NAME] [--seed 12345]

--llm local (default) uses Ollama (model $OLLAMA_MODEL, default qwen3-vl:4b);
--llm gemini uses Google Gemini (model $GEMINI_MODEL, default gemini-3.8-flash, key
from $GEMINI_API_KEY). --model overrides either. Starts GolfEnv with rendering, sends
the screenshot and the game state (positions in the backend's coordinate frame, see
llm.py), asks for one shot as JSON, validates it (retrying once), fires it, and
reports the result. The backend and model are stored with the shot in the trace.
"""

import argparse
import math
import sys

from golf_env import GolfEnv
from llm import DEFAULT_LLM, LLM_CHOICES, ShotError, direction, make_shooter

PROMPT = """You are playing a 2D mini-golf game, viewed from above. Choose ONE shot.

{frame}

- Ball (small white circle): {ball}
- Hole (dark circle): {hole}; from the ball it is in direction {hole_dir:.1f} degrees, {hole_dist:.0f} px away
- Course: the ball stays inside walls from {top_left} (top-left) to {bottom_right} (bottom-right).
  Shapes inside the course (see the screenshot) are solid obstacles; the ball bounces off
  walls and obstacles almost without losing speed.

Shot:
- angle_degrees: the direction the ball travels, in degrees: 0 = right, 90 = down,
  180 or -180 = left, -90 = up.
- power: 0.0 to 1.0. Power 1.0 launches the ball at {shot_power:.0f} px/s; it slows by
  friction and travels roughly {per_power:.0f} x power pixels in a straight line if
  nothing is in the way. Near the hole it is pulled in if it is slow enough.
- target_xy (optional): where you want the ball to end up, in the same coordinates as above.

Reply with JSON only: {{"angle_degrees": float, "power": float, "reasoning": string, "target_xy": [x, y]}}
Keep reasoning to one or two sentences."""


def build_prompt(frame, ball, info) -> str:
    hole, c = tuple(info["hole"]), info["course"]
    hole_dir, hole_dist = direction(ball, hole)
    return PROMPT.format(
        frame=frame.describe(), ball=frame.pt(*ball), hole=frame.pt(*hole), hole_dir=hole_dir,
        hole_dist=hole_dist, top_left=frame.pt(c["left"], c["top"]), bottom_right=frame.pt(c["right"], c["bottom"]),
        shot_power=info["shot_power"], per_power=info["shot_power"] / info["linear_damp"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--llm", choices=LLM_CHOICES, default=DEFAULT_LLM)
    ap.add_argument("--model", default=None, help="override the backend's model")
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    try:
        shooter = make_shooter(args.llm, model=args.model, temperature=0.2, timeout_s=90)
    except ShotError as e:
        sys.exit(f"FAILED: {e}")

    with GolfEnv(godot=args.godot, render=True) as env:
        obs = env.reset(seed=args.seed, level="level_01")
        info = env.level_info
        png = env.screenshot()
        ball, hole = tuple(obs["ball_position"]), tuple(info["hole"])
        dist_before = math.dist(ball, hole)
        try:
            shot = shooter.choose(png, build_prompt(shooter.frame, ball, info))
        except ShotError as e:
            sys.exit(f"FAILED: {e}")
        env.step({"type": "shoot", "angle": shot["angle_degrees"], "power": shot["power"],
                  "meta": {"backend": shooter.backend, "model": shooter.model}})
        obs, _ = env.wait_until_rest()
        fx, fy = obs["ball_position"]
        dist_after = math.dist((fx, fy), hole)

    print(f"backend/model:  {shooter.backend} / {shooter.model}")
    print(f"reasoning:      {shot['reasoning']}")
    target = (f", aiming at {shot['target_xy']} -> game ({shot['target_game_xy'][0]:.0f}, "
              f"{shot['target_game_xy'][1]:.0f})" if "target_game_xy" in shot else "")
    print(f"shot:           angle {shot['angle_degrees']:.2f} deg, power {shot['power']:.3f}{target}")
    print(f"ball:           ({ball[0]:.1f}, {ball[1]:.1f}) -> ({fx:.1f}, {fy:.1f}){'  IN THE HOLE' if obs['in_hole'] else ''}")
    print(f"distance:       {dist_before:.1f} px before -> {dist_after:.1f} px after "
          f"({dist_before - dist_after:+.1f})")
    waits = (f", plus {sum(shooter.retry_waits):.0f} s waiting before retries" if shooter.retry_waits else "")
    print(f"API time:       {sum(shooter.call_seconds):.2f} s over {len(shooter.call_seconds)} call(s){waits}")
    print(f"trace:          {env.trace_path}")


if __name__ == "__main__":
    main()
