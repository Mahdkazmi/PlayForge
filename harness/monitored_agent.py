"""Random agent under the Invariant Monitor.

    python harness/monitored_agent.py [--shots 50] [--bug wall_speedup] [--seed 12345] [--agent-seed 7]

Plays random shots across all four levels (shots split evenly; if the ball goes
in, the level is restarted until its share of shots is used). After each shot it
either waits for the ball to rest or waits 30-180 ticks so the next shot hits a
moving ball. (After a hole, env.wait_until_rest() lets the scoring animation play
for 1 s.) Every physics tick is checked by InvariantMonitor. Violations are
printed and saved to harness/out/violations_<clean|bug>.json.
"""

import argparse
import json
import random

from golf_env import OUT, GolfEnv
from invariant_monitor import InvariantMonitor

LEVELS = ["level_01", "level_02", "level_03", "level_04"]


def play(shots: int, bugs: list[str], seed: int, agent_seed: int, godot: str | None = None,
         tag: str = "run", observers=()) -> InvariantMonitor:
    """Play `shots` random shots across all levels under a fresh monitor; return it.
    observers (e.g. a coverage.Coverage) also get every tick."""
    rng = random.Random(agent_seed)
    monitor = InvariantMonitor()
    shares = [shots // len(LEVELS) + (i < shots % len(LEVELS)) for i in range(len(LEVELS))]
    with GolfEnv(godot=godot, bugs=bugs, monitor=monitor, observers=observers) as env:
        for level, share in zip(LEVELS, shares):
            taken = 0
            while taken < share:
                env.reset(seed=seed, level=level, trace_path=OUT / "env_traces" / f"monitored_{tag}_{level}.json")
                while taken < share:
                    angle, power = rng.uniform(-180.0, 180.0), rng.uniform(0.15, 1.0)
                    env.step({"type": "shoot", "angle": angle, "power": power})
                    taken += env.last_info["fired"]
                    if rng.random() < 0.4:
                        obs, _ = env.step({"type": "wait", "ticks": rng.randint(30, 180)})
                    else:
                        obs, _ = env.wait_until_rest()
                    if obs["in_hole"]:
                        env.wait_until_rest()  # plays the scoring animation (1 s) if not already done
                        break
                if taken >= share:
                    env.wait_until_rest()
    return monitor


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shots", type=int, default=50)
    ap.add_argument("--bug", action="append", default=[], help="planted bug to enable, e.g. wall_speedup")
    ap.add_argument("--seed", type=int, default=12345, help="game seed")
    ap.add_argument("--agent-seed", type=int, default=7)
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    tag = "_".join(args.bug) if args.bug else "clean"
    monitor = play(args.shots, args.bug, args.seed, args.agent_seed, args.godot, tag)
    s = monitor.summary()
    print(f"bugs: {args.bug or 'none'}   shots: {s['shots']}   ticks checked: {s['ticks_checked']}   "
          f"violations: {s['violations']} {s['by_rule'] or ''}")
    if s["repeats_suppressed"]:
        print(f"(further repeats within the same shot, not listed: {s['repeats_suppressed']})")
    for v in monitor.violations[:15]:
        print(f"  [{v['rule']}] {v['level']} tick {v['tick']}, shot {v['shots_in_episode']} of this episode "
              f"({v['shots_total']} overall): {v['explanation']}")
    if len(monitor.violations) > 15:
        print(f"  ... {len(monitor.violations) - 15} more")
    out = OUT / f"violations_{tag}.json"
    out.write_text(json.dumps({"summary": s, "violations": monitor.violations}, indent=2))
    print(f"saved {out}")


if __name__ == "__main__":
    main()
