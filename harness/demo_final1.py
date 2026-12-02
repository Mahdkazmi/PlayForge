"""Final-1 live demo: the Coordinator, bug reports, replay, the vision inspector and the clean game.

    python harness/demo_final1.py [--parts 1,2,3,4,5] [--events FILE] [--godot PATH]
    python harness/demo_final1.py --pick BUG --seed SEED [--events FILE]     (the panel's choice)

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

--pick BUG --seed SEED: the panel's choice. The Coordinator (UCB1) on any condition of the evaluation
(hole_offset, fast_wall_shot, wall_gap, sprite_offset, ball_invisible, clean) with any of its seeds and
the evaluation's full 180 s budget (60 s for the clean game). A caught rule bug then becomes a bug
report and is replayed (parts 2 and 3, as above); a miss is shown as a miss.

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
import demo_windows  # noqa: E402
import inspector as inspector_mod  # noqa: E402
import replay_window  # noqa: E402
from golf_env import OUT  # noqa: E402
from inspector_check import crop_around  # noqa: E402

HOLD_S = 3.0  # seconds the game windows stay up after a catch
PAUSE_S = {2: 8.0}  # seconds the page keeps a finished part on screen before the next starts (default 4)
PARTS = {
    1: {"kind": "coord", "title": "The Coordinator finds a rule bug", "bug": "hole_offset", "seed": 12347, "budget": 180.0,
        "what": "UCB1 splits a 180 s budget between three agents; the Invariant Monitor catches hole_offset."},
    2: {"kind": "report", "title": "The catch becomes a bug report",
        "what": "Confirm, minimise to the fewest shots, 3 exact replays, a control without the bug, noise."},
    3: {"kind": "replay", "title": "The report replayed in the game",
        "what": "One window, real time: the monitor must fire on the report's exact tick."},
    4: {"kind": "coord", "title": "The vision inspector finds a visual bug", "bug": "sprite_offset", "seed": 12346, "budget": 180.0,
        "what": "sprite_offset: the ball is drawn away from where the physics puts it. No rule can see it."},
    5: {"kind": "coord", "title": "The clean game: no false alarms", "bug": None, "seed": 12346, "budget": 30.0,
        "what": "No bug planted: nothing should fire."},
}
# The panel's choice (--pick): the conditions and seeds of the evaluation (CLAUDE.md §6j/§6k), nothing else.
PICK_BUGS = ["hole_offset", "fast_wall_shot", "wall_gap", "sprite_offset", "ball_invisible", "clean"]
PICK_SEEDS = [12346, 12347, 12348, 12349, 12350]
CLEAN_PICK_BUDGET = 60.0


def pick_parts(bug: str, seed: int) -> dict:
    rules, _anomalies, _visual = coordinator.answer_key()
    clean = bug == "clean"
    parts = {1: {"kind": "coord", "title": "The Coordinator on the panel's choice", "bug": None if clean else bug, "seed": seed,
                 "budget": CLEAN_PICK_BUDGET if clean else 180.0,
                 "what": (f"No bug planted, seed {seed}, {CLEAN_PICK_BUDGET:.0f} s: nothing should fire." if clean else
                          f"{bug}, seed {seed}, the full 180 s budget of the evaluation.")}}
    if bug in rules:
        parts[2] = {**PARTS[2], "what": "If caught: " + PARTS[2]["what"][0].lower() + PARTS[2]["what"][1:]}
        parts[3] = dict(PARTS[3])
    return parts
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
    import os
    agents_at = os.environ.get("PLAYFORGE_WINDOW")
    if os.environ.get("PLAYFORGE_REPLAY_WINDOW"):  # the dashboard: replay on top in the middle, agents' games stay off-screen
        os.environ["PLAYFORGE_WINDOW"] = os.environ["PLAYFORGE_REPLAY_WINDOW"]
    try:
        replay_window.replay(trace, rep["bugs"], 1.0, rep["rule"], rep.get("violation_tick"), 3.0, EV, godot,
                             camera=True, report=rep)  # bug camera: overlay, zoom, slow motion (drawing and pacing only)
    finally:
        if agents_at is None:
            os.environ.pop("PLAYFORGE_WINDOW", None)
        else:
            os.environ["PLAYFORGE_WINDOW"] = agents_at


def main() -> None:
    global EV
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parts", default="1,2,3,4,5")
    ap.add_argument("--events", default=None)
    ap.add_argument("--godot", default=None)
    ap.add_argument("--pick", default=None, choices=PICK_BUGS, help="the panel's choice: run this condition (with --seed)")
    ap.add_argument("--seed", type=int, default=None, choices=PICK_SEEDS)
    args = ap.parse_args()
    if args.pick and args.seed is None:
        ap.error("--pick needs --seed")
    EV = Events(args.events)
    if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl+Break from the dashboard's Stop button
        def _stop(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGBREAK, _stop)
    plan = pick_parts(args.pick, args.seed) if args.pick else PARTS
    parts = list(plan) if args.pick else [int(x) for x in args.parts.split(",") if x.strip()]
    EV.emit("run_start", demo="pick" if args.pick else "final1", recorded=time.strftime("%Y-%m-%d %H:%M:%S"), parts=parts,
            titles={k: plan[k]["title"] for k in parts},
            plan=[[k, plan[k]["kind"], plan[k]["title"], plan[k]["what"]] for k in parts],
            **({"pick": {"bug": args.pick, "seed": args.seed}} if args.pick else {}))
    results, folder, caught_rule = [], None, None
    status = "complete"
    import os
    hidden = (os.environ.get("PLAYFORGE_WINDOW", "").split(",") + [""])[0].lstrip("-").isdigit() and         int(os.environ["PLAYFORGE_WINDOW"].split(",")[0]) <= -1300  # agents' games off-screen (the dashboard's default)
    pin = demo_windows.pinned_page(hidden)  # their windows open behind the page instead of flashing on it
    pin.__enter__()
    try:
        for k in parts:
            p = plan[k]
            EV.part = k
            if p["kind"] in ("report", "replay") and args.pick and caught_rule is None:
                EV.emit("part_skip", title=p["title"], reason="nothing to report: the rule bug was not caught in the budget")
                results.append({"part": k, "title": p["title"], "ok": None, "skipped": True})
                continue
            EV.emit("part_start", title=p["title"], role=p["kind"], **{x: p[x] for x in ("bug", "seed", "budget") if x in p})
            t0 = time.perf_counter()
            if p["kind"] == "coord":
                out = coordinator_part(p, args.godot)
                ok = bool(out["caught"]) if p["bug"] else not any(v["class"] == "unexplained" for v in out.get("violations", []))
                if out["caught"] and out["caught"]["finding"][0] == "rule":
                    caught_rule = out["caught"]["finding"][1]
                results.append({"part": k, "title": p["title"], "ok": ok, **({"caught_s": out["caught"]["seconds"]} if out["caught"] else {})})
            elif p["kind"] == "report":
                folder = report_part(caught_rule or "hole_mismatch", args.godot)
                results.append({"part": k, "title": p["title"], "ok": folder is not None})
            elif p["kind"] == "replay":
                if folder is None:
                    found = sorted(DEMO_REPORTS.glob(f"*_{caught_rule or 'hole_mismatch'}_*"), key=lambda f: f.stat().st_mtime)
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
    finally:
        pin.__exit__(None, None, None)
    EV.part = None
    EV.emit("summary", results=results, seconds=round(time.perf_counter() - EV.t0, 1))
    EV.emit("run_end", status=status)


if __name__ == "__main__":
    main()
