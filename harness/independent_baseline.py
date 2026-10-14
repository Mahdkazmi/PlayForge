"""Independent multi-agent baseline (no Coordinator).

    python harness/independent_baseline.py [--config harness/configs/independent_baseline.json]
                                           [--conditions clean,wall_gap] [--seeds 12346]
                                           [--shots-per-agent N] [--out PATH] [--report]

Settings come from the config file (shared with the later Coordinator run). For each
condition (clean = no bug, or one planted bug alone) and seed, the agents in the
config play one after the other with their fixed share of the shots: each on its own
fresh game processes (GolfEnv restarts Godot per episode), with its own Invariant
Monitor, cell Coverage and WallCoverage, and nothing passed between them. Each agent
spreads its own shots over the levels with its usual schedule (agents.common.run_levels).

Per run:
- caught: the bug's expected rule (bugs.json) fired for any agent; which agent(s) caught
  it, and shots to first catch counted within that agent's own shots;
- every violation, classed as caught / anomaly:<id> (matches a known pre-existing
  anomaly in bugs.json) / unexplained. In a clean run, every violation that is not a
  known anomaly is a false alarm;
- cell and wall coverage per agent and combined (union of what either agent covered).

Results are saved after every run (safe_io.save_json) to --out; runs already there
without an error are skipped, so the evaluation can be stopped and resumed. --report
prints the table, next to the random agent (50 random shots, same game seed) from the
config's random_baseline file.
"""

import argparse
import json
import time
from pathlib import Path
from statistics import mean

from agents.boundary_breaker import run_boundary_breaker
from agents.common import LEVELS
from agents.explorer import run_explorer
from bug_baseline import matches
from coverage import Coverage
from golf_env import HARNESS, OUT, GolfEnv
from invariant_monitor import InvariantMonitor
from llm import ShotError
from safe_io import load_json, save_json
from wall_coverage import WallCoverage

ROOT = HARNESS.parent
DEFAULT_CONFIG = HARNESS / "configs" / "independent_baseline.json"
DEFAULT_OUT = HARNESS / "results" / "independent_baseline.json"


def level_infos(bugs: list[str], godot) -> list[dict]:
    """level_info of every level with these bugs on (wall_gap changes the walls)."""
    with GolfEnv(godot=godot, bugs=bugs) as env:
        out = []
        for lv in LEVELS:
            env.reset(level=lv, trace_path=OUT / "env_traces" / "grid_probe.json")
            out.append(env.level_info)
        return out


def classify(violations: list[dict], expected: str | None, anomalies: list) -> list[dict]:
    out = []
    for v in violations:
        kind = ("caught" if expected and v["rule"] == expected
                else next((f"anomaly:{a['id']}" for a in anomalies if matches(v, a)), "unexplained"))
        out.append({"class": kind, "rule": v["rule"], "level": v["level"], "tick": v["tick"],
                    "shots_into_agent": v["shots_total"], "position": v["snapshot"]["ball_position"],
                    "explanation": v["explanation"]})
    return out


def play_agent(agent: dict, condition: str, seed: int, expected, anomalies, infos, godot, log) -> dict:
    bugs = [] if condition == "clean" else [condition]
    monitor, cells, walls = InvariantMonitor(), Coverage(), WallCoverage()
    for info in infos:
        cells.add_level(info)
        walls.add_level(info)
    t0 = time.perf_counter()
    error = None
    try:
        if agent["name"] == "explorer":
            r = run_explorer(agent["shots"], seed, monitor, cells, bugs, godot, log=log, llm=agent["llm"], walls=walls)
        elif agent["name"] == "boundary_breaker":
            r = run_boundary_breaker(agent["shots"], seed, agent["picker"], monitor, cells, walls, bugs, godot, log=log,
                                     **({"llm": agent["llm"]} if "llm" in agent else {}))
        else:
            raise ValueError(f"unknown agent {agent['name']}")
        error = r.get("stopped_early")
    except ShotError as e:  # e.g. Ollama unreachable
        r, error = {}, str(e)
    viol = classify(monitor.violations, expected, anomalies)
    first = next((v for v in viol if v["class"] == "caught"), None)
    api = r.get("api_seconds") or []
    return {"agent": agent["name"], "picker": agent.get("picker"), "planned_shots": agent["shots"],
            "shots": monitor.total_shots, "seconds": round(time.perf_counter() - t0, 1), "error": error,
            "model": r.get("model"), "server_version": r.get("server_version"),
            "api_calls": len(api), "api_avg_seconds": round(mean(api), 2) if api else None,
            "caught": first is not None, "first_catch_shot": first["shots_into_agent"] if first else None,
            "violations": viol,
            "cell_coverage": {n: round(cells.percent(n), 1) for n in cells.levels},
            "cell_coverage_overall": round(cells.overall(), 1),
            "wall_coverage": {n: round(walls.percent(n), 1) for n in walls.levels},
            "wall_coverage_overall": round(walls.overall(), 1),
            "follow_ups_fired": r.get("follow_ups_fired"), "visits": r.get("visits", []),
            "agent_log": r.get("log_path"),
            "_cells": cells, "_walls": walls}


def combined(parts: list[dict]) -> dict:
    """Union of the cells / wall segments any agent covered."""
    cells = {}
    walls = {}
    for name in parts[0]["_cells"].levels:
        reach = parts[0]["_cells"].levels[name]["reachable"]
        visited = set().union(*(p["_cells"].levels[name]["visited"] for p in parts))
        cells[name] = (len(visited), len(reach))
    for name in parts[0]["_walls"].levels:
        segs = len(parts[0]["_walls"].levels[name]["segments"])
        hit = set().union(*(p["_walls"].levels[name]["fast_hits"].keys() for p in parts))
        walls[name] = (len(hit), segs)
    pct = lambda a, b: round(100.0 * a / max(1, b), 1)
    return {"cell_coverage": {n: pct(*v) for n, v in cells.items()},
            "cell_coverage_overall": pct(sum(v[0] for v in cells.values()), sum(v[1] for v in cells.values())),
            "wall_coverage": {n: pct(*v) for n, v in walls.items()},
            "wall_coverage_overall": pct(sum(v[0] for v in walls.values()), sum(v[1] for v in walls.values()))}


def one_run(cfg: dict, condition: str, seed: int, expected, anomalies, godot) -> dict:
    tag = f"{condition}_{seed}"
    log_path = OUT / f"independent_baseline_{tag}.log"
    infos = level_infos([] if condition == "clean" else [condition], godot)
    with open(log_path, "w", encoding="utf-8") as logf:
        def log(msg):
            logf.write(msg + "\n")
            logf.flush()
        parts = []
        for agent in cfg["agents"]:
            log(f"===== {agent['name']} ({agent['shots']} shots)")
            parts.append(play_agent(agent, condition, seed, expected, anomalies, infos, godot, log))
    comb = combined(parts)
    for p in parts:
        del p["_cells"], p["_walls"]
    catchers = [p["agent"] for p in parts if p["caught"]]
    all_viol = [{**v, "agent": p["agent"]} for p in parts for v in p["violations"]]
    errors = [f"{p['agent']}: {p['error']}" for p in parts if p["error"]]
    return {"condition": condition, "seed": seed, "expected_rule": expected,
            "shots": sum(p["shots"] for p in parts), "seconds": round(sum(p["seconds"] for p in parts), 1),
            "error": "; ".join(errors) or None,
            "caught": bool(catchers), "caught_by": catchers,
            "first_catch_shot": {p["agent"]: p["first_catch_shot"] for p in parts if p["caught"]},
            "known_anomalies": [v for v in all_viol if v["class"].startswith("anomaly")],
            "unexplained": [v for v in all_viol if v["class"] == "unexplained"],
            "false_alarms": [v for v in all_viol if v["class"] == "unexplained"] if condition == "clean" else None,
            **{f"combined_{k}": v for k, v in comb.items()},
            "agents": parts, "console_log": str(log_path.relative_to(ROOT))}


def random_runs(cfg: dict) -> list[dict]:
    p = ROOT / cfg["random_baseline"]
    return json.loads(p.read_text()) if p.exists() else []


def report(results: list[dict], cfg: dict, conditions: list[str], seeds: list[int]) -> None:
    rnd = random_runs(cfg)
    print(f"{'condition':15} {'seed':>6} {'caught':>6} {'by (shot of first catch)':32} {'cells':>6} {'walls':>6} "
          f"{'E cells/walls':>13} {'BB cells/walls':>14} {'other violations':24} | {'random (50 shots)':18}")
    for c in conditions:
        for s in seeds:
            r = next((x for x in results if x["condition"] == c and x["seed"] == s), None)
            rr = next((x for x in rnd if x["bug"] == c and x["seed"] == s), None)
            if rr is None:
                rtxt = "no random run"
            elif c == "clean":
                fa = [v["rule"] for v in rr["violations"] if v["class"] == "unexplained"]
                rtxt = f"false alarms: {len(fa)}"
            else:
                rtxt = f"caught at {rr['first_caught']['shots_into_run']}" if rr.get("first_caught") else "not caught"
            if r is None:
                print(f"{c:15} {s:>6} {'(not run yet)':>6}{'':>100} | {rtxt}")
                continue
            by = ", ".join(f"{a} {n}" for a, n in r["first_catch_shot"].items()) or "-"
            a = {p["agent"]: p for p in r["agents"]}
            ex, bb = a.get("explorer", {}), a.get("boundary_breaker", {})
            other = [v["rule"] + ("*" if v["class"].startswith("anomaly") else "") + f"({v['agent'][0].upper()})"
                     for v in r["known_anomalies"] + r["unexplained"]]
            caught = "-" if c == "clean" else ("yes" if r["caught"] else "no")
            print(f"{c:15} {s:>6} {caught:>6} {by:32} {r['combined_cell_coverage_overall']:>5.1f}% "
                  f"{r['combined_wall_coverage_overall']:>5.1f}% "
                  f"{ex.get('cell_coverage_overall', 0):>5.1f}/{ex.get('wall_coverage_overall', 0):<5.1f}  "
                  f"{bb.get('cell_coverage_overall', 0):>6.1f}/{bb.get('wall_coverage_overall', 0):<5.1f}  "
                  f"{', '.join(other) or 'none':24} | {rtxt}" + (f"  ERROR: {r['error']}" if r.get("error") else ""))
    print("(* = known pre-existing anomaly; (E)/(B) = agent; in clean runs every non-anomaly violation is a false alarm)")
    print()
    print(f"{'condition':15} {'system caught':>13} {'avg shot (own 25)':>18}   {'random caught':>13} {'avg shot (of 50)':>16}")
    for c in conditions:
        if c == "clean":
            continue
        rs = [x for x in results if x["condition"] == c and x["seed"] in seeds]
        rr = [x for x in rnd if x["bug"] == c and x["seed"] in seeds]
        hits = [min(x["first_catch_shot"].values()) for x in rs if x["caught"]]
        rh = [x["first_caught"]["shots_into_run"] for x in rr if x.get("first_caught")]
        avg = lambda h: f"{mean(h):.1f}" if h else "-"
        print(f"{c:15} {f'{len(hits)}/{len(rs)}':>13} {avg(hits):>18}   "
              f"{(f'{len(rh)}/{len(rr)}' if rr else 'no random run'):>13} {avg(rh):>16}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--conditions", default=None, help="comma-separated; default: all in the config")
    ap.add_argument("--seeds", default=None, help="comma-separated; default: all in the config")
    ap.add_argument("--shots-per-agent", type=int, default=None, help="override every agent's shots (dry runs)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--report", action="store_true", help="only print the table from saved results")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    cfg = json.loads(args.config.read_text())
    if args.shots_per_agent:
        for a in cfg["agents"]:
            a["shots"] = args.shots_per_agent
    conditions = args.conditions.split(",") if args.conditions else cfg["conditions"]
    seeds = [int(s) for s in args.seeds.split(",")] if args.seeds else cfg["seeds"]

    def load() -> dict:
        return load_json(args.out, {"config": cfg, "runs": []})

    if not args.report:
        key = json.loads((HARNESS / "bugs.json").read_text())
        expected = {b["flag"]: b["expected_rule"] for b in key["bugs"]}
        anomalies = key.get("known_anomalies", [])
        for c in conditions:
            for s in seeds:
                data = load()
                if any(r["condition"] == c and r["seed"] == s and not r.get("error") for r in data["runs"]):
                    print(f"{c} seed {s}: already done, skipping", flush=True)
                    continue
                print(f"{time.strftime('%H:%M:%S')} {c} seed {s} ...", flush=True)
                r = one_run(cfg, c, s, expected.get(c), anomalies, args.godot)
                data = load()
                data["config"] = cfg
                data["runs"] = [x for x in data["runs"] if not (x["condition"] == c and x["seed"] == s)] + [r]
                ex = next((p for p in r["agents"] if p.get("model")), {})
                data["model"], data["server_version"] = ex.get("model"), ex.get("server_version")
                save_json(args.out, data)
                print(f"{time.strftime('%H:%M:%S')} {c} seed {s}: "
                      + ("clean" if c == "clean" else ("CAUGHT by " + ", ".join(f"{a} at shot {n}" for a, n in r["first_catch_shot"].items())
                                                         if r["caught"] else "not caught"))
                      + f", {len(r['unexplained'])} unexplained / {len(r['known_anomalies'])} anomaly violations, "
                        f"cells {r['combined_cell_coverage_overall']}%, walls {r['combined_wall_coverage_overall']}%, "
                        f"{r['seconds'] / 60:.1f} min" + (f", ERROR: {r['error']}" if r["error"] else ""), flush=True)
    data = load()
    if data.get("model"):
        print(f"model {data['model']}, Ollama {data.get('server_version')}\n")
    report(data["runs"], cfg, conditions, seeds)


if __name__ == "__main__":
    main()
