"""Explorer agent: a vision-language-model player that tries to cover as much of each
level as it can, then finishes the hole so later levels get tested too.

    python harness/agents/explorer.py [--llm local|gemini] [--shots 50] [--seed 12345] [--bug NAME]

Before each shot it sends the model the screenshot, the game state, a text summary of
which parts of the level are still unvisited (from coverage.Coverage) and its last 3
shots on the level with how much new coverage each gained. The shot budget is shared
across the four levels: each level gets the remaining shots divided by the levels
still to play, so shots saved by holing early go to later levels. A level ends when
the ball is holed or its budget is used up.

The model aims by target: it returns {"target": [x, y], "power", "reasoning"} and the
code shoots from the ball toward the target (llm.aim_angle), so the model never has
to turn positions into angles. A target may be a point on a wall, for a bank shot.

--llm local (default): Ollama, $OLLAMA_MODEL (default qwen3-vl:4b); --llm gemini:
$GEMINI_MODEL (default gemini-3.8-flash), needs GEMINI_API_KEY. Temperature 0, 60 s
timeout per call with retries (see llm.py). Positions in the prompt use the
backend's coordinate frame (0-1000 image grid for Qwen). For every shot the target,
the computed angle, the power, the coverage gained, the regions that gained new cells,
the reasoning, backend and model are printed and saved to
harness/out/explorer_<time>.json; backend/model are also stored with each shot in the
episode's trace.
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
from llm import DEFAULT_LLM, LLM_CHOICES, ShotError, aim_angle, make_shooter  # noqa: E402

LEVELS = ["level_01", "level_02", "level_03", "level_04"]
FINISH_COVERAGE = 50.0  # % of the level after which the agent should go for the hole
FINISH_SHOTS_LEFT = 3   # ... or when this few shots are left for the level
HISTORY = 3             # recent shots on this level shown in the prompt
LOW_GAIN = 3.0          # coverage gain (percentage points) below which a shot counts as wasted

PROMPT = """You are a game tester playing a 2D mini-golf game, viewed from above. Choose ONE shot.

{frame}

- Level {level_no} of 4. Ball (small white circle): {ball}, {motion}.
- Hole (dark circle): {hole}, {hole_dist:.0f} px from the ball.
- Course: the ball stays inside walls from {top_left} (top-left) to {bottom_right} (bottom-right).
  Shapes inside the course (see the screenshot) are solid obstacles; the ball bounces off
  walls and obstacles almost without losing speed. Some levels have zones that push the
  ball (marked with arrows).

What the ball has explored so far on this level:
{coverage}

{history}

Your goal: EXPLORE. Send the ball through parts of the course it has not visited yet:
unvisited regions, corners, along walls, around obstacles, through push zones. Bugs hide
in places normal players rarely go. Long bouncing shots cover a lot of ground.
Budget: {level_shots_left} of {budget} shots left on this level, {total_left} shots left in the whole
run, {levels_after} more level(s) after this one. When this level's coverage is above
{finish_cov:.0f}% or you have {finish_shots} or fewer shots left here, switch to FINISHING:
aim to sink the ball, because holing it ends this level and lets the next levels be tested.

How to shoot: pick a TARGET point. The ball is hit in a straight line from where it is
toward the target. The target does not have to be where the ball stops: it can be a point
on a wall or an obstacle, to bounce the ball off it (a bank shot) into an area behind it.
- target: [x, y] in the same coordinates as above, anywhere in the image except on the ball.
- power: 0.0 to 1.0. Power 1.0 launches the ball at {shot_power:.0f} px/s; it slows by
  friction and travels roughly {per_power:.0f} x power pixels in total (bounces included).
  Near the hole it is pulled in if it is slow enough.

Reply with JSON only: {{"target": [x, y], "power": float, "reasoning": string}}
In reasoning (one or two sentences) say whether you are exploring or finishing, which area
you are trying to reach, and why."""


def history_text(shots: list[dict], frame) -> str:
    if not shots:
        return "Your shots on this level so far: none."
    lines = [f"Your last {len(shots)} shot(s) on this level (oldest first):"]
    for s in shots:
        lines.append(f"- target {frame.pt(*s['target_game_xy'])}, power {s['power']:.2f} -> ball stopped at "
                     f"{frame.pt(*s['ball_after'])}, new coverage {s['coverage_gain']:+.1f}%")
    lines.append(f"Do not repeat a shot that gained little new coverage (under {LOW_GAIN:.0f}%): choose a "
                 f"clearly different target or power.")
    return "\n".join(lines)


def run_explorer(total_shots: int, seed: int, monitor=None, coverage: Coverage | None = None,
                 bugs=(), godot: str | None = None, log=print, llm: str = DEFAULT_LLM) -> dict:
    """Play up to total_shots across the levels. Returns a result dict with the shot log."""
    coverage = coverage or Coverage()
    shooter = make_shooter(llm, temperature=0.0, timeout_s=60, log=log)
    frame = shooter.frame
    shots_log, levels_reached = [], []
    shots_left = total_shots
    stopped = None  # why the run ended early, if it did
    t_start = time.perf_counter()
    log(f"Explorer: backend {shooter.backend}, model {shooter.model}, {total_shots} shots, seed {seed}")
    with GolfEnv(godot=godot, render=True, bugs=list(bugs), monitor=monitor, observers=[coverage]) as env:
        for li, level in enumerate(LEVELS):
            if shots_left <= 0:
                break
            budget = math.ceil(shots_left / (len(LEVELS) - li))
            obs = env.reset(seed=seed, level=level, trace_path=OUT / "env_traces" / f"explorer_{level}.json")
            levels_reached.append(level)
            name, info = env.level_info["level"], env.level_info
            hole, c = tuple(info["hole"]), info["course"]
            level_shots: list[dict] = []
            used = 0
            while used < budget:
                png = env.screenshot()
                ball = tuple(obs["ball_position"])
                speed = math.hypot(*obs["ball_velocity"])
                prompt = PROMPT.format(
                    frame=frame.describe(), level_no=li + 1, ball=frame.pt(*ball),
                    motion="at rest" if speed < 5 else f"still moving at {speed:.0f} px/s",
                    hole=frame.pt(*hole), hole_dist=math.dist(ball, hole),
                    top_left=frame.pt(c["left"], c["top"]), bottom_right=frame.pt(c["right"], c["bottom"]),
                    coverage=coverage.summary(name, pt=frame.pt, ball=ball, directions=False),
                    history=history_text(level_shots[-HISTORY:], frame),
                    level_shots_left=budget - used, budget=budget,
                    total_left=shots_left - used, levels_after=len(LEVELS) - li - 1,
                    finish_cov=FINISH_COVERAGE, finish_shots=FINISH_SHOTS_LEFT,
                    shot_power=info["shot_power"], per_power=info["shot_power"] / info["linear_damp"])
                cov_before = coverage.percent(name)
                regions_before = coverage.region_counts(name)
                n_calls = len(shooter.call_seconds)
                try:
                    shot = shooter.choose(png, prompt, ball=ball)
                except ShotError as e:
                    stopped = str(e)
                    log(f"STOPPED on {level} after {len(shots_log)} shots: {stopped}")
                    break
                api_s = sum(shooter.call_seconds[n_calls:])
                angle = aim_angle(ball, shot["target_game_xy"])
                env.step({"type": "shoot", "angle": angle, "power": shot["power"],
                          "meta": {"backend": shooter.backend, "model": shooter.model,
                                   "target_game_xy": shot["target_game_xy"]}})
                fired = env.last_info["fired"]
                obs, _ = env.wait_until_rest()
                used += 1
                cov_after = coverage.percent(name)
                regions_after = coverage.region_counts(name)
                new_cells = {r: regions_after[r] - regions_before[r]
                             for r in regions_after if regions_after[r] > regions_before[r]}
                entry = {"level": level, "shot": used, "budget": budget, "backend": shooter.backend,
                         "model": shooter.model, "ball_before": [round(v, 1) for v in ball],
                         "target": [round(v, 1) for v in shot["target"]], "target_game_xy": shot["target_game_xy"],
                         "angle_degrees": round(angle, 2), "power": shot["power"], "reasoning": shot["reasoning"],
                         "fired": fired, "api_seconds": round(api_s, 2), "coverage_before": round(cov_before, 1),
                         "coverage_after": round(cov_after, 1), "coverage_gain": round(cov_after - cov_before, 1),
                         "new_cells_by_region": new_cells,
                         "ball_after": [round(v, 1) for v in obs["ball_position"]], "in_hole": obs["in_hole"]}
                shots_log.append(entry)
                level_shots.append(entry)
                regions = ", ".join(f"{r} +{n}" for r, n in sorted(new_cells.items(), key=lambda kv: -kv[1])) or "none"
                log(f"[{level} shot {used}/{budget}] {shooter.backend}/{shooter.model} | target "
                    f"{frame.pt(*shot['target_game_xy'])} = game ({shot['target_game_xy'][0]:.0f}, "
                    f"{shot['target_game_xy'][1]:.0f}) -> angle {angle:.1f}, power {shot['power']:.2f}"
                    f"{'' if fired else ' (REFUSED)'} | API {api_s:.1f} s | coverage {cov_before:.0f}% -> "
                    f"{cov_after:.0f}% ({cov_after - cov_before:+.1f}) | ball ends "
                    f"({obs['ball_position'][0]:.0f}, {obs['ball_position'][1]:.0f}){' | HOLED' if obs['in_hole'] else ''}\n"
                    f"    new cells in: {regions}\n"
                    f"    reasoning: {shot['reasoning']}")
                if obs["in_hole"]:
                    break
            shots_left -= used
            if stopped:
                break
    elapsed = time.perf_counter() - t_start
    result = {"agent": "explorer", "backend": shooter.backend, "model": shooter.model,
              "coordinate_frame": frame.name, "aiming": "target", "seed": seed, "shots": len(shots_log),
              "planned_shots": total_shots, "stopped_early": stopped,
              "levels_reached": levels_reached, "seconds": round(elapsed, 1),
              "api_calls": len(shooter.call_seconds), "api_seconds": [round(s, 2) for s in shooter.call_seconds],
              "retry_waits": shooter.retry_waits,
              "coverage": {n: round(coverage.percent(n), 1) for n in coverage.levels}, "shot_log": shots_log}
    OUT.mkdir(exist_ok=True)
    path = OUT / f"explorer_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(result, indent=2))
    log(f"Explorer log saved: {path}")
    result["log_path"] = str(path)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--llm", choices=LLM_CHOICES, default=DEFAULT_LLM)
    ap.add_argument("--shots", type=int, default=50)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--bug", action="append", default=[])
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    monitor, coverage = InvariantMonitor(), Coverage()
    try:
        r = run_explorer(args.shots, args.seed, monitor, coverage, args.bug, args.godot, llm=args.llm)
    except ShotError as e:
        sys.exit(f"FAILED: {e}")
    print(f"\nshots {r['shots']}, levels reached {len(r['levels_reached'])}, run time {r['seconds']:.0f} s")
    for name in coverage.levels:
        print(f"  {name}: coverage {coverage.percent(name):.1f}%")
    print(f"  overall (levels played): {coverage.overall():.1f}%")
    s = monitor.summary()
    print(f"violations: {s['violations']} {s['by_rule'] or ''}")


if __name__ == "__main__":
    main()
