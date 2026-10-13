"""Wall coverage: which wall and obstacle segments the ball has hit hard.

The game splits every wall and obstacle face the ball can touch into ~100 px segments
(level_info["walls"]["segments"]) and reports each new contact in the per-tick rows
(hit_speed, hit_x, hit_y: ball speed and centre at the contact). Each contact is
matched to the nearest segment (the ball's centre is about one radius from the face).
A segment counts as covered once it has been hit faster than FAST_HIT px/s.

Pass it to GolfEnv as an observer: GolfEnv(observers=[walls]).
"""

import math

from shot_planner import segment_distance

FAST_HIT = 600.0   # px/s
MATCH_SLACK = 15.0 # px beyond the ball radius within which a contact is matched to a segment


class WallCoverage:
    def __init__(self, fast_hit: float = FAST_HIT):
        self.fast_hit = fast_hit
        self.levels: dict[str, dict] = {}  # level file -> {segments, radius, hits, fast_hits, unmatched}
        self.current: dict | None = None

    # --- Observer interface (called by GolfEnv) ---

    def start_episode(self, level_info: dict) -> None:
        self.current = self.add_level(level_info)

    def feed(self, ticks: list[dict]) -> None:
        if self.current is None:
            return
        lv = self.current
        for r in ticks:
            speed = r.get("hit_speed") or 0.0
            if speed <= 0:
                continue
            pos = (r["hit_x"], r["hit_y"])
            seg, d = self.nearest(lv, pos)
            if seg is None or d > lv["radius"] + MATCH_SLACK:
                lv["unmatched"] += 1  # e.g. a corner contact a little away from any segment
                continue
            lv["hits"][seg["id"]] = lv["hits"].get(seg["id"], 0) + 1
            if speed > self.fast_hit:
                lv["fast_hits"][seg["id"]] = lv["fast_hits"].get(seg["id"], 0) + 1

    def on_shot(self, fired: bool, snapshot: dict) -> None:
        pass

    # --- Queries ---

    def add_level(self, level_info: dict) -> dict:
        name = level_info["level"]
        if name not in self.levels:
            self.levels[name] = {"segments": level_info["walls"]["segments"], "radius": level_info["ball_radius"],
                                 "hits": {}, "fast_hits": {}, "unmatched": 0}
        return self.levels[name]

    @staticmethod
    def nearest(lv: dict, pos) -> tuple[dict | None, float]:
        best, best_d = None, math.inf
        for s in lv["segments"]:
            d = segment_distance(pos, s["a"], s["b"])
            if d < best_d:
                best, best_d = s, d
        return best, best_d

    def percent(self, level: str) -> float:
        lv = self.levels[level]
        return 100.0 * len(lv["fast_hits"]) / max(1, len(lv["segments"]))

    def overall(self) -> float:
        total = sum(len(lv["segments"]) for lv in self.levels.values())
        return 100.0 * sum(len(lv["fast_hits"]) for lv in self.levels.values()) / max(1, total)

    def fast_hits(self, level: str, segment_id: int) -> int:
        return self.levels[level]["fast_hits"].get(segment_id, 0)

    def summary(self, level: str) -> dict:
        lv = self.levels[level]
        return {"segments": len(lv["segments"]), "hit_fast": len(lv["fast_hits"]), "hit_at_all": len(lv["hits"]),
                "wall_coverage": round(self.percent(level), 1), "unmatched_contacts": lv["unmatched"]}
