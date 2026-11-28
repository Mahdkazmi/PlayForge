"""Replay a trace in a visible game window, paced to the clock, with the Invariant Monitor watching.

    python harness/replay_window.py <trace.json> [--bug NAME ...] [--speed 1.0] [--expect-rule R]
                                    [--expect-tick N] [--hold 3] [--events FILE] [--godot PATH]

The visual counterpart of monitor_trace.py, for showing a bug report: the same replay (placed start
if the trace has one, every shot on its recorded tick, then until the ball rests), but in a game
window and in real time (--speed 0.5 = half speed, so a fast bug can be followed). The game is the
same deterministic run, so the monitor flags the rule on the same tick as the report; with
--expect-tick it says whether it did. After the expected rule fires (any rule if none is given) the
game keeps running for --hold seconds, then the window closes.

--events FILE writes one JSON line per event (replay_start, shot, violation, replay_end), used by the
dashboard's Bug Reports tab. Ctrl+Break (the dashboard's Stop) ends it cleanly and closes the game.
"""

import argparse
import json
import signal
import time
from pathlib import Path

from golf_env import OUT, GolfEnv
from invariant_monitor import InvariantMonitor

TICKS_PER_S = 120
CHUNK = 2  # ticks per paced step (~60 window updates per second at speed 1)


class Events:
    def __init__(self, path: str | None):
        self.f = open(path, "a", encoding="utf-8") if path else None
        self.t0 = time.perf_counter()

    def emit(self, kind: str, **data) -> None:
        line = {"t": round(time.perf_counter() - self.t0, 3), "type": kind, **data}
        print(json.dumps(line), flush=True)
        if self.f:
            self.f.write(json.dumps(line) + "\n")
            self.f.flush()


class Stop(Exception):
    pass


class PacedEnv(GolfEnv):
    """GolfEnv in a window; every wait is cut into small steps that take real time."""

    def __init__(self, speed: float, on_tick, **kw):
        super().__init__(render=True, **kw)
        self.speed, self.on_tick = speed, on_tick

    def _paced(self, msg: dict, ticks: int) -> dict:
        t0 = time.perf_counter()
        reply = self._call(msg)
        self.on_tick(reply["snapshot"])
        left = ticks / (TICKS_PER_S * self.speed) - (time.perf_counter() - t0)
        if left > 0:
            time.sleep(left)
        return reply

    def wait_ticks(self, n: int) -> dict:
        reply = None
        while n > 0:
            k = min(CHUNK, n)
            reply = self._paced({"cmd": "wait", "ticks": k}, k)
            n -= k
        return reply["snapshot"] if reply else None

    def until_rest(self, max_ticks: int = 36000) -> dict:
        total, reply = 0, None
        while total < max_ticks:
            reply = self._paced({"cmd": "wait_until_rest", "max_ticks": CHUNK}, CHUNK)
            total += reply.get("ticks", 0)
            if reply.get("ticks", 0) < CHUNK:  # the game stopped the wait: the ball is at rest
                break
        return reply["snapshot"]


def replay(trace: dict, bugs, speed: float, expect_rule: str | None, expect_tick: int | None,
           hold_s: float, ev: Events, godot: str | None = None) -> str:
    monitor = InvariantMonitor()
    seen = 0
    state = {"fired_at": None}

    def on_tick(snapshot):
        nonlocal seen
        for v in monitor.violations[seen:]:
            x, y = v["snapshot"]["ball_position"]
            ev.emit("violation", rule=v["rule"], tick=v["tick"], position=[round(x, 1), round(y, 1)],
                    explanation=v["explanation"], expected=(expect_rule is None or v["rule"] == expect_rule),
                    same_tick=(None if expect_tick is None else v["tick"] == expect_tick))
            if state["fired_at"] is None and (expect_rule is None or v["rule"] == expect_rule):
                state["fired_at"] = time.perf_counter()
        seen = len(monitor.violations)
        if state["fired_at"] is not None and time.perf_counter() - state["fired_at"] >= hold_s:
            raise Stop()

    status = "complete"
    with PacedEnv(speed, on_tick, godot=godot, bugs=list(bugs), monitor=monitor) as env:
        obs = env.reset(seed=trace["seed"], level=trace["level"], trace_path=OUT / "env_traces" / "replay_window.json")
        ev.emit("replay_start", level=env.level_info["level"], seed=trace["seed"], bugs=list(bugs), speed=speed,
                shots=len(trace["shots"]), start=trace.get("start"), expect_rule=expect_rule, expect_tick=expect_tick)
        try:
            # One second to see the level first. The game is lockstepped, so sleeping does not advance it;
            # advancing it here would shift every tick and the replay would no longer be exact.
            time.sleep(1.0)
            if trace.get("start"):
                st = trace["start"]
                obs, _ = env.place(st["x"], st["y"], st["vx"], st["vy"])
                ev.emit("placed", x=st["x"], y=st["y"], vx=st["vx"], vy=st["vy"])
            tick = obs["tick"]
            for i, s in enumerate(sorted(trace["shots"], key=lambda s: s["tick"]), 1):
                if s.get("phase", "idle") != "idle":
                    raise SystemExit("replay_window only supports idle-phase shots")
                if s["tick"] - 1 > tick:  # a shot fired now takes effect on the next tick
                    tick = env.wait_ticks(s["tick"] - 1 - tick)["tick"]
                ev.emit("shot", n=i, angle=round(s["angle_degrees"], 2), power=round(s["power"], 3), tick=s["tick"])
                obs, _ = env.step({"type": "shoot", "angle": s["angle_degrees"], "power": s["power"]})
                tick = obs["tick"]
            snap = env.until_rest()
            if snap.get("in_hole"):  # like GolfEnv.wait_until_rest(after_hole_s=1.0): the hole is checked after it settles
                env.wait_ticks(TICKS_PER_S)
            if state["fired_at"] is None:  # nothing fired (e.g. a visual bug: look at the ball): show the rest for --hold s
                ev.emit("at_rest", tick=env.state()[0]["tick"])
                env.wait_ticks(int(TICKS_PER_S * speed * hold_s))
            elif state["fired_at"] is not None:  # rule fired as the ball came to rest: still show it for a moment
                env.wait_ticks(int(TICKS_PER_S * speed * max(0.0, hold_s - (time.perf_counter() - state["fired_at"]))))
        except Stop:
            pass
        except KeyboardInterrupt:
            status = "stopped"
    fired = [v for v in monitor.violations if expect_rule is None or v["rule"] == expect_rule]
    ev.emit("replay_end", status=status, fired=bool(fired), tick=fired[0]["tick"] if fired else None,
            same_tick=(None if expect_tick is None or not fired else fired[0]["tick"] == expect_tick),
            violations=len(monitor.violations))
    return status


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("trace", type=Path)
    ap.add_argument("--bug", action="append", default=[])
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--expect-rule", default=None)
    ap.add_argument("--expect-tick", type=int, default=None)
    ap.add_argument("--hold", type=float, default=3.0, help="seconds to keep the game running after the rule fires")
    ap.add_argument("--events", default=None)
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl+Break from the dashboard's Stop button
        def _stop(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGBREAK, _stop)
    replay(json.loads(args.trace.read_text(encoding="utf-8")), args.bug, max(0.05, args.speed), args.expect_rule,
           args.expect_tick, args.hold, Events(args.events), args.godot)


if __name__ == "__main__":
    main()
