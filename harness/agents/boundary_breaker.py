"""Boundary-Breaker agent: stresses walls and edges, the opposite of the Explorer's gentle
stop-at-a-spot shots.

    python harness/agents/boundary_breaker.py [--picker vlm|heuristic] [--llm local|gemini]
                                              [--shots 50] [--seed 12345] [--bug NAME]

Each turn the code builds a menu of up to 8 targets on the course boundary and obstacle
edges, from the wall geometry the game reports (level_info["walls"]): wall segments
(~100 px pieces of every face the ball can touch) and reachable corners. Segments not
yet hit hard come first, then ones the ball can reach in a clear straight line (push
zones are ignored: a hard shot is only nudged by them); the menu is spread over
different walls and obstacles. A picker then chooses:
- the target (shot straight at it),
- the power, from 0.8 / 0.9 / 1.0 (never a gentle stop-at-a-spot shot),
- whether to fire a follow-up shot: a second shot fired while the ball is still moving
  faster than 400 px/s, at the moment its edge comes within FOLLOW_UP_WALL_PX of a wall
  face (about two ticks before impact at full speed), aimed at that nearest wall.
Every shot, including the follow-up, is fired between physics frames through GolfEnv
like all other shots and is recorded in the episode's trace, so replays are exact.

Pickers: --picker vlm (default) asks the vision-language model, in the Explorer's
style (screenshot + numbered menu); --picker heuristic picks the menu target hit hard
least often, at power 1.0 with a follow-up, without any model call. Same menu, same shot
code; only the chooser differs.

Shot budget: shared with the Explorer (agents.common.run_levels); leftover shots go to
the level with the lowest wall coverage. Follow-up shots count against the budget.
Metric: wall coverage = share of wall segments hit faster than 600 px/s
(wall_coverage.WallCoverage), logged per level next to cell coverage.
"""

import argparse
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # harness/

from agents.common import run_levels, save_run_log  # noqa: E402
from coverage import Coverage  # noqa: E402
from golf_env import HARNESS, OUT, GolfEnv  # noqa: E402
from invariant_monitor import InvariantMonitor  # noqa: E402
from llm import DEFAULT_LLM, LLM_CHOICES, InvalidShot, ShotError, make_shooter  # noqa: E402
from shot_planner import angle_to, segment_distance  # noqa: E402
from wall_coverage import WallCoverage  # noqa: E402

POWERS = (0.8, 0.9, 1.0)
MENU_SIZE = 8
MAX_CORNERS = 2
MIN_TARGET_PX = 80.0         # targets closer than this to the ball are skipped
FOLLOW_UP_MIN_SPEED = 400.0  # px/s
FOLLOW_UP_WALL_PX = 25.0     # fire when the ball's edge is this close to a wall face
FOLLOW_UP_MAX_TICKS = 360
HISTORY = 3

CHOICE_SCHEMA = {
    "type": "object",
    "properties": {"choice": {"type": "integer"}, "power": {"type": "number"},
                   "follow_up": {"type": "boolean"}, "reasoning": {"type": "string"}},
    "required": ["choice", "power", "follow_up", "reasoning"],
}

PROMPT = """You are a game tester trying to break the walls of a 2D mini-golf course, viewed
from above. Bugs hide where the ball hits walls, corners and obstacle edges hard.

{frame}

- Level {level_label}. Ball (small white circle): {ball}, {motion}.
- Wall coverage on this level: {wall_cov:.0f}% of its {n_segments} wall segments have been hit hard
  (faster than 600 px/s).

{history}

Targets. The ball is shot in a straight line at the target with high power:
{menu}

Choose:
- choice: the number of a target. Prefer targets never hit hard, with a clear line.
- power: 0.8, 0.9 or 1.0.
- follow_up: true to fire a second shot while the ball is still moving fast, just before it
  reaches a wall, aimed at that wall (it costs one more shot from the budget).
Budget: {shots_left} shots left on this level.

Reply with JSON only: {{"choice": number, "power": number, "follow_up": true or false, "reasoning": string}}
In reasoning (one or two sentences) say why this target and whether you use a follow-up."""


# --- Menu ---

def _side(normal) -> str:
    nx, ny = normal
    names = {(0, -1): "up", (0, 1): "down", (-1, 0): "left", (1, 0): "right"}
    return names.get((round(nx), round(ny)), f"{'up' if ny < 0 else 'down'}-{'left' if nx < 0 else 'right'}")


def describe(t: dict) -> str:
    if t["type"] == "corner":
        if t["kind"] == "course corner":
            x, y = t["point"]
            return f"course corner ({'top' if y < 540 else 'bottom'}-{'left' if x < 960 else 'right'})"
        return "obstacle corner"
    a, b = t["a"], t["b"]
    if t["kind"] == "border":
        wall = {"up": "bottom", "down": "top", "right": "left", "left": "right"}.get(_side(t["normal"]), "border")
        span = (f"x {min(a[0], b[0]):.0f}-{max(a[0], b[0]):.0f}" if wall in ("top", "bottom")
                else f"y {min(a[1], b[1]):.0f}-{max(a[1], b[1]):.0f}")
        return f"{wall} wall, {span}"
    return f"obstacle edge facing {_side(t['normal'])}"


def build_menu(env, walls: WallCoverage, ball, n: int = MENU_SIZE) -> list[dict]:
    info = env.level_info
    name, r = info["level"], info["ball_radius"]
    geo = info["walls"]
    targets = []
    for s in geo["segments"]:
        targets.append({"type": "segment", "id": s["id"], "kind": s["kind"], "shape": s["shape"], "a": s["a"],
                        "b": s["b"], "aim": s["mid"], "normal": s["normal"],
                        "fast_hits": walls.fast_hits(name, s["id"])})
    for c in geo["corners"]:
        near = [s for s in geo["segments"] if math.dist(c["point"], s["mid"]) < 80]
        targets.append({"type": "corner", "id": c["id"], "kind": c["kind"], "shape": c["shape"], "point": c["point"],
                        "aim": c["point"], "normal": c["normal"],
                        "fast_hits": min((walls.fast_hits(name, s["id"]) for s in near), default=0)})
    # where the ball's centre is when it touches the target
    for t in targets:
        t["contact"] = [t["aim"][0] + t["normal"][0] * (r + 1), t["aim"][1] + t["normal"][1] * (r + 1)]
        t["distance"] = math.dist(ball, t["contact"])
    targets = [t for t in targets if t["distance"] >= MIN_TARGET_PX]
    if not targets:
        return []
    fractions = env.clear_paths([t["contact"] for t in targets], zones=False)
    for t, f in zip(targets, fractions):
        t["clear"] = f >= 0.98
    rank = lambda t: (t["fast_hits"] > 0, t["fast_hits"], not t["clear"], -t["distance"])
    corners = sorted((t for t in targets if t["type"] == "corner"), key=rank)[:MAX_CORNERS]
    groups: dict = {}
    for t in sorted((t for t in targets if t["type"] == "segment"), key=rank):
        groups.setdefault((t["shape"], _side(t["normal"])), []).append(t)
    order = sorted(groups.values(), key=lambda g: rank(g[0]))
    picked = []
    while len(picked) < n - len(corners) and any(order):
        for g in order:  # round-robin over walls / obstacle faces, best first
            if g and len(picked) < n - len(corners):
                picked.append(g.pop(0))
    menu = picked + corners
    for i, t in enumerate(menu, 1):
        t["n"] = i
        t["angle"] = angle_to(ball, t["aim"])
        t["description"] = describe(t)
    return menu


def menu_lines(menu: list[dict], frame) -> str:
    lines = []
    for t in menu:
        hits = "never hit hard" if t["fast_hits"] == 0 else f"hit hard {t['fast_hits']}x"
        line = "clear straight line" if t["clear"] else "something in the way"
        lines.append(f"{t['n']}. {t['description']} at {frame.pt(*t['aim'])}: {hits}, {line}, {t['distance']:.0f} px away")
    return "\n".join(lines)


# --- Pickers ---

def heuristic_pick(menu: list[dict]) -> dict:
    """The target hit hard least often (segments before corners, clear line, farthest), full power,
    with a follow-up."""
    best = min(menu, key=lambda t: (t["fast_hits"], t["type"] != "segment", not t["clear"], -t["distance"]))
    return {"choice": best["n"], "power": 1.0, "follow_up": True,
            "reasoning": f"heuristic: least-hit target ({best['fast_hits']} hard hits), full power, follow-up"}


def parse_pick(text: str, n: int) -> dict:
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise InvalidShot(f"reply is not JSON ({e}): {text[:200]!r}")
    if not isinstance(d, dict) or not all(k in d for k in ("choice", "power", "follow_up", "reasoning")):
        raise InvalidShot(f"reply needs choice, power, follow_up and reasoning: {text[:200]!r}")
    try:
        choice, power = int(str(d["choice"]).strip().lstrip("#")), float(d["power"])
    except (TypeError, ValueError):
        raise InvalidShot(f"choice and power must be numbers: {text[:200]!r}")
    if not 1 <= choice <= n:
        raise InvalidShot(f"choice {choice} is not one of the targets 1-{n}")
    snapped = min(POWERS, key=lambda p: abs(p - power))
    if abs(snapped - power) > 0.001:
        raise InvalidShot(f"power {power} is not one of {', '.join(map(str, POWERS))}")
    fu = d["follow_up"]
    if isinstance(fu, str):
        fu = fu.strip().lower() in ("true", "yes", "1")
    return {"choice": choice, "power": snapped, "follow_up": bool(fu), "reasoning": str(d["reasoning"])}


# --- Shots ---

def nearest_wall(segments: list[dict], pos) -> tuple[dict, list, float]:
    """(segment, closest point on it, distance from pos to the segment)."""
    best, best_d = None, math.inf
    for s in segments:
        d = segment_distance(pos, s["a"], s["b"])
        if d < best_d:
            best, best_d = s, d
    ax, ay, bx, by = best["a"][0], best["a"][1], best["b"][0], best["b"][1]
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((pos[0] - ax) * dx + (pos[1] - ay) * dy) / (dx * dx + dy * dy or 1)))
    return best, [ax + t * dx, ay + t * dy], best_d


def take_turn(env, target: dict, power: float, follow_up: bool, shots_left: int, meta: dict) -> dict:
    """Fire at the target; optionally fire the follow-up; wait for rest. Returns the turn record."""
    assert power in POWERS, "the Boundary-Breaker only takes hard shots"
    info = env.level_info
    segments, radius = info["walls"]["segments"], info["ball_radius"]
    obs, _ = env.state()
    ball = tuple(obs["ball_position"])
    env.step({"type": "shoot", "angle": target["angle"], "power": power,
              "meta": {**meta, "target": target["description"], "follow_up_shot": False}})
    fired = [env.last_info["fired"]]
    fu = None
    if follow_up and shots_left >= 2:
        fu = {"fired": False, "reason": f"ball did not come within {FOLLOW_UP_WALL_PX:.0f} px of a wall "
                                        f"within {FOLLOW_UP_MAX_TICKS} ticks"}
        for t in range(FOLLOW_UP_MAX_TICKS):
            obs, _ = env.step({"type": "wait", "ticks": 1})
            if obs["in_hole"]:
                fu = {"fired": False, "reason": "ball went in the hole"}
                break
            speed = math.hypot(*obs["ball_velocity"])
            if speed < FOLLOW_UP_MIN_SPEED:
                fu = {"fired": False, "reason": f"ball slowed below {FOLLOW_UP_MIN_SPEED:.0f} px/s after {t + 1} ticks"}
                break
            pos = obs["ball_position"]
            seg, point, d = nearest_wall(segments, pos)
            if d - radius <= FOLLOW_UP_WALL_PX:
                angle2 = angle_to(pos, point)
                env.step({"type": "shoot", "angle": angle2, "power": power,
                          "meta": {**meta, "target": f"nearest wall (segment {seg['id']})", "follow_up_shot": True}})
                fired.append(env.last_info["fired"])
                fu = {"fired": fired[-1], "after_ticks": t + 1, "speed": round(speed, 1),
                      "wall_gap_px": round(d - radius, 1), "segment": seg["id"], "angle": round(angle2, 2),
                      "kind": seg["kind"]}
                break
    elif follow_up:
        fu = {"fired": False, "reason": "no shot left in the budget for a follow-up"}
    obs, _ = env.wait_until_rest()
    return {"ball_before": [round(v, 1) for v in ball], "angle": round(target["angle"], 2), "power": power,
            "follow_up": fu, "shots_fired": sum(fired), "ball_after": [round(v, 1) for v in obs["ball_position"]],
            "in_hole": obs["in_hole"]}


# --- Run ---

def run_boundary_breaker(total_shots: int, seed: int, picker: str = "vlm", monitor=None,
                         coverage: Coverage | None = None, walls: WallCoverage | None = None, bugs=(),
                         godot: str | None = None, log=print, llm: str = DEFAULT_LLM) -> dict:
    coverage = coverage or Coverage()
    walls = walls or WallCoverage()
    shooter = make_shooter(llm, temperature=0.0, timeout_s=60, log=log) if picker == "vlm" else None
    turns: list[dict] = []
    traces: list[str] = []
    visit_no = [0]
    t_start = time.perf_counter()
    log(f"Boundary-Breaker: picker {picker}"
        + (f", backend {shooter.backend}, model {shooter.model}, server {shooter.server_version}" if shooter else "")
        + f", {total_shots} shots, seed {seed}, bugs {list(bugs) or 'none'}")

    def play_level(env, level: str, budget: int, label: str, levels_after: int) -> dict:
        visit_no[0] += 1
        trace = OUT / "env_traces" / f"bb_{picker}_{level}_{visit_no[0]}.json"
        traces.append(str(trace))
        obs = env.reset(seed=seed, level=level, trace_path=trace)
        name = env.level_info["level"]
        visit = {"ended": "budget used", "exhausted": False, "stop": None}
        level_turns: list[dict] = []
        used = 0
        while used < budget:
            ball = tuple(obs["ball_position"])
            menu = build_menu(env, walls, ball)
            if not menu:
                visit.update(exhausted=True, ended="no target left")
                break
            wall_before, cell_before = walls.percent(name), coverage.percent(name)
            api_s = 0.0
            if shooter:
                frame = shooter.frame
                history = "\n".join(
                    [f"Your last {len(level_turns[-HISTORY:])} turn(s) on this level:"] +
                    [f"- {t['target']}, power {t['power']}, follow-up "
                     f"{'fired' if t['follow_up'] and t['follow_up']['fired'] else 'not fired'}: "
                     f"wall coverage {t['wall_gain']:+.1f}%" for t in level_turns[-HISTORY:]]) if level_turns \
                    else "Your turns on this level so far: none."
                speed = math.hypot(*obs["ball_velocity"])
                prompt = PROMPT.format(
                    frame=frame.describe(), level_label=label, ball=frame.pt(*ball),
                    motion="at rest" if speed < 5 else f"moving at {speed:.0f} px/s", wall_cov=wall_before,
                    n_segments=len(env.level_info["walls"]["segments"]), history=history,
                    menu=menu_lines(menu, frame), shots_left=budget - used)
                n_calls = len(shooter.call_seconds)
                try:
                    pick = shooter.ask(env.screenshot(), prompt, lambda text: parse_pick(text, len(menu)), CHOICE_SCHEMA)
                except ShotError as e:
                    visit.update(stop=str(e), ended="model failed")
                    log(f"STOPPED on {level}: {e}")
                    break
                api_s = sum(shooter.call_seconds[n_calls:])
            else:
                pick = heuristic_pick(menu)
            target = menu[pick["choice"] - 1]
            meta = {"agent": "boundary_breaker", "picker": picker}
            if shooter:
                meta.update(backend=shooter.backend, model=shooter.model, server_version=shooter.server_version)
            turn = take_turn(env, target, pick["power"], pick["follow_up"], budget - used, meta)
            used += turn["shots_fired"] or 1
            obs, _ = env.state()
            entry = {"level": level, "visit": visit_no[0], "turn": len(level_turns) + 1, "picker": picker,
                     "menu": [{k: t[k] for k in ("n", "type", "description", "aim", "fast_hits", "clear", "distance")}
                              for t in menu],
                     "choice": pick["choice"], "target": target["description"], "target_aim": target["aim"],
                     "reasoning": pick["reasoning"], "api_seconds": round(api_s, 2), **turn,
                     "wall_coverage_before": round(wall_before, 1), "wall_coverage_after": round(walls.percent(name), 1),
                     "wall_gain": round(walls.percent(name) - wall_before, 1),
                     "cell_coverage_after": round(coverage.percent(name), 1),
                     "cell_gain": round(coverage.percent(name) - cell_before, 1)}
            turns.append(entry)
            level_turns.append(entry)
            fu = turn["follow_up"]
            fu_text = ("" if fu is None else f" | follow-up fired after {fu['after_ticks']} ticks at {fu['speed']:.0f} px/s, "
                       f"{fu['wall_gap_px']:.0f} px from {'a border wall' if fu['kind'] == 'border' else 'an obstacle'}" if fu["fired"] else f" | follow-up not fired: {fu['reason']}")
            log(f"[{level} ({label}) turn {entry['turn']}, shots {used}/{budget}] {target['description']} "
                f"| angle {turn['angle']:.1f}, power {turn['power']}{fu_text} | wall coverage {wall_before:.0f}% -> "
                f"{walls.percent(name):.0f}%, cells {coverage.percent(name):.0f}%{' | HOLED' if turn['in_hole'] else ''}"
                + (f"\n    reasoning: {pick['reasoning']}" if shooter else ""))
            if turn["in_hole"]:
                visit["ended"] = "holed"
                break
        visit["used"] = used
        log(f"[{level}] visit done ({visit['ended']}): wall coverage {walls.percent(name):.1f}% "
            f"({walls.summary(name)['hit_fast']}/{walls.summary(name)['segments']} segments hit hard), "
            f"cell coverage {coverage.percent(name):.1f}%")
        return visit

    wall_score = lambda lv: walls.percent(f"{lv}.tscn") if f"{lv}.tscn" in walls.levels else 0.0
    with GolfEnv(godot=godot, render=shooter is not None, bugs=list(bugs), monitor=monitor,
                 observers=[coverage, walls]) as env:
        sched = run_levels(total_shots, lambda lv, b, label, after: play_level(env, lv, b, label, after),
                           wall_score, log)
    result = {"agent": "boundary_breaker", "picker": picker, "seed": seed, "bugs": list(bugs),
              "backend": shooter.backend if shooter else None, "model": shooter.model if shooter else None,
              "server_version": shooter.server_version if shooter else None,
              "shots": total_shots - sched["shots_left"], "planned_shots": total_shots, "turns": len(turns),
              "follow_ups_fired": sum(1 for t in turns if t["follow_up"] and t["follow_up"]["fired"]),
              "stopped_early": sched["stopped"], "visits": sched["visits"],
              "levels_reached": list(dict.fromkeys(v["level"] for v in sched["visits"])),
              "seconds": round(time.perf_counter() - t_start, 1),
              "api_seconds": [round(s, 2) for s in shooter.call_seconds] if shooter else [],
              "wall_coverage": {n: walls.summary(n) for n in walls.levels},
              "wall_coverage_overall": round(walls.overall(), 1),
              "cell_coverage": {n: round(coverage.percent(n), 1) for n in coverage.levels},
              "traces": traces, "turn_log": turns}
    result["log_path"] = save_run_log(result, f"boundary_breaker_{picker}", log)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--picker", choices=("vlm", "heuristic"), default="vlm")
    ap.add_argument("--llm", choices=LLM_CHOICES, default=DEFAULT_LLM)
    ap.add_argument("--shots", type=int, default=50)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--bug", action="append", default=[])
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    monitor, coverage, walls = InvariantMonitor(), Coverage(), WallCoverage()
    try:
        r = run_boundary_breaker(args.shots, args.seed, args.picker, monitor, coverage, walls, args.bug,
                                 args.godot, llm=args.llm)
    except ShotError as e:
        sys.exit(f"FAILED: {e}")

    expected = {b["flag"]: b["expected_rule"] for b in json.loads((HARNESS / "bugs.json").read_text())["bugs"]}
    print(f"\nBoundary-Breaker ({args.picker}), bugs {args.bug or 'none'}, seed {args.seed}: {r['shots']} shots in "
          f"{r['turns']} turns ({r['follow_ups_fired']} follow-ups fired), {len(r['levels_reached'])} levels, "
          f"{r['seconds']:.0f} s")
    for name in walls.levels:
        s = walls.summary(name)
        print(f"  {name}: wall coverage {s['wall_coverage']:.1f}% ({s['hit_fast']}/{s['segments']} segments hit "
              f"hard), cell coverage {coverage.percent(name):.1f}%")
    print(f"  overall: wall coverage {walls.overall():.1f}%, cell coverage {coverage.overall():.1f}%")
    for bug in args.bug:
        rule = expected.get(bug)
        hit = next((v for v in monitor.violations if v["rule"] == rule), None)
        print(f"bug {bug} (expected rule {rule}): " +
              (f"CAUGHT at shot {hit['shots_total']} ({hit['level']}, tick {hit['tick']}): {hit['explanation']}"
               if hit else "not caught"))
    others = [v for v in monitor.violations if v["rule"] not in {expected.get(b) for b in args.bug}]
    print(f"other violations: {len(others)}" + "".join(f"\n  [{v['rule']}] {v['level']} tick {v['tick']}, shot "
                                                        f"{v['shots_total']}: {v['explanation']}" for v in others))


if __name__ == "__main__":
    main()
