"""Coordinator headroom check: how much could a budget split gain over the fixed 25/25 split?

    python harness/coordinator_headroom.py [--out results/coordinator_headroom.json]

Reads stored results only (no game, no model):
- results/independent_baseline_temp0.7.json   Explorer 25 + Boundary-Breaker 25 (the fixed split)
- results/bb_only_followup_speed50.json       Boundary-Breaker alone, 25 shots (same agent code as today)
- results/bb_only_50shots.json                Boundary-Breaker alone with the whole 50-shot budget
- the agents' run logs (per-shot coverage gain), from harness/evidence or harness/out

For every condition and seed it compares, with a total budget of 50 shots:
- fixed split   both agents take turns shot for shot, so a catch on an agent's own shot k costs 2k shots
- all-BB        the whole budget goes to the Boundary-Breaker (measured, 50-shot runs)
- best single   the better of the two agents alone, known only up to 25 own shots for the Explorer
The gap between the fixed split and the best choice is the most a perfect Coordinator could gain
on these bugs (its "headroom"). It also prints each agent's coverage gain per shot, because a
Coordinator that rewards new coverage will move budget towards the agent that gains more.

Limits (stated, not hidden): three seeds; the Explorer was never run beyond 25 shots; an agent's
path depends on its total budget through the level schedule (agents.common.run_levels), so stored
runs cannot be replayed under other splits. The check gives bounds, not a simulation.
"""

import argparse
import json
import os
from pathlib import Path
from statistics import mean

HARNESS = Path(__file__).resolve().parent
RESULTS = HARNESS / "results"
BUDGET = 50


def load(name: str) -> dict:
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


def agent(run: dict, name: str) -> dict | None:
    return next((a for a in run["agents"] if a["agent"] == name), None)


def run_of(data: dict, condition: str, seed: int) -> dict:
    return next(r for r in data["runs"] if r["condition"] == condition and r["seed"] == seed)


def agent_log(a: dict) -> dict | None:
    """The agent's run log: the path stored in the result, or its copy in harness/evidence."""
    stored = Path(a["agent_log"].replace("\\", "/"))
    for p in (stored, HARNESS / "evidence" / stored.name):
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    return None


def gain_per_shot(a: dict) -> tuple[float, float] | None:
    """(cell coverage gain per shot, wall coverage gain per shot), in percentage points of a level."""
    log = agent_log(a)
    if log is None:
        return None
    if "shot_log" in log:  # Explorer: one entry per shot
        return mean(s["coverage_gain"] for s in log["shot_log"]), 0.0
    turns = log["turn_log"]  # Boundary-Breaker: one entry per turn (1 or 2 shots)
    shots = sum(t["shots_fired"] for t in turns)
    return sum(t["cell_gain"] for t in turns) / shots, sum(t["wall_gain"] for t in turns) / shots


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=RESULTS / "coordinator_headroom.json")
    args = ap.parse_args()
    base = load("independent_baseline_temp0.7.json")
    bb25 = load("bb_only_followup_speed50.json")
    bb50 = load("bb_only_50shots.json")
    conditions = [c for c in base["config"]["conditions"] if c != "clean"]
    seeds = base["config"]["seeds"]

    rows = []
    for c in conditions:
        for s in seeds:
            r = run_of(base, c, s)
            e_own = agent(r, "explorer")["first_catch_shot"]
            b_own = agent(run_of(bb25, c, s), "boundary_breaker")["first_catch_shot"]
            b_old = agent(r, "boundary_breaker")["first_catch_shot"]
            b_all = agent(run_of(bb50, c, s), "boundary_breaker")["first_catch_shot"]
            fixed = min((2 * k for k in (e_own, b_own) if k is not None), default=None)
            single = min((k for k in (e_own, b_all) if k is not None), default=None)
            rows.append({"condition": c, "seed": s, "explorer_own_25": e_own, "bb_own_25": b_own,
                         "bb_own_25_old_code": b_old, "bb_all_50": b_all, "fixed_split_total": fixed,
                         "best_single_total": single,
                         "best_single_agent": None if single is None else ("explorer" if single == e_own else "boundary_breaker")})

    print(f"{'condition':<15}{'seed':>6}  E own(25)  BB own(25)  BB all(50)  fixed split  best single")
    for x in rows:
        f = lambda v: "-" if v is None else str(v)
        print(f"{x['condition']:<15}{x['seed']:>6}  {f(x['explorer_own_25']):>9}  {f(x['bb_own_25']):>10}  "
              f"{f(x['bb_all_50']):>10}  {f(x['fixed_split_total']):>11}  {f(x['best_single_total']):>11}"
              + ("" if x["bb_own_25"] == x["bb_own_25_old_code"] else f"   (BB with the old code: {x['bb_own_25_old_code']})"))

    summary = {}
    print(f"\n{'condition':<15} caught: fixed / all-BB / best    mean shots to catch: fixed / all-BB / best")
    for c in conditions:
        xs = [x for x in rows if x["condition"] == c]
        col = lambda k: [x[k] for x in xs if x[k] is not None]
        fx, ab, bs = col("fixed_split_total"), col("bb_all_50"), col("best_single_total")
        m = lambda v: round(mean(v), 1) if v else None
        summary[c] = {"runs": len(xs), "caught_fixed": len(fx), "caught_all_bb": len(ab), "caught_best": len(bs),
                      "mean_shots_fixed": m(fx), "mean_shots_all_bb": m(ab), "mean_shots_best": m(bs)}
        print(f"{c:<15}        {len(fx)}/{len(xs)}  /  {len(ab)}/{len(xs)}  /  {len(bs)}/{len(xs)}"
              f"                     {m(fx)} / {m(ab)} / {m(bs)}")
    tot = lambda k: sum(v[k] for v in summary.values())
    n = sum(v["runs"] for v in summary.values())
    print(f"{'all bugs':<15}        {tot('caught_fixed')}/{n}  /  {tot('caught_all_bb')}/{n}  /  {tot('caught_best')}/{n}")

    gains = {"explorer": [], "boundary_breaker": []}
    for r in base["runs"]:
        for name in gains:
            g = gain_per_shot(agent(r, name))
            if g:
                gains[name].append(g)
    coverage = {name: {"runs_with_logs": len(v), "cell_gain_per_shot": round(mean(g[0] for g in v), 2) if v else None,
                       "wall_gain_per_shot": round(mean(g[1] for g in v), 2) if v else None,
                       "seconds_per_25_shots": round(mean(agent(r, name)["seconds"] for r in base["runs"]), 1)}
                for name, v in gains.items()}
    print("\ncoverage gain per shot (percentage points of the level being played) and time per 25 shots:")
    for name, v in coverage.items():
        print(f"  {name:<17} cells {v['cell_gain_per_shot']}  walls {v['wall_gain_per_shot']}  "
              f"{v['seconds_per_25_shots']} s   ({v['runs_with_logs']} runs with logs)")

    out = {"budget": BUDGET, "sources": ["independent_baseline_temp0.7.json", "bb_only_followup_speed50.json",
                                         "bb_only_50shots.json"],
           "limits": "3 seeds; Explorer never run beyond 25 shots; stored runs cannot be replayed under other "
                     "splits because the level schedule depends on the agent's total budget",
           "rows": rows, "summary": summary, "coverage": coverage}
    args.out.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\nsaved {os.path.relpath(args.out, HARNESS.parent)}")


if __name__ == "__main__":
    main()
