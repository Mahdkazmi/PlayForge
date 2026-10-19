"""Is wall_gap hard to reach, or does detection fail? A standalone check (agents untouched).

    python harness/wall_gap_check.py [--seed 12346] [--angle 32.2 --power 1.0] [--scan] [--random N]

The planted bug (games/2DGolf/level.gd, _cut_wall_gap): on level 1 the bottom border
wall has no collision between x 1600 and 1650. The ball (radius 10) fits through when
its centre crosses the wall face (y 877) between x 1610 and 1640. The expected rule is
out_of_bounds (ball centre outside x 204-1718, y 205-877).

1. Geometry: where the gap is, the start position (game seed --seed), and whether a
   straight shot at the middle of the gap is possible. On level 1 it is not: an
   obstacle blocks the straight line, so the ball has to get there off a bounce.
2. Fire the shot --angle/--power (default 32.2 deg, full power: a bank shot found with
   --scan) with wall_gap planted, under the Invariant Monitor, and print the ball's path
   (where it bounced). out_of_bounds should fire.
3. Fire the same shot on the clean game: nothing should fire.
4. --scan: every angle in 0.05 deg steps over 360 deg at full power, then the powers
   0.15-1.0 at each angle that went through, to measure how wide the windows are and
   estimate the chance that a random shot goes through. --random N: N single random
   shots from the level-1 start, drawn like the random agent (angle uniform -180..180,
   power uniform 0.15..1.0), as a direct cross-check.

Each shot is one episode from the level-1 start. The scan and random shots reuse one
Godot process (fresh_process=False, ~0.6 s per shot instead of ~11 s); reloading the
same level that way has matched fresh-process runs so far. Steps 2-3 use fresh processes.
"""

import argparse
import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from golf_env import OUT, GolfEnv  # noqa: E402
from invariant_monitor import InvariantMonitor  # noqa: E402

GAP = (1600.0, 1650.0)    # level.gd: _cut_wall_gap(1600., 1650.)
WALL_Y = 877.0            # inner face of the bottom border wall
TRACE = OUT / "env_traces" / "wall_gap_check.json"


def fire(env: GolfEnv, seed: int, angle: float, power: float) -> dict:
    """One shot from the level-1 start; returns violations and where the ball ended."""
    env.reset(seed=seed, level="level_01", trace_path=TRACE)
    env.step({"type": "shoot", "angle": angle, "power": power})
    ticks = list(env.last_ticks)
    obs, _ = env.wait_until_rest(max_ticks=6000)
    m = env.monitor
    return {"violations": list(m.violations) if m else [], "end": obs["ball_position"],
            "path": bounces(ticks + list(env.last_ticks))}


def through(r: dict) -> bool:
    return any(v["rule"] == "out_of_bounds" for v in r["violations"])


def bounces(ticks: list[dict], min_turn: float = 20.0) -> list[tuple[float, float]]:
    """Points where the ball's direction of travel turned by more than min_turn degrees."""
    out, prev = [], None
    for t in ticks:
        if math.hypot(t["vx"], t["vy"]) < 30:
            continue
        d = math.degrees(math.atan2(t["vy"], t["vx"]))
        if prev is not None and abs((d - prev + 180) % 360 - 180) > min_turn:
            out.append((round(t["x"]), round(t["y"])))
        prev = d
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=12346, help="game seed (sets the ball's start offset)")
    ap.add_argument("--angle", type=float, default=32.2, help="shot for steps 2-3 (found with --scan)")
    ap.add_argument("--power", type=float, default=1.0)
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--random", type=int, default=0, metavar="N")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    # Start position and geometry.
    with GolfEnv(godot=args.godot, bugs=["wall_gap"]) as env:
        start = tuple(env.reset(seed=args.seed, level="level_01", trace_path=TRACE)["ball_position"])
        info = env.level_info
        r = info["ball_radius"]
        target = ((GAP[0] + GAP[1]) / 2, WALL_Y + r)
        clear = env.clear_paths([target], zones=False)[0]
        clear_z = env.clear_paths([target], zones=True)[0]
    c = info["course"]
    angle = math.degrees(math.atan2(target[1] - start[1], target[0] - start[0]))
    dist = math.dist(start, target)
    window_px = (GAP[1] - GAP[0]) - 2 * r
    incidence = math.degrees(math.atan2(target[1] - start[1], target[0] - start[0]))
    apparent = window_px * math.sin(math.radians(incidence))
    print(f"wall_gap: level 1, bottom border wall (inner face y {WALL_Y:.0f}), no collision for x "
          f"{GAP[0]:.0f}-{GAP[1]:.0f} ({GAP[1] - GAP[0]:.0f} px); ball radius {r:.0f} px, so its centre must "
          f"cross between x {GAP[0] + r:.0f} and {GAP[1] - r:.0f} ({window_px:.0f} px)")
    print(f"course bounds: x {c['left']:.0f}-{c['right']:.0f}, y {c['top']:.0f}-{c['bottom']:.0f}; "
          f"expected rule: out_of_bounds")
    print(f"start (seed {args.seed}): ({start[0]:.1f}, {start[1]:.1f}); aim at ({target[0]:.0f}, {target[1]:.0f}): "
          f"angle {angle:.2f} deg, {dist:.0f} px away; straight path clear of walls: {clear:.2f}, "
          f"also of push zones: {clear_z:.2f}")
    print(f"the ball meets the wall at {incidence:.1f} deg, so the {window_px:.0f} px window looks "
          f"{apparent:.1f} px wide from the start: about {math.degrees(apparent / dist):.2f} deg of aim"
          + ("" if clear >= 0.999 else f"; but the straight line is blocked {clear * dist:.0f} px out, so a "
             f"direct shot cannot work and the ball must arrive off a bounce") + "\n")

    # Steps 2-3: the bank shot, with the bug and on the clean game (fresh processes).
    a, power = args.angle, args.power
    with GolfEnv(godot=args.godot, bugs=["wall_gap"], monitor=InvariantMonitor()) as env:
        res = fire(env, args.seed, a, power)
    print(f"WITH wall_gap: angle {a:.2f} deg, power {power}; bounced at {res['path']}")
    for v in res["violations"]:
        print(f"  VIOLATION {v['rule']} at tick {v['tick']}, ball at "
              f"({v['snapshot']['ball_position'][0]:.1f}, {v['snapshot']['ball_position'][1]:.1f}): {v['explanation']}")
    if not res["violations"]:
        print("  no violation")
    print(f"  ball ended at ({res['end'][0]:.1f}, {res['end'][1]:.1f})")
    with GolfEnv(godot=args.godot, bugs=[], monitor=InvariantMonitor()) as env:
        clean = fire(env, args.seed, a, power)
    print(f"CLEAN game, same shot: {len(clean['violations'])} violation(s)"
          + "".join(f"\n  {v['rule']}: {v['explanation']}" for v in clean["violations"])
          + f"; bounced at {clean['path'][:6]}; ball ended at ({clean['end'][0]:.1f}, {clean['end'][1]:.1f})\n")

    # Step 4: how wide is the window?
    if args.scan or args.random:
        env = GolfEnv(godot=args.godot, bugs=["wall_gap"], monitor=None, fresh_process=False)
        mon = InvariantMonitor()
        env.monitor = mon

        def hit(angle_deg, pw):
            mon.__init__()
            return through(fire(env, args.seed, angle_deg, pw))
        try:
            if args.scan:
                t0 = time.perf_counter()
                step = 0.05
                angles = [round(-180 + step * i, 2) for i in range(int(360 / step))]
                hits = [ang for ang in angles if hit(ang, 1.0)]
                print(f"scan at full power: {len(hits)}/{len(angles)} angles went through "
                      f"({time.perf_counter() - t0:.0f} s): {hits}")
                powers = [round(0.15 + 0.05 * i, 2) for i in range(18)]  # 0.15 .. 1.0
                good = 0
                for ang in hits:
                    ok = [pw for pw in powers if hit(ang, pw)]
                    good += len(ok)
                    print(f"  angle {ang:+.2f}: goes through at powers {ok}")
                # Each hit angle stands for a 0.05 deg slice of aim; a random shot picks the angle
                # uniformly over 360 deg and the power uniformly over 0.15-1.0 (the 18 sampled powers).
                est = good / len(powers) * step / 360
                print(f"estimated chance a random first shot from the start goes through: {100 * est:.3f}% "
                      f"(about 1 in {1 / est:.0f})\n" if est else "estimated chance: below the scan's resolution\n")
            if args.random:
                rng = random.Random(f"wall_gap_check/{args.seed}")
                t0 = time.perf_counter()
                n_hit, hit_shots = 0, []
                for i in range(args.random):
                    ang, pw = rng.uniform(-180.0, 180.0), rng.uniform(0.15, 1.0)
                    if hit(ang, pw):
                        n_hit += 1
                        hit_shots.append((round(ang, 2), round(pw, 2)))
                print(f"random single shots from the level-1 start: {n_hit}/{args.random} went through "
                      f"({100 * n_hit / args.random:.2f}%) {hit_shots} ({time.perf_counter() - t0:.0f} s)")
        finally:
            env.close()


if __name__ == "__main__":
    main()
