"""Explorer agent: a Gemini-driven player that tries to cover as much of each level
as it can, then finishes the hole so later levels get tested too.

    python harness/agents/explorer.py [--shots 50] [--seed 12345] [--bug NAME]

Before each shot it sends Gemini the screenshot, the game state and a text summary
of which parts of the level are still unvisited (from coverage.Coverage). The shot
budget is shared across the four levels: each level gets the remaining shots divided
by the levels still to play, so shots saved by holing early go to later levels. A
level ends when the ball is holed or its budget is used up.

Model: $GEMINI_MODEL, else gemini-3.8-flash; temperature 0; 60 s timeout per call
with retries (see llm.py). Every shot's reasoning is printed and saved to
harness/out/explorer_<time>.json. Needs GEMINI_API_KEY.
"""

import argparse
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # harness/

from coverage import Coverage  # noqa: E402
from golf_env import OUT, GolfEnv  # noqa: E402
from invariant_monitor import InvariantMonitor  # noqa: E402
from llm import GeminiShooter, ShotError  # noqa: E402

LEVELS = ["level_01", "level_02", "level_03", "level_04"]
FINISH_COVERAGE = 50.0  # % of the level after which the agent should go for the hole
FINISH_SHOTS_LEFT = 3   # ... or when this few shots are left for the level

PROMPT = """You are a game tester playing a 2D mini-golf game, viewed from above. Choose ONE shot.

Coordinates are game pixels: x grows to the right, y grows DOWNWARD. The screenshot is
scaled to {img_w}x{img_h}; game coordinates are 1920x1080, so multiply image pixels by
{scale:.3f} to get game pixels.

- Level {level_no} of 4. Ball (small white circle): ({bx:.1f}, {by:.1f}), {motion}.
- Hole (dark circle): ({hx:.1f}, {hy:.1f}); distance from ball {dist:.1f} px.
- Course: the ball stays inside walls at x {left:.0f}-{right:.0f}, y {top:.0f}-{bottom:.0f}.
  Shapes inside the course (see the screenshot) are solid obstacles; the ball bounces off
  walls and obstacles almost without losing speed. Some levels have zones that push the
  ball (marked with arrows).

What the ball has explored so far on this level:
{coverage}

Your goal: EXPLORE. Send the ball through parts of the course it has not visited yet:
unvisited regions, corners, along walls, around obstacles, through push zones. Bugs hide
in places normal players rarely go. Long bouncing shots cover a lot of ground.
Budget: {level_shots_left} of {budget} shots left on this level, {total_left} shots left in the whole
run, {levels_after} more level(s) after this one. When this level's coverage is above
{finish_cov:.0f}% or you have {finish_shots} or fewer shots left here, switch to FINISHING:
aim to sink the ball, because holing it ends this level and lets the next levels be tested.

Shot:
- angle_degrees: the direction the ball travels. 0 = right (+x), 90 = down (+y),
  180 or -180 = left, -90 = up.
- power: 0.0 to 1.0. Power 1.0 launches the ball at {shot_power:.0f} px/s; it slows by
  friction and travels roughly {per_power:.0f} x power pixels in a straight line if
  nothing is in the way. Near the hole it is pulled in if it is slow enough.

Reply with JSON only: {{"angle_degrees": float, "power": float, "reasoning": string}}
In reasoning (one or two sentences) say whether you are exploring or finishing, and why."""


def png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


def run_explorer(total_shots: int, seed: int, monitor=None, coverage: Coverage | None = None,
                 bugs=(), godot: str | None = None, log=print) -> dict:
    """Play up to total_shots across the levels. Returns a result dict with the shot log."""
    coverage = coverage or Coverage()
    shooter = GeminiShooter(temperature=0.0, timeout_s=60, log=log)
    shots_log, levels_reached = [], []
    shots_left = total_shots
    stopped = None  # why the run ended early, if it did
    t_start = time.perf_counter()
    log(f"Explorer: model {shooter.model}, {total_shots} shots, seed {seed}")
    with GolfEnv(godot=godot, render=True, bugs=list(bugs), monitor=monitor, observers=[coverage]) as env:
        for li, level in enumerate(LEVELS):
            if shots_left <= 0:
                break
            budget = math.ceil(shots_left / (len(LEVELS) - li))
            obs = env.reset(seed=seed, level=level, trace_path=OUT / "env_traces" / f"explorer_{level}.json")
            levels_reached.append(level)
            name, info = env.level_info["level"], env.level_info
            (hx, hy), c = info["hole"], info["course"]
            used = 0
            while used < budget:
                png = env.screenshot()
                img_w, img_h = png_size(png)
                bx, by = obs["ball_position"]
                speed = math.hypot(*obs["ball_velocity"])
                prompt = PROMPT.format(
                    img_w=img_w, img_h=img_h, scale=1920 / img_w, level_no=li + 1, bx=bx, by=by,
                    motion="at rest" if speed < 5 else f"still moving at {speed:.0f} px/s",
                    hx=hx, hy=hy, dist=math.dist((bx, by), (hx, hy)),
                    left=c["left"], right=c["right"], top=c["top"], bottom=c["bottom"],
                    coverage=coverage.summary(name), level_shots_left=budget - used, budget=budget,
                    total_left=shots_left - used, levels_after=len(LEVELS) - li - 1,
                    finish_cov=FINISH_COVERAGE, finish_shots=FINISH_SHOTS_LEFT,
                    shot_power=info["shot_power"], per_power=info["shot_power"] / info["linear_damp"])
                cov_before = coverage.percent(name)
                n_calls = len(shooter.call_seconds)
                try:
                    shot = shooter.choose(png, prompt)
                except ShotError as e:
                    stopped = str(e)
                    log(f"STOPPED on {level} after {len(shots_log)} shots: {stopped}")
                    break
                api_s = sum(shooter.call_seconds[n_calls:])
                env.step({"type": "shoot", "angle": shot["angle_degrees"], "power": shot["power"]})
                fired = env.last_info["fired"]
                obs, _ = env.wait_until_rest()
                used += 1
                entry = {"level": level, "shot": used, "budget": budget, **shot, "fired": fired,
                         "api_seconds": round(api_s, 2), "coverage_before": round(cov_before, 1),
                         "coverage_after": round(coverage.percent(name), 1),
                         "ball_after": [round(v, 1) for v in obs["ball_position"]], "in_hole": obs["in_hole"]}
                shots_log.append(entry)
                log(f"[{level} shot {used}/{budget}] angle {shot['angle_degrees']:.1f}, power {shot['power']:.2f}"
                    f"{'' if fired else ' (REFUSED)'} | API {api_s:.1f} s | coverage {cov_before:.0f}% -> "
                    f"{entry['coverage_after']:.0f}%{' | HOLED' if obs['in_hole'] else ''}\n"
                    f"    reasoning: {shot['reasoning']}")
                if obs["in_hole"]:
                    break
            shots_left -= used
            if stopped:
                break
    elapsed = time.perf_counter() - t_start
    result = {"agent": "explorer", "model": shooter.model, "seed": seed, "shots": len(shots_log),
              "planned_shots": total_shots, "stopped_early": stopped,
              "levels_reached": levels_reached, "seconds": round(elapsed, 1),
              "api_calls": len(shooter.call_seconds), "api_seconds": [round(s, 2) for s in shooter.call_seconds],
              "retry_waits": shooter.retry_waits, "shot_log": shots_log}
    OUT.mkdir(exist_ok=True)
    path = OUT / f"explorer_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(result, indent=2))
    log(f"Explorer log saved: {path}")
    result["log_path"] = str(path)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shots", type=int, default=50)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--bug", action="append", default=[])
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    monitor, coverage = InvariantMonitor(), Coverage()
    r = run_explorer(args.shots, args.seed, monitor, coverage, args.bug, args.godot)
    print(f"\nshots {r['shots']}, levels reached {len(r['levels_reached'])}, run time {r['seconds']:.0f} s")
    for name in coverage.levels:
        print(f"  {name}: coverage {coverage.percent(name):.1f}%")
    print(f"  overall (levels played): {coverage.overall():.1f}%")
    s = monitor.summary()
    print(f"violations: {s['violations']} {s['by_rule'] or ''}")


if __name__ == "__main__":
    main()
