"""Shared pieces of the agents (Explorer, Boundary-Breaker).

run_levels() spreads a shot budget over the four levels the same way for every agent:
- first pass: each level in order gets ceil(shots left / levels left), so shots saved
  on one level go to the next;
- leftovers: shots still left after the last level go to the level that scores lowest
  on the agent's own measure (cell coverage for the Explorer, wall coverage for the
  Boundary-Breaker), all of them at once; if that visit ends early the rest go to the
  next lowest, until the shots run out or every level is exhausted.

With visit_shots (used when the total is not known in advance, e.g. a Coordinator that hands
out time round by round; harness/team.py): every visit is at most visit_shots long. First each
level once in order, then again and again the level that scores lowest, until the shots run out,
every level is exhausted, or the agent is stopped from outside. The default (None) is the plan
above, which the baselines used.

The agent supplies play_level(level, budget, label, levels_after) -> dict with
"used" (shots fired), "ended" (why the visit ended), "exhausted" (no shot left to try
on this level) and optionally "stop" (a reason to end the whole run).
"""

import json
import math
import time

from golf_env import OUT

LEVELS = ["level_01", "level_02", "level_03", "level_04"]


def run_levels(total_shots: int, play_level, score_of, log=print, levels=LEVELS, visit_shots: int | None = None) -> dict:
    """Play the levels; returns {"shots_left", "stopped", "visits"}. score_of(level) is the
    agent's own coverage measure, used to pick the level that gets leftover shots."""
    shots_left, stopped, visits, exhausted = total_shots, None, [], set()

    def visit(level, budget, label, levels_after):
        nonlocal shots_left, stopped
        r = play_level(level, budget, label, levels_after)
        visits.append({"level": level, "label": label, "budget": budget, "shots": r["used"], "ended": r["ended"]})
        shots_left -= r["used"]
        if r.get("exhausted") or r["used"] == 0:
            exhausted.add(level)
        if r.get("stop"):
            stopped = r["stop"]
        return r

    for i, level in enumerate(levels):
        if shots_left <= 0 or stopped:
            break
        budget = min(visit_shots, shots_left) if visit_shots else math.ceil(shots_left / (len(levels) - i))
        visit(level, budget, f"{i + 1} of {len(levels)}", len(levels) - i - 1)
    while shots_left > 0 and not stopped:
        open_levels = [lv for lv in levels if lv not in exhausted]
        if not open_levels:
            log(f"{shots_left} shots left, but no level has a shot left to try")
            break
        level = min(open_levels, key=score_of)
        log(f"{shots_left} shots left: revisiting the lowest-scoring level, {level}")
        visit(level, min(visit_shots, shots_left) if visit_shots else shots_left, "revisit", 0)
    return {"shots_left": shots_left, "stopped": stopped, "visits": visits}


def save_run_log(result: dict, prefix: str, log=print) -> str:
    """Write an agent's run result to harness/out/<prefix>_<time>.json; returns the path."""
    OUT.mkdir(exist_ok=True)
    path = OUT / f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(result, indent=2))
    log(f"{prefix} log saved: {path}")
    return str(path)
