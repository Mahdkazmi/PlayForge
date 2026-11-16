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
        cmd += ["--", f"--control-port={port}"]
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
        """The current frame as PNG bytes. Needs GolfEnv(render=True)."""
        return base64.b64decode(self._call({"cmd": "screenshot"})["png_base64"])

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
