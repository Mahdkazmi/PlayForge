"""Unit tests for InvariantMonitor with synthetic ticks (no game needed).

    python harness/test_invariant_monitor.py

Each rule gets a sequence of ticks that breaks it, and must fire; a clean
sequence must not fire anything.
"""

import math
import sys

from invariant_monitor import InvariantMonitor

INFO = {  # level_01 values, as reported by the game
    "level": "level_01.tscn", "par": 2, "hole": [1520.0, 540.0],
    "course": {"left": 204.0, "right": 1718.0, "top": 205.0, "bottom": 877.0},
    "ball_radius": 10.0, "shot_power": 1578.0, "linear_damp": 0.3, "max_area_gravity": 350.0,
    "physics_ticks_per_second": 120, "sleep_threshold_linear": 2.0, "time_before_sleep": 0.5,
    "max_distance_to_score": 6.0, "reset_velocity_on_shot": False, "bugs": [],
}


K = 1 - 0.3 / 120  # per-tick damping


def row(tick, x=400.0, y=540.0, vx=0.0, vy=0.0, sleeping=0, in_hole=0, shot_count=0, shots_fired=0,
        shot_power=0.0, shot_ix=0.0, shot_iy=0.0, shot_v0x=None, shot_v0y=None):
    return dict(tick=tick, x=x, y=y, vx=vx, vy=vy, sleeping=sleeping, in_hole=in_hole,
                shot_count=shot_count, shots_fired=shots_fired, shot_power=shot_power,
                shot_ix=shot_ix, shot_iy=shot_iy, shot_v0x=shot_v0x, shot_v0y=shot_v0y)


def shot_row(tick, prev_v, angle_deg, power, factor=1.0, **kw):
    """A row where a shot fired: velocity = damped previous velocity + factor x the
    nominal impulse (factor 2 = the fast_wall_shot bug). The row reports the nominal one."""
    ix = math.cos(math.radians(angle_deg)) * 1578 * power
    iy = math.sin(math.radians(angle_deg)) * 1578 * power
    return row(tick, vx=prev_v[0] * K + factor * ix, vy=prev_v[1] * K + factor * iy,
               shot_power=power, shot_ix=ix, shot_iy=iy, **kw)


def rolling(start, n, v0, **kw):
    """n ticks of a ball decaying from v0 like the real game (no hits)."""
    return [row(start + i, vx=v0 * K ** i, **kw) for i in range(n)]


def rules_fired(ticks, shots=()):
    m = InvariantMonitor()
    m.start_episode(INFO)
    m.feed(ticks)
    for fired, snap in shots:
        m.on_shot(fired, snap)
    return {v["rule"] for v in m.violations}


CASES = {
    "clean": (
        [row(1, sleeping=1), shot_row(2, (0, 0), 0, 0.5, shot_count=1, shots_fired=1)]
        + rolling(3, 2000, 787.0, shot_count=1, shots_fired=1) + [row(2003, sleeping=1, shot_count=1, shots_fired=1)],
        set(),
    ),
    "shot on a moving ball is allowed": (
        rolling(1, 10, 1500.0) + [shot_row(11, (1500 * K ** 9, 0), 0, 0.9)] + rolling(12, 10, 2900.0),
        set(),
    ),
    "shot at right angles to the motion is allowed": (
        [row(1, vy=-1146.0), shot_row(2, (0, -1146.0), 0, 0.5)],
        set(),
    ),
    "doubled shot at right angles (fast_wall_shot bug)": (
        [row(1, vy=-1146.0), shot_row(2, (0, -1146.0), 0, 0.5, factor=2.0)],
        {"impossible_speed"},
    ),
    "doubled shot along the motion": (
        [row(1, vx=1146.0), shot_row(2, (1146.0, 0), 0, 0.5, factor=2.0)],
        {"impossible_speed"},
    ),
    "shot on a sleeping ball lands a row late": (
        [row(1, vx=1.2, sleeping=1), row(2, vx=1.2 * K, shot_power=0.5, shot_ix=789.0),
         row(3, vx=1.2 * K * K + 789.0)] + rolling(4, 10, 787.0),
        set(),
    ),
    "doubled shot on a sleeping ball": (
        [row(1, vx=1.2, sleeping=1), row(2, vx=1.2 * K, shot_power=0.5, shot_ix=789.0),
         row(3, vx=1.2 * K * K + 2 * 789.0)],
        {"impossible_speed"},
    ),
    "bounce just before a shot (game reports velocity at the shot)": (
        [row(1, vx=648.0),
         row(2, vx=-648.0 * K - 695.0, shot_power=0.44, shot_ix=-695.0, shot_v0x=-648.0 * K, shot_v0y=0.0)],
        set(),
    ),
    "bounce just before a doubled shot": (
        [row(1, vx=648.0),
         row(2, vx=-648.0 * K, vy=-2 * 695.0, shot_power=0.44, shot_iy=-695.0, shot_v0x=-648.0 * K, shot_v0y=0.0)],
        {"impossible_speed"},
    ),
    "invalid_state": ([row(1), row(2, x=math.nan)], {"invalid_state"}),
    "impossible_speed": (rolling(1, 10, 500.0) + [row(11, vx=560.0)], {"impossible_speed"}),
    "out_of_bounds": ([row(1, x=500.0, vx=-900.0), row(2, x=200.0, vx=-897.0)], {"out_of_bounds"}),
    "never_rests": (rolling(1, 120 * 30, 1.5) + [row(120 * 30 + 1, vx=1.5)], {"never_rests"}),
    "hole_mismatch": ([row(1, x=1520.0, y=540.0, in_hole=1), row(2, x=1540.0, y=540.0, in_hole=1)], {"hole_mismatch"}),
    "stroke_mismatch (game counter)": ([row(1, shot_count=2, shots_fired=1)], {"stroke_mismatch"}),
}


def main() -> None:
    failed = 0
    for name, (ticks, expected) in CASES.items():
        got = rules_fired(ticks)
        ok = got == expected
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}: fired {sorted(got) or 'nothing'}")
    got = rules_fired([row(1, shot_count=1, shots_fired=1)], shots=[(True, {"tick": 1, "shot_count": 2})])
    ok = got == {"stroke_mismatch"}
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} stroke_mismatch (env count): fired {sorted(got) or 'nothing'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
