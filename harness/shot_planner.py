"""Plan straight shots that stop at a chosen spot: candidate destinations and the power
to reach them.

Distance to power. Two things slow the ball:
- damping: each physics tick the velocity is multiplied by (1 - c/hz), c = effective
  linear damping, hz = 120 ticks/s. The ball's damping mode is COMBINE at runtime, so
  c = 0.3 (ball) + 0.1 (project default) = 0.4 (level_info["effective_linear_damp"];
  measured 0.408);
- Ball._integrate_forces also takes (1 - v/shot_power)/hz px/s off every tick: a
  nearly constant braking of a = 1 px/s^2 while the ball is slow.
With v' = -c v - a the ball stops after T = ln(1 + c v0 / a) / c and rolls

    d(v0) = v0 * (1/c - 1/hz) - (a / c^2) * ln(1 + c v0 / a),    v0 = shot_power * p

(the first term is the exact per-tick damping sum; the second is the braking loss,
about 24-31 px for 300-900 px shots). d grows with p, so the power for a distance is
found by bisection (power_for_distance). With damping alone, d = 3932 * p.
Not modelled: push zones and the hole's pull; bounces (candidates only use clear
straight paths).

Candidates. Unvisited coverage cells whose centre the ball can reach in a straight
line without touching a wall, an obstacle or a push zone (GolfEnv.clear_paths, using
the level's real collision shapes), spread over the least-covered regions, farthest
first (a longer roll covers more cells on the way). Excluded: paths that pass within
HOLE_CLEARANCE of the hole (the hole's pull and strong damping can capture a passing
ball and end the level early), and spots that already failed on this level (the
caller passes them in). Plus a "go for the hole" candidate when the hole is in a clear
straight line and has not failed.
"""

import math

from coverage import REGION_NAMES

MIN_DISTANCE = 60.0     # px: shorter shots barely explore
BRAKING = 1.0           # px/s^2, from Ball._integrate_forces: 1/hz px/s per tick at low speed
HOLE_OVERSHOOT = 10.0   # px: aim slightly past the hole so the ball does not stop short
HOLE_CLEARANCE = 40.0   # px: other paths must pass at least this far from the hole centre
                        # (its pull area reaches 7.5 + 10 px = 17.5 px from the centre)


def distance_for_power(power: float, info: dict) -> float:
    """Pixels the ball rolls on open ground for a shot of this power (see module docstring)."""
    c = info.get("effective_linear_damp", info["linear_damp"])
    hz = info["physics_ticks_per_second"]
    v0 = info["shot_power"] * power
    return max(0.0, v0 * (1 / c - 1 / hz) - BRAKING / c ** 2 * math.log(1 + c * v0 / BRAKING))


def travel_per_power(info: dict) -> float:
    """Longest roll, at power 1.0."""
    return distance_for_power(1.0, info)


def power_for_distance(distance: float, info: dict) -> float:
    """Inverse of distance_for_power, by bisection (d grows with power)."""
    lo, hi = 0.0, 1.0
    if distance >= distance_for_power(hi, info):
        return 1.0
    for _ in range(50):
        mid = (lo + hi) / 2
        if distance_for_power(mid, info) < distance:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def angle_to(ball, point) -> float:
    return math.degrees(math.atan2(point[1] - ball[1], point[0] - ball[0]))


def segment_distance(p, a, b) -> float:
    """Distance from point p to the segment a-b."""
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    if dx == dy == 0:
        return math.dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / (dx * dx + dy * dy)))
    return math.dist(p, (ax + t * dx, ay + t * dy))


def region_of(level: dict, i: int, j: int) -> str:
    g = level["grid"]
    return REGION_NAMES[min(2, j * 3 // g["rows"])][min(2, i * 3 // g["cols"])]


def candidates(env, coverage, ball, max_n: int = 8, failed=()) -> list[dict]:
    """Up to max_n destinations for the next shot, each with the angle and power to stop there.
    failed: game-pixel points chosen earlier on this level where the ball did not stop."""
    info = env.level_info
    level = coverage.levels[info["level"]]
    g = level["grid"]
    centre = lambda i, j: (g["origin"][0] + (i + .5) * g["cell"], g["origin"][1] + (j + .5) * g["cell"])
    reach = travel_per_power(info)
    hole = tuple(info["hole"])
    was_failed = lambda p: any(math.dist(p, f) < g["cell"] / 2 for f in failed)

    def cells(pool):
        pts = [(c, centre(*c)) for c in pool]
        return [(c, p) for c, p in pts if MIN_DISTANCE <= math.dist(ball, p) <= reach
                and segment_distance(hole, ball, p) >= HOLE_CLEARANCE and not was_failed(p)]

    pool = cells(level["reachable"] - level["visited"])
    kind = "unvisited"
    if pool:
        fractions = env.clear_paths([p for _, p in pool])
        pool = [(c, p) for (c, p), f in zip(pool, fractions) if f >= 0.999]
    if not pool:  # nothing unvisited in sight: fall back to visited spots, still in clear lines
        pool = cells(level["visited"])
        kind = "visited"
        if pool:
            fractions = env.clear_paths([p for _, p in pool])
            pool = [(c, p) for (c, p), f in zip(pool, fractions) if f >= 0.999]

    hole_clear = not was_failed(hole) and env.clear_paths([hole])[0] >= 0.999
    slots = max_n - (1 if hole_clear else 0)

    by_region: dict[str, list] = {}
    for c, p in pool:
        by_region.setdefault(region_of(level, *c), []).append(p)
    for pts in by_region.values():
        pts.sort(key=lambda p: -math.dist(ball, p))  # farthest first
    region_cov = coverage.region_counts(info["level"])
    region_size: dict[str, int] = {}
    for c in level["reachable"]:
        region_size[region_of(level, *c)] = region_size.get(region_of(level, *c), 0) + 1
    order = sorted(by_region, key=lambda r: region_cov.get(r, 0) / max(1, region_size.get(r, 1)))

    picked = []
    while len(picked) < slots and any(by_region[r] for r in order):
        for r in order:  # round-robin over regions, least covered first
            if by_region[r] and len(picked) < slots:
                picked.append((r, by_region[r].pop(0)))

    out = []
    for r, p in picked:
        d = math.dist(ball, p)
        out.append({"kind": kind, "region": r, "point": [round(p[0], 1), round(p[1], 1)], "distance": round(d),
                    "angle": angle_to(ball, p), "power": power_for_distance(d, info),
                    "to_hole": round(math.dist(p, hole))})
    if hole_clear:
        d = math.dist(ball, hole)
        out.append({"kind": "hole", "region": "the hole", "point": list(hole), "distance": round(d),
                    "angle": angle_to(ball, hole), "power": power_for_distance(d + HOLE_OVERSHOOT, info),
                    "to_hole": 0})
    for n, c in enumerate(out, 1):
        c["id"] = n
    return out
