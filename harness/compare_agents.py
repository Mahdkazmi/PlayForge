"""Compare agents on coverage, levels reached, violations and time.

    python harness/compare_agents.py [--agents random,explorer] [--shots 50] [--bug NAME]

Each agent plays --shots shots across the four levels with the Invariant Monitor
and coverage tracking attached. Overall coverage is over all four levels (a level
an agent never reaches counts as 0%). The explorer uses --llm local (Ollama, default)
or gemini (needs GEMINI_API_KEY).
Results are printed and saved to harness/out/compare_agents.json.
"""

import argparse
import json
import time
from statistics import mean

from agents.common import LEVELS
from agents.explorer import run_explorer
from coverage import Coverage
from golf_env import OUT, GolfEnv
from invariant_monitor import InvariantMonitor
from llm import DEFAULT_LLM, LLM_CHOICES
from monitored_agent import play


def level_infos(godot) -> list[dict]:
    with GolfEnv(godot=godot) as env:
        out = []
        for lv in LEVELS:
            env.reset(level=lv, trace_path=OUT / "env_traces" / "grid_probe.json")
            out.append(env.level_info)
        return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agents", default="random,explorer")
    ap.add_argument("--shots", type=int, default=50)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--agent-seed", type=int, default=7, help="random agent's seed")
    ap.add_argument("--bug", action="append", default=[])
    ap.add_argument("--llm", choices=LLM_CHOICES, default=DEFAULT_LLM, help="explorer's model backend")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    infos = level_infos(args.godot)
    results = []
    for agent in args.agents.split(","):
        coverage = Coverage()
        for info in infos:
            coverage.add_level(info)
        print(f"\n===== {agent}", flush=True)
        t0 = time.perf_counter()
        if agent == "random":
            monitor = play(args.shots, args.bug, args.seed, args.agent_seed, args.godot, tag="compare_random",
                           observers=[coverage])
            api = []
        elif agent == "explorer":
            monitor = InvariantMonitor()
            r = run_explorer(args.shots, args.seed, monitor, coverage, args.bug, args.godot,
                             log=lambda m: print(m, flush=True), llm=args.llm)
            api = r["api_seconds"]
        else:
            raise SystemExit(f"unknown agent {agent}")
        seconds = time.perf_counter() - t0
        results.append({
            "agent": agent, "shots": monitor.total_shots, "seconds": round(seconds, 1),
            "stopped_early": r.get("stopped_early") if agent == "explorer" else None,
            "coverage": {name: round(coverage.percent(name), 1) for name in coverage.levels},
            "coverage_overall": round(coverage.overall(), 1),
            "levels_reached": [name for name, lv in coverage.levels.items() if lv["episodes"]],
            "violations": monitor.violations, "violations_by_rule": monitor.summary()["by_rule"],
            "api_calls": len(api), "api_avg_seconds": round(mean(api), 2) if api else None,
            "coverage_maps": {name: coverage.ascii_map(name) for name in coverage.levels},
        })
        (OUT / "compare_agents.json").write_text(json.dumps(results, indent=2))  # keep finished agents

    print("\n" + "=" * 100)
    names = [i["level"] for i in infos]
    print(f"{'agent':10} {'shots':>5} " + " ".join(f"{n.replace('.tscn', ''):>9}" for n in names)
          + f" {'overall':>8} {'levels':>6} {'violations':>10} {'run time':>9} {'avg API':>8}")
    for r in results:
        print(f"{r['agent']:10} {r['shots']:>5} " + " ".join(f"{r['coverage'][n]:>8.1f}%" for n in names)
              + f" {r['coverage_overall']:>7.1f}% {len(r['levels_reached']):>4}/4 {len(r['violations']):>10} "
              f"{r['seconds']:>8.0f}s {(str(r['api_avg_seconds']) + 's') if r['api_avg_seconds'] else '-':>8}")
    for r in results:
        if r["stopped_early"]:
            print(f"  {r['agent']} stopped early after {r['shots']} shots: {r['stopped_early']}")
        for v in r["violations"]:
            print(f"  {r['agent']}: [{v['rule']}] {v['level']} tick {v['tick']}: {v['explanation']}")
    (OUT / "compare_agents.json").write_text(json.dumps(results, indent=2))
    print(f"\nsaved {OUT / 'compare_agents.json'}")


if __name__ == "__main__":
    main()
