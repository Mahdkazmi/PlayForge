"""Shared agent interface: run the existing agents side by side, each paused and resumed from outside.

    from team import Team
    team = Team(seed=12346, bugs=["fast_wall_shot"])
    bb = team.add("boundary_breaker", shots=25)
    ex = team.add("explorer_random", shots=25)
    team.start()
    bb.grant(shots=5); ex.grant(seconds=20)      # both now play at the same time
    team.wait_idle()                             # until every agent has used its grant (or finished)
    print(bb.progress(), team.combined_coverage(), team.violations())
    team.close()

Why it is built this way: the agents (agents/boundary_breaker.py, agents/explorer.py) are not
changed. Each runs in its own thread with its own game process, monitor and coverage, exactly
as in the baselines, but its game connection is a GatedEnv: before every shot it asks its Gate
for permission and waits there until a grant arrives. The game only advances while a command
needs ticks (test_hook.gd), so a paused agent's game is frozen and its results do not depend on
when or how often it was paused: one grant of the whole budget reproduces the stored baseline
runs exactly, and so does any other way of slicing it (harness/test_team.py checks this).

A grant is a number of shots, a number of seconds of play, or both; the agent stops at the gate
when either is used up (it always finishes the shot in progress, so seconds can be overshot a
little; used_seconds is the truth). Time spent waiting at the gate is not counted.

Shared state for a Coordinator: every agent's own coverage and violations (progress()), and the
team's combined view (combined_coverage(), violations()). Agents do not read each other's state
yet; that is the Coordinator's job.

Open-ended budgets: add(kind, shots=None) gives the agent no fixed total; it plays visits of
VISIT_SHOTS shots (agents.common.run_levels, visit_shots) until the Coordinator stops it.

Frames for the vision inspector: Team(frames=True) runs the games with a window and keeps a
screenshot every time an agent's ball comes to rest outside the hole (team.frames, newest last,
at most MAX_FRAMES). Taking one does not advance the game.

Kinds: "boundary_breaker" (rule-based picker), "explorer_random" (the Explorer with the random
picker, see agents/explorer.py) and "random" (the random baseline player, agents/random_player.py). One agent per kind in a team: the gate is attached by replacing
the GolfEnv name inside that agent's module, as demo_mid1.py does.
"""

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agents.boundary_breaker as bb_module  # noqa: E402
import agents.explorer as explorer_module  # noqa: E402
import agents.random_player as random_module  # noqa: E402
from agents.common import LEVELS  # noqa: E402
from coverage import Coverage  # noqa: E402
from golf_env import OUT, GolfEnv  # noqa: E402
from invariant_monitor import InvariantMonitor  # noqa: E402
from wall_coverage import WallCoverage  # noqa: E402

VISIT_SHOTS = 7       # open-ended budgets: shots per level visit, what each level gets in the 25-shot baselines
OPEN_ENDED = 10 ** 6  # the shot total given to an agent whose budget is decided round by round
MAX_FRAMES = 200

KINDS = {
    "boundary_breaker": (bb_module, lambda a: bb_module.run_boundary_breaker(
        a.shots, a.seed, "heuristic", a.monitor, a.cells, a.walls, a.bugs, a.godot, log=a.log,
        visit_shots=a.visit_shots)),
    "explorer_random": (explorer_module, lambda a: explorer_module.run_explorer(
        a.shots, a.seed, a.monitor, a.cells, a.bugs, a.godot, log=a.log, walls=a.walls, picker="random",
        visit_shots=a.visit_shots)),
    "random": (random_module, lambda a: random_module.run_random_player(
        a.shots, a.seed, a.monitor, a.cells, a.bugs, a.godot, log=a.log, walls=a.walls, visit_shots=a.visit_shots)),
}


class Stopped(BaseException):
    """Raised inside a stopped agent's thread to unwind it (not an Exception, so agent code does not catch it)."""


class Gate:
    """Permission to shoot, handed out from outside the agent's thread."""

    def __init__(self):
        self._cond = threading.Condition()
        self._shots = 0          # shots still granted
        self._seconds = 0.0      # seconds of play still granted
        self._by_shots = self._by_seconds = False
        self._running_since: float | None = None
        self._stop = False
        self.waiting = False     # the agent is at the gate with nothing granted
        self.used_shots = 0
        self.used_seconds = 0.0

    def grant(self, shots: int | None = None, seconds: float | None = None) -> None:
        if shots is None and seconds is None:
            raise ValueError("grant shots, seconds or both")
        with self._cond:
            self._by_shots, self._by_seconds = shots is not None, seconds is not None
            self._shots, self._seconds = shots or 0, seconds or 0.0
            self.waiting = False
            self._cond.notify_all()

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    def _allowed(self) -> bool:
        return ((self._by_shots or self._by_seconds)
                and (not self._by_shots or self._shots > 0) and (not self._by_seconds or self._seconds > 0))

    def _clock_off(self) -> None:
        if self._running_since is not None:
            dt = time.perf_counter() - self._running_since
            self.used_seconds += dt
            self._seconds -= dt
            self._running_since = None

    def before_shot(self) -> None:
        """Called in the agent's thread before every shot: waits until a shot is allowed."""
        with self._cond:
            self._clock_off()
            while not self._stop and not self._allowed():
                self.waiting = True
                self._cond.notify_all()
                self._cond.wait()
            if self._stop:
                raise Stopped()
            self._shots -= 1
            self.used_shots += 1
            self._running_since = time.perf_counter()

    def finished(self) -> None:
        with self._cond:
            self._clock_off()
            self._cond.notify_all()

    def wait_idle(self, alive, timeout: float | None = None) -> bool:
        """Block until the agent waits at the gate or its thread has ended."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while not self.waiting and alive():
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    return False
                self._cond.wait(0.2 if left is None else min(0.2, left))
            return True


class HoleCounter:
    """Observer: how many times this agent holed the ball (one more kind of progress)."""

    def __init__(self):
        self.holes = 0
        self.levels_holed: set = set()
        self._in_hole = False
        self._level = None

    def start_episode(self, level_info: dict) -> None:
        self._in_hole = False
        self._level = level_info.get("level")

    def feed(self, ticks: list[dict]) -> None:
        for r in ticks:
            if r["in_hole"] and not self._in_hole:
                self.holes += 1
                self.levels_holed.add(self._level)
            self._in_hole = bool(r["in_hole"])

    def on_shot(self, fired: bool, snapshot: dict) -> None:
        pass


class Agent:
    """One agent of a team: its thread, gate, monitor and coverage."""

    def __init__(self, kind: str, shots: int | None, seed: int, bugs: list[str], godot, infos: list[dict], log,
                 frames: list | None = None, frames_lock=None):
        self.kind, self.seed, self.bugs, self.godot, self.log = kind, seed, list(bugs), godot, log
        self.shots = OPEN_ENDED if shots is None else shots
        self.visit_shots = VISIT_SHOTS if shots is None else None
        self.frames, self.frames_lock = frames, frames_lock  # None: no window, no screenshots
        self.gate = Gate()
        self.monitor, self.cells, self.walls, self.holes = InvariantMonitor(), Coverage(), WallCoverage(), HoleCounter()
        for info in infos:  # so coverage is measured against all four levels, as in the baselines
            self.cells.add_level(info)
            self.walls.add_level(info)
        self.result: dict | None = None
        self.error: str | None = None
        self._thread = threading.Thread(target=self._run, name=kind, daemon=True)

    def _env_class(self):
        gate, holes, agent = self.gate, self.holes, self

        class GatedEnv(GolfEnv):
            def __init__(self, *args, observers=(), render=False, **kw):
                super().__init__(*args, observers=list(observers) + [holes],
                                 render=render or agent.frames is not None, **kw)

            def step(self, action: dict):
                if action.get("type") == "shoot":
                    gate.before_shot()
                return super().step(action)

            def wait_until_rest(self, *args, **kw):
                obs, h = super().wait_until_rest(*args, **kw)
                if agent.frames is not None and not obs["in_hole"]:
                    frame = {"agent": agent.kind, "level": self.level_info["level"], "tick": obs["tick"],
                             "ball": [round(v, 1) for v in obs["ball_position"]], "png": self.screenshot(),
                             "shots": agent.monitor.total_shots}
                    with agent.frames_lock:
                        agent.frames.append(frame)
                        del agent.frames[:-MAX_FRAMES]
                return obs, h

        return GatedEnv

    def _run(self) -> None:
        module, run = KINDS[self.kind]
        module.GolfEnv = self._env_class()
        try:
            self.result = run(self)
        except Stopped:
            self.error = "stopped"
        except Exception as e:  # keep the team alive; the Coordinator sees the error
            self.error = f"{type(e).__name__}: {e}"
        finally:
            module.GolfEnv = GolfEnv
            self.gate.finished()

    # --- used from outside the agent's thread ---

    def start(self) -> None:
        self._thread.start()

    def alive(self) -> bool:
        return self._thread.is_alive()

    def grant(self, shots: int | None = None, seconds: float | None = None) -> None:
        self.gate.grant(shots, seconds)

    def wait_idle(self, timeout: float | None = None) -> bool:
        return self.gate.wait_idle(self.alive, timeout)

    def stop(self) -> None:
        self.gate.stop()
        self._thread.join(timeout=30)

    def progress(self) -> dict:
        """Where this agent stands now; the difference between two calls is what a round achieved."""
        return {"kind": self.kind, "alive": self.alive(), "error": self.error,
                "shots": self.monitor.total_shots, "seconds": round(self.gate.used_seconds, 2),
                "cells_visited": sum(len(lv["visited"]) for lv in self.cells.levels.values()),
                "walls_hit": sum(len(lv["fast_hits"]) for lv in self.walls.levels.values()),
                "holes": self.holes.holes, "violations": len(self.monitor.violations),
                "cell_coverage": round(self.cells.overall(), 1), "wall_coverage": round(self.walls.overall(), 1)}


class Team:
    """A set of agents on the same game seed and bugs, with a combined view of what they found."""

    def __init__(self, seed: int, bugs: list[str] | tuple = (), godot: str | None = None, log=None,
                 frames: bool = False):
        self.seed, self.bugs, self.godot = seed, list(bugs), godot
        self.log = log or (lambda msg: None)
        self.agents: list[Agent] = []
        self.frames: list[dict] | None = [] if frames else None
        self.frames_lock = threading.Lock()
        with GolfEnv(godot=godot, bugs=self.bugs) as env:  # level geometry with these bugs on
            self.infos = []
            for lv in LEVELS:
                env.reset(level=lv, trace_path=OUT / "env_traces" / "grid_probe.json")
                self.infos.append(env.level_info)

    def add(self, kind: str, shots: int | None = None) -> Agent:
        if kind not in KINDS:
            raise ValueError(f"unknown agent kind {kind!r}; choose one of {', '.join(KINDS)}")
        if any(a.kind == kind for a in self.agents):
            raise ValueError(f"a team holds one agent per kind; {kind} is already in it")
        agent = Agent(kind, shots, self.seed, self.bugs, self.godot, self.infos, self.log, self.frames, self.frames_lock)
        self.agents.append(agent)
        return agent

    def start(self) -> None:
        for a in self.agents:
            a.start()

    def wait_idle(self, timeout: float | None = None) -> bool:
        return all(a.wait_idle(timeout) for a in self.agents)

    def close(self) -> None:
        for a in self.agents:
            if a.alive():
                a.stop()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def combined_coverage(self) -> dict:
        """Cells and wall segments covered by any agent, as percentages over all levels."""
        cells = walls = cells_all = walls_all = 0
        for name in self.agents[0].cells.levels:
            cells += len(set().union(*(a.cells.levels[name]["visited"] for a in self.agents)))
            cells_all += len(self.agents[0].cells.levels[name]["reachable"])
        for name in self.agents[0].walls.levels:
            walls += len(set().union(*(a.walls.levels[name]["fast_hits"].keys() for a in self.agents)))
            walls_all += len(self.agents[0].walls.levels[name]["segments"])
        return {"cell_coverage": round(100.0 * cells / max(1, cells_all), 1),
                "wall_coverage": round(100.0 * walls / max(1, walls_all), 1)}

    def newest_frame(self, skip: set) -> dict | None:
        """The most recent screenshot whose id(frame) is not in skip (frames the inspector already saw)."""
        with self.frames_lock:
            return next((f for f in reversed(self.frames or []) if id(f) not in skip), None)

    def violations(self) -> list[dict]:
        """Every agent's monitor violations, in one list, tagged with the agent."""
        return [{**v, "agent": a.kind} for a in self.agents for v in a.monitor.violations]
