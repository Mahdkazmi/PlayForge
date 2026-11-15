"""Independent multi-agent baseline (no Coordinator).

    python harness/independent_baseline.py [--config harness/configs/independent_baseline.json]
                                           [--conditions clean,wall_gap] [--seeds 12346]
                                           [--shots-per-agent N] [--out PATH] [--resume] [--report]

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

Crash safety: each finished run is written to its own file in <out stem>_runs/
(e.g. results/independent_baseline_runs/wall_gap_12346.json), in full to a temp file
that is then renamed, so a power cut never leaves a partial result. After every run the
combined --out file is rebuilt from those files the same way. --resume skips runs whose
file is complete and valid (all fields, no error, same agents and shots as the config);
without it the runner refuses to start when results exist. On start, leftovers of an
interrupted run (temp files, invalid result files, console logs of runs without a
result) are moved to harness/out/interrupted/<time>/. If an agent uses the VLM, Ollama
must be running and its version must match the one recorded in the completed runs.
--report prints the table, next to the random agent (50 random shots, same game seed)
from the config's random_baseline file.
"""

import argparse
import json
import os
import time
import urllib.request
from pathlib import Path
from statistics import mean

from agents.boundary_breaker import run_boundary_breaker
from agents.common import LEVELS
from agents.explorer import run_explorer
from bug_baseline import matches
from coverage import Coverage
from golf_env import HARNESS, OUT, GolfEnv, GolfEnvError, godot_version
from invariant_monitor import InvariantMonitor
from llm import DEFAULT_OLLAMA_URL, ShotError, model_settings
from safe_io import save_json
from wall_coverage import WallCoverage

ROOT = HARNESS.parent
DEFAULT_CONFIG = HARNESS / "configs" / "independent_baseline.json"

def default_out(temperature: float) -> Path:
    """Results file for this model temperature. The temperature-0 runs (commit b499af3) are in
    results/independent_baseline.json and are never touched by runs at another temperature."""
    return HARNESS / "results" / f"independent_baseline_temp{temperature:g}.json"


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
            r = run_explorer(agent["shots"], seed, monitor, cells, bugs, godot, log=log, llm=agent.get("llm", "local"),
                             walls=walls, picker=agent.get("picker", "vlm"))
        elif agent["name"] == "boundary_breaker":
            r = run_boundary_breaker(agent["shots"], seed, agent["picker"], monitor, cells, walls, bugs, godot, log=log,
                                     **({"llm": agent["llm"]} if "llm" in agent else {}))
        else:
            raise ValueError(f"unknown agent {agent['name']}")
        error = r.get("stopped_early")
    except ShotError as e:  # e.g. Ollama unreachable
        r, error = {}, str(e)
    except (GolfEnvError, OSError) as e:  # the game crashed or hung: record it, keep the batch going
        r, error = {}, f"game process failed: {e}"
    viol = classify(monitor.violations, expected, anomalies)
    first = next((v for v in viol if v["class"] == "caught"), None)
    api = r.get("api_seconds") or []
    return {"agent": agent["name"], "picker": agent.get("picker"), "planned_shots": agent["shots"],
            "shots": monitor.total_shots, "seconds": round(time.perf_counter() - t0, 1), "error": error,
            "model": r.get("model"), "server_version": r.get("server_version"),
            "api_calls": len(api), "api_avg_seconds": round(mean(api), 2) if api else None,
            "temperature": r.get("temperature"), "model_seed": r.get("model_seed"),
            "model_seed_key": r.get("model_seed_key"), "model_questions": r.get("questions", 0),
            "invalid_replies": r.get("invalid_replies", 0), "failed_questions": r.get("failed_questions", 0),
            "invalid_reply_log": r.get("invalid_reply_log", []),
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
    return {"condition": condition, "seed": seed, "expected_rule": expected, "godot_version": godot_version(godot),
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


REQUIRED = ("condition", "seed", "expected_rule", "shots", "seconds", "error", "caught", "caught_by",
            "first_catch_shot", "known_anomalies", "unexplained", "combined_cell_coverage_overall",
            "combined_wall_coverage_overall", "agents", "console_log")
AGENT_REQUIRED = ("agent", "planned_shots", "shots", "error", "caught", "violations", "cell_coverage_overall",
                  "wall_coverage_overall")


def run_file(runs_dir: Path, condition: str, seed: int) -> Path:
    return runs_dir / f"{condition}_{seed}.json"


def valid_run(path: Path, cfg: dict, condition: str, seed: int) -> dict | None:
    """The run's result if the file is complete and valid for this config, else None."""
    try:
        r = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(r, dict) or any(k not in r for k in REQUIRED) or r["error"]:
        return None
    if r["condition"] != condition or r["seed"] != seed or len(r["agents"]) != len(cfg["agents"]):
        return None
    for a, want in zip(r["agents"], cfg["agents"]):
        if any(k not in a for k in AGENT_REQUIRED) or a["agent"] != want["name"] or a["planned_shots"] != want["shots"]:
            return None
        if want.get("picker") == "vlm" and a.get("temperature") != cfg["model_temperature"]:
            return None  # another temperature: not a result of this evaluation
    return r


def foreign_result(path: Path) -> bool:
    """A complete result file that does not belong to this config (e.g. another temperature)."""
    try:
        r = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(r, dict) and all(k in r for k in REQUIRED) and not r["error"]


def ollama_version() -> str | None:
    url = os.environ.get("OLLAMA_URL", DEFAULT_OLLAMA_URL).rstrip("/") + "/api/version"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return json.loads(resp.read())["version"]
    except (OSError, ValueError, KeyError):
        return None


def set_aside(paths: list[Path], log=print) -> None:
    """Move leftovers of an interrupted run (temp files, logs of runs without a result) out of the way."""
    if not paths:
        return
    dest = OUT / "interrupted" / time.strftime("%Y%m%d_%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    for p in paths:
        os.replace(p, dest / p.name)
        log(f"moved aside (interrupted run): {p.name} -> {dest}")


def write_combined(out: Path, runs_dir: Path, cfg: dict) -> dict:
    """Rebuild the combined results file from the per-run files (temp file + fsync + rename)."""
    runs = [r for c in cfg["conditions"] for s in cfg["seeds"]
            if (r := valid_run(run_file(runs_dir, c, s), cfg, c, s))]
    versions = sorted({a["server_version"] for r in runs for a in r["agents"] if a.get("server_version")})
    models = sorted({a["model"] for r in runs for a in r["agents"] if a.get("model")})
    data = {"config": cfg, "model": ", ".join(models) or None, "server_version": ", ".join(versions) or None,
            "model_temperature": cfg["model_temperature"],
            "complete_runs": len(runs), "planned_runs": len(cfg["conditions"]) * len(cfg["seeds"]), "runs": runs}
    save_json(out, data)
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--conditions", default=None, help="comma-separated; default: all in the config")
    ap.add_argument("--seeds", default=None, help="comma-separated; default: all in the config")
    ap.add_argument("--shots-per-agent", type=int, default=None, help="override every agent's shots (dry runs)")
    ap.add_argument("--out", type=Path, default=None,
                    help="default: results/independent_baseline_temp<temperature>.json")
    ap.add_argument("--resume", action="store_true",
                    help="skip runs that already have a complete, valid result (required once any exist)")
    ap.add_argument("--report", action="store_true", help="only print the table from saved results")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    cfg = json.loads(args.config.read_text())
    cfg["model_temperature"] = float(model_settings()["temperature"])  # configs/model.json, shared by all agents
    args.out = args.out or default_out(cfg["model_temperature"])
    if args.shots_per_agent:
        for a in cfg["agents"]:
            a["shots"] = args.shots_per_agent
    conditions = args.conditions.split(",") if args.conditions else cfg["conditions"]
    seeds = [int(s) for s in args.seeds.split(",")] if args.seeds else cfg["seeds"]
    runs_dir = args.out.with_name(args.out.stem + "_runs")  # one file per finished run
    if not args.report:
        runs_dir.mkdir(parents=True, exist_ok=True)
    plan = [(c, s) for c in cfg["conditions"] for s in cfg["seeds"]]

    if not args.report:
        done = {(c, s) for c, s in plan if valid_run(run_file(runs_dir, c, s), cfg, c, s)}
        if done and not args.resume:
            raise SystemExit(f"{len(done)} complete run(s) already in {runs_dir}; pass --resume to run only the "
                             f"rest, or move that folder away to start over")
        # Leftovers of an interrupted run: temp files, invalid result files, console logs without a result.
        keep = {run_file(runs_dir, c, s) for c, s in done}
        foreign = [p.name for p in runs_dir.glob("*.json") if p not in keep and foreign_result(p)]
        if foreign:
            raise SystemExit(f"{runs_dir} holds complete results made with other settings ({', '.join(foreign[:4])}"
                             f"{', ...' if len(foreign) > 4 else ''}); use another --out")
        leftovers = list(runs_dir.glob("*.tmp")) + [p for p in runs_dir.glob("*.json") if p not in keep]
        leftovers += [OUT / f"independent_baseline_{c}_{s}.log" for c, s in plan
                      if (c, s) not in done and (OUT / f"independent_baseline_{c}_{s}.log").exists()]
        set_aside(leftovers)
        # One model server version for the whole evaluation: mixed versions would make results inconsistent.
        if any(a.get("picker") == "vlm" for a in cfg["agents"]):
            now = ollama_version()
            if now is None:
                raise SystemExit("Ollama is not reachable; start it (ollama serve) before running")
            recorded = {a["server_version"] for c, s in done
                        for a in valid_run(run_file(runs_dir, c, s), cfg, c, s)["agents"] if a.get("server_version")}
            if recorded and now not in recorded:
                raise SystemExit(f"Ollama is now {now}, but the completed runs used {', '.join(sorted(recorded))}; "
                                 f"not resuming, since mixed versions would make the results inconsistent")

        key = json.loads((HARNESS / "bugs.json").read_text())
        expected = {b["flag"]: b["expected_rule"] for b in key["bugs"]}
        anomalies = key.get("known_anomalies", [])
        for c in conditions:
            for s in seeds:
                if (c, s) in done:
                    print(f"{c} seed {s}: complete result found, skipping", flush=True)
                    continue
                print(f"{time.strftime('%H:%M:%S')} {c} seed {s} ...", flush=True)
                r = one_run(cfg, c, s, expected.get(c), anomalies, args.godot)
                save_json(run_file(runs_dir, c, s), r)  # written in full to a temp file, then renamed
                write_combined(args.out, runs_dir, cfg)
                print(f"{time.strftime('%H:%M:%S')} {c} seed {s}: "
                      + ("clean" if c == "clean" else ("CAUGHT by " + ", ".join(f"{a} at shot {n}" for a, n in r["first_catch_shot"].items())
                                                         if r["caught"] else "not caught"))
                      + f", {len(r['unexplained'])} unexplained / {len(r['known_anomalies'])} anomaly violations, "
                        f"cells {r['combined_cell_coverage_overall']}%, walls {r['combined_wall_coverage_overall']}%, "
                        f"{r['seconds'] / 60:.1f} min" + (f", ERROR: {r['error']}" if r["error"] else ""), flush=True)
    # --report only reads: it never rewrites a results file (it may hold runs made with other settings).
    data = json.loads(args.out.read_text(encoding="utf-8")) if args.report else write_combined(args.out, runs_dir, cfg)
    data.setdefault("complete_runs", len(data["runs"]))
    data.setdefault("planned_runs", len(cfg["conditions"]) * len(cfg["seeds"]))
    print(f"{data['complete_runs']}/{data['planned_runs']} runs complete"
          + (f"; model {data['model']}, Ollama {data['server_version']}" if data.get("model") else "") + "\n")
    report(data["runs"], cfg, conditions, seeds)


if __name__ == "__main__":
    main()
