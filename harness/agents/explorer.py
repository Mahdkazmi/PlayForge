"""Explorer agent: a vision-language-model player that tries to cover as much of each
level as it can, then finishes the hole so later levels get tested too.

    python harness/agents/explorer.py [--llm local|gemini] [--shots 50] [--seed 12345] [--bug NAME]
                                      [--picker vlm|random]

The model does not control angle or power. Before each shot the code builds up to 8
candidate destinations (shot_planner.candidates): unvisited spots the ball can reach
in a straight line without touching a wall or obstacle, spread over the least-covered
regions, plus "go for the hole" when the hole is in a clear line. The model gets the
screenshot, the numbered candidates, the coverage summary and its last 3 shots, and
replies {"choice": n, "reasoning": "..."}. The code then shoots at the chosen spot
with the power that makes the ball stop there (shot_planner.power_for_distance).

The shot budget is shared across the four levels: each level gets the remaining shots
divided by the levels still to play, so shots saved by holing early go to later
levels. A level ends when the ball is holed, its budget is used up, or no candidate is
left. Shots still left after the last level go to the least-covered level. Once a
level is 50% covered or 3 shots are left on it, the model is told to finish (pick the
hole). A chosen spot where the ball did not stop (more than 60 px away) is not offered
again on that level.

--llm local (default): Ollama, $OLLAMA_MODEL (default qwen3-vl:4b); --llm gemini:
$GEMINI_MODEL (default gemini-3.8-flash), needs GEMINI_API_KEY. Temperature from
configs/model.json, 60 s timeout per call with retries (see llm.py). Positions in the prompt use the backend's
coordinate frame (0-1000 image grid for Qwen). Every run logs the backend, model and
server version (Ollama version); every shot logs the candidates, the choice, angle,
power, where the ball stopped and how far from the chosen spot, coverage gained and
the reasoning, to the console and harness/out/explorer_<time>.json.

--picker random is an ablation that shows what the model adds: same candidates, same
level schedule and the same finish rule (go for the hole, or the spot closest to it,
once a level is 50% covered or 3 shots are left), but outside finishing the candidate is
drawn uniformly at random from the run's seeded generator. No model, no screenshot,
so the game runs headless.
"""

import argparse
import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # harness/

import shot_planner  # noqa: E402
from agents.common import run_levels, save_run_log  # noqa: E402
from coverage import Coverage  # noqa: E402
from golf_env import OUT, GolfEnv  # noqa: E402
from invariant_monitor import InvariantMonitor  # noqa: E402
from llm import DEFAULT_LLM, LLM_CHOICES, ShotError, make_shooter  # noqa: E402

FINISH_COVERAGE = 50.0  # % of the level after which the agent should go for the hole
FINISH_SHOTS_LEFT = 3   # ... or when this few shots are left for the level
HISTORY = 3             # recent shots on this level shown in the prompt
LOW_GAIN = 3.0          # coverage gain (percentage points) below which a shot counts as wasted
NEAR_PX = 60.0          # "stopped near the chosen spot"

PROMPT = """You are a game tester playing a 2D mini-golf game, viewed from above.

{frame}

- Level {level_no}. Ball (small white circle): {ball}.
- Hole (dark circle): {hole}, {hole_dist:.0f} px from the ball.

What the ball has explored so far on this level:
{coverage}

{history}

Possible shots. Each one rolls the ball in a straight line, with nothing in the way, and
stops it at the given spot:
{candidates}

Your goal: EXPLORE. Pick the shot that best opens up parts of the course that have not been
visited yet: unvisited regions, corners, along walls, around obstacles, push zones. Bugs hide
in places normal players rarely go.
Budget: {level_shots_left} of {budget} shots left on this level, {total_left} shots left in the whole
run, {levels_after} more level(s) after this one. {finish_rule}

Reply with JSON only: {{"choice": number, "reasoning": string}}
In reasoning (one or two sentences) say whether you are exploring or finishing, and why this option."""


def candidate_lines(cands: list[dict], frame) -> str:
    lines = []
    for c in cands:
        if c["kind"] == "hole":
            lines.append(f"{c['id']}. GO FOR THE HOLE: roll {c['distance']} px straight at the hole {frame.pt(*c['point'])}")
        else:
            where = "unvisited spot" if c["kind"] == "unvisited" else "already visited spot (no unvisited spot is in a clear line)"
            lines.append(f"{c['id']}. {where} in the {c['region']} region at {frame.pt(*c['point'])}: "
                         f"rolls {c['distance']} px, stops {c['to_hole']} px from the hole")
    return "\n".join(lines)


def history_text(shots: list[dict], frame) -> str:
    if not shots:
        return "Your shots on this level so far: none."
    lines = [f"Your last {len(shots)} shot(s) on this level (oldest first):"]
    for s in shots:
        lines.append(f"- chose {s['chosen']['kind']} spot in the {s['chosen']['region']} region "
                     f"{frame.pt(*s['chosen']['point'])}: ball stopped at {frame.pt(*s['ball_after'])}, "
                     f"new coverage {s['coverage_gain']:+.1f}%")
    lines.append(f"Avoid choices like ones that gained little new coverage (under {LOW_GAIN:.0f}%).")
    return "\n".join(lines)


def finish_rule(cov: float, left: int, has_hole: bool) -> str:
    finishing = cov > FINISH_COVERAGE or left <= FINISH_SHOTS_LEFT
    rule = (f"When this level's coverage is above {FINISH_COVERAGE:.0f}% or you have {FINISH_SHOTS_LEFT} or "
            f"fewer shots left here, switch to FINISHING: holing the ball ends this level so the next ones "
            f"can be tested.")
    if finishing:
        rule += (" You are FINISHING now: choose GO FOR THE HOLE." if has_hole else
                 " You are FINISHING now, but the hole is not in a clear line: choose the spot that "
                 "stops closest to the hole.")
    return rule


def random_pick(cands: list[dict], finishing: bool, rng: random.Random) -> dict:
    """The ablation's choice: the finish rule as code, otherwise a uniform draw."""
    if finishing:
        best = min(cands, key=lambda c: (c["kind"] != "hole", c["to_hole"]))
        return {"choice": best["id"], "reasoning": "random picker: finishing, so the hole or the spot closest to it"}
    return {"choice": rng.choice(cands)["id"], "reasoning": "random picker: uniform draw from the candidates"}


def run_explorer(total_shots: int, seed: int, monitor=None, coverage: Coverage | None = None,
                 bugs=(), godot: str | None = None, log=print, llm: str = DEFAULT_LLM, walls=None,
                 picker: str = "vlm", visit_shots: int | None = None) -> dict:
    """Play up to total_shots across the levels (scheduled by agents.common.run_levels:
    leftover shots go to the least-covered level). Returns a result dict with the shot log.
    walls: optional extra observer (e.g. wall_coverage.WallCoverage), only measured, never used to choose."""
    coverage = coverage or Coverage()
    if picker == "random":
        return _run_random(total_shots, seed, monitor, coverage, bugs, godot, log, walls, visit_shots)
    shooter = make_shooter(llm, timeout_s=60, log=log, seed_key=f"explorer/{seed}")  # temperature: configs/model.json
    frame = shooter.frame
    shots_log: list[dict] = []
    failed: dict[str, list] = {}   # level -> chosen spots where the ball did not stop (dropped)
    visit_no = [0]
    t_start = time.perf_counter()
    log(f"Explorer: backend {shooter.backend}, model {shooter.model}, server {shooter.server_version}, "
        f"{total_shots} shots, seed {seed}, temperature {shooter.temperature}, model seed {shooter.seed}")

    def play_level(env, level: str, budget: int, label: str, levels_after: int) -> dict:
        """One visit to a level (see agents.common.run_levels)."""
        visit_no[0] += 1
        obs = env.reset(seed=seed, level=level, trace_path=OUT / "env_traces" / f"explorer_{level}_{visit_no[0]}.json")
        name, info = env.level_info["level"], env.level_info
        hole = tuple(info["hole"])
        visit = {"ended": "budget used", "exhausted": False, "stop": None}
        level_shots: list[dict] = []
        used = 0
        while used < budget:
            ball = tuple(obs["ball_position"])
            cands = shot_planner.candidates(env, coverage, ball, failed=failed.get(level, []))
            if not cands:
                visit["exhausted"] = True
                visit["ended"] = "no candidate left"
                log(f"[{level}] no clear, untried candidate from ({ball[0]:.0f}, {ball[1]:.0f}): leaving the level")
                break
            cov_before = coverage.percent(name)
            prompt = PROMPT.format(
                frame=frame.describe(), level_no=label, ball=frame.pt(*ball), hole=frame.pt(*hole),
                hole_dist=math.dist(ball, hole), coverage=coverage.summary(name, pt=frame.pt),
                history=history_text(level_shots[-HISTORY:], frame), candidates=candidate_lines(cands, frame),
                level_shots_left=budget - used, budget=budget, total_left=total_shots - len(shots_log),
                levels_after=levels_after,
                finish_rule=finish_rule(cov_before, budget - used, any(c["kind"] == "hole" for c in cands)))
            png = env.screenshot()
            n_calls = len(shooter.call_seconds)
            try:
                pick = shooter.pick(png, prompt, len(cands))
            except ShotError as e:
                visit["stop"] = str(e)
                visit["ended"] = "model failed"
                log(f"STOPPED on {level} after {len(shots_log)} shots: {e}")
                break
            api_s = sum(shooter.call_seconds[n_calls:])
            c = cands[pick["choice"] - 1]
            env.step({"type": "shoot", "angle": c["angle"], "power": c["power"],
                      "meta": {"backend": shooter.backend, "model": shooter.model,
                               "server_version": shooter.server_version, "chosen_point": c["point"]}})
            fired = env.last_info["fired"]
            obs, _ = env.wait_until_rest()
            used += 1
            end = obs["ball_position"]
            miss = math.dist(end, c["point"])
            if miss > NEAR_PX and not obs["in_hole"]:
                failed.setdefault(level, []).append(tuple(c["point"]))  # do not offer this spot again
            cov_after = coverage.percent(name)
            entry = {"level": level, "visit": visit_no[0], "shot": used, "budget": budget, "backend": shooter.backend,
                     "model": shooter.model, "server_version": shooter.server_version,
                     "ball_before": [round(v, 1) for v in ball], "candidates": cands, "choice": pick["choice"],
                     "chosen": c, "angle_degrees": round(c["angle"], 2), "power": round(c["power"], 4),
                     "reasoning": pick["reasoning"], "fired": fired, "api_seconds": round(api_s, 2),
                     "ball_after": [round(v, 1) for v in end], "miss_px": round(miss, 1),
                     "coverage_before": round(cov_before, 1), "coverage_after": round(cov_after, 1),
                     "coverage_gain": round(cov_after - cov_before, 1), "in_hole": obs["in_hole"]}
            shots_log.append(entry)
            level_shots.append(entry)
            log(f"[{level} ({label}) shot {used}/{budget}] picked {pick['choice']}/{len(cands)}: {c['kind']} "
                f"{c['region']} {frame.pt(*c['point'])} | angle {c['angle']:.1f}, power {c['power']:.3f} | "
                f"stopped {miss:.0f} px from it | API {api_s:.1f} s | coverage {cov_before:.0f}% -> {cov_after:.0f}% "
                f"({cov_after - cov_before:+.1f}){' | HOLED' if obs['in_hole'] else ''}\n"
                f"    reasoning: {pick['reasoning']}")
            if obs["in_hole"]:
                visit["ended"] = "holed"
                break
        visit["used"] = used
        return visit

    cell_cov = lambda lv: coverage.percent(f"{lv}.tscn") if f"{lv}.tscn" in coverage.levels else 0.0
    with GolfEnv(godot=godot, render=True, bugs=list(bugs), monitor=monitor,
                 observers=[coverage] + ([walls] if walls is not None else [])) as env:
        sched = run_levels(total_shots, lambda lv, b, label, after: play_level(env, lv, b, label, after),
                           cell_cov, log, visit_shots=visit_shots)

    elapsed = time.perf_counter() - t_start
    near = sum(s["miss_px"] <= NEAR_PX for s in shots_log)
    result = {"agent": "explorer", "backend": shooter.backend, "model": shooter.model,
              "server_version": shooter.server_version, "coordinate_frame": frame.name,
              "aiming": "pick a candidate; code computes angle and power", "seed": seed, "bugs": list(bugs),
              "shots": len(shots_log), "planned_shots": total_shots, "stopped_early": sched["stopped"],
              "levels_reached": list(dict.fromkeys(v["level"] for v in sched["visits"])), "visits": sched["visits"],
              "seconds": round(elapsed, 1), "api_calls": len(shooter.call_seconds),
              "api_seconds": [round(s, 2) for s in shooter.call_seconds], "retry_waits": shooter.retry_waits,
              **shooter.sampling(),
              "stopped_within_60px": near,
              "coverage": {n: round(coverage.percent(n), 1) for n in coverage.levels}, "shot_log": shots_log}
    result["log_path"] = save_run_log(result, "explorer", log)
    return result


def _run_random(total_shots: int, seed: int, monitor, coverage: Coverage, bugs, godot, log, walls,
                visit_shots: int | None = None) -> dict:
    """run_explorer with picker="random": the same loop without the model (see the module docstring)."""
    rng = random.Random(f"explorer_random/{seed}")
    shots_log: list[dict] = []
    failed: dict[str, list] = {}
    visit_no = [0]
    t_start = time.perf_counter()
    log(f"Explorer (random picker): {total_shots} shots, seed {seed}, bugs {list(bugs) or 'none'}")

    def play_level(env, level: str, budget: int, label: str, levels_after: int) -> dict:
        visit_no[0] += 1
        obs = env.reset(seed=seed, level=level, trace_path=OUT / "env_traces" / f"explorer_random_{level}_{visit_no[0]}.json")
        name = env.level_info["level"]
        visit = {"ended": "budget used", "exhausted": False, "stop": None}
        used = 0
        while used < budget:
            ball = tuple(obs["ball_position"])
            cands = shot_planner.candidates(env, coverage, ball, failed=failed.get(level, []))
            if not cands:
                visit.update(exhausted=True, ended="no candidate left")
                break
            cov_before = coverage.percent(name)
            finishing = cov_before > FINISH_COVERAGE or budget - used <= FINISH_SHOTS_LEFT
            pick = random_pick(cands, finishing, rng)
            c = cands[pick["choice"] - 1]
            env.step({"type": "shoot", "angle": c["angle"], "power": c["power"],
                      "meta": {"backend": "none", "picker": "random", "chosen_point": c["point"]}})
            fired = env.last_info["fired"]
            obs, _ = env.wait_until_rest()
            used += 1
            end = obs["ball_position"]
            miss = math.dist(end, c["point"])
            if miss > NEAR_PX and not obs["in_hole"]:
                failed.setdefault(level, []).append(tuple(c["point"]))
            cov_after = coverage.percent(name)
            shots_log.append({"level": level, "visit": visit_no[0], "shot": used, "budget": budget, "backend": "none",
                              "ball_before": [round(v, 1) for v in ball], "candidates": cands, "choice": pick["choice"],
                              "chosen": c, "angle_degrees": round(c["angle"], 2), "power": round(c["power"], 4),
                              "reasoning": pick["reasoning"], "fired": fired, "api_seconds": 0.0,
                              "ball_after": [round(v, 1) for v in end], "miss_px": round(miss, 1),
                              "coverage_before": round(cov_before, 1), "coverage_after": round(cov_after, 1),
                              "coverage_gain": round(cov_after - cov_before, 1), "in_hole": obs["in_hole"]})
            log(f"[{level} ({label}) shot {used}/{budget}] picked {pick['choice']}/{len(cands)}: {c['kind']} {c['region']} | "
                f"angle {c['angle']:.1f}, power {c['power']:.3f} | stopped {miss:.0f} px from it | coverage "
                f"{cov_before:.0f}% -> {cov_after:.0f}%{' | HOLED' if obs['in_hole'] else ''}")
            if obs["in_hole"]:
                visit["ended"] = "holed"
                break
        visit["used"] = used
        return visit

    cell_cov = lambda lv: coverage.percent(f"{lv}.tscn") if f"{lv}.tscn" in coverage.levels else 0.0
    with GolfEnv(godot=godot, render=False, bugs=list(bugs), monitor=monitor,
                 observers=[coverage] + ([walls] if walls is not None else [])) as env:
        sched = run_levels(total_shots, lambda lv, b, label, after: play_level(env, lv, b, label, after), cell_cov, log,
                           visit_shots=visit_shots)
    result = {"agent": "explorer", "picker": "random", "backend": "none", "model": None, "server_version": None,
              "aiming": "random candidate (finish rule as code); code computes angle and power", "seed": seed,
              "bugs": list(bugs), "shots": len(shots_log), "planned_shots": total_shots,
              "stopped_early": sched["stopped"],
              "levels_reached": list(dict.fromkeys(v["level"] for v in sched["visits"])), "visits": sched["visits"],
              "seconds": round(time.perf_counter() - t_start, 1), "api_calls": 0, "api_seconds": [], "retry_waits": [],
              "temperature": None, "model_seed": None, "model_seed_key": None, "questions": 0, "invalid_replies": 0,
              "invalid_reply_log": [], "failed_questions": 0,
              "stopped_within_60px": sum(s["miss_px"] <= NEAR_PX for s in shots_log),
              "coverage": {n: round(coverage.percent(n), 1) for n in coverage.levels}, "shot_log": shots_log}
    result["log_path"] = save_run_log(result, "explorer_random", log)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--llm", choices=LLM_CHOICES, default=DEFAULT_LLM)
    ap.add_argument("--picker", choices=("vlm", "random"), default="vlm")
    ap.add_argument("--shots", type=int, default=50)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--bug", action="append", default=[])
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    monitor, coverage = InvariantMonitor(), Coverage()
    try:
        r = run_explorer(args.shots, args.seed, monitor, coverage, args.bug, args.godot, llm=args.llm,
                         picker=args.picker)
    except ShotError as e:
        sys.exit(f"FAILED: {e}")
    print(f"\nshots {r['shots']}, levels reached {len(r['levels_reached'])}, run time {r['seconds']:.0f} s, "
          f"{r['server_version']}")
    for name in coverage.levels:
        print(f"  {name}: coverage {coverage.percent(name):.1f}%")
    print(f"  overall (levels played): {coverage.overall():.1f}%")
    print(f"stopped within {NEAR_PX:.0f} px of the chosen spot: {r['stopped_within_60px']}/{r['shots']}")
    s = monitor.summary()
    print(f"violations: {s['violations']} {s['by_rule'] or ''}")


if __name__ == "__main__":
    main()
