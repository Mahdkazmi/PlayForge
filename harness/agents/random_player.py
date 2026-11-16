"""Random player for team runs: the random-agent baseline on the same footing as the other agents.

    from agents.random_player import run_random_player

Shots are drawn exactly like the random baseline (harness/monitored_agent.py): angle uniform in
-180..180 degrees, power uniform in 0.15..1.0, and after a shot, with probability 0.4, a short wait
of 30-180 ticks and another shot while the ball is still moving; otherwise wait for rest. What
differs from monitored_agent.py is only the level schedule (agents.common.run_levels, so a team can
give it an open-ended budget) and that it runs inside harness/team.py, where the Coordinator's time
budget applies to it like to every other agent. All random choices come from
random.Random("random_player/<seed>").
"""

import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # harness/

from agents.common import run_levels, save_run_log  # noqa: E402
from coverage import Coverage  # noqa: E402
from golf_env import OUT, GolfEnv  # noqa: E402


def run_random_player(total_shots: int, seed: int, monitor=None, coverage: Coverage | None = None, bugs=(),
                      godot: str | None = None, log=print, walls=None, visit_shots: int | None = None) -> dict:
    coverage = coverage or Coverage()
    rng = random.Random(f"random_player/{seed}")
    visit_no = [0]
    shots: list[dict] = []
    t_start = time.perf_counter()
    log(f"Random player: {total_shots} shots, seed {seed}, bugs {list(bugs) or 'none'}")

    def play_level(env, level: str, budget: int, label: str, levels_after: int) -> dict:
        visit_no[0] += 1
        env.reset(seed=seed, level=level, trace_path=OUT / "env_traces" / f"random_player_{level}_{visit_no[0]}.json")
        visit = {"ended": "budget used", "exhausted": False, "stop": None}
        used = 0
        while used < budget:
            angle, power = rng.uniform(-180.0, 180.0), rng.uniform(0.15, 1.0)
            env.step({"type": "shoot", "angle": angle, "power": power})
            used += 1
            shots.append({"level": level, "visit": visit_no[0], "angle": round(angle, 2), "power": round(power, 4),
                          "fired": env.last_info["fired"]})
            if rng.random() < 0.4:
                obs, _ = env.step({"type": "wait", "ticks": rng.randint(30, 180)})
            else:
                obs, _ = env.wait_until_rest()
            if obs["in_hole"]:
                env.wait_until_rest()  # plays the scoring animation (1 s) if not already done
                visit["ended"] = "holed"
                break
        if used >= budget:
            env.wait_until_rest()
        visit["used"] = used
        return visit

    cell_cov = lambda lv: coverage.percent(f"{lv}.tscn") if f"{lv}.tscn" in coverage.levels else 0.0
    with GolfEnv(godot=godot, bugs=list(bugs), monitor=monitor,
                 observers=[coverage] + ([walls] if walls is not None else [])) as env:
        sched = run_levels(total_shots, lambda lv, b, label, after: play_level(env, lv, b, label, after), cell_cov, log,
                           visit_shots=visit_shots)
    result = {"agent": "random_player", "seed": seed, "bugs": list(bugs), "shots": len(shots), "planned_shots": total_shots,
              "visits": sched["visits"], "seconds": round(time.perf_counter() - t_start, 1), "shot_log": shots}
    result["log_path"] = save_run_log(result, "random_player", log)
    return result
