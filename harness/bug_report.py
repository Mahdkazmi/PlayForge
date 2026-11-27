"""Turn a caught bug into a bug report a developer can act on.

    python harness/bug_report.py <evidence.json> [--trials 10] [--no-screenshot]
    python harness/bug_report.py --latest [--rule out_of_bounds]

Input: an evidence file saved by GolfEnv the moment the Invariant Monitor flagged a rule
(harness/out/evidence/): the rule, the tick, and the shots played on that level up to then.
Output: results/bug_reports/<name>/ with report.md (for people), report.json (for tools),
minimal_trace.json (replay it with monitor_trace.py) and evidence.png (the moment of the bug).

Steps:
1. Confirm: replay the recorded shots exactly (same ticks, fresh game) and check the rule fires.
2. Minimise: delta debugging (ddmin) over the shots. A shot keeps its timing: "at rest" if the
   ball was asleep when it was fired, otherwise "N ticks after the previous shot". A subset
   counts if the same rule still fires on the same level. Result: a shortest sequence from
   which no single shot can be dropped.
3. Check the minimal trace: record it, then replay it exactly 3 times in fresh games; the rule
   must fire on the same tick every time (deterministic).
4. Robustness: replay the minimal sequence with small random changes to every shot's angle and
   power, at three noise levels; report how often the rule still fires. A bug that survives
   noise is easy for a developer to hit; one that does not needs the exact input.
5. Screenshot: replay the minimal trace in a window, stop on the tick of the violation and save
   the frame with the ball's physics position marked.

No AI: every step is a replay checked by the same monitor rules. Needs the game ($GODOT) and
Pillow (screenshot only).
"""

import argparse
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from golf_env import HARNESS, OUT, GolfEnv  # noqa: E402
from invariant_monitor import InvariantMonitor  # noqa: E402

REPORTS = HARNESS / "results" / "bug_reports"
SCRATCH = OUT / "bug_report_scratch"
NOISE = [("small", 0.5, 0.01), ("medium", 2.0, 0.04), ("large", 5.0, 0.10)]  # (name, +-degrees, +-power fraction)
MAX_TESTS = 300


class Replayer:
    """Plays shot sequences in fresh headless games and says whether the target rule fired."""

    def __init__(self, seed: int, level: str, bugs: list[str], rule: str, godot=None):
        self.seed, self.level, self.bugs, self.rule, self.godot = seed, level, bugs, rule, godot
        self.tests = 0

    def _fired(self, monitor) -> dict | None:
        return next((v for v in monitor.violations if v["rule"] == self.rule), None)

    def exact(self, shots: list[dict], start=None, render=False, stop_tick=None, record=None):
        """Fire each shot on its recorded tick, from the level start or a placed start state.
        Returns (first matching violation or None, info); info["states"] has the ball's state just
        before each shot. With stop_tick the game stops on that tick (screenshot if render)."""
        monitor = InvariantMonitor()
        labels, states, png = [], [], None
        with GolfEnv(godot=self.godot, bugs=self.bugs, monitor=monitor, render=render) as env:
            obs = env.reset(seed=self.seed, level=self.level, trace_path=record or SCRATCH / "exact.json")
            if start:
                obs, _ = env.place(start["x"], start["y"], start["vx"], start["vy"])
            for s in sorted(shots, key=lambda s: s["tick"]):
                if s.get("phase", "idle") != "idle":
                    raise SystemExit("only idle-phase shots are supported (all hook shots are)")
                if s["tick"] - 1 > obs["tick"]:
                    obs, _ = env.step({"type": "wait", "ticks": s["tick"] - 1 - obs["tick"]})
                labels.append(bool(obs["ball_sleeping"]))  # was the ball at rest when this shot was fired?
                (x, y), (vx, vy) = obs["ball_position"], obs["ball_velocity"]
                states.append({"x": x, "y": y, "vx": 0.0 if labels[-1] else vx, "vy": 0.0 if labels[-1] else vy})
                obs, _ = env.step({"type": "shoot", "angle": s["angle_degrees"], "power": s["power"]})
            if stop_tick is not None:
                if stop_tick > obs["tick"]:
                    obs, _ = env.step({"type": "wait", "ticks": stop_tick - obs["tick"]})
                if render:
                    png = env.screenshot()
            else:
                env.wait_until_rest()
            ball = obs["ball_position"]
        return self._fired(monitor), {"labels": labels, "states": states, "png": png, "ball": ball,
                                      "level_info": env.level_info}

    def relative(self, seq: list[dict], start=None, record=None) -> dict | None:
        """Play shots by timing ("now", "rest", or "gap" ticks after the previous shot), from the
        level start or a placed start state; stop as soon as the rule fires. Returns the first
        matching violation or None."""
        self.tests += 1
        monitor = InvariantMonitor()
        with GolfEnv(godot=self.godot, bugs=self.bugs, monitor=monitor) as env:
            obs = env.reset(seed=self.seed, level=self.level, trace_path=record or SCRATCH / "relative.json")
            if start:
                obs, _ = env.place(start["x"], start["y"], start["vx"], start["vy"])
            last_shot = obs["tick"]
            for s in seq:
                if obs["in_hole"]:
                    break  # level over: later shots would be refused
                if s["when"] == "rest":
                    obs, _ = env.wait_until_rest()
                    if obs["in_hole"]:
                        break
                elif s["when"] == "gap" and last_shot + s["gap"] - 1 > obs["tick"]:
                    obs, _ = env.step({"type": "wait", "ticks": last_shot + s["gap"] - 1 - obs["tick"]})
                before = obs["tick"]
                obs, _ = env.step({"type": "shoot", "angle": s["angle"], "power": s["power"]})
                last_shot = before + 1  # an idle-phase shot is recorded on the next tick
                if self._fired(monitor):
                    break
            if not self._fired(monitor):
                env.wait_until_rest()
        return self._fired(monitor)


def ddmin(items: list, test) -> list:
    """Zeller's delta debugging: a 1-minimal subsequence of items for which test() is True."""
    n = 2
    while len(items) >= 2:
        chunk = len(items) / n
        parts = [items[round(i * chunk):round((i + 1) * chunk)] for i in range(n)]
        for p in parts:  # one part alone
            if test(p):
                items, n = p, 2
                break
        else:
            for i in range(n):  # everything except one part
                rest = [x for j, p in enumerate(parts) if j != i for x in p]
                if test(rest):
                    items, n = rest, max(n - 1, 2)
                    break
            else:
                if n >= len(items):
                    break
                n = min(n * 2, len(items))
    if len(items) == 1 and test([]):
        return []
    return items


def to_sequence(shots: list[dict], labels: list[bool]) -> list[dict]:
    seq, prev = [], None
    for s, at_rest in zip(sorted(shots, key=lambda s: s["tick"]), labels):
        seq.append({"angle": s["angle_degrees"], "power": s["power"],
                    "when": "rest" if at_rest or prev is None else "gap", "gap": None if prev is None else s["tick"] - prev})
        prev = s["tick"]
    return seq


def annotate(png: bytes, ball, level_info: dict, text: str) -> bytes:
    import io

    from PIL import Image, ImageDraw
    from llm import GAME_W
    img = Image.open(io.BytesIO(png)).convert("RGB")
    k = img.width / GAME_W
    x, y = ball[0] * k, ball[1] * k
    d = ImageDraw.Draw(img)
    for r, w in ((26, 4), (34, 2)):
        d.ellipse([x - r, y - r, x + r, y + r], outline=(230, 30, 30), width=w)
    d.rectangle([0, 0, img.width, 28], fill=(0, 0, 0))
    d.text((8, 7), text, fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def describe(seq: list[dict], start=None) -> list[str]:
    out = []
    if start:
        moving = abs(start["vx"]) + abs(start["vy"]) > 0
        out.append(f"0. Start of the level, then place the ball at ({start['x']:.1f}, {start['y']:.1f})"
                   + (f" moving at ({start['vx']:.1f}, {start['vy']:.1f}) px/s" if moving else " at rest")
                   + " (test hook command place)")
    for i, s in enumerate(seq, 1):
        when = {"rest": "with the ball at rest", "now": "immediately"}.get(
            s["when"], f"{s['gap']} ticks ({(s['gap'] or 0) / 120:.2f} s) after shot {i - 1}, ball still moving")
        out.append(f"{i}. angle {s['angle']:.2f} deg, power {s['power']:.3f}, {when}")
    return out


def build(evidence_path: Path, trials: int, screenshot: bool, godot=None, log=print) -> Path:
    t0 = time.perf_counter()
    ev = json.loads(evidence_path.read_text(encoding="utf-8"))
    v, trace = ev["violation"], ev["trace"]
    rule, level, seed, bugs = v["rule"], trace["level"], trace["seed"], list(ev.get("bugs") or trace.get("bugs") or [])
    SCRATCH.mkdir(parents=True, exist_ok=True)
    rp = Replayer(seed, level, bugs, rule, godot)
    stem = Path(level).stem
    log(f"{rule} on {stem}, seed {seed}, bugs {bugs or 'none'}: {len(trace['shots'])} recorded shots")

    # 1. confirm
    hit, info = rp.exact(trace["shots"], start=trace.get("start"))
    report = {"rule": rule, "level": stem, "seed": seed, "bugs": bugs, "evidence": str(evidence_path),
              "original": {"shots": len(trace["shots"]), "tick": v["tick"], "explanation": v["explanation"],
                           "placed_start": trace.get("start")},  # set: the evidence began from a placed ball, not agent play
              "confirmed": hit is not None}
    if not hit:
        report["verdict"] = "not reproduced: the recorded shots no longer trigger the rule in a fresh game"
        return save(report, None, None, rule, stem, log)
    log(f"  confirmed by exact replay (tick {hit['tick']})")
    report["position"] = hit["snapshot"]["ball_position"]
    # a known pre-existing anomaly of the game (bugs.json), matched like the evaluation does
    from bug_baseline import matches
    known = next((a for a in json.loads((HARNESS / "bugs.json").read_text(encoding="utf-8")).get("known_anomalies", [])
                  if matches(hit, a)), None)
    if known:
        report["known_anomaly"] = {"id": known["id"], "status": known["status"]}
        log(f"  matches known anomaly {known['id']}")

    # 2. minimise
    seq = to_sequence(trace["shots"], info["labels"])
    cache: dict = {}

    def test(sub):
        key = tuple(id(x) for x in sub)
        if key not in cache:
            if rp.tests >= MAX_TESTS:
                return False
            cache[key] = rp.relative(sub) is not None
        return cache[key]

    start, method = None, "none"
    if not seq and trace.get("start"):  # already minimal: a placed ball and no shot
        minimal, start, method, exact_shots = [], trace["start"], "placed start, no shots", None
    # a) shortest final stretch of shots from a placed ball: the state just before shot n-k, then the last k shots
    if method == "none" and not trace.get("start"):
        for k in range(1, len(seq)):
            i = len(seq) - k
            st = info["states"][i]
            suffix = [{**seq[i], "when": "rest" if info["labels"][i] else "now", "gap": None}] + seq[i + 1:]
            if rp.relative(suffix, start=st) is not None:
                minimal, start, method, exact_shots = suffix, st, f"placed start + last {k} shot(s)", None
                break
    if method == "none":
        # b) drop whole shots from the level start (delta debugging)
        if trace.get("start"):
            log("  the evidence already starts from a placed state; keeping its shots")
            minimal, start, exact_shots = seq, trace["start"], trace["shots"]
        elif not test(seq):
            log("  replaying by timing does not reproduce it; keeping the exact trace")
            minimal, exact_shots = seq, trace["shots"]
        else:
            minimal, method, exact_shots = ddmin(seq, test), "delta debugging over shots", None
    minimised = method != "none"
    log(f"  minimised ({method}): {len(trace['shots'])} -> {len(minimal)} shots in {rp.tests} replays")

    # 3. record the minimal trace and check it replays exactly
    folder = new_folder(rule, stem)
    # the recorded play up to the bug (the agent's from the level start, or from a placed ball if the evidence has
    # a start): replayed exactly in step 1
    (folder / "full_trace.json").write_text(json.dumps(trace, indent=1), encoding="utf-8")
    trace_file = folder / "minimal_trace.json"
    if exact_shots is None:
        rp.relative(minimal, start=start, record=trace_file)
    else:
        trace_file.write_text(json.dumps({**trace, "shots": exact_shots}, indent=1), encoding="utf-8")
    min_trace = json.loads(trace_file.read_text(encoding="utf-8"))
    ticks = []
    for _ in range(3):
        h, _info = rp.exact(min_trace["shots"], start=min_trace.get("start"))
        ticks.append(h["tick"] if h else None)
    deterministic = len(set(ticks)) == 1 and ticks[0] is not None
    log(f"  exact replays of the minimal trace: rule on tick {ticks} -> {'deterministic' if deterministic else 'NOT deterministic'}")

    # 3b. control: the same input on the game without the build flags must not fire the rule; otherwise
    # the placing (or something else than the flagged code) causes it, and the report says so
    control = None
    if bugs:
        clean = Replayer(seed, level, [], rule, godot)
        ch, _ci = clean.exact(min_trace["shots"], start=min_trace.get("start"))
        control = {"fired_without_flags": ch is not None}
        log(f"  control without {bugs}: rule {'FIRES (not caused by the flag)' if ch else 'does not fire'}")

    # 4. robustness under input noise
    rng = random.Random(f"bug_report/{rule}/{stem}/{seed}")
    robust = []
    # "all shots": how easy the whole sequence is to hit; "last shot only": how fragile the triggering
    # shot is once the earlier shots have put the ball in place (with one shot the two are the same).
    if not minimal and start:  # no shot to perturb: move the placed start instead (how large is the bad area?)
        for name, px in (("small", 5.0), ("medium", 20.0), ("large", 50.0)):
            hits = 0
            for _ in range(trials):
                moved = {**start, "x": start["x"] + rng.uniform(-px, px), "y": start["y"] + rng.uniform(-px, px)}
                hits += rp.relative([], start=moved) is not None
            robust.append({"scope": "start position", "noise": name, "start_px": px, "fired": hits, "trials": trials})
            log(f"  start moved up to +-{px:.0f} px: {hits}/{trials}")
    for scope in ("all shots", "last shot only")[:0 if not minimal else 1 if len(minimal) == 1 else 2]:
        for name, deg, frac in NOISE:
            hits = 0
            for _ in range(trials):
                noisy = [{**s, "angle": s["angle"] + rng.uniform(-deg, deg),
                          "power": min(1.0, max(0.0, s["power"] * (1 + rng.uniform(-frac, frac))))}
                         if scope == "all shots" or i == len(minimal) - 1 else s for i, s in enumerate(minimal)]
                hits += rp.relative(noisy, start=start) is not None
            robust.append({"scope": scope, "noise": name, "angle_deg": deg, "power_pct": frac * 100,
                           "fired": hits, "trials": trials})
            log(f"  noise {name} on {scope} (+-{deg} deg, +-{frac * 100:.0f}% power): {hits}/{trials}")

    # 5. screenshot of the moment
    shot_png = None
    if screenshot and ticks[0] is not None:
        try:
            _h, inf = rp.exact(min_trace["shots"], start=min_trace.get("start"), render=True, stop_tick=ticks[0])
            shot_png = annotate(inf["png"], inf["ball"], inf["level_info"],
                                f"{rule} on {stem}, tick {ticks[0]}: red ring = where the physics puts the ball")
        except Exception as e:  # a missing screenshot must not lose the report
            log(f"  screenshot failed: {type(e).__name__}: {e}")

    report.update({
        "minimised": minimised, "method": method, "start": start,
        "minimal_shots": len(minimal), "sequence": minimal, "replays_used": rp.tests,
        "minimal_trace": trace_file.name, "violation_tick": ticks[0], "deterministic": deterministic,
        "exact_replay_ticks": ticks, "robustness": robust, "control": control,
        "explanation": hit["explanation"], "seconds": round(time.perf_counter() - t0, 1),
    })
    return save(report, folder, shot_png, rule, stem, log)


def frame_at(seed, level, bugs, shots, start=None, stop_tick=None, godot=None):
    """Replay in a window and return (png, ball position) on stop_tick, or once the ball rests."""
    with GolfEnv(godot=godot, bugs=bugs, render=True) as env:
        obs = env.reset(seed=seed, level=level, trace_path=SCRATCH / "frame.json")
        if start:
            obs, _ = env.place(start["x"], start["y"], start.get("vx", 0.0), start.get("vy", 0.0))
        for s in sorted(shots, key=lambda s: s["tick"]):
            if s["tick"] - 1 > obs["tick"]:
                obs, _ = env.step({"type": "wait", "ticks": s["tick"] - 1 - obs["tick"]})
            obs, _ = env.step({"type": "shoot", "angle": s["angle_degrees"], "power": s["power"]})
        if stop_tick is not None and stop_tick > obs["tick"]:
            obs, _ = env.step({"type": "wait", "ticks": stop_tick - obs["tick"]})
        elif stop_tick is None:
            obs, _ = env.wait_until_rest()
        return env.screenshot(), [round(v, 1) for v in obs["ball_position"]]


def build_visual(evidence_path: Path, looks: int, godot=None, log=print) -> Path:
    """Report for a vision-inspector suspicion (a SUSPECTED visual bug, not rule-confirmed): replay to the
    same frame, ask the inspector `looks` times with the build flags and `looks` times without (control),
    then try the shortest setup: the ball placed at rest where it was, no shots."""
    from inspector import Inspector  # needs Ollama and Pillow
    t0 = time.perf_counter()
    ev = json.loads(evidence_path.read_text(encoding="utf-8"))
    rec, ctx = ev["visual"], ev["context"]
    if not ctx or not ctx.get("trace"):
        raise SystemExit("this evidence has no replay context (saved before frame contexts existed)")
    kind = rec["suspicion"]["type"]
    trace, bugs, tick = ctx["trace"], list(ctx.get("bugs") or []), ctx["tick"]
    seed, level, stem = trace["seed"], trace["level"], Path(trace["level"]).stem
    SCRATCH.mkdir(parents=True, exist_ok=True)
    log(f"visual suspicion {kind} on {stem}, seed {seed}, flags {bugs or 'none'}: {len(trace['shots'])} shots before the frame")
    insp = Inspector(seed=seed, log=lambda m: None)

    types: dict = {}

    def ask(png, ball, label):
        """Looks that raise any suspicion (the question is whether the ball looks wrong; the type
        the model names is recorded per setup, since it can be wrong, e.g. the hole taken for the ball)."""
        hits = 0
        for _ in range(looks):
            r = insp.look({"png": png, "ball": ball, "level": stem, "agent": "bug_report", "tick": tick})
            if r["suspicion"]:
                hits += 1
                t = types.setdefault(label, {})
                t[r["suspicion"]["type"]] = t.get(r["suspicion"]["type"], 0) + 1
        return hits

    png, ball = frame_at(seed, level, bugs, trace["shots"], start=trace.get("start"), stop_tick=tick, godot=godot)
    full = ask(png, ball, "replayed frame")
    log(f"  replayed frame: the inspector raises a suspicion in {full}/{looks} looks {types.get('replayed frame', {})}")
    placed = {"x": ball[0], "y": ball[1], "vx": 0.0, "vy": 0.0}
    ppng, pball = frame_at(seed, level, bugs, [], start=placed, godot=godot)
    short = ask(ppng, pball, "placed ball")
    log(f"  ball placed at rest at {ball}, no shots: {short}/{looks} {types.get('placed ball', {})}")
    use_placed = short * 2 > looks
    cpng, cball = frame_at(seed, level, [], [] if use_placed else trace["shots"],
                           start=placed if use_placed else trace.get("start"), stop_tick=None if use_placed else tick, godot=godot)
    control = ask(cpng, cball, "control") if bugs else None
    log(f"  control without {bugs}: {control}/{looks}")
    named: dict = {}
    for label in ("replayed frame", "placed ball"):
        for t, n in types.get(label, {}).items():
            named[t] = named.get(t, 0) + n
    first_kind, kind = kind, max(named, key=named.get) if named else kind  # the type the model names most often
    folder = new_folder(f"visual_{kind}", stem)
    shown_png, shown_ball = (ppng, pball) if use_placed else (png, ball)
    try:
        (folder / "evidence.png").write_bytes(annotate(shown_png, shown_ball, {}, f"suspected {kind} on {stem}: red ring = where the physics puts the ball"))
    except Exception as e:
        log(f"  screenshot annotation failed: {type(e).__name__}: {e}")
    report = {"kind": "visual (suspected by the vision model, not rule-confirmed)", "suspicion": kind, "level": stem,
              "seed": seed, "bugs": bugs, "evidence": str(evidence_path), "original_detail": rec["suspicion"]["detail"],
              "first_suspicion": first_kind,
              "looks": looks, "flagged_on_replayed_frame": full, "flagged_with_placed_ball": short,
              "minimal": "ball placed at rest, no shots" if use_placed else f"{len(trace['shots'])} shots from the level start",
              "start": placed if use_placed else None, "control_flagged_without_flags": control,
              "suspicion_types": types,
              "seconds": round(time.perf_counter() - t0, 1)}
    (folder / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    trace_out = {**trace, "shots": [] if use_placed else trace["shots"]}
    if use_placed:
        trace_out["start"] = {**placed, "tick": 1}
    (folder / "minimal_trace.json").write_text(json.dumps(trace_out, indent=1), encoding="utf-8")
    md = [f"# Suspected visual bug: {kind} on {stem}", "",
          "**Status:** suspected by the vision model (the physics rules see nothing wrong). Check the picture.", "",
          f"**What the model reported:** {rec['suspicion']['detail']}", "",
          f"**Game:** seed {seed}, build flags {', '.join(bugs) or 'none'}", "", "## Steps to reproduce", ""]
    md += ([f"1. Start the level, place the ball at ({ball[0]}, {ball[1]}) at rest (test hook command place), and look at it."]
           if use_placed else [f"Play the {len(trace['shots'])} shots in minimal_trace.json and stop on tick {tick}."])
    md += ["", "## How reliable", "",
           f"- On the replayed frame: a suspicion in {full}/{looks} looks {types.get('replayed frame', {})}",
           f"- With the ball placed at rest, no shots: {short}/{looks} {types.get('placed ball', {})}"]
    if control is not None:
        md += [f"- Control, same setup without {', '.join(bugs)}: {control}/{looks}"
               + (" (the flagged code is the likely cause)" if control == 0 else " (the model also flags the clean game: treat with care)")]
    md += ["", "## Evidence", "", "![frame](evidence.png)", ""]
    (folder / "report.md").write_text("\n".join(md), encoding="utf-8")
    log(f"  report: {folder}")
    return folder


def new_folder(rule: str, stem: str) -> Path:
    base = REPORTS / f"{time.strftime('%Y%m%d_%H%M%S')}_{rule}_{stem}"
    folder, k = base, 1
    while folder.exists():  # never overwrite an earlier report
        k += 1
        folder = base.with_name(f"{base.name}_{k}")
    folder.mkdir(parents=True)
    return folder


def save(report: dict, folder: Path | None, png: bytes | None, rule: str, stem: str, log) -> Path:
    folder = folder or new_folder(rule, stem)
    (folder / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    if png:
        (folder / "evidence.png").write_bytes(png)
    md = [f"# {rule} on {stem}", ""]
    if not report["confirmed"]:
        md += [report["verdict"]]
    else:
        md += [f"**What goes wrong:** {report['explanation']}", ""]
        if report.get("known_anomaly"):
            md += [f"**Known anomaly {report['known_anomaly']['id']}:** {report['known_anomaly']['status']}", ""]
        md += [
               f"**Game:** seed {report['seed']}, build flags {', '.join(report['bugs']) or 'none'}", "",
               f"## Steps to reproduce ({report['minimal_shots']} shot{'s' if report['minimal_shots'] != 1 else ''}"
               + (f", cut down from {report['original']['shots']})" if report['original']['shots'] else ")"), ""]
        md += describe(report["sequence"], report.get("start")) or ["(no shots: the rule fires on its own)"]
        md += ["", f"The rule fires on tick {report['violation_tick']} ({report['violation_tick'] / 120:.2f} s into the level).", "",
               "## How reliable", "",
               f"- Exact replay: {'same tick in 3 of 3 fresh games (deterministic)' if report['deterministic'] else 'ticks differ: ' + str(report['exact_replay_ticks'])}",
               *[(f"- Start moved up to +-{r['start_px']:.0f} px: {r['fired']}/{r['trials']}" if "start_px" in r else
                  f"- {r['noise'].capitalize()} input noise on {r['scope']} (angle +-{r['angle_deg']} deg, "
                  f"power +-{r['power_pct']:.0f}%): {r['fired']}/{r['trials']}") for r in report["robustness"]],
               *([f"- Control: the same input on the game without {', '.join(report['bugs'])} "
                  + ("ALSO fires the rule: the cause is not (only) the flagged code" if report["control"]["fired_without_flags"]
                     else "does not fire the rule: the flagged code is the cause")] if report.get("control") else []),
               "", "## Replay it", "",
               "Shortest (from the placed state, if any):", "",
               f"    python harness/monitor_trace.py {(folder / report['minimal_trace']).relative_to(HARNESS.parent).as_posix()}"
               + "".join(f" --bug {b}" for b in report["bugs"]), "",
               (f"The recorded evidence ({report['original']['shots']} shots from a ball placed at "
                f"({report['original']['placed_start']['x']:.0f}, {report['original']['placed_start']['y']:.0f}) with the "
                f"test-only place command, not from agent play; confirmed by exact replay):"
                if report["original"].get("placed_start") else
                f"In normal play from the level start ({report['original']['shots']} shots, as the agent played them; "
                f"confirmed by exact replay):"), "",
               f"    python harness/monitor_trace.py {(folder / 'full_trace.json').relative_to(HARNESS.parent).as_posix()}"
               + "".join(f" --bug {b}" for b in report["bugs"]), ""]
        if png:
            md += ["## Evidence", "", "![moment of the bug](evidence.png)", ""]
    (folder / "report.md").write_text("\n".join(md), encoding="utf-8")
    log(f"  report: {folder}")
    return folder


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("evidence", nargs="?", type=Path)
    ap.add_argument("--latest", action="store_true", help="use the newest evidence file")
    ap.add_argument("--rule", default=None, help="with --latest: newest evidence for this rule")
    ap.add_argument("--trials", type=int, default=10, help="noisy replays per noise level")
    ap.add_argument("--no-screenshot", action="store_true")
    ap.add_argument("--looks", type=int, default=5, help="visual evidence: inspector looks with and without the flags")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    path = args.evidence
    if args.latest:
        files = sorted((OUT / "evidence").glob(f"*_{args.rule}_*.json" if args.rule else "*.json"), key=lambda p: p.stat().st_mtime)
        files = [f for f in files if not f.name.endswith("_crop.json")]
        if not files:
            raise SystemExit("no evidence files in harness/out/evidence/")
        path = files[-1]
    if path is None:
        ap.error("give an evidence file or --latest")
    if "visual" in json.loads(path.read_text(encoding="utf-8")):
        build_visual(path, args.looks, args.godot)
    else:
        build(path, args.trials, not args.no_screenshot, args.godot)


if __name__ == "__main__":
    main()
