"""Replay a trace through the live env with the Invariant Monitor watching every tick.

    python harness/monitor_trace.py <trace.json> [--bug NAME ...] [--godot PATH]

Fires each shot on its recorded tick (idle phase, like the original), then waits
for the ball to rest, and prints every violation. Use it to reproduce a reported
violation, e.g. the known anomalies in bugs.json.
"""

import argparse
import json
from pathlib import Path

from golf_env import OUT, GolfEnv
from invariant_monitor import InvariantMonitor


def monitor_trace(trace: dict, bugs=(), godot: str | None = None) -> InvariantMonitor:
    monitor = InvariantMonitor()
    with GolfEnv(godot=godot, bugs=list(bugs), monitor=monitor) as env:
        obs = env.reset(seed=trace["seed"], level=trace["level"], trace_path=OUT / "env_traces" / "monitor_trace.json")
        if trace.get("start"):  # a bug report's trace may start from a placed ball (GolfEnv.place)
            st = trace["start"]
            obs, _ = env.place(st["x"], st["y"], st["vx"], st["vy"])
        for s in sorted(trace["shots"], key=lambda s: s["tick"]):
            if s.get("phase", "idle") != "idle":
                raise SystemExit("monitor_trace only supports idle-phase shots")
            # A shot fired now takes effect on the next tick.
            if s["tick"] - 1 > obs["tick"]:
                obs, _ = env.step({"type": "wait", "ticks": s["tick"] - 1 - obs["tick"]})
            obs, _ = env.step({"type": "shoot", "angle": s["angle_degrees"], "power": s["power"]})
        env.wait_until_rest()
    return monitor


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("trace", type=Path)
    ap.add_argument("--bug", action="append", default=[])
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    m = monitor_trace(json.loads(args.trace.read_text()), args.bug, args.godot)
    s = m.summary()
    print(f"shots {s['shots']}, ticks checked {s['ticks_checked']}, violations {s['violations']} {s['by_rule'] or ''}")
    for v in m.violations:
        x, y = v["snapshot"]["ball_position"]
        print(f"  [{v['rule']}] tick {v['tick']} at ({x:.0f}, {y:.0f}): {v['explanation']}")


if __name__ == "__main__":
    main()
