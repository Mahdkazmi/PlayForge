"""Live Python interface to 2DGolf, in the style of a Gymnasium env.

    from golf_env import GolfEnv

    with GolfEnv() as env:
        obs = env.reset(seed=12345, level="level_01")
        obs, state_hash = env.step({"type": "shoot", "angle": 0.0, "power": 0.5})
        obs, state_hash = env.wait_until_rest()

The game runs in its own Godot process (headless unless render=True) and only
advances when this env tells it to. Shots fire between physics frames (the "idle"
phase), exactly as mouse input and trace replays do, so runs are reproducible.

Every reset starts a new trace in the harness trace format; it is written as the
episode runs and can be replayed with run_replays.py.

Each reset starts a fresh Godot process by default. Godot's physics carries hidden
state across levels inside one process (an episode on level 4 played after levels
1-3 differs from the same episode in a fresh process), so only fresh-process
episodes are guaranteed to match a replay of their trace. fresh_process=False
reuses the process (faster); reloading the same level that way has matched so far,
switching levels does not.

Evidence: when the monitor reports a new violation, the trace up to that moment is saved with
it in harness/out/evidence/ (one file per violation, never overwritten), so a catch can be
turned into a bug report (bug_report.py) even after the run's own traces are overwritten.
Saving it does not change the game or the agent's play.

Per-tick data: every reply carries one row per physics tick that passed, as dicts in
env.last_ticks (tick, x, y, vx, vy, sleeping, in_hole, shot_count, shots_fired,
shot_power). Pass monitor= (e.g. invariant_monitor.InvariantMonitor) to have them
checked automatically; env.level_info has the level facts from the last reset.

Actions passed to step():
    {"type": "shoot", "angle": deg, "power": 0..1}  fire, then advance 1 tick
        (optional "meta": {...} is stored with the shot in the trace)
    {"type": "wait", "ticks": N}                      advance N ticks
angle is the direction of travel in degrees (0 = right, 90 = down).
"""

import base64
import json
import os
import socket
import subprocess
import time
from pathlib import Path

HARNESS = Path(__file__).resolve().parent
GAME = HARNESS.parent / "games" / "2DGolf"
OUT = HARNESS / "out"


def godot_version(godot: str | None = None) -> str | None:
    """The engine build, e.g. 4.7.2.stable.official.ed1daf0bf (exact replay depends on it); None if unknown."""
    try:
        out = subprocess.run([godot or os.environ.get("GODOT", "godot"), "--version"], capture_output=True,
                             text=True, timeout=30).stdout.strip().splitlines()
        return out[-1] if out else None
    except (OSError, subprocess.SubprocessError):
        return None


START_ATTEMPTS = 3

# Live demo only: PLAYFORGE_WINDOW="x,y" opens every game window with its top-left corner at (x, y) on the
# screen and brings the window that shoots to the front (the dashboard sets it for its runs). Position
# only: the size stays 1280x720, because a smaller window also makes the screenshots smaller (checked
# 2026-11-30: 1280x720 -> 855x481), which would change what the vision inspector sees.
WINDOW_ENV = "PLAYFORGE_WINDOW"


def window_position() -> tuple[int, int] | None:
    raw = os.environ.get(WINDOW_ENV, "").strip()
    try:
        x, y = (int(v) for v in raw.split(","))
        return x, y
    except ValueError:
        return None

# Where recent screenshots came from, so evidence for a visual finding can be replayed: frame_context(png).
_FRAMES: list[tuple[bytes, dict]] = []
_FRAMES_LOCK = __import__("threading").Lock()
MAX_FRAME_CONTEXTS = 200


def frame_context(png: bytes) -> dict | None:
    """Seed, level, build flags, tick and the trace so far for a PNG returned by GolfEnv.screenshot()."""
    with _FRAMES_LOCK:
        return next((c for p, c in reversed(_FRAMES) if p is png), None)


class GolfEnvError(RuntimeError):
    pass


class GolfEnv:
    def __init__(self, godot: str | None = None, render: bool = False, timeout: float = 60.0,
                 bugs: list[str] | tuple = (), monitor=None, fresh_process: bool = True,
                 observers: list | tuple = ()):
        """Start a Godot instance and connect to it.

        godot: path to the Godot 4.7.2 executable (default: $GODOT, else `godot`).
        render: open a window so screenshot() works; otherwise run headless.
        bugs: planted bugs to switch on, e.g. ["wall_speedup"] (see game.gd).
        monitor: object with start_episode(level_info), feed(ticks) and
            on_shot(fired, snapshot); called on every reset / reply / shot.
        fresh_process: restart Godot on every reset after the first, so each
            episode is exactly reproducible (see module docstring).
        observers: more objects with the same interface as monitor (e.g.
            coverage.Coverage); all of them get every reset, tick and shot.
        """
        self.godot = godot or os.environ.get("GODOT", "godot")
        self.render = render
        self.monitor = monitor
        self.observers = list(observers)
        self.fresh_process = fresh_process
        self.trace_path: Path | None = None
        self.level_info: dict = {}
        self.last_info: dict = {}
        self.last_ticks: list[dict] = []
        self._episode = 0
        self._hole_settled = False
        self._timeout = timeout
        self._bugs = list(bugs)
        self._evidence_seen = 0
        self._sock = None
        self._log = None
        self._start()

    def _start(self) -> None:
        """Start Godot and connect. A start that fails is retried (START_ATTEMPTS in all): with the
        model loaded and several game windows open the GPU is nearly full, and a window then
        sometimes never comes up. A fresh process is used each time, so results cannot change."""
        for attempt in range(1, START_ATTEMPTS + 1):
            try:
                return self._start_once()
            except GolfEnvError:
                if attempt == START_ATTEMPTS:
                    raise
                time.sleep(2.0)

    def _start_once(self) -> None:
        timeout, bugs, render = self._timeout, self._bugs, self.render
        port = _free_port()
        OUT.mkdir(exist_ok=True)
        self._log_path = OUT / f"godot_env_{port}.log"
        cmd = [self.godot, "--fixed-fps", "120", "--path", str(GAME)]
        cmd += ["--resolution", "1280x720"] if render else ["--headless"]
        if render:
            # A rendered game advances one physics tick per drawn frame, so with vsync its speed is the monitor's
            # refresh rate (measured 2026-12-01: 165 ticks/s here, 60 on a 60 Hz screen; off: ~2000). The
            # Coordinator's rounds are wall-clock time, so that would make results depend on whether the screen
            # is on: the evaluation ran unthrottled (round 1 of ucb1 hole_offset 12347: 498 cells, reproduced
            # exactly with vsync off; 80 with vsync on). Frames and physics are unchanged; only waiting goes.
            cmd.append("--disable-vsync")
        demo_window = window_position() if render else None
        if demo_window:  # the window's first position, before the game runs (x is kept; Godot puts y at the top here,
            cmd += ["--position", f"{demo_window[0]},0"]  # the game moves it to y itself): no splash flashing elsewhere
        cmd += ["--", f"--control-port={port}"]
        if demo_window:  # live demo only: every game window at one fixed spot, the shooting one in front
            cmd.append(f"--demo-window={demo_window[0]},{demo_window[1]}")
        if bugs:
            cmd.append("--bug=" + ",".join(bugs))
        self._log = open(self._log_path, "w")
        self._proc = subprocess.Popen(cmd, stdout=self._log, stderr=subprocess.STDOUT)

        deadline = time.monotonic() + timeout
        while True:
            try:
                self._sock = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                break
            except OSError:
                if self._proc.poll() is not None or time.monotonic() > deadline:
                    self.close()
                    raise GolfEnvError(f"could not connect to Godot; see {self._log_path}")
                time.sleep(0.05)
        self._sock.settimeout(timeout)
        self._file = self._sock.makefile("rb")

    # --- Gymnasium-style API ---

    def reset(self, seed: int = 12345, level: str = "level_01", trace_path: str | os.PathLike | None = None) -> dict:
        """Load `level` with `seed` and return the first snapshot.

        level: "level_01" or a full "res://scenes/level_01.tscn" path.
        trace_path: where to write this episode's trace (default: harness/out/env_traces/).
        """
        if not level.startswith("res://"):
            level = f"res://scenes/{level}.tscn"
        if self.fresh_process and self._episode > 0:
            self._stop()
            self._start()
        self._episode += 1
        if trace_path is None:
            name = f"{Path(level).stem}_seed{seed}_{time.strftime('%Y%m%d_%H%M%S')}_{self._episode}.json"
            trace_path = OUT / "env_traces" / name
        self.trace_path = Path(trace_path).resolve()
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        reply = self._call({"cmd": "reset", "seed": seed, "level": level, "record": self.trace_path.as_posix()},
                           feed=False)
        self.level_info = reply["level_info"]
        self._hole_settled = False
        for o in self._observers():
            o.start_episode(self.level_info)
            o.feed(self.last_ticks)
        return reply["snapshot"]

    def step(self, action: dict) -> tuple[dict, str]:
        """Apply a shoot or wait action; return (snapshot, state_hash).

        For a shot, last_info["fired"] says whether the game accepted it (it refuses
        when the ball is in the hole or can_shoot is false).
        """
        kind = action.get("type")
        if kind == "shoot":
            msg = {"cmd": "shoot", "angle": float(action["angle"]), "power": float(action["power"])}
            if action.get("meta"):
                msg["meta"] = action["meta"]  # stored with the shot in the trace (e.g. backend, model)
            reply = self._call(msg)
            for o in self._observers():
                o.on_shot(reply["fired"], reply["snapshot"])
        elif kind == "wait":
            reply = self._call({"cmd": "wait", "ticks": int(action.get("ticks", 1))})
        else:
            raise ValueError(f"unknown action type: {kind!r}")
        self._keep_evidence()
        return reply["snapshot"], reply["hash"]

    def wait_until_rest(self, max_ticks: int = 36000, after_hole_s: float = 1.0) -> tuple[dict, str]:
        """Advance until the ball is asleep or in the hole (or max_ticks pass).

        When the ball has been holed, the game keeps running for after_hole_s more
        seconds (once per hole) so the scoring animation plays out: some bugs only
        show up there. last_info["ticks"] says how many ticks were advanced in all.
        """
        reply = self._call({"cmd": "wait_until_rest", "max_ticks": max_ticks})
        if reply["snapshot"]["in_hole"] and not self._hole_settled and after_hole_s > 0:
            self._hole_settled = True
            waited, ticks = reply.get("ticks", 0), list(self.last_ticks)
            n = round(after_hole_s * self.level_info.get("physics_ticks_per_second", 120))
            reply = self._call({"cmd": "wait", "ticks": n})
            self.last_ticks = ticks + self.last_ticks
            self.last_info["ticks"] = waited + n
        self._keep_evidence()
        return reply["snapshot"], reply["hash"]

    def place(self, x: float, y: float, vx: float = 0.0, vy: float = 0.0) -> tuple[dict, str]:
        """Test only, for bug reports: put the ball at (x, y) with velocity (vx, vy), right after
        reset and before any shot, then advance 1 tick. Observers start a new episode from here,
        so the jump is not checked as motion. Recorded in the trace as "start"."""
        reply = self._call({"cmd": "place", "x": float(x), "y": float(y), "vx": float(vx), "vy": float(vy)},
                           feed=False)
        for o in self._observers():
            o.start_episode(self.level_info)
            o.feed(self.last_ticks)
        return reply["snapshot"], reply["hash"]

    def clear_paths(self, points: list, zones: bool = True) -> list[float]:
        """For each game-pixel point, how far (0..1) the ball could roll straight toward it
        before touching a wall, an obstacle or (if zones) a push zone (1.0 = clear). Uses the
        level's real collision shapes and the ball's radius; does not advance the game."""
        return self._call({"cmd": "clear_paths", "zones": zones,
                           "points": [[float(x), float(y)] for x, y in points]})["fractions"]

    def state(self) -> tuple[dict, str]:
        """Current (snapshot, state_hash) without advancing."""
        reply = self._call({"cmd": "state"})
        return reply["snapshot"], reply["hash"]

    def screenshot(self) -> bytes:
        """The current frame as PNG bytes. Needs GolfEnv(render=True). Its context (trace so far,
        tick) is kept for frame_context(); this does not change the game."""
        png = base64.b64decode(self._call({"cmd": "screenshot"})["png_base64"])
        try:
            trace = json.loads(self.trace_path.read_text(encoding="utf-8")) if self.trace_path else None
        except (OSError, ValueError):
            trace = None
        snap, _ = self.state()
        ctx = {"tick": snap["tick"], "level": self.level_info.get("level"), "bugs": self._bugs,
               "ball_position": snap["ball_position"], "trace": trace}
        with _FRAMES_LOCK:
            _FRAMES.append((png, ctx))
            del _FRAMES[:-MAX_FRAME_CONTEXTS]
        return png

    def close(self) -> None:
        self._stop()

    def _stop(self) -> None:
        try:
            if self._sock:
                try:
                    self._send({"cmd": "close"})
                except OSError:
                    pass
                self._sock.close()
                self._sock = None
            if self._proc.poll() is None:
                try:
                    self._proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
        finally:
            if self._log:
                self._log.close()
                self._log = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _keep_evidence(self) -> None:
        """Save each new monitor violation with the episode's trace so far (see module docstring)."""
        found = getattr(self.monitor, "violations", None)
        if not found or len(found) <= self._evidence_seen or self.trace_path is None:
            return
        try:
            trace = json.loads(self.trace_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # no trace on disk yet: nothing to keep
        folder = OUT / "evidence"
        folder.mkdir(parents=True, exist_ok=True)
        for v in found[self._evidence_seen:]:
            shots = [s for s in trace.get("shots", []) if s["tick"] <= v["tick"]]
            name = (f"{time.strftime('%Y%m%d_%H%M%S')}_{v['rule']}_{Path(str(v.get('level'))).stem}"
                    f"_t{v['tick']}_{os.getpid()}_{id(self) % 100000}.json")
            path = folder / name
            if not path.exists():
                path.write_text(json.dumps({"violation": v, "bugs": self._bugs, "source_trace": str(self.trace_path),
                                            "trace": {**trace, "shots": shots}}, indent=1), encoding="utf-8")
        self._evidence_seen = len(found)

    # --- Wire protocol: one JSON object per line ---

    def _observers(self) -> list:
        return ([self.monitor] if self.monitor else []) + self.observers

    def _send(self, msg: dict) -> None:
        self._sock.sendall((json.dumps(msg) + "\n").encode("utf-8"))

    def _call(self, msg: dict, feed: bool = True) -> dict:
        self._send(msg)
        line = self._file.readline()
        if not line:
            raise GolfEnvError(f"Godot closed the connection; see {self._log_path}")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise GolfEnvError(reply.get("error", "unknown error"))
        if "snapshot" in reply:
            reply["snapshot"] = _floats(reply["snapshot"])
        cols = reply.pop("sample_columns", None)
        rows = reply.pop("samples", None)
        if rows is not None:
            self.last_ticks = [dict(zip(cols, _floats(r))) for r in rows]
            if feed:
                for o in self._observers():
                    o.feed(self.last_ticks)
        self.last_info = {k: v for k, v in reply.items() if k not in ("ok", "snapshot", "hash", "png_base64")}
        return reply


def _floats(v):
    """Undo the game's JSON encoding of non-finite floats ("nan", "inf", "-inf")."""
    if isinstance(v, str) and v in ("nan", "inf", "-inf"):
        return float(v)
    if isinstance(v, list):
        return [_floats(x) for x in v]
    if isinstance(v, dict):
        return {k: _floats(x) for k, x in v.items()}
    return v


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
