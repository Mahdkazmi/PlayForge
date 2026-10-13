"""Invariant Monitor for 2DGolf: fixed rules checked on every physics tick. No AI.

    from golf_env import GolfEnv
    from invariant_monitor import InvariantMonitor

    monitor = InvariantMonitor()
    with GolfEnv(monitor=monitor) as env:
        ...                       # play; every tick is checked automatically
    for v in monitor.violations:
        print(v["rule"], v["tick"], v["explanation"])

The env feeds the monitor one row per physics tick (see golf_env.py), so a ball
that clips through a wall and comes back between two step() calls is still seen.
All game constants come from env.level_info, which the game reads from itself at
reset: wall positions, hole, shot power, damping, area gravity, sleep settings.

Rules and thresholds
--------------------
invalid_state
    Position or velocity is NaN or infinite. Never legitimate.

impossible_speed
    Between two ticks the ball's speed may only grow by:
      - damping: the ball's damping mode is COMBINE at runtime (its scene file
        suggests REPLACE, but Godot 4.7 reports COMBINE), so its linear_damp 0.3
        adds to the project default 0.1: effective damping 0.4 (measured 0.408),
        and every tick the velocity is multiplied by (1 - 0.4/120). The rule uses
        the ball's own 0.3, i.e. (1 - 0.3/120): it allows slightly more speed than
        the ball can really keep (about 0.08% per tick), a deliberately lenient
        bound that the tolerances below were measured with;
      - area gravity: at most the sum of all gravity areas in the level (hole
        350 px/s^2, plus 250 per push zone in levels 3-4), i.e. g/120 per tick;
      - a shot: the game reports each shot's nominal impulse vector (requested
        angle and power x shot_power 1578 px/s). It adds to the ball's motion as
        a vector to the ball's velocity at the moment of the shot, which the game
        also reports (rows are taken before each physics step, so a bounce can
        change the direction between the previous row and the shot). The bound is
        |velocity at shot + impulse|, not speed + impulse size, so a doubled shot
        at right angles to the motion is caught too; the bounce itself is checked
        not to add speed. On a moving ball the impulse shows in the shot's own row;
        on a sleeping ball it shows a row later, so if the row still looks like
        no shot happened, the expected velocity is checked on the next row.
        (With the game's reset_velocity_on_shot option the shot replaces the
        velocity instead, and the bound is |impulse|.)
    Bounces (bounce <= 1) and friction should not add speed, but Godot's contact
    solver sometimes does: in the tick before some wall bounces the whole velocity
    is scaled up by ~2%. Over 142,000 clean ticks (400 random shots, all levels)
    the largest gain beyond damping and gravity was 1.56% of the speed, and only
    3 ticks exceeded 0.5%. Tolerance: 3% of the previous speed + 1 px/s, about
    twice the worst clean case; a 10% per-hit speed-up still stands out. Ticks
    where the ball is in the hole are skipped: it is frozen and its "velocity"
    comes from the scoring animation, not physics.

out_of_bounds
    The ball's centre is outside the course, i.e. past the inner face of a border
    wall (x 204-1718, y 205-877 on all four levels). The ball's radius is 10 px; on
    clean runs it never sank more than 4 px into a wall, so a centre past the wall
    face means it went at least 10 px in: it clipped through.

never_rests
    The ball stays awake too long since the last shot (or since it last woke up).
    With the effective damping of 0.4/s (see impossible_speed) its speed decays as
    v0 * e^(-0.4 t), and Godot puts it to sleep once it stays under 2 px/s for
    0.5 s. The rule computes the legit time with the ball's own 0.3 instead,
    ln(v / 2) / 0.3 + 0.5 s (about 22.7 s from a full 1578 px/s shot, where 0.4
    would give about 17.2 s), so it allows roughly a third more time than damping
    needs: a deliberately lenient bound. Allowed: 1.5x that plus 2 s, for push
    zones and bounces. The peak is the highest speed since the last shot, so speed
    gained in push zones is included.

hole_mismatch
    The ball is marked in the hole (frozen by Ball.score()) but its centre is
    more than max_distance_to_score (6 px) + 0.5 px from the hole. The game only
    scores within 6 px, and the scoring animation moves it toward the centre.

stroke_mismatch
    Game.shot_count differs from the number of shots the game actually fired
    (shot_fired signals since the level loaded), or from the number of shots the
    env saw accepted.

Each violation records the rule, tick, a plain explanation, the snapshot at that
tick, and how many shots in it happened. A rule is reported at most once per
shot, so one bug that fires on every tick does not flood the report; later
repeats are counted in `repeats`.
"""

import math

SPEED_TOL_REL = 0.03
SPEED_TOL_ABS = 1.0
REST_SLACK_MUL = 1.5
REST_SLACK_SEC = 2.0
HOLE_TOL = 0.5


class InvariantMonitor:
    def __init__(self):
        self.violations: list[dict] = []
        self.repeats: dict[str, int] = {}
        self.ticks_checked = 0
        self.total_shots = 0
        self.episode = 0
        self.info: dict = {}

    # --- Called by GolfEnv ---

    def start_episode(self, level_info: dict) -> None:
        self.info = level_info
        self.episode += 1
        self.episode_shots = 0
        self._prev = None
        self._pending = None  # velocity a shot on a sleeping ball should produce next row
        self._awake_since = None
        self._peak = 0.0
        self._reported: set = set()  # (rule, shot window) already reported

    def on_shot(self, fired: bool, snapshot: dict) -> None:
        if not fired:
            return
        self.total_shots += 1
        self.episode_shots += 1
        if snapshot["shot_count"] != self.episode_shots:
            self._flag("stroke_mismatch", snapshot["tick"], snapshot,
                       f"the game says {snapshot['shot_count']} strokes, but {self.episode_shots} shots "
                       f"were accepted this episode")

    def feed(self, ticks: list[dict]) -> None:
        for row in ticks:
            self._check(row)

    # --- Rules ---

    def _check(self, r: dict) -> None:
        info = self.info
        hz = info["physics_ticks_per_second"]
        self.ticks_checked += 1
        snap = self._snapshot(r)

        values = (r["x"], r["y"], r["vx"], r["vy"])
        if not all(math.isfinite(v) for v in values):
            self._flag("invalid_state", r["tick"], snap,
                       f"position/velocity is not a finite number: pos ({r['x']}, {r['y']}), "
                       f"vel ({r['vx']}, {r['vy']})")
            self._prev = None
            return

        speed = math.hypot(r["vx"], r["vy"])
        shot = r["shot_power"] > 0
        if shot:
            self._awake_since, self._peak = r["tick"], 0.0

        # impossible_speed
        if self._prev is not None and not r["in_hole"] and not self._prev["in_hole"]:
            k = 1 - info["linear_damp"] / hz
            g = info["max_area_gravity"] / hz
            prev_speed = self._prev["speed"]
            v = (r["vx"], r["vy"])
            pending, self._pending = self._pending, None
            if shot:
                ix, iy = r["shot_ix"], r["shot_iy"]
                if r.get("shot_v0x") is not None:
                    # The ball's real velocity when the shot fired. The physics step
                    # since the previous row may have bounced it, but not sped it up.
                    v0 = (r["shot_v0x"], r["shot_v0y"])
                    allowed0 = prev_speed * k + g + prev_speed * SPEED_TOL_REL + SPEED_TOL_ABS
                    if math.hypot(*v0) > allowed0:
                        self._flag("impossible_speed", r["tick"], snap,
                                   f"just before a shot the ball was at {math.hypot(*v0):.1f} px/s, up from "
                                   f"{prev_speed:.1f} px/s a tick earlier; at most {allowed0:.1f} px/s is possible")
                else:
                    v0 = (self._prev["vx"] * k, self._prev["vy"] * k)
                with_shot = (ix, iy) if info.get("reset_velocity_on_shot") else (v0[0] + ix, v0[1] + iy)
                if math.dist(v, v0) < math.dist(v, with_shot):
                    # Not visible yet (the ball was asleep): expect it on the next row.
                    self._pending = with_shot
                    expected, base = prev_speed * k, prev_speed
                    why = f"from {prev_speed:.1f} px/s while a shot is still to land"
                else:
                    expected = math.hypot(*with_shot)
                    base = max(prev_speed, expected)
                    why = (f"after a shot of {math.hypot(ix, iy):.0f} px/s at {math.degrees(math.atan2(iy, ix)):.0f} "
                           f"deg on a ball moving at {math.hypot(*v0):.1f} px/s")
            elif pending is not None:
                expected = base = math.hypot(*pending)
                why = f"after a shot on a resting ball that should give {expected:.1f} px/s"
            else:
                expected, base, why = prev_speed * k, prev_speed, f"from {prev_speed:.1f} px/s with no shot"
            allowed = expected + g + base * SPEED_TOL_REL + SPEED_TOL_ABS
            if speed > allowed:
                self._flag("impossible_speed", r["tick"], snap,
                           f"speed reached {speed:.1f} px/s {why}; damping, area gravity "
                           f"({info['max_area_gravity']:.0f} px/s^2) and the shot allow at most {allowed:.1f} px/s")

        # out_of_bounds
        c = info["course"]
        if not (c["left"] <= r["x"] <= c["right"] and c["top"] <= r["y"] <= c["bottom"]):
            self._flag("out_of_bounds", r["tick"], snap,
                       f"ball centre ({r['x']:.1f}, {r['y']:.1f}) is outside the course "
                       f"(x {c['left']:.0f}-{c['right']:.0f}, y {c['top']:.0f}-{c['bottom']:.0f}): it has passed "
                       f"through a wall")

        # never_rests
        if r["sleeping"] or r["in_hole"]:
            self._awake_since, self._peak = None, 0.0
        else:
            if self._awake_since is None:
                self._awake_since = r["tick"]
            self._peak = max(self._peak, speed)
            thr = info["sleep_threshold_linear"]
            legit = math.log(max(self._peak, thr) / thr) / info["linear_damp"] + info["time_before_sleep"]
            budget = legit * REST_SLACK_MUL + REST_SLACK_SEC
            awake_s = (r["tick"] - self._awake_since) / hz
            if awake_s > budget:
                self._flag("never_rests", r["tick"], snap,
                           f"ball has been moving for {awake_s:.1f} s since its last shot (peak "
                           f"{self._peak:.0f} px/s); damping should stop it within {legit:.1f} s "
                           f"(limit {budget:.1f} s); now at {speed:.1f} px/s")
                self._awake_since = r["tick"]  # re-arm instead of firing every tick

        # hole_mismatch
        if r["in_hole"] and info.get("hole"):
            d = math.dist((r["x"], r["y"]), info["hole"])
            limit = info["max_distance_to_score"] + HOLE_TOL
            if d > limit:
                self._flag("hole_mismatch", r["tick"], snap,
                           f"ball is marked in the hole but is {d:.1f} px from it (the game only scores "
                           f"within {info['max_distance_to_score']:.0f} px)")

        # stroke_mismatch
        if r["shot_count"] != r["shots_fired"]:
            self._flag("stroke_mismatch", r["tick"], snap,
                       f"shot_count is {r['shot_count']} but the game fired {r['shots_fired']} shots "
                       f"this level")

        self._prev = {"speed": speed, "vx": r["vx"], "vy": r["vy"], "in_hole": r["in_hole"]}

    # --- Helpers ---

    def _snapshot(self, r: dict) -> dict:
        return {"tick": r["tick"], "level": self.info.get("level"), "par": self.info.get("par"),
                "ball_position": [r["x"], r["y"]], "ball_velocity": [r["vx"], r["vy"]],
                "ball_sleeping": bool(r["sleeping"]), "in_hole": bool(r["in_hole"]),
                "shot_count": r["shot_count"]}

    def _flag(self, rule: str, tick: int, snapshot: dict, explanation: str) -> None:
        key = (rule, self.episode_shots)
        if key in self._reported:
            self.repeats[rule] = self.repeats.get(rule, 0) + 1
            return
        self._reported.add(key)
        self.violations.append({
            "rule": rule, "tick": tick, "explanation": explanation, "snapshot": snapshot,
            "episode": self.episode, "level": self.info.get("level"),
            "shots_in_episode": self.episode_shots, "shots_total": self.total_shots,
            "ticks_total": self.ticks_checked,
        })

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for v in self.violations:
            counts[v["rule"]] = counts.get(v["rule"], 0) + 1
        return {"ticks_checked": self.ticks_checked, "shots": self.total_shots,
                "violations": len(self.violations), "by_rule": counts, "repeats_suppressed": self.repeats}
