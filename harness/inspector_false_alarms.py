"""Diagnose the inspector's false alarms (step 3). Read-only for the project: it only asks the model.

For each of the 5 distinct false-alarm frames of the rerun:
  A) the same crop the inspector sent, asked with 10 other model seeds  -> is a miss chance (seed) or the image?
  B) the same frame cropped with 10 other random shifts, original seed   -> does the crop position matter?
Run from harness/ (Ollama running): python inspector_false_alarms.py. Writes results/inspector_false_alarms/probe.json.
The frames come from out/evidence/ (git-ignored); copies of the five are kept in results/inspector_false_alarms/.
"""
import json, sys, time
from pathlib import Path

sys.path.insert(0, ".")
from inspector_check import CROP_FRAME, PROMPT, SCHEMA, crop_around, parse
from llm import make_shooter, ShotError

EV = Path("out/evidence")
FRAMES = [  # one evidence file per distinct (seed, look, frame); the repeats are byte-identical
    "20261126_041337_visual_ball_not_visible_level_04_t6768_73088",
    "20261126_023701_visual_ball_not_visible_level_02_t1341_63904",
    "20261126_051511_visual_ball_not_visible_level_01_t3446_53088",
    "20261126_024039_visual_ball_not_visible_level_04_t7241_79616",
    "20261126_053913_visual_ball_not_visible_level_04_t7749_5664",
]
N = 10
prompt = PROMPT.format(frame=CROP_FRAME)


def ask(shooter, png):
    try:
        r = shooter.ask(png, prompt, parse, SCHEMA)
        return r["ball_visible"]
    except ShotError as e:
        return None


out = []
for name in FRAMES:
    e = json.loads((EV / f"{name}.json").read_text())
    seed, ball, look = e["context"]["trace"]["seed"], e["visual"]["ball"], e["visual"]["look"]
    full = (EV / f"{name}.png").read_bytes()
    crop = (EV / f"{name}_crop.png").read_bytes()
    t0 = time.time()
    # sanity: the original question again (original crop, original seed)
    orig = ask(make_shooter("local", timeout_s=90, log=lambda *a: None, seed_key=f"inspector/{seed}"), crop)
    a = [ask(make_shooter("local", timeout_s=90, log=lambda *a: None, seed_key=f"fa_probe/seed/{i}"), crop) for i in range(N)]
    sh = make_shooter("local", timeout_s=90, log=lambda *a: None, seed_key=f"inspector/{seed}")
    b = [ask(sh, crop_around(full, ball, 1000 + i)[0]) for i in range(N)]
    row = {"frame": name, "seed": seed, "look": look, "ball": ball,
           "original_again_visible": orig,
           "A_other_seeds_missed": sum(x is False for x in a), "A_errors": sum(x is None for x in a),
           "B_other_crops_missed": sum(x is False for x in b), "B_errors": sum(x is None for x in b),
           "seconds": round(time.time() - t0, 1)}
    print(json.dumps(row), flush=True)
    out.append(row)

Path("results/inspector_false_alarms/probe.json").write_text(json.dumps(out, indent=1))
