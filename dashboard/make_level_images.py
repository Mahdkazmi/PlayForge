"""Make the level pictures the dashboard draws findings on (run once; needs the game).

    python dashboard/make_level_images.py      # from the repo root; GODOT must be set

For each level: a fresh rendered game, one screenshot right after reset (ball on its start spot),
saved as dashboard/static/levels/<level>.png, plus the level's coverage grid (origin, cell size,
columns, rows) in dashboard/static/levels/levels.json, so the dashboard can place a finding at its
game position and draw the Coordinator's 3x3 regions exactly as coordinator.suspicion_map() counts them.
Read-only for the game and the results: it only resets each level and takes one screenshot.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "harness"))
from golf_env import GolfEnv  # noqa: E402

LEVELS = ["level_01", "level_02", "level_03", "level_04"]
OUT = Path(__file__).resolve().parent / "static" / "levels"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"game_size": [1920, 1080], "levels": {}}
    for lv in LEVELS:
        with GolfEnv(render=True) as env:
            env.reset(seed=12346, level=lv)
            png = env.screenshot()
            info = env.level_info
        (OUT / f"{lv}.png").write_bytes(png)
        g = info["coverage_grid"]
        meta["levels"][info["level"]] = {"image": f"{lv}.png", "origin": g["origin"], "cell": g["cell"],
                                         "cols": g["cols"], "rows": g["rows"], "hole": info.get("hole"),
                                         "start": info.get("start")}
        print(lv, info["level"], g["origin"], g["cell"], g["cols"], g["rows"], len(png), "bytes")
    (OUT / "levels.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
