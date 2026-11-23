"""Comparison of three systems on the same seeds and time budget.

    python harness/coordinated_comparison.py [--budget 180] [--seeds 12346,...,12350] [--report]

Systems (coordinator.py):
- ucb1:   the coordinated system: Boundary-Breaker, random-picker Explorer and vision inspector, budget split by UCB1;
- equal:  the same three agents, arms in turn: the fixed equal split with no learning (the independent baseline);
- random: the random player alone (the random baseline), on the same time budget.
Every condition and seed is run with every system, interleaved: for each seed, each condition, all
systems, the order rotating, so a slow-down during the session hits all of them. One file per finished run in
results/coordinated_comparison_runs/ (written in full, then renamed); a run that is already there
is skipped, so an interrupted session continues where it stopped. A run that fails is reported
and left out; start the script again to retry it. --report only prints the table. --runs-dir
results/<name> keeps a separate set of runs (the 2026-11-23 rerun after the close-stall fix).

Needs the game ($GODOT), Ollama with the model (the inspector) and Pillow.
"""

import argparse
import json
import sys
import time
import traceback
from pathlib import Path
from statistics import mean, median

sys.path.insert(0, str(Path(__file__).resolve().parent))

from coordinator import run  # noqa: E402
from golf_env import HARNESS  # noqa: E402
from safe_io import save_json  # noqa: E402

CONDITIONS = ["clean", "hole_offset", "fast_wall_shot", "wall_gap", "sprite_offset", "ball_invisible"]
POLICIES = ["ucb1", "equal", "random"]
SEEDS = "12346,12347,12348,12349,12350"
RUNS = HARNESS / "results" / "coordinated_comparison_runs"


def run_file(policy: str, condition: str, seed: int) -> Path:
    return RUNS / f"{policy}_{condition}_{seed}.json"


def report(seeds: list[int]) -> None:
    print(f"\n{'condition':<15}{'policy':<7} caught  first catch (s) per seed       cells %   walls %   rounds BB/EX/IN   suspicions  false alarms")
    for c in CONDITIONS:
        for p in POLICIES:
            rs = [json.loads(f.read_text(encoding="utf-8")) for s in seeds if (f := run_file(p, c, s)).exists()]
            if not rs:
                continue
            catch = [r["first_catch"]["seconds"] if r["first_catch"] else None for r in rs]
            fa = sum(len(r["false_alarms"] or []) for r in rs) if c == "clean" else "-"
            arms = "/".join(str(round(mean(r["arms_used"].get(a, {}).get("rounds", 0) for r in rs), 1))
                            for a in ("boundary_breaker", "explorer_random", "inspector"))
            print(f"{c:<15}{p:<7} {'-' if c == 'clean' else f'{sum(x is not None for x in catch)}/{len(rs)}':>6}  "
                  f"{', '.join('-' if x is None else str(x) for x in catch):<28}  "
                  f"{mean(r['combined_coverage']['cell_coverage'] for r in rs):6.1f}   "
                  f"{mean(r['combined_coverage']['wall_coverage'] for r in rs):6.1f}   {arms:<16}  "
                  f"{sum(len(r['suspicions']) for r in rs):>10}  {fa:>12}")
    print("\nfirst catch = seconds of budget spent when the expected finding first appeared (rule bugs: the expected "
          "monitor rule; visual bugs: any inspector suspicion). Clean runs: every suspicion is a model false alarm.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--budget", type=float, default=180.0)
    ap.add_argument("--seeds", default=SEEDS)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--hidden", action="store_true", help="run the hidden bugs (harness/hidden_bugs.json) instead of the known conditions")
    ap.add_argument("--godot", default=None)
    ap.add_argument("--runs-dir", default=None, help="folder for the run files (default results/coordinated_comparison_runs); "
                    "a new folder starts a new set of runs, e.g. after a fix to the harness")
    args = ap.parse_args()
    global RUNS
    if args.runs_dir:
        RUNS = Path(args.runs_dir) if Path(args.runs_dir).is_absolute() else HARNESS / args.runs_dir
    seeds = [int(s) for s in args.seeds.split(",")]
    if args.hidden:  # the flags only; what each bug does is not read here
        CONDITIONS[:] = [b["flag"] for b in json.loads((HARNESS / "hidden_bugs.json").read_text(encoding="utf-8"))["bugs"]]
    RUNS.mkdir(parents=True, exist_ok=True)
    if not args.report:
        plan = []
        for i, seed in enumerate(seeds):
            for j, c in enumerate(CONDITIONS):
                k = (i + j) % len(POLICIES)
                order = POLICIES[k:] + POLICIES[:k]
                plan += [(p, c, seed) for p in order]
        todo = [x for x in plan if not run_file(*x).exists()]
        print(f"{len(plan) - len(todo)} of {len(plan)} runs already done; {len(todo)} to go, budget {args.budget:.0f} s each", flush=True)
        for k, (p, c, seed) in enumerate(todo, 1):
            t0 = time.perf_counter()
            print(f"{time.strftime('%H:%M:%S')} [{k}/{len(todo)}] {p} {c} seed {seed} ...", flush=True)
            try:
                arms = ("random",) if p == "random" else None
                r = run(seed, [] if c == "clean" else [c], args.budget, "equal" if p == "random" else p,
                        **({"arms": arms} if arms else {}), godot=args.godot, log=lambda m: None)
                r["system"] = p
            except Exception as e:  # leave it out; a rerun of the script retries it
                print(f"    FAILED: {type(e).__name__}: {e}", flush=True)
                traceback.print_exc()
                continue
            save_json(run_file(p, c, seed), r)
            print(f"    caught: {r['first_catch'] or 'no'}; coverage {r['combined_coverage']}; suspicions "
                  f"{len(r['suspicions'])}; violations {len(r['violations'])}; agent errors "
                  f"{[a['error'] for a in r['agents'].values() if a['error']] or 'none'}; {time.perf_counter() - t0:.0f} s", flush=True)
    report(seeds)


if __name__ == "__main__":
    main()
