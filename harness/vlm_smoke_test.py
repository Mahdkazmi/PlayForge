"""Smoke test: let a vision-language model take one shot on level 1.

    python harness/vlm_smoke_test.py [--llm local|gemini] [--model NAME] [--seed 12345]

--llm local (default) uses Ollama (model $OLLAMA_MODEL, default qwen3-vl:4b);
--llm gemini uses Google Gemini (model $GEMINI_MODEL, default gemini-3.8-flash, key
from $GEMINI_API_KEY). --model overrides either. Starts GolfEnv with rendering, sends
the screenshot and the game state (positions in the backend's coordinate frame, see
llm.py), asks for one shot as JSON {"target", "power", "reasoning"}, validates it
(retrying once), shoots from the ball toward the target (the angle is computed by the
code), and reports the result. The backend and model are stored with the shot in the
trace.
"""

import argparse
import math
import sys

from golf_env import GolfEnv
from llm import DEFAULT_LLM, LLM_CHOICES, ShotError, aim_angle, make_shooter

PROMPT = """You are playing a 2D mini-golf game, viewed from above. Choose ONE shot.

{frame}

- Ball (small white circle): {ball}
- Hole (dark circle): {hole}, {hole_dist:.0f} px from the ball
- Course: the ball stays inside walls from {top_left} (top-left) to {bottom_right} (bottom-right).
  Shapes inside the course (see the screenshot) are solid obstacles; the ball bounces off
  walls and obstacles almost without losing speed.

How to shoot: pick a TARGET point. The ball is hit in a straight line from where it is
toward the target. The target does not have to be where the ball stops: it can be a point
on a wall or an obstacle, to bounce the ball off it (a bank shot).
- target: [x, y] in the same coordinates as above, anywhere in the image except on the ball.
- power: 0.0 to 1.0. Power 1.0 launches the ball at {shot_power:.0f} px/s; it slows by
  friction and travels roughly {per_power:.0f} x power pixels in total (bounces included).
  Near the hole it is pulled in if it is slow enough.

Reply with JSON only: {{"target": [x, y], "power": float, "reasoning": string}}
Keep reasoning to one or two sentences."""


def build_prompt(frame, ball, info) -> str:
    hole, c = tuple(info["hole"]), info["course"]
    return PROMPT.format(
        frame=frame.describe(), ball=frame.pt(*ball), hole=frame.pt(*hole), hole_dist=math.dist(ball, hole),
        top_left=frame.pt(c["left"], c["top"]), bottom_right=frame.pt(c["right"], c["bottom"]),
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
            shot = shooter.choose(png, build_prompt(shooter.frame, ball, info), ball=ball)
        except ShotError as e:
            sys.exit(f"FAILED: {e}")
        angle = aim_angle(ball, shot["target_game_xy"])
        env.step({"type": "shoot", "angle": angle, "power": shot["power"],
                  "meta": {"backend": shooter.backend, "model": shooter.model,
                           "target_game_xy": shot["target_game_xy"]}})
        obs, _ = env.wait_until_rest()
        fx, fy = obs["ball_position"]
        dist_after = math.dist((fx, fy), hole)

    print(f"backend/model:  {shooter.backend} / {shooter.model}")
    print(f"reasoning:      {shot['reasoning']}")
    tg = shot["target_game_xy"]
    print(f"shot:           target {shooter.frame.pt(*tg)} = game ({tg[0]:.0f}, {tg[1]:.0f}) -> "
          f"angle {angle:.2f} deg (computed), power {shot['power']:.3f}")
    print(f"ball:           ({ball[0]:.1f}, {ball[1]:.1f}) -> ({fx:.1f}, {fy:.1f}){'  IN THE HOLE' if obs['in_hole'] else ''}")
    print(f"distance:       {dist_before:.1f} px before -> {dist_after:.1f} px after "
          f"({dist_before - dist_after:+.1f})")
    waits = (f", plus {sum(shooter.retry_waits):.0f} s waiting before retries" if shooter.retry_waits else "")
    print(f"API time:       {sum(shooter.call_seconds):.2f} s over {len(shooter.call_seconds)} call(s){waits}")
    print(f"trace:          {env.trace_path}")


if __name__ == "__main__":
    main()
