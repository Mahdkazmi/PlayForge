"""Vision inspector feasibility check: can the local model see visual bugs that the rules cannot?

    python harness/inspector_check.py [--mode full|crop] [--first-frame 0] [--clean 20] [--offset 10]
                                      [--invisible 10] [--out FILE]

The inspector idea: the model is used as a sensor, the code decides. For a screenshot of the
ball at rest the model is asked only where it sees the golf ball (the prompt describes what the
ball, the hole and the start marker look like, facts about the game's graphics; it is NOT told where the
game says the ball is). The code then compares that with the ball's physics position and
flags the frame when the model sees no ball or sees it more than a threshold away.

This script measures whether that works before anything is built on it. It takes screenshots
of the clean game and of two planted visual bugs (games/2DGolf/ball.gd, off by default,
answer key under "visual_bugs" in harness/bugs.json):
- sprite_offset   the ball is drawn 60 px to the right of where it really is
- ball_invisible  the ball is not drawn at all
The physics is untouched by both, so the Invariant Monitor cannot see them.

Each frame is a fresh game: a level (1-4 in turn), 0-2 gentle random shots so the ball rests
somewhere new, then one screenshot. Every random choice comes from random.Random(frame id).
The table at the end gives, for several thresholds, how many buggy frames were flagged and how
many clean frames were flagged by mistake (false alarms). Screenshots go to harness/out/.
--mode full sends the whole screenshot (the ball is about 13 px wide in it). --mode crop sends a
zoomed part instead: a 240 px window of the screenshot around the place where the game says the
ball is, shifted by a random amount so the ball is not always in the middle, enlarged 3x (needs
Pillow; local model only). The question stays the same: is a ball visible, and where. --first-frame
shifts the frame numbers, which changes every seed and ball position: use it to test on frames
that were not looked at while the prompt was written.
Answers are saved after every frame (<out>_partial.json), so an interrupted run continues when started again.
"""

import argparse
import io
import json
import math
import random
import sys
import time
from pathlib import Path
from statistics import mean, median

sys.path.insert(0, str(Path(__file__).resolve().parent))

from golf_env import HARNESS, OUT, GolfEnv, GolfEnvError, godot_version  # noqa: E402
from invariant_monitor import InvariantMonitor  # noqa: E402
from llm import DEFAULT_LLM, GAME_W, LLM_CHOICES, InvalidShot, ShotError, _json_object, make_shooter  # noqa: E402
from safe_io import load_json, save_json  # noqa: E402

LEVELS = ["level_01", "level_02", "level_03", "level_04"]
THRESHOLDS = (30.0, 40.0, 50.0)   # px between where the model sees the ball and where it is
SCHEMA = {"type": "object",
          "properties": {"ball_visible": {"type": "boolean"},
                         "ball_xy": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}},
          "required": ["ball_visible", "ball_xy"]}
PROMPT = """This is a screenshot of a 2D mini-golf game, viewed from above, on a dark green course.
Up to three round objects can be on the course. Do not confuse them:
- the START MARKER: a hollow ring (an empty circle outline), the largest of the three;
- the HOLE: a black disc with a light rim;
- the GOLF BALL: the smallest one, a small grey disc with a white dot in its centre.
{frame}
Find the golf ball in the screenshot.
Reply with JSON only: {{"ball_visible": true or false, "ball_xy": [x, y]}}
If you cannot see a golf ball anywhere, reply with ball_visible false and ball_xy [0, 0]."""
CROP_PX, CROP_ZOOM, CROP_JITTER = 240, 3, 50   # window size, enlargement and random shift, in screenshot pixels
CROP_FRAME = ("The image is a zoomed-in part of the screenshot, so some of these objects may be outside it. "
              "Positions are on a 0-1000 grid over this image: (0, 0) is the top-left corner, (1000, 1000) "
              "the bottom-right; x grows to the right, y grows DOWNWARD.")


def crop_around(png: bytes, ball, n: int):
    """(png of the zoomed window, function from a 0-1000 point in it to game pixels)."""
    from PIL import Image
    img = Image.open(io.BytesIO(png))
    scale = img.width / GAME_W
    rng = random.Random(f"inspector/crop/{n}")
    cx = ball[0] * scale + rng.uniform(-CROP_JITTER, CROP_JITTER)
    cy = ball[1] * scale + rng.uniform(-CROP_JITTER, CROP_JITTER)
    x0 = min(max(0, round(cx - CROP_PX / 2)), img.width - CROP_PX)
    y0 = min(max(0, round(cy - CROP_PX / 2)), img.height - CROP_PX)
    part = img.crop((x0, y0, x0 + CROP_PX, y0 + CROP_PX)).resize((CROP_PX * CROP_ZOOM,) * 2, Image.LANCZOS)
    buf = io.BytesIO()
    part.save(buf, format="PNG")
    return buf.getvalue(), lambda x, y: ((x0 + x / 1000 * CROP_PX) / scale, (y0 + y / 1000 * CROP_PX) / scale)


def parse(text: str) -> dict:
    d = _json_object(text)
    if not isinstance(d.get("ball_visible"), bool) or not isinstance(d.get("ball_xy"), list) or len(d["ball_xy"]) != 2:
        raise InvalidShot(f"reply needs ball_visible (true/false) and ball_xy [x, y]: {text[:200]!r}")
    try:
        xy = [float(v) for v in d["ball_xy"]]
    except (TypeError, ValueError):
        raise InvalidShot(f"ball_xy must be two numbers: {text[:200]!r}")
    return {"ball_visible": d["ball_visible"], "ball_xy": xy}


def take_frame(n: int, condition: str, godot, frames_dir: Path) -> dict:
    """One fresh game with this condition; returns the screenshot and the ball's true position."""
    rng = random.Random(f"inspector/{n}")
    level = LEVELS[n % len(LEVELS)]
    seed = 12346 + n
    monitor = InvariantMonitor()
    with GolfEnv(godot=godot, render=True, bugs=[] if condition == "clean" else [condition], monitor=monitor) as env:
        obs = env.reset(seed=seed, level=level, trace_path=OUT / "env_traces" / f"inspector_{n}.json")
        shots = rng.randint(0, 2)
        for _ in range(shots):
            env.step({"type": "shoot", "angle": rng.uniform(-180, 180), "power": rng.uniform(0.1, 0.35)})
            obs, _ = env.wait_until_rest()
        png = env.screenshot()
    path = frames_dir / f"frame_{n:02d}_{condition}.png"
    path.write_bytes(png)
    return {"frame": n, "condition": condition, "level": level, "seed": seed, "shots": shots,
            "ball": [round(v, 1) for v in obs["ball_position"]], "in_hole": bool(obs["in_hole"]),
            "monitor_violations": len(monitor.violations), "png": png, "screenshot": str(path.relative_to(HARNESS.parent))}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=("full", "crop"), default="full")
    ap.add_argument("--first-frame", type=int, default=0)
    ap.add_argument("--clean", type=int, default=20)
    ap.add_argument("--offset", type=int, default=10)
    ap.add_argument("--invisible", type=int, default=10)
    ap.add_argument("--llm", choices=LLM_CHOICES, default=DEFAULT_LLM)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    if args.out is None:
        args.out = HARNESS / "results" / ("inspector_check" + ("" if args.mode == "full" else f"_{args.mode}")
                                          + (f"_from{args.first_frame}" if args.first_frame else "") + ".json")
    plan = ["clean"] * args.clean + ["sprite_offset"] * args.offset + ["ball_invisible"] * args.invisible
    random.Random("inspector/order").shuffle(plan)  # mix the conditions over levels and frame numbers
    frames_dir = OUT / "inspector_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    try:
        shooter = make_shooter(args.llm, timeout_s=90, seed_key="inspector")  # temperature: configs/model.json
    except ShotError as e:
        sys.exit(f"FAILED: {e}")
    frame = shooter.frame
    if args.mode == "crop" and frame.name != "0-1000 image grid":
        sys.exit("--mode crop needs a model that answers on the 0-1000 grid (the local model)")
    prompt = PROMPT.format(frame=frame.describe() if args.mode == "full" else CROP_FRAME)
    partial = args.out.with_name(args.out.stem + "_partial.json")  # saved after every frame; a rerun continues from it
    plan = dict(enumerate(plan, args.first_frame))  # frame number -> condition
    rows = [r for r in load_json(partial, []) if plan.get(r["frame"]) == r["condition"]]
    if rows:
        print(f"continuing: {len(rows)} frame(s) already answered in {partial.name}")
    for n, condition in plan.items():
        if any(r["frame"] == n for r in rows):
            continue
        for attempt in (1, 2, 3):  # a game window sometimes fails to start; try again
            try:
                f = take_frame(n, condition, args.godot, frames_dir)
                break
            except (GolfEnvError, OSError) as e:
                print(f"frame {n}: game failed to start or answer ({e}); attempt {attempt} of 3", flush=True)
                if attempt == 3:
                    raise
        png = f.pop("png")
        to_game = frame.to_game
        if args.mode == "crop":
            png, to_game = crop_around(png, f["ball"], n)
        t0 = time.perf_counter()
        try:
            reply = shooter.ask(png, prompt, parse, SCHEMA)
            seen = [round(v, 1) for v in to_game(*reply["ball_xy"])]
            f.update(model_visible=reply["ball_visible"], model_ball=seen,
                     error_px=round(math.dist(seen, f["ball"]), 1) if reply["ball_visible"] else None, failed=None)
        except ShotError as e:
            f.update(model_visible=None, model_ball=None, error_px=None, failed=str(e))
        f["seconds"] = round(time.perf_counter() - t0, 1)
        rows.append(f)
        save_json(partial, rows)
        print(f"frame {n:2d} {condition:<14} {f['level']} ball {f['ball']} -> "
              + (f"FAILED: {f['failed']}" if f["failed"] else
                 ("no ball seen" if not f["model_visible"] else f"seen at {f['model_ball']}, {f['error_px']} px off"))
              + f"  ({f['seconds']} s)", flush=True)

    rows.sort(key=lambda r: r["frame"])
    ok = [r for r in rows if not r["failed"]]
    flagged = lambda r, thr: (not r["model_visible"]) or r["error_px"] > thr
    table = {}
    print(f"\n{'threshold':>9}  clean flagged (false alarms)  sprite_offset flagged  ball_invisible flagged")
    for thr in THRESHOLDS:
        cell = {}
        for c in ("clean", "sprite_offset", "ball_invisible"):
            rs = [r for r in ok if r["condition"] == c]
            cell[c] = {"flagged": sum(flagged(r, thr) for r in rs), "frames": len(rs)}
        table[str(thr)] = cell
        print(f"{thr:>7.0f}px  {cell['clean']['flagged']:>6}/{cell['clean']['frames']:<21}  "
              f"{cell['sprite_offset']['flagged']:>6}/{cell['sprite_offset']['frames']:<14}  "
              f"{cell['ball_invisible']['flagged']:>6}/{cell['ball_invisible']['frames']}")
    errs = {c: [r["error_px"] for r in ok if r["condition"] == c and r["error_px"] is not None]
            for c in ("clean", "sprite_offset", "ball_invisible")}
    for c, v in errs.items():
        if v:
            print(f"{c}: distance between seen and true ball, median {median(v):.1f} px, mean {mean(v):.1f}, "
                  f"min {min(v):.1f}, max {max(v):.1f} ({len(v)} frames where a ball was seen)")
    secs = [r["seconds"] for r in ok]
    out = {"description": "Vision inspector feasibility check (see harness/inspector_check.py)",
           "mode": args.mode, "first_frame": args.first_frame,
           "model": shooter.model, "backend": shooter.backend, "server_version": shooter.server_version,
           "temperature": shooter.temperature, "godot_version": godot_version(args.godot),
           "prompt": prompt, "thresholds_px": list(THRESHOLDS), "frames": len(rows), "failed_frames": len(rows) - len(ok),
           "invalid_replies": len(shooter.invalid_replies), "seconds_per_frame_mean": round(mean(secs), 1) if secs else None,
           "table": table, "monitor_violations_total": sum(r["monitor_violations"] for r in rows), "rows": rows}
    args.out.write_text(json.dumps(out, indent=2), encoding="utf-8")
    for leftover in (partial, partial.with_name(partial.name + ".bak")):  # the full result is saved: drop the running copy
        leftover.unlink(missing_ok=True)
    print(f"\n{len(ok)}/{len(rows)} frames answered, {len(shooter.invalid_replies)} invalid replies, "
          f"mean {out['seconds_per_frame_mean']} s per frame; saved {args.out}")


if __name__ == "__main__":
    main()
