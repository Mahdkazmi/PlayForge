"""FYP Mid-1 demo: three short runs with the game window visible at normal speed.

    python harness/demo_mid1.py [--explorer-seed 12346] [--parts 1,2,3] [--clean-shots 5] [--events FILE]

Part 1  Boundary-Breaker (heuristic) on power_overflow, seed 12346, until the bug is caught.
Part 2  Explorer (VLM, temperature from configs/model.json) on hole_offset, at most 10 shots,
        until the bug is caught.
Part 3  Boundary-Breaker (heuristic) on the clean game, seed 12346, --clean-shots shots
        (default 5): no false alarms.

The agents and the baseline code are used unchanged. This script only wraps the game
environment (DemoEnv) so that it:
- always opens the game window (render=True), also for the heuristic Boundary-Breaker;
- advances time in small steps paced to the wall clock (120 ticks = 1 s), so the ball
  moves at normal speed. Waiting for rest still stops at exactly the same tick as
  GolfEnv.wait_until_rest, because the game itself stops the wait at the rest tick;
- prints one readable line per shot, and a block whenever an invariant fires;
- ends a part once the expected rule has fired and the ball has come to rest.
Each agent's own detailed log goes to harness/out/demo_mid1_<part>.log, not the terminal.

--events FILE (optional, used by the dashboard's Live Run tab) also writes one JSON object
per line to FILE, each with "t" (seconds since the start) and "type": run_start,
part_start, level (with the level's walls, hole and course bounds), ball (the ball's
position, about 20 per second), thinking_start / thinking_end (the Explorer waiting for
the model), shot (agent, shot, level, angle, power, target, the Explorer's reason),
violation (kind, bug, invariant, shot, explanation), part_end, summary and run_end.
With --events, Ctrl+Break stops the run cleanly (the game processes are closed).
Without --events the demo behaves and prints exactly as before.
"""

import argparse
import json
import signal
import sys
import textwrap
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agents.boundary_breaker as bb_module  # noqa: E402
import agents.explorer as explorer_module  # noqa: E402
import llm  # noqa: E402
from golf_env import OUT, GolfEnv  # noqa: E402
from invariant_monitor import InvariantMonitor  # noqa: E402

TICKS_PER_S = 120
CHUNK = 2            # ticks per paced step (~60 window updates per second)
SETTLE_S = 2.0       # seconds the game keeps running after a catch, before the part ends
PART_PAUSE_S = 3.0


BALL_EVENT_S = 0.05  # at most ~20 ball-position events per second


class BugCaught(Exception):
    """Raised by DemoEnv to end a part once the expected rule has fired and the ball rests."""


class Events:
    """Optional JSON-lines event log (--events). Every method is a no-op without a file."""

    def __init__(self):
        self.f = None
        self.t0 = 0.0
        self.last_ball = -1.0

    def open(self, path: str) -> None:
        self.f = open(path, "w", encoding="utf-8")
        self.t0 = time.perf_counter()

    def emit(self, event_type: str, /, **data) -> None:
        if self.f is None:
            return
        self.f.write(json.dumps({"t": round(time.perf_counter() - self.t0, 3), "type": event_type, **data}) + "\n")
        self.f.flush()

    def ball(self, pos, force: bool = False) -> None:
        if self.f is None:
            return
        now = time.perf_counter()
        if force or now - self.last_ball >= BALL_EVENT_S:
            self.last_ball = now
            self.emit("ball", part=DEMO.part, x=round(pos[0], 1), y=round(pos[1], 1))

    def close(self) -> None:
        if self.f is not None:
            self.f.close()
            self.f = None


EVENTS = Events()


class Demo:
    """Shared state of the current part: what to print and when to stop."""

    def __init__(self, part: int = 0):
        self.part = part
        self.agent = ""
        self.condition = ""
        self.expected: str | None = None
        self.monitor: InvariantMonitor | None = None
        self.shots = 0
        self.level = ""
        self.reason: str | None = None
        self.reported = 0
        self.caught_at: int | None = None

    def start(self, part: int, agent: str, condition: str, expected: str | None, monitor: InvariantMonitor):
        self.__init__(part)
        self.agent, self.condition, self.expected, self.monitor = agent, condition, expected, monitor

    def report_new_violations(self) -> None:
        for v in self.monitor.violations[self.reported:]:
            self.reported += 1
            bug = self.condition if self.condition != "clean" else "none planted (clean game)"
            kind = ("BUG CAUGHT" if v["rule"] == self.expected
                    else "FALSE ALARM" if self.condition == "clean" else "OTHER VIOLATION")
            bar = "!" * 64
            print(f"\n{bar}\n  {kind}\n"
                  f"  bug:       {bug}\n"
                  f"  invariant: {v['rule']}\n"
                  f"  shot:      {self.shots} ({self.agent}, {self.level})")
            for line in textwrap.wrap(v["explanation"], 58)[:3]:
                print(f"  {line}")
            print(f"{bar}\n", flush=True)
            EVENTS.emit("violation", part=self.part, kind=kind, bug=bug, invariant=v["rule"], shot=self.shots,
                        agent=self.agent, level=self.level, explanation=v["explanation"],
                        position=[round(c, 1) for c in v["snapshot"]["ball_position"]])
            if v["rule"] == self.expected and self.caught_at is None:
                self.caught_at = self.shots


DEMO = Demo()


class DemoEnv(GolfEnv):
    def __init__(self, *args, **kwargs):
        kwargs["render"] = True  # always show the window
        super().__init__(*args, **kwargs)

    def reset(self, *args, **kwargs):
        obs = super().reset(*args, **kwargs)
        DEMO.level = f"level {self.level_info['level'][6:8].lstrip('0')}"
        print(f"  -- {DEMO.level} --", flush=True)
        if EVENTS.f is not None:
            info = self.level_info
            EVENTS.emit("level", part=DEMO.part, level=DEMO.level, course=info["course"], hole=info["hole"],
                        ball_radius=info["ball_radius"], ball=obs["ball_position"],
                        walls=[[s["a"], s["b"]] for s in info["walls"]["segments"]])
        return obs

    def _paced(self, msg: dict, ticks: int) -> dict:
        t0 = time.perf_counter()
        reply = self._call(msg)
        EVENTS.ball(reply["snapshot"]["ball_position"])
        DEMO.report_new_violations()
        left = ticks / TICKS_PER_S - (time.perf_counter() - t0)
        if left > 0:
            time.sleep(left)
        return reply

    def step(self, action: dict):
        if action.get("type") == "shoot":
            DEMO.shots += 1
            meta = action.get("meta") or {}
            what = ("follow-up at the nearest wall" if meta.get("follow_up_shot")
                    else meta.get("target") or "")
            print(f"[{DEMO.agent}] shot {DEMO.shots:>2} | {DEMO.level} | angle {float(action['angle']):7.1f} deg"
                  f" | power {float(action['power']):.2f}" + (f" | {what}" if what else ""), flush=True)
            EVENTS.emit("shot", part=DEMO.part, agent=DEMO.agent, shot=DEMO.shots, level=DEMO.level,
                        angle=round(float(action["angle"]), 2), power=round(float(action["power"]), 3),
                        target=what or None, follow_up=bool(meta.get("follow_up_shot")), reason=DEMO.reason)
            if DEMO.reason:
                print(f"    reason: {DEMO.reason}", flush=True)
                DEMO.reason = None
            out = super().step(action)
            DEMO.report_new_violations()
            return out
        if action.get("type") == "wait":
            n = int(action.get("ticks", 1))
            while n > 0:
                k = min(CHUNK, n)
                reply = self._paced({"cmd": "wait", "ticks": k}, k)
                n -= k
            return reply["snapshot"], reply["hash"]
        return super().step(action)

    def wait_until_rest(self, max_ticks: int = 36000, after_hole_s: float = 1.0):
        total = 0
        while total < max_ticks:
            reply = self._paced({"cmd": "wait_until_rest", "max_ticks": CHUNK}, CHUNK)
            total += reply.get("ticks", 0)
            if reply.get("ticks", 0) < CHUNK:  # the game stopped the wait: the ball is at rest
                break
        EVENTS.ball(reply["snapshot"]["ball_position"], force=True)
        if reply["snapshot"]["in_hole"] and not self._hole_settled and after_hole_s > 0:
            self._hole_settled = True
            n = round(after_hole_s * self.level_info.get("physics_ticks_per_second", TICKS_PER_S))
            while n > 0:
                k = min(CHUNK, n)
                reply = self._paced({"cmd": "wait", "ticks": k}, k)
                n -= k
                total += k
        self.last_info["ticks"] = total
        if DEMO.caught_at is not None:
            end = time.perf_counter() + SETTLE_S
            while time.perf_counter() < end:
                reply = self._paced({"cmd": "wait", "ticks": CHUNK}, CHUNK)
            raise BugCaught()
        return reply["snapshot"], reply["hash"]


def make_demo_shooter(*args, **kwargs):
    """The Explorer's model, wrapped so the demo can print a short reason with each shot."""
    shooter = llm.make_shooter(*args, **kwargs)
    pick = shooter.pick

    def demo_pick(png, prompt, n):
        print(f"    ({DEMO.agent} asks the model to choose a target...)", flush=True)
        EVENTS.emit("thinking_start", part=DEMO.part, agent=DEMO.agent, model=shooter.model)
        t0 = time.perf_counter()
        try:
            r = pick(png, prompt, n)
        finally:
            EVENTS.emit("thinking_end", part=DEMO.part, seconds=round(time.perf_counter() - t0, 1))
        DEMO.reason = textwrap.shorten(r["reasoning"], 110, placeholder="...")
        return r
    shooter.pick = demo_pick
    return shooter


# Swap in the demo environment and the printing model wrapper; agent code is unchanged.
bb_module.GolfEnv = DemoEnv
explorer_module.GolfEnv = DemoEnv
explorer_module.make_shooter = make_demo_shooter


def title(text: str, pause: bool) -> None:
    if pause:
        time.sleep(PART_PAUSE_S)
    print(f"\n{'=' * 70}\n=== {text} ===\n{'=' * 70}", flush=True)


def run_part(n: int, agent: str, condition: str, expected: str | None, play, title_text: str = "") -> dict:
    monitor = InvariantMonitor()
    DEMO.start(n, agent, condition, expected, monitor)
    EVENTS.emit("part_start", part=n, title=title_text, agent=agent, condition=condition, expected=expected)
    log_path = OUT / f"demo_mid1_part{n}.log"
    t0 = time.perf_counter()
    with open(log_path, "w", encoding="utf-8") as logf:
        def log(msg):
            logf.write(msg + "\n")
            logf.flush()
        try:
            play(monitor, log)
        except BugCaught:
            pass
    secs = time.perf_counter() - t0
    if expected:
        result = (f"{condition} caught by {expected} at shot {DEMO.caught_at}" if DEMO.caught_at
                  else f"{condition} NOT caught in {DEMO.shots} shots")
    else:
        result = (f"{DEMO.shots} shots on the clean game, "
                  + ("no false alarms" if not monitor.violations else f"{len(monitor.violations)} violation(s)"))
    print(f"\n>>> Part {n} result: {result} ({secs:.0f} s)", flush=True)
    EVENTS.emit("part_end", part=n, result=result, seconds=round(secs, 1), caught_at=DEMO.caught_at,
                shots=DEMO.shots, violations=len(monitor.violations), expected=expected, condition=condition)
    return {"part": n, "result": result}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--explorer-seed", type=int, default=12346)
    ap.add_argument("--godot", default=None)
    ap.add_argument("--parts", default="1,2,3", help="which parts to run, e.g. 2")
    ap.add_argument("--clean-shots", type=int, default=5, metavar="N", help="shots in Part 3, the clean game (default 5)")
    ap.add_argument("--events", default=None, metavar="FILE", help="also write JSON-line events to FILE")
    args = ap.parse_args()
    parts = [int(p) for p in args.parts.split(",")]
    temp = llm.model_settings()["temperature"]
    t_start = time.perf_counter()
    results = []
    first = True
    titles = {1: "Part 1: Boundary-Breaker finds power_overflow",
              2: f"Part 2: Explorer finds hole_offset (VLM, temperature {temp:g}, seed {args.explorer_seed})",
              3: "Part 3: Boundary-Breaker on the clean game (no bug planted)"}

    if args.events:
        EVENTS.open(args.events)
        if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl+Break from the dashboard's Stop button
            def _stop(signum, frame):
                raise KeyboardInterrupt
            signal.signal(signal.SIGBREAK, _stop)
        EVENTS.emit("run_start", recorded=datetime.now().isoformat(timespec="seconds"),
                    parts=[{"part": p, "title": titles[p]} for p in parts],
                    temperature=temp, explorer_seed=args.explorer_seed)
    status = "error"
    try:
        if 1 in parts:
            title(titles[1], pause=not first)
            first = False
            results.append(run_part(1, "Boundary-Breaker", "power_overflow", "impossible_speed",
                                    lambda m, log: bb_module.run_boundary_breaker(
                                        25, 12346, "heuristic", m, bugs=["power_overflow"], godot=args.godot, log=log),
                                    titles[1]))
        if 2 in parts:
            title(titles[2], pause=not first)
            first = False
            results.append(run_part(2, "Explorer", "hole_offset", "hole_mismatch",
                                    lambda m, log: explorer_module.run_explorer(
                                        10, args.explorer_seed, m, bugs=["hole_offset"], godot=args.godot, log=log),
                                    titles[2]))
        if 3 in parts:
            title(titles[3], pause=not first)
            first = False
            results.append(run_part(3, "Boundary-Breaker", "clean", None,
                                    lambda m, log: bb_module.run_boundary_breaker(
                                        args.clean_shots, 12346, "heuristic", m, bugs=[], godot=args.godot, log=log),
                                    titles[3]))

        print(f"\n{'=' * 70}\nDemo finished in {time.perf_counter() - t_start:.0f} s", flush=True)
        for r in results:
            print(f"  Part {r['part']}: {r['result']}", flush=True)
        EVENTS.emit("summary", seconds=round(time.perf_counter() - t_start, 1), results=results)
        status = "complete"
    except KeyboardInterrupt:
        status = "stopped"
        if EVENTS.f is None:
            raise
    finally:
        EVENTS.emit("run_end", status=status)
        EVENTS.close()


if __name__ == "__main__":
    main()
