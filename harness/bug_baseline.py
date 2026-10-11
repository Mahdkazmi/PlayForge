"""Baseline: how well does a random agent + the Invariant Monitor find each planted bug?

    python harness/bug_baseline.py [--runs 5] [--shots 50] [--jobs 4]

For each planted bug in harness/bugs.json (plus a clean control with no bug), plays
--runs sessions of --shots random shots across all four levels with only that bug
on. Run i uses game seed 12345+i and agent seed i, the same for every bug.

Every violation is classified:
  caught      the bug's expected rule fired
  anomaly     it matches a known pre-existing anomaly in bugs.json (neither a
              catch nor a false positive)
  unexplained anything else: a false positive, or the bug showing up under
              another rule
Results are printed and saved to harness/out/bug_baseline.json.
"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from statistics import mean

from golf_env import HARNESS, OUT
from monitored_agent import play


def matches(v: dict, anomaly: dict) -> bool:
    m = anomaly["match"]
    x, y = v["snapshot"]["ball_position"]
    return (v["rule"] == m["rule"] and v["level"] == m["level"]
            and m["x"][0] <= x <= m["x"][1] and m["y"][0] <= y <= m["y"][1])


def one_run(bug: str | None, i: int, shots: int, expected: str | None, anomalies: list, godot) -> dict:
    m = play(shots, [bug] if bug else [], seed=12345 + i, agent_seed=i, godot=godot, tag=f"{bug or 'clean'}_{i}")
    out = {"bug": bug or "clean", "run": i, "seed": 12345 + i, "agent_seed": i,
           "ticks": m.ticks_checked, "shots": m.total_shots, "violations": []}
    for v in m.violations:
        kind = ("caught" if v["rule"] == expected
                else next((f"anomaly:{a['id']}" for a in anomalies if matches(v, a)), "unexplained"))
        out["violations"].append({"class": kind, "rule": v["rule"], "level": v["level"], "tick": v["tick"],
                                  "ticks_into_run": v["ticks_total"], "shots_into_run": v["shots_total"],
                                  "position": v["snapshot"]["ball_position"], "explanation": v["explanation"]})
    out["first_caught"] = next((v for v in out["violations"] if v["class"] == "caught"), None)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--shots", type=int, default=50)
    ap.add_argument("--jobs", type=int, default=4, help="sessions to run in parallel")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    key = json.loads((HARNESS / "bugs.json").read_text())
    anomalies = key.get("known_anomalies", [])
    plan = [(None, None)] + [(b["flag"], b["expected_rule"]) for b in key["bugs"]]
    jobs = [(bug, i, exp) for bug, exp in plan for i in range(1, args.runs + 1)]
    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(lambda j: one_run(j[0], j[1], args.shots, j[2], anomalies, args.godot), jobs))

    print(f"{'bug':16} {'expected rule':17} {'caught':>6}  {'avg first tick':>14}  {'avg ticks into run':>18}  "
          f"{'avg shots in':>12}  {'anomaly':>7}  unexplained")
    for bug, exp in plan:
        rs = [r for r in results if r["bug"] == (bug or "clean")]
        hits = [r["first_caught"] for r in rs if r["first_caught"]]
        anom = sum(v["class"].startswith("anomaly") for r in rs for v in r["violations"])
        unexp: dict[str, int] = {}
        for r in rs:
            for v in r["violations"]:
                if v["class"] == "unexplained":
                    unexp[v["rule"]] = unexp.get(v["rule"], 0) + 1
        avg = lambda k: f"{mean(h[k] for h in hits):.0f}" if hits else "-"
        print(f"{bug or 'clean (control)':16} {exp or '-':17} {f'{len(hits)}/{len(rs)}' if exp else '-':>6}  "
              f"{avg('tick'):>14}  {avg('ticks_into_run'):>18}  {avg('shots_into_run'):>12}  {anom:>7}  "
              f"{unexp or 'none'}")
    OUT.mkdir(exist_ok=True)
    (OUT / "bug_baseline.json").write_text(json.dumps(results, indent=2))
    print(f"\nper-run details: {OUT / 'bug_baseline.json'}")


if __name__ == "__main__":
    main()
