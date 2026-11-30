"""Final-1 live demo: the Coordinator, bug reports, replay, the vision inspector and the clean game.

    python harness/demo_final1.py [--parts 1,2,3,4,5] [--events FILE] [--godot PATH]

Needs Godot ($GODOT) and Ollama with qwen3-vl:4b (parts 4-5 use the vision inspector). About 4-5 min.

1. Coordinator (UCB1) on hole_offset, seed 12347, game windows open: each round streamed (which agent,
   the UCB scores behind the choice, what it added); stops a few seconds after the catch.
2. Bug report from that catch (bug_report.build): confirm, minimise, 3 exact replays, control, noise.
   Written to harness/out/demo_reports/ (git-ignored), so rehearsals never add to results/bug_reports/.
3. That report replayed in a game window in real time (replay_window.replay); the monitor must fire
   on the report's tick.
4. Coordinator (UCB1) on sprite_offset, seed 12346: the inspector's zoomed view, where the model sees the
   ball and where the physics puts it; stops after the catch.
5. Coordinator (UCB1) on the clean game, seed 12346, 30 s of budget: no rule violation expected.

Honesty: parts 1, 4 and 5 run coordinator.run() itself, the frozen evaluation code (tag
final1-agents-frozen), unchanged. The demo only wraps the functions run() calls (choose, reward_of,
team_state, Inspector.look) to report what happens, and ends a part early after the catch (the
evaluation always spends the full 180 s; the page says so). Seeds are the evaluation's.

--events FILE writes one JSON line per event for the dashboard's Live Run tab. Ctrl+Break stops cleanly.
"""

import argparse
import base64
import json
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bug_report  # noqa: E402
import coordinator  # noqa: E402
import inspector as inspector_mod  # noqa: E402
import replay_window  # noqa: E402
from golf_env import OUT  # noqa: E402
from inspector_check import crop_around  # noqa: E402

HOLD_S = 3.0  # seconds the game windows stay up after a catch
PAUSE_S = {2: 8.0}  # seconds the page keeps a finished part on screen before the next starts (default 4)
PARTS = {
    1: {"title": "The Coordinator finds a rule bug", "bug": "hole_offset", "seed": 12347, "budget": 180.0},
    2: {"title": "The catch becomes a bug report"},
    3: {"title": "The report replayed in the game"},
    4: {"title": "The vision inspector finds a visual bug", "bug": "sprite_offset", "seed": 12346, "budget": 180.0},
    5: {"title": "The clean game: no false alarms", "bug": None, "seed": 12346, "budget": 30.0},
}
DEMO_REPORTS = OUT / "demo_reports"


class Events:
    def __init__(self, path: str | None):
        self.f = open(path, "w", encoding="utf-8") if path else None
        self.t0 = time.perf_counter()
        self.part = None

    def emit(self, kind: str, **data) -> None:
        line = {"t": round(time.perf_counter() - self.t0, 3), "type": kind, "part": self.part, **data}
        if self.f:
            self.f.write(json.dumps(line) + "\n")
            self.f.flush()
        if kind not in ("look",):  # the look event carries an image; keep the console readable
            print(json.dumps(line)[:240], flush=True)


EV = Events(None)


class PartDone(Exception):
    """Raised from inside coordinator.run() to end a part early, after the catch has been shown."""


# --- Watching coordinator.run() without changing it ---------------------------------------------

class Watch:
    def __init__(self, condition: str):
        rules, _anomalies, visual = coordinator.answer_key()
        self.expected = ("rule", rules[condition]) if condition in rules else (("model", None) if condition in visual else None)
        self.round, self.spent, self.team, self.caught = 0, 0.0, None, None

    def install(self):
        orig_choose, orig_reward, orig_state, orig_look = (coordinator.choose, coordinator.reward_of,
                                                           coordinator.team_state, inspector_mod.Inspector.look)
        self.restore = lambda: (setattr(coordinator, "choose", orig_choose), setattr(coordinator, "reward_of", orig_reward),
                                setattr(coordinator, "team_state", orig_state), setattr(inspector_mod.Inspector, "look", orig_look))
        w = self

        def choose(policy, available, stats, turn):
            arm, ucb = orig_choose(policy, available, stats, turn)
            w.round += 1
            EV.emit("round_start", round=w.round, arm=arm, ucb=ucb, available=list(available),
                    tried={a: stats[a]["n"] for a in available},
                    mean={a: round(stats[a]["reward"] / stats[a]["n"], 3) for a in available if stats[a]["n"]})
            return arm, ucb

        def team_state(team, insp):
            w.team = team
            return orig_state(team, insp)

        def reward_of(before, after, cost):
            reward, new = orig_reward(before, after, cost)
            w.spent += cost
            cov = w.team.combined_coverage() if w.team else {}
            found = None
            if w.caught is None and w.expected:
                found = next((f for f in after["found"] if f[0] == w.expected[0]
                              and (w.expected[1] is None or f[1] == w.expected[1])), None)
            EV.emit("round_end", round=w.round, cost=round(cost, 2), spent=round(w.spent, 1), reward=reward, new=new,
                    coverage=cov)
            if found:
                w.caught = {"seconds": round(w.spent, 1), "round": w.round, "finding": list(found)}
                EV.emit("catch", **w.caught, violations=_violations(w.team))
                time.sleep(HOLD_S)
                raise PartDone()
            return reward, new

        def look(self_insp, frame):
            n = len(self_insp.looks)
            png, to_game = crop_around(frame["png"], frame["ball"], n)  # the same zoomed view look() will send
            EV.emit("look_start", round=w.round, agent=frame["agent"], level=frame["level"])
            rec = orig_look(self_insp, frame)
            (gx0, gy0), (gx1, gy1) = to_game(0, 0), to_game(1000, 1000)
            norm = lambda p: [round((p[0] - gx0) / (gx1 - gx0), 4), round((p[1] - gy0) / (gy1 - gy0), 4)] if p else None
            EV.emit("look", round=w.round, agent=frame["agent"], level=frame["level"], seconds=rec.get("seconds"),
                    crop="data:image/png;base64," + base64.b64encode(png).decode(), ball=frame["ball"], seen=rec.get("seen"),
                    ball_xy=norm(frame["ball"]), seen_xy=norm(rec.get("seen")), off_px=rec.get("off_px"),
                    suspicion=rec.get("suspicion"), error=rec.get("error"))
            return rec

        coordinator.choose, coordinator.reward_of, coordinator.team_state = choose, reward_of, team_state
        inspector_mod.Inspector.look = look


def _violations(team) -> list:
    out = []
    for v in team.violations() if team else []:
        x, y = v["snapshot"]["ball_position"]
        out.append({"rule": v["rule"], "level": v["level"], "agent": v["agent"], "tick": v["tick"],
                    "position": [round(x, 1), round(y, 1)], "explanation": v["explanation"]})
    return out


def coordinator_part(p: dict, godot) -> dict:
    bugs = [p["bug"]] if p["bug"] else []
    w = Watch(p["bug"] or "clean")
    w.install()
    EV.emit("coordinator_start", bug=p["bug"] or "clean", seed=p["seed"], budget=p["budget"], policy="ucb1",
            arms=list(coordinator.DEFAULT_ARMS), expected=list(w.expected) if w.expected else None)
    result = None
    try:
        result = coordinator.run(p["seed"], bugs, p["budget"], "ucb1", godot=godot,
                                 log=lambda m: print("   " + str(m), flush=True))
    except PartDone:
        pass
    finally:
        w.restore()
    out = {"caught": w.caught, "rounds": w.round, "spent": round(w.spent, 1)}
    if result is not None:  # ran to the end of its budget (the clean part)
        out.update(violations=result["violations"], suspicions=result["suspicions"],
                   coverage=result["combined_coverage"], inspector_looks=result["inspector_looks"])
    EV.emit("coordinator_end", **out)
    return out


def report_part(rule: str, godot) -> Path | None:
    files = sorted((OUT / "evidence").glob(f"*_{rule}_*.json"), key=lambda f: f.stat().st_mtime)
    if not files:
        EV.emit("report_error", message=f"no evidence for {rule}")
        return None
    bug_report.REPORTS = DEMO_REPORTS  # rehearsals never write into results/bug_reports/

    def log(msg):
        msg = str(msg)
        print("   " + msg, flush=True)
        EV.emit("report_step", text=msg.strip())

    folder = bug_report.build(files[-1], trials=10, screenshot=True, godot=godot, log=log)
    rep = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    EV.emit("report_done", folder=folder.name, report=rep)
    return folder


def replay_part(folder: Path, godot) -> None:
    rep = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    trace = json.loads((folder / "minimal_trace.json").read_text(encoding="utf-8"))
    replay_window.replay(trace, rep["bugs"], 1.0, rep["rule"], rep.get("violation_tick"), 3.0, EV, godot)


def main() -> None:
    global EV
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parts", default="1,2,3,4,5")
    ap.add_argument("--events", default=None)
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    EV = Events(args.events)
    if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl+Break from the dashboard's Stop button
        def _stop(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGBREAK, _stop)
    parts = [int(x) for x in args.parts.split(",") if x.strip()]
    EV.emit("run_start", demo="final1", recorded=time.strftime("%Y-%m-%d %H:%M:%S"), parts=parts,
            titles={k: PARTS[k]["title"] for k in parts})
    results, folder = [], None
    status = "complete"
    try:
        for k in parts:
            p = PARTS[k]
            EV.part = k
            EV.emit("part_start", title=p["title"], **{x: p[x] for x in ("bug", "seed", "budget") if x in p})
            t0 = time.perf_counter()
            if k in (1, 4, 5):
                out = coordinator_part(p, args.godot)
                ok = bool(out["caught"]) if p["bug"] else not any(v["class"] == "unexplained" for v in out.get("violations", []))
                results.append({"part": k, "title": p["title"], "ok": ok, **({"caught_s": out["caught"]["seconds"]} if out["caught"] else {})})
            elif k == 2:
                folder = report_part("hole_mismatch", args.godot)
                results.append({"part": k, "title": p["title"], "ok": folder is not None})
            elif k == 3:
                if folder is None:
                    found = sorted(DEMO_REPORTS.glob("*_hole_mismatch_*"), key=lambda f: f.stat().st_mtime)
                    folder = found[-1] if found else None
                if folder is None:
                    EV.emit("replay_end", status="skipped", fired=False, tick=None, same_tick=None, violations=0)
                    results.append({"part": k, "title": p["title"], "ok": False})
                else:
                    replay_part(folder, args.godot)
                    results.append({"part": k, "title": p["title"], "ok": True})
            EV.emit("part_end", seconds=round(time.perf_counter() - t0, 1))
            if k != parts[-1]:
                time.sleep(PAUSE_S.get(k, 4.0))  # time to look at the result and explain it
    except KeyboardInterrupt:
        status = "stopped"
    EV.part = None
    EV.emit("summary", results=results, seconds=round(time.perf_counter() - EV.t0, 1))
    EV.emit("run_end", status=status)


if __name__ == "__main__":
    main()
