"""Evaluate the Explorer on planted bugs, next to the random agent's baseline.

    python harness/explorer_bug_eval.py [--bugs wall_gap,fast_wall_shot,hole_offset] [--runs 3]
                                        [--shots 50] [--llm local] [--report]

For each bug (alone) and run i = 1..runs, plays the Explorer with game seed 12345+i
(the seeds of the random baseline's runs; the Explorer is deterministic at
temperature 0, so the random agent's agent seed has no counterpart) under the
Invariant Monitor, with coverage tracked over all four levels. A run catches the bug
when its expected rule (bugs.json) fires; shots-to-first-catch counts shots from the
start of the run.

Results are saved after every run to harness/out/explorer_bug_eval.json, crash-safely
(safe_io.save_json: a power cut never leaves a half-written file, and the previous
version is kept as .bak), and runs already there are skipped, so the evaluation can be
stopped and resumed. Each run's
full console log goes to harness/out/explorer_bug_eval_<bug>_<run>.log. --report only
prints the table, next to the random agent's numbers for the same seeds from
harness/out/bug_baseline.json.
"""

import argparse
import json
import time
from statistics import mean

from agents.explorer import run_explorer
from bug_baseline import matches
from compare_agents import level_infos
from coverage import Coverage
from golf_env import HARNESS, OUT
from invariant_monitor import InvariantMonitor
from llm import DEFAULT_LLM, LLM_CHOICES, ShotError
from safe_io import load_json, save_json

RESULTS = OUT / "explorer_bug_eval.json"


def load() -> list[dict]:
    return load_json(RESULTS, [])


def one_run(bug: str, i: int, shots: int, llm: str, expected: str, anomalies: list, infos: list, godot) -> dict:
    monitor, coverage = InvariantMonitor(), Coverage()
    for info in infos:
        coverage.add_level(info)
    log_path = OUT / f"explorer_bug_eval_{bug}_{i}.log"
    with open(log_path, "w", encoding="utf-8") as logf:
        def log(msg):
            logf.write(msg + "\n")
            logf.flush()
        t0 = time.perf_counter()
        try:
            r = run_explorer(shots, 12345 + i, monitor, coverage, [bug], godot, log=log, llm=llm)
            error = r.get("stopped_early")
        except ShotError as e:  # e.g. Ollama unreachable at start
            r, error = {"shots_log": [], "server_version": None, "api_seconds": [], "stopped_within_60px": 0,
                        "visits": [], "log_path": None, "shots": 0}, str(e)
        seconds = time.perf_counter() - t0
    viol = []
    for v in monitor.violations:
        kind = ("caught" if v["rule"] == expected
                else next((f"anomaly:{a['id']}" for a in anomalies if matches(v, a)), "unexplained"))
        viol.append({"class": kind, "rule": v["rule"], "level": v["level"], "tick": v["tick"],
                     "shots_into_run": v["shots_total"], "position": v["snapshot"]["ball_position"],
                     "explanation": v["explanation"]})
    first = next((v for v in viol if v["class"] == "caught"), None)
    api = r.get("api_seconds", [])
    return {"bug": bug, "run": i, "seed": 12345 + i, "shots": monitor.total_shots, "seconds": round(seconds, 1),
            "server_version": r.get("server_version"), "error": error, "caught": first is not None,
            "first_caught": first, "violations": viol,
            "coverage": {n: round(coverage.percent(n), 1) for n in coverage.levels},
            "coverage_overall": round(coverage.overall(), 1),
            "visits": r.get("visits", []), "stopped_within_60px": r.get("stopped_within_60px"),
            "api_avg_seconds": round(mean(api), 2) if api else None,
            "explorer_log": r.get("log_path"), "console_log": str(log_path)}


def report(results: list[dict], bugs: list[str], runs: int) -> None:
    base_path = OUT / "bug_baseline.json"
    base = json.loads(base_path.read_text()) if base_path.exists() else []
    print(f"{'bug':16} {'Explorer caught':>15} {'avg shots to catch':>19}   {'random caught':>13} "
          f"{'avg shots to catch':>19}")
    for bug in bugs:
        ex = [r for r in results if r["bug"] == bug]
        rn = [r for r in base if r["bug"] == bug and r["run"] <= runs]
        ex_hits = [r["first_caught"]["shots_into_run"] for r in ex if r["caught"]]
        rn_hits = [r["first_caught"]["shots_into_run"] for r in rn if r.get("first_caught")]
        avg = lambda h: f"{mean(h):.1f}" if h else "-"
        print(f"{bug:16} {f'{len(ex_hits)}/{len(ex)}':>15} {avg(ex_hits):>19}   {f'{len(rn_hits)}/{len(rn)}':>13} "
              f"{avg(rn_hits):>19}")
    print()
    print(f"{'bug':16} {'run':>3} {'seed':>6} {'shots':>5} " + " ".join(f"{f'L{k}':>6}" for k in (1, 2, 3, 4))
          + f" {'overall':>8} {'caught at shot':>14} {'other violations':>17} {'near 60px':>9} {'time':>6}")
    for r in sorted(results, key=lambda r: (bugs.index(r["bug"]) if r["bug"] in bugs else 99, r["run"])):
        cov = [r["coverage"].get(f"level_0{k}.tscn", 0.0) for k in (1, 2, 3, 4)]
        other = [v["rule"] + ("*" if v["class"].startswith("anomaly") else "") for v in r["violations"]
                 if v["class"] != "caught"]
        print(f"{r['bug']:16} {r['run']:>3} {r['seed']:>6} {r['shots']:>5} " + " ".join(f"{c:>5.1f}%" for c in cov)
              + f" {r['coverage_overall']:>7.1f}% {str(r['first_caught']['shots_into_run']) if r['caught'] else '-':>14}"
              f" {', '.join(sorted(set(other))) or 'none':>17} {r['stopped_within_60px']}/{r['shots']:<5}"
              f" {r['seconds'] / 60:>5.0f}m" + (f"  ERROR: {r['error']}" if r.get("error") else ""))
    print("(* = matches a known pre-existing anomaly)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bugs", default="wall_gap,fast_wall_shot,hole_offset")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--shots", type=int, default=50)
    ap.add_argument("--llm", choices=LLM_CHOICES, default=DEFAULT_LLM)
    ap.add_argument("--report", action="store_true", help="only print the table from saved results")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    bugs = args.bugs.split(",")

    if not args.report:
        key = json.loads((HARNESS / "bugs.json").read_text())
        expected = {b["flag"]: b["expected_rule"] for b in key["bugs"]}
        anomalies = key.get("known_anomalies", [])
        infos = level_infos(args.godot)
        for bug in bugs:
            for i in range(1, args.runs + 1):
                results = load()
                if any(r["bug"] == bug and r["run"] == i and not r.get("error") for r in results):
                    print(f"{bug} run {i}: already done, skipping", flush=True)
                    continue
                print(f"{time.strftime('%H:%M:%S')} {bug} run {i} (seed {12345 + i}) ...", flush=True)
                r = one_run(bug, i, args.shots, args.llm, expected[bug], anomalies, infos, args.godot)
                results = [x for x in load() if not (x["bug"] == bug and x["run"] == i)] + [r]
                save_json(RESULTS, results)  # crash-safe: temp file + fsync + rename, previous kept as .bak
                print(f"{time.strftime('%H:%M:%S')} {bug} run {i}: {'CAUGHT at shot ' + str(r['first_caught']['shots_into_run']) if r['caught'] else 'not caught'}, "
                      f"{r['shots']} shots, coverage {r['coverage_overall']}%, {r['seconds'] / 60:.0f} min"
                      + (f", ERROR: {r['error']}" if r.get("error") else ""), flush=True)
    report(load(), bugs, args.runs)


if __name__ == "__main__":
    main()
