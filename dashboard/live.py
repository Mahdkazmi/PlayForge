"""Live Run: start, stream and stop the Mid-1 demo, and replay saved runs.

The demo itself is harness/demo_mid1.py, run unchanged as a subprocess with
--events <file>: it writes one JSON line per event (shot, violation, ...). This module
only starts it, follows that file and serves it to the page as Server-Sent Events.

- One run at a time. Events go to dashboard/recordings/<YYYYmmdd_HHMMSS>.jsonl and the
  demo's console output to the matching .log file.
- Stop sends Ctrl+Break: the demo ends the part, closes its game windows and writes
  run_end "stopped". If it has not exited after STOP_GRACE_S, the whole process tree
  (the demo and its Godot processes) is killed.
- A recording counts as complete when it ends with run_end "complete"; only complete
  recordings are offered for replay. Stopped or failed runs stay on disk, unused.
- Replay needs no game and no model: the page fetches a recording and plays it back
  with the recorded timing.
- Bug report replay (POST /api/live/replay): harness/replay_window.py shows one report's minimal
  trace in a game window, paced to the clock, with the monitor watching. It uses the same single
  run slot (one game at a time, same Stop) but writes to recordings/replays/, so it never appears
  among the Live Run recordings; run_state() says which kind is running.
"""

import asyncio
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse
from fastapi.responses import StreamingResponse

ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT / "harness"
DEMO = HARNESS / "demo_mid1.py"
DEMO_FINAL1 = HARNESS / "demo_final1.py"
DEMO_REPORTS = HARNESS / "out" / "demo_reports"  # written by demo_final1.py part 2 (git-ignored)
REPLAY = HARNESS / "replay_window.py"
REPORTS = HARNESS / "results" / "bug_reports"
RECORDINGS = Path(__file__).resolve().parent / "recordings"
# Used when $GODOT is not set: the console exe documented in CLAUDE.md §7.
DEFAULT_GODOT = "C:/Users/PC/Downloads/Godot_v4.7.2-stable_win64.exe/Godot_v4.7.2-stable_win64_console.exe"
STOP_GRACE_S = 10.0
CLEAN_SHOTS = 2  # Part 3 (clean game) in the live demo: 2 shots instead of the script's default 5, to keep the run short
NAME_RE = re.compile(r"^\d{8}_\d{6}\.jsonl$")
REPLAY_RE = re.compile(r"^replay_\d{8}_\d{6}\.jsonl$")
REPLAYS = Path(__file__).resolve().parent / "recordings" / "replays"

sys.path.insert(0, str(HARNESS))
import llm  # noqa: E402  (constants only: Ollama URL, model, keep-alive)

router = APIRouter(prefix="/api/live")


PICK_BUGS = ["hole_offset", "fast_wall_shot", "wall_gap", "sprite_offset", "ball_invisible", "clean"]  # = demo_final1.py
PICK_SEEDS = [12346, 12347, 12348, 12349, 12350]
WINDOW_ENV = "PLAYFORGE_WINDOW"  # = golf_env.WINDOW_ENV
GAME_W, GAME_H = 1280, 720


REPLAY_WINDOW_ENV = "PLAYFORGE_REPLAY_WINDOW"  # read by demo_final1.py for its replay part
OFF_SCREEN = "-3000,304"  # left of the main screen, where no monitor is


def _work_area():
    import ctypes
    import ctypes.wintypes as wt
    r = wt.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
    return r


def demo_window(show: bool = True) -> str:
    """Where the agents' game windows of dashboard runs open (top-left of the game area, screen pixels).
    show=False (the default for demo runs): off the screen. On a projector the agents' games are a blur (they play
    at ~16x speed, as in the evaluation) and a 1280x720 window would cover the page; off-screen windows render the
    same frames (checked 2026-12-01: the inspector's screenshots are pixel-identical). show=True: $PLAYFORGE_WINDOW,
    else the bottom-right corner of the main screen. Size stays 1280x720 (see golf_env.window_position)."""
    if not show:
        return OFF_SCREEN
    if os.environ.get(WINDOW_ENV, "").strip():
        return os.environ[WINDOW_ENV].strip()
    try:
        r = _work_area()
        return f"{max(r.left, r.right - GAME_W - 8)},{max(r.top + 32, r.bottom - GAME_H - 8)}"
    except (AttributeError, OSError):
        return ""


def replay_window_at() -> str:
    """Replays (the bug camera) open in the middle of the main screen, on top: the moment the panel sees the bug."""
    try:
        r = _work_area()
        return f"{max(r.left, (r.left + r.right - GAME_W) // 2)},{max(r.top + 32, (r.top + r.bottom - GAME_H) // 2 + 16)}"
    except (AttributeError, OSError):
        return ""


class Run:
    def __init__(self, proc: subprocess.Popen, name: str, log, kind: str = "demo"):
        self.proc, self.name, self.log, self.kind = proc, name, log, kind
        self.started = datetime.now().isoformat(timespec="seconds")
        self.stopping = False

    @property
    def events(self) -> Path:
        return (REPLAYS if self.kind == "replay" else RECORDINGS) / self.name

    def running(self) -> bool:
        return self.proc.poll() is None


LOCK = threading.Lock()
RUN: Run | None = None


# --- Checks -----------------------------------------------------------------

def ollama_url() -> str:
    return (os.environ.get("OLLAMA_URL") or llm.DEFAULT_OLLAMA_URL).rstrip("/")


def model_name() -> str:
    return os.environ.get("OLLAMA_MODEL") or llm.DEFAULT_OLLAMA_MODEL


def _get_json(path: str, timeout: float = 3.0):
    with urllib.request.urlopen(ollama_url() + path, timeout=timeout) as r:
        return json.loads(r.read())


def godot_path() -> tuple[str | None, str]:
    env = os.environ.get("GODOT")
    if env and Path(env).exists():
        return env, "GODOT environment variable"
    if Path(DEFAULT_GODOT).exists():
        return DEFAULT_GODOT, "default path (GODOT not set)"
    return None, "not found: set GODOT to the Godot 4.7.2 console exe"


def last_event(path: Path) -> dict | None:
    try:
        lines = path.read_text(encoding="utf-8").strip().splitlines()
        return json.loads(lines[-1]) if lines else None
    except (OSError, ValueError):
        return None


def run_state() -> dict:
    run = RUN
    if run is None:
        return {"running": False}
    end = last_event(run.events)
    status = "running" if run.running() else (end.get("status") if end and end.get("type") == "run_end" else "failed")
    end_status = status if status != "running" else None
    if run.kind == "replay" and end and end.get("type") == "replay_end":
        end_status = end.get("status")
    return {"running": run.running(), "name": run.name, "started": run.started, "kind": run.kind,
            "status": status if run.kind in ("demo", "final1") else ("running" if run.running() else end_status or "failed")}


@router.get("/status")
def status():
    out = {"ollama": {"ok": False}, "model": {"name": model_name(), "loaded": False}, "run": run_state()}
    try:
        out["ollama"] = {"ok": True, "version": _get_json("/api/version").get("version"), "url": ollama_url()}
        loaded = [m.get("name") or m.get("model") for m in _get_json("/api/ps").get("models", [])]
        out["model"]["loaded"] = model_name() in loaded
    except (OSError, ValueError) as e:
        out["ollama"] = {"ok": False, "error": f"not reachable at {ollama_url()} ({e.__class__.__name__}); run: ollama serve"}
    path, how = godot_path()
    out["godot"] = {"ok": path is not None, "path": path, "source": how}
    return out


@router.post("/warmup")
def warmup():
    """One small model call, so the first Explorer shot doesn't wait for the model to load."""
    body = {"model": model_name(), "prompt": "Reply with OK.", "stream": False, "think": False,
            "keep_alive": llm.OLLAMA_KEEP_ALIVE, "options": {"num_predict": 8}}
    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(ollama_url() + "/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise HTTPException(502, f"Ollama error {e.code}: {e.read().decode(errors='replace')[:200]}")
    except (OSError, ValueError) as e:
        raise HTTPException(503, f"Ollama not reachable: {e}")
    return {"ok": True, "model": model_name(), "seconds": round(time.perf_counter() - t0, 1)}


# --- Run control --------------------------------------------------------------

@router.post("/start")
def start(body: dict | None = Body(default=None)):
    """Start a demo: {"demo": "final1"} runs harness/demo_final1.py; {"demo": "pick", "bug": ..., "seed": ...} runs it
    on the panel's choice (a condition and seed of the evaluation); no body (or "mid1") the Mid-1 demo."""
    global RUN
    which = (body or {}).get("demo", "mid1")
    if which not in ("mid1", "final1", "pick"):
        raise HTTPException(400, "unknown demo")
    show_games = bool((body or {}).get("show_games", False))
    pick = []
    if which == "pick":
        bug, seed = str((body or {}).get("bug", "")), (body or {}).get("seed")
        if bug not in PICK_BUGS or seed not in PICK_SEEDS:
            raise HTTPException(400, f"pick one of {PICK_BUGS} and a seed of {PICK_SEEDS}")
        pick = ["--pick", bug, "--seed", str(seed)]
    with LOCK:
        if RUN is not None and RUN.running():
            raise HTTPException(409, "a live run is already in progress")
        godot, how = godot_path()
        if godot is None:
            raise HTTPException(400, f"Godot {how}")
        try:
            _get_json("/api/version")
        except (OSError, ValueError):
            raise HTTPException(400, f"Ollama is not reachable at {ollama_url()}: start it with 'ollama serve'")
        if RUN is not None and not RUN.log.closed:
            RUN.log.close()
        RECORDINGS.mkdir(exist_ok=True)
        name = datetime.now().strftime("%Y%m%d_%H%M%S") + ".jsonl"
        log = open(RECORDINGS / name.replace(".jsonl", ".log"), "w", encoding="utf-8")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        cmd = ([sys.executable, "-u", str(DEMO_FINAL1), "--events", str(RECORDINGS / name), *pick] if which in ("final1", "pick") else
               [sys.executable, "-u", str(DEMO), "--clean-shots", str(CLEAN_SHOTS), "--events", str(RECORDINGS / name)])
        proc = subprocess.Popen(
            cmd,
            cwd=str(HARNESS), stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
            env={**os.environ, "GODOT": godot, "PYTHONIOENCODING": "utf-8",
                 WINDOW_ENV: demo_window(show_games or which == "mid1"), REPLAY_WINDOW_ENV: replay_window_at()})
        RUN = Run(proc, name, log, kind="final1" if which in ("final1", "pick") else "demo")
        return {"ok": True, "name": name, "demo": which}


@router.post("/replay")
def replay(body: dict):
    """Replay one bug report in a game window: {"report": <folder name>, "speed": 1.0}."""
    global RUN
    rid, speed = str(body.get("report", "")), body.get("speed", 1.0)
    folder = REPORTS / rid
    if (not re.fullmatch(r"[0-9]{8}_[0-9]{6}_[a-z0-9_]+", rid) or folder.parent != REPORTS
            or not (folder / "report.json").exists() or not (folder / "minimal_trace.json").exists()):
        raise HTTPException(404, "no such report")
    try:
        speed = min(2.0, max(0.1, float(speed)))
    except (TypeError, ValueError):
        raise HTTPException(400, "bad speed")
    rep = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    with LOCK:
        if RUN is not None and RUN.running():
            raise HTTPException(409, "the game is busy: a live run or another replay is in progress")
        godot, how = godot_path()
        if godot is None:
            raise HTTPException(400, f"Godot {how}")
        if RUN is not None and not RUN.log.closed:
            RUN.log.close()
        REPLAYS.mkdir(parents=True, exist_ok=True)
        name = "replay_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".jsonl"
        log = open(REPLAYS / name.replace(".jsonl", ".log"), "w", encoding="utf-8")
        cmd = [sys.executable, "-u", str(REPLAY), str(folder / "minimal_trace.json"), "--speed", str(speed),
               "--events", str(REPLAYS / name)]
        for b in rep.get("bugs") or []:
            cmd += ["--bug", b]
        if body.get("camera", True):  # bug camera for the projector (replay_window.py --camera); drawing and pacing only
            cmd += ["--camera", "--report", str(folder / "report.json")]
        if rep.get("rule"):  # rule report: stop a few seconds after the rule fires; say if it is the report's tick
            cmd += ["--expect-rule", rep["rule"], "--hold", "3"]
            if rep.get("violation_tick") is not None:
                cmd += ["--expect-tick", str(rep["violation_tick"])]
        else:  # visual report: show the ball for a while
            cmd += ["--hold", "6"]
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        proc = subprocess.Popen(cmd, cwd=str(HARNESS), stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
                                env={**os.environ, "GODOT": godot, "PYTHONIOENCODING": "utf-8", WINDOW_ENV: replay_window_at()})
        RUN = Run(proc, name, log, kind="replay")
        return {"ok": True, "name": name}


def stop_run() -> str:
    run = RUN
    if run is None or not run.running():
        return "not running"
    run.stopping = True
    try:
        if os.name == "nt":
            os.kill(run.proc.pid, signal.CTRL_BREAK_EVENT)
        else:
            run.proc.send_signal(signal.SIGINT)
        run.proc.wait(timeout=STOP_GRACE_S)
        how = "stopped"
    except (subprocess.TimeoutExpired, OSError):
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(run.proc.pid)], capture_output=True)
        else:
            run.proc.kill()
        run.proc.wait(timeout=10)
        how = "killed"
    if not run.log.closed:
        run.log.close()
    try:  # a killed demo cannot release the page it kept on top of its game windows (demo_windows.py): do it here
        import demo_windows
        demo_windows.pin_page(False)
    except (ImportError, OSError):
        pass
    return how


@router.post("/stop")
def stop():
    with LOCK:
        return {"ok": True, "result": stop_run()}


@router.get("/stream")
async def stream(name: str | None = None):
    """Server-Sent Events: every line of the run's event file, from the start, then new
    lines as they are written; a final 'end' event when the run has finished."""
    run = RUN
    if name is None:
        if run is None:
            raise HTTPException(404, "no live run")
        name = run.name
    if NAME_RE.match(name):
        path = RECORDINGS / name
    elif REPLAY_RE.match(name):
        path = REPLAYS / name
    else:
        raise HTTPException(400, "bad name")

    async def gen():
        pos, buf, idle = 0, "", 0.0
        while True:
            chunk = ""
            if path.exists():
                with open(path, encoding="utf-8") as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
            if chunk:
                buf += chunk
                *lines, buf = buf.split("\n")
                for line in lines:
                    if line.strip():
                        yield f"data: {line}\n\n"
                idle = 0.0
                continue
            current = RUN
            finished = current is None or current.name != name or not current.running()
            if finished:
                yield f"event: end\ndata: {json.dumps(run_state())}\n\n"
                return
            await asyncio.sleep(0.1)
            idle += 0.1
            if idle >= 15:
                idle = 0.0
                yield ": keep-alive\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --- Recordings ----------------------------------------------------------------

def _summary(path: Path) -> dict | None:
    try:
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return None
    if not events or events[-1].get("type") != "run_end" or events[-1].get("status") != "complete":
        return None
    first = next((e for e in events if e["type"] == "run_start"), {})
    summ = next((e for e in events if e["type"] == "summary"), {})
    return {"name": path.name, "demo": first.get("demo", "mid1"), "recorded": first.get("recorded"), "seconds": summ.get("seconds"),
            "results": summ.get("results", []), "events": len(events)}


@router.get("/recordings")
def recordings():
    if not RECORDINGS.exists():
        return []
    current = RUN.name if RUN is not None and RUN.running() else None
    out = [s for p in sorted(RECORDINGS.glob("*.jsonl"), reverse=True)
           if p.name != current and NAME_RE.match(p.name) and (s := _summary(p))]
    return out


@router.get("/recordings/{name}")
def recording(name: str):
    if not NAME_RE.match(name) or not (RECORDINGS / name).exists():
        raise HTTPException(404, "no such recording")
    if _summary(RECORDINGS / name) is None:
        raise HTTPException(409, "that run did not complete")
    return [json.loads(line) for line in (RECORDINGS / name).read_text(encoding="utf-8").splitlines() if line.strip()]


@router.get("/demo-report/{folder}/{name}")
def demo_report_file(folder: str, name: str):
    """Files of a report made during the Final-1 demo (part 2)."""
    d = DEMO_REPORTS / folder
    if (not re.fullmatch(r"[0-9]{8}_[0-9]{6}_[a-z0-9_]+", folder) or d.parent != DEMO_REPORTS
            or name not in ("evidence.png", "report.md", "report.json", "minimal_trace.json") or not (d / name).exists()):
        raise HTTPException(404, "no such file")
    return FileResponse(d / name)


def shutdown() -> None:
    """Called when the dashboard stops: don't leave a demo or game windows running."""
    with LOCK:
        stop_run()
