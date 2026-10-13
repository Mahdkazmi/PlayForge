"""Coverage of each level's playable area, from the per-tick rows.

The course (inside the border walls) is split into square cells (40 px by default,
see level_info["coverage_grid"], computed by the game). Cells whose centre is inside
an obstacle are not reachable and do not count. Every cell the ball's centre passes
through is marked visited; between two ticks the path is filled in, so fast balls
do not skip cells.

Pass it to GolfEnv as an observer: GolfEnv(observers=[coverage]).
"""

import math

REGION_NAMES = [["top-left", "top-centre", "top-right"],
                ["middle-left", "centre", "middle-right"],
                ["bottom-left", "bottom-centre", "bottom-right"]]


class Coverage:
    def __init__(self):
        self.levels: dict[str, dict] = {}  # level file -> {grid, reachable, visited}
        self.current: dict | None = None
        self._last = None

    # --- Observer interface (called by GolfEnv) ---

    def start_episode(self, level_info: dict) -> None:
        self.current = self.add_level(level_info)
        self.current["episodes"] += 1
        self._last = None

    def feed(self, ticks: list[dict]) -> None:
        if self.current is None:
            return
        for r in ticks:
            x, y = r["x"], r["y"]
            if not (math.isfinite(x) and math.isfinite(y)):
                self._last = None
                continue
            if self._last is not None:
                lx, ly = self._last
                steps = max(1, int(math.dist((lx, ly), (x, y)) / (self.current["grid"]["cell"] / 2)))
                for k in range(1, steps + 1):
                    self._mark(lx + (x - lx) * k / steps, ly + (y - ly) * k / steps)
            else:
                self._mark(x, y)
            self._last = (x, y)

    def on_shot(self, fired: bool, snapshot: dict) -> None:
        pass

    # --- Queries ---

    def add_level(self, level_info: dict) -> dict:
        """Register a level's grid (also usable without playing it, for 0% entries)."""
        name = level_info["level"]
        if name not in self.levels:
            g = level_info["coverage_grid"]
            blocked = {tuple(c) for c in g["blocked"]}
            reachable = {(i, j) for i in range(g["cols"]) for j in range(g["rows"])} - blocked
            self.levels[name] = {"grid": g, "reachable": reachable, "visited": set(), "episodes": 0}
        return self.levels[name]

    def percent(self, level: str) -> float:
        lv = self.levels[level]
        return 100.0 * len(lv["visited"]) / len(lv["reachable"])

    def overall(self) -> float:
        total = sum(len(lv["reachable"]) for lv in self.levels.values())
        return 100.0 * sum(len(lv["visited"]) for lv in self.levels.values()) / total

    def summary(self, level: str, pt=None, ball: tuple[float, float] | None = None,
                directions: bool = True) -> str:
        """Plain-text description of what is still unvisited, for a prompt.

        pt formats a game-pixel point for the prompt (e.g. a shooter frame's pt; default
        game pixels). If ball is given, each unvisited area also gets its distance in
        pixels from the ball, and (if directions) its direction in game degrees."""
        pt = pt or (lambda x, y: f"({x:.0f}, {y:.0f})")
        lv = self.levels[level]
        g = lv["grid"]
        regions: dict[tuple, list] = {}
        for (i, j) in lv["reachable"]:
            key = (min(2, j * 3 // g["rows"]), min(2, i * 3 // g["cols"]))
            regions.setdefault(key, [0, 0, []])
            regions[key][0] += 1
            if (i, j) in lv["visited"]:
                regions[key][1] += 1
            else:
                regions[key][2].append(self._centre(g, i, j))
        lines = [f"Coverage of this level: {self.percent(level):.0f}% of the reachable area visited."]
        ranked = sorted(regions.items(), key=lambda kv: kv[1][1] / kv[1][0])
        for (r, c), (n, seen, unvisited) in ranked:
            line = f"- {REGION_NAMES[r][c]}: {100 * seen / n:.0f}% visited"
            if unvisited:
                cx = sum(p[0] for p in unvisited) / len(unvisited)
                cy = sum(p[1] for p in unvisited) / len(unvisited)
                line += f", unvisited part centred near {pt(cx, cy)}"
                if ball is not None and directions:
                    ang = math.degrees(math.atan2(cy - ball[1], cx - ball[0]))
                    line += f" (direction {ang:.0f} deg, {math.dist(ball, (cx, cy)):.0f} px from the ball)"
                elif ball is not None:
                    line += f" ({math.dist(ball, (cx, cy)):.0f} px from the ball)"
            lines.append(line)
        return "\n".join(lines)

    def region_counts(self, level: str) -> dict[str, int]:
        """Visited cells per region (3x3: top-left ... bottom-right), e.g. to see where a shot went."""
        lv = self.levels[level]
        g = lv["grid"]
        counts = {name: 0 for row in REGION_NAMES for name in row}
        for (i, j) in lv["visited"]:
            counts[REGION_NAMES[min(2, j * 3 // g["rows"])][min(2, i * 3 // g["cols"])]] += 1
        return counts

    def ascii_map(self, level: str) -> str:
        """# = obstacle, o = visited, . = not visited yet."""
        lv = self.levels[level]
        g = lv["grid"]
        rows = []
        for j in range(g["rows"]):
            rows.append("".join("#" if (i, j) not in lv["reachable"] else "o" if (i, j) in lv["visited"] else "."
                                for i in range(g["cols"])))
        return "\n".join(rows)

    # --- Internals ---

    def _mark(self, x: float, y: float) -> None:
        g = self.current["grid"]
        i = int((x - g["origin"][0]) // g["cell"])
        j = int((y - g["origin"][1]) // g["cell"])
        if (i, j) in self.current["reachable"]:
            self.current["visited"].add((i, j))

    @staticmethod
    def _centre(g: dict, i: int, j: int) -> tuple[float, float]:
        return g["origin"][0] + (i + .5) * g["cell"], g["origin"][1] + (j + .5) * g["cell"]
