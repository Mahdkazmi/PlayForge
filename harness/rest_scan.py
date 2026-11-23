"""Rest scan: place the ball at rest on a grid of points and measure how long it takes to settle.

    python harness/rest_scan.py <levels> <step px> <cap s> <out.json>
    python harness/rest_scan.py level_03,level_04 20 120 harness/results/rest_scan_level03_04.json

Uses the test-only place command (GolfEnv.place). One game process for all points (fresh_process=False):
fine for a map; confirm any interesting point in a fresh game (bug_report.py does). Found the extent of
the level04_zone_bounce anomaly (CLAUDE.md section 6i). On a clean game every ball should settle within
about a second, except where push zones move it.
"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from golf_env import GolfEnv, OUT
levels = sys.argv[1].split(","); step = int(sys.argv[2]); cap_s = float(sys.argv[3]); out = sys.argv[4]
xs = sorted(set(list(range(224, 1699, step)) + [224, 1698])); ys = sorted(set(list(range(225, 858, step)) + [225, 857]))
res = []
t0 = time.time()
with GolfEnv(fresh_process=False) as e:
    for lv in levels:
        for x in xs:
            for y in ys:
                e.reset(seed=12345, level=lv, trace_path=OUT / "env_traces" / "_scan.json")
                e.place(x, y)
                peak, ticks = 0.0, 0
                obs, _ = e.wait_until_rest(max_ticks=int(cap_s * 120), after_hole_s=0)
                for r in e.last_ticks:
                    peak = max(peak, (r["vx"] ** 2 + r["vy"] ** 2) ** 0.5)
                res.append({"level": lv, "x": x, "y": y, "seconds": round(e.last_info.get("ticks", 0) / 120, 2),
                            "rested": bool(obs["ball_sleeping"]), "in_hole": bool(obs["in_hole"]), "peak": round(peak, 1),
                            "end": [round(v, 1) for v in obs["ball_position"]]})
        print(lv, "done", round(time.time() - t0), "s", flush=True)
json.dump(res, open(out, "w"), indent=0)
