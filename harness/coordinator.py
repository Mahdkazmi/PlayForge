"""Coordinator: splits a time budget between the agents, round by round, with a UCB1 bandit.

    python harness/coordinator.py --bug hole_offset --seed 12346 [--budget 240] [--policy ucb1|equal]
                                  [--arms boundary_breaker,explorer_random,inspector] [--out FILE]

Arms (CLAUDE.md sections 6b-6d): the Boundary-Breaker and the Explorer with the random picker
play the game (cheap, a few seconds per shot); the vision inspector looks at one screenshot of a
ball at rest (costly, about 12 s per look). Each round the Coordinator picks ONE arm:
- a playing arm is granted ROUND_S seconds of play, or what is left of the budget if less (harness/team.py;
  it finishes the shot in progress, so a round runs over by up to one shot, about 5 s);
- the inspector looks at the newest screenshot it has not seen (it is unavailable until one exists).
The round's cost is the time it really took. The budget is the sum of the costs; the last round
can take the total a little past it (an inspector look is about 12 s and cannot be cut short).

Reward of a round, in [0, 1] (each kind of progress counted on its own, so the cheap agents' large
coverage gains cannot drown out a rare finding):
    score  = 0.5 * found   + 0.5 * mean(new cells, new wall segments, new level holed)
    reward = score * min(1, ROUND_S / cost)
"found" is 1 if the round produced a monitor violation (rule, level) or an inspector suspicion
(type, level) the team had not seen before; each "new ..." is 1 if the team as a whole (union of
the agents) gained at least one. Novelty is counted for the team, not per agent.

Policies: "ucb1" (each available arm once, then the arm with the highest mean reward +
sqrt(2 ln N / n)); "equal" (the arms in turn, the no-learning control). Rule-confirmed bugs (the
monitor) and model suspicions (the inspector) are reported in separate lists.
"""

import argparse
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bug_baseline import matches  # noqa: E402
from golf_env import HARNESS, godot_version  # noqa: E402
from shot_planner import region_of  # noqa: E402
from team import Team  # noqa: E402

ROUND_S = 10.0
PLAYERS = ("boundary_breaker", "explorer_random", "random")
ARMS = PLAYERS + ("inspector",)
DEFAULT_ARMS = ("boundary_breaker", "explorer_random", "inspector")  # the coordinated system; "random" is the baseline


def answer_key() -> tuple[dict, list, set]:
    """Expected rule per planted bug, known anomalies, and the visual bugs. Also reads hidden_bugs.json when it
    exists (hidden bugs written by a teammate after the agents were frozen; a null expected_rule = a visual bug)."""
    key = json.loads((HARNESS / "bugs.json").read_text(encoding="utf-8"))
    rules = {b["flag"]: b["expected_rule"] for b in key["bugs"]}
    visual = {b["flag"] for b in key.get("visual_bugs", [])}
    hidden = HARNESS / "hidden_bugs.json"
    if hidden.exists():
        for b in json.loads(hidden.read_text(encoding="utf-8"))["bugs"]:
            if b.get("expected_rule"):
                rules[b["flag"]] = b["expected_rule"]
            else:
                visual.add(b["flag"])
    return rules, key.get("known_anomalies", []), visual


def team_state(team: Team, inspector) -> dict:
    """What the team as a whole has found so far (sets, for novelty)."""
    cells = {(name, c) for a in team.agents for name, lv in a.cells.levels.items() for c in lv["visited"]}
    walls = {(name, s) for a in team.agents for name, lv in a.walls.levels.items() for s in lv["fast_hits"]}
    holed = set().union(*(a.holes.levels_holed for a in team.agents))
    found = {("rule", v["rule"], v["level"]) for v in team.violations()}
    if inspector:
        found |= {("model", s["suspicion"]["type"], s["level"]) for s in inspector.suspicions}
    return {"cells": cells, "walls": walls, "holed": holed, "found": found}


def suspicion_map(team: Team, inspector) -> dict:
    """Where the team's findings are: level -> region of the course (3x3) -> counts per finding, e.g.
    {"level_02.tscn": {"bottom-left": {"rule:impossible_speed": 2, "model:ball_drawn_off": 1}}}.
    Built from monitor violations and inspector suspicions. It is kept and reported; it does not steer
    the agents yet (hints to the agents are planned for FYP-2)."""
    grids = {name: lv for a in team.agents for name, lv in a.cells.levels.items()}

    def region(level, pos):
        lv = grids.get(level)
        if lv is None or pos is None:
            return "unknown"
        g = lv["grid"]
        i = min(max(int((pos[0] - g["origin"][0]) // g["cell"]), 0), g["cols"] - 1)
        j = min(max(int((pos[1] - g["origin"][1]) // g["cell"]), 0), g["rows"] - 1)
        return region_of(lv, i, j)

    out: dict = {}
    found = [(v["level"], v["snapshot"]["ball_position"], f"rule:{v['rule']}") for v in team.violations()]
    if inspector:
        found += [(s["level"], s["ball"], f"model:{s['suspicion']['type']}") for s in inspector.suspicions]
    for level, pos, kind in found:
        cell = out.setdefault(level, {}).setdefault(region(level, pos), {})
        cell[kind] = cell.get(kind, 0) + 1
    return out


def reward_of(before: dict, after: dict, cost: float) -> tuple[float, dict]:
    new = {k: len(after[k] - before[k]) for k in after}
    found = 1.0 if new["found"] else 0.0
    explore = sum(1.0 for k in ("cells", "walls", "holed") if new[k]) / 3
    score = 0.5 * found + 0.5 * explore
    return round(score * min(1.0, ROUND_S / max(cost, 1e-6)), 4), new


def choose(policy: str, available: list[str], stats: dict, turn: int) -> tuple[str, dict]:
    if policy == "equal":
        return available[turn % len(available)], {}
    for arm in available:
        if stats[arm]["n"] == 0:
            return arm, {}
    total = sum(stats[a]["n"] for a in available)
    ucb = {a: stats[a]["reward"] / stats[a]["n"] + math.sqrt(2 * math.log(total) / stats[a]["n"]) for a in available}
    return max(available, key=lambda a: (ucb[a], -available.index(a))), {a: round(v, 3) for a, v in ucb.items()}


def run(seed: int, bugs: list[str], budget: float, policy: str = "ucb1", arms=DEFAULT_ARMS, godot=None, llm="local",
        log=print) -> dict:
    rules, anomalies, visual = answer_key()
    condition = bugs[0] if bugs else "clean"
    expected = ("rule", rules[condition]) if condition in rules else (("model", None) if condition in visual else None)
    inspector = None
    if "inspector" in arms:
        from inspector import Inspector  # needs Ollama and Pillow; imported only when used
        inspector = Inspector(seed=seed, llm=llm, log=log)
    t0 = time.perf_counter()
    # Every system renders and keeps screenshots, so the time budget buys the same per-shot cost whatever the arms
    # (rendering is about 20% slower than headless; the random baseline would otherwise get more shots per second).
    with Team(seed=seed, bugs=bugs, godot=godot, frames=True) as team:
        agents = {k: team.add(k) for k in arms if k in PLAYERS}
        team.start()
        seen: set = set()
        stats = {a: {"n": 0, "reward": 0.0, "seconds": 0.0} for a in arms}
        rounds, spent, catch, turn = [], 0.0, None, 0
        state = team_state(team, inspector)
        while spent < budget:
            available = [a for a in arms if (a in agents and agents[a].alive())
                         or (a == "inspector" and team.newest_frame(seen) is not None)]
            if not available:
                if not any(ag.alive() for ag in agents.values()):
                    log("no arm can play any more: stopping early")
                    break
                available = [a for a in arms if a in agents and agents[a].alive()]
            arm, ucb = choose(policy, available, stats, turn)
            turn += 1
            detail = None
            if arm == "inspector":
                frame = team.newest_frame(seen)
                seen.add(id(frame))
                look = inspector.look(frame)
                cost = look["seconds"]
                detail = {k: look.get(k) for k in ("agent", "level", "ball", "seen", "off_px", "suspicion", "error")}
            else:
                ag = agents[arm]
                before_s = ag.gate.used_seconds
                ag.grant(seconds=min(ROUND_S, budget - spent))
                ag.wait_idle()
                cost = ag.gate.used_seconds - before_s
                if ag.error and ag.error != "stopped":
                    detail = {"agent_error": ag.error}
            after = team_state(team, inspector)
            reward, new = reward_of(state, after, cost)
            state = after
            spent += cost
            stats[arm]["n"] += 1
            stats[arm]["reward"] += reward
            stats[arm]["seconds"] += cost
            if catch is None and expected:
                hit = next((f for f in after["found"] if f[0] == expected[0] and (expected[1] is None or f[1] == expected[1])), None)
                if hit:
                    catch = {"seconds": round(spent, 1), "round": len(rounds) + 1, "arm": arm, "finding": list(hit)}
            rounds.append({"round": len(rounds) + 1, "arm": arm, "cost": round(cost, 2), "spent": round(spent, 1),
                           "new": new, "reward": reward, "ucb": ucb, **({"detail": detail} if detail else {})})
            log(f"round {len(rounds):3d} {arm:<17} {cost:5.1f} s  spent {spent:6.1f}/{budget:.0f}  reward {reward:.2f}  "
                f"new cells {new['cells']:3d} walls {new['walls']:2d} holed {new['holed']} found {new['found']}"
                + (f"  [{', '.join(f'{a} {v}' for a, v in ucb.items())}]" if ucb else ""))
        violations = []
        for v in team.violations():
            kind = ("caught" if expected and expected[0] == "rule" and v["rule"] == expected[1]
                    else next((f"anomaly:{a['id']}" for a in anomalies if matches(v, a)), "unexplained"))
            violations.append({"class": kind, "agent": v["agent"], "rule": v["rule"], "level": v["level"], "tick": v["tick"],
                               "position": v["snapshot"]["ball_position"], "explanation": v["explanation"]})
        result = {
            "condition": condition, "seed": seed, "policy": policy, "arms": list(arms), "budget_seconds": budget,
            "round_seconds": ROUND_S, "spent_seconds": round(spent, 1), "wall_clock_seconds": round(time.perf_counter() - t0, 1),
            "godot_version": godot_version(godot),
            "model": inspector.shooter.model if inspector else None,
            "server_version": inspector.shooter.server_version if inspector else None,
            "temperature": inspector.shooter.temperature if inspector else None,
            "expected": list(expected) if expected else None, "caught": catch is not None, "first_catch": catch,
            "arms_used": {a: {"rounds": s["n"], "seconds": round(s["seconds"], 1),
                              "mean_reward": round(s["reward"] / s["n"], 3) if s["n"] else None} for a, s in stats.items()},
            "agents": {k: a.progress() for k, a in agents.items()},
            "combined_coverage": team.combined_coverage(),
            "suspicion_map": suspicion_map(team, inspector),
            "violations": violations,
            "false_alarms": [v for v in violations if v["class"] == "unexplained"] if condition == "clean" else None,
            "suspicions": [{k: s[k] for k in ("agent", "level", "ball", "seen", "off_px", "suspicion") if k in s}
                           for s in (inspector.suspicions if inspector else [])],
            "inspector_looks": len(inspector.looks) if inspector else 0,
            "inspector_errors": sum(1 for x in inspector.looks if x["error"]) if inspector else 0,
            "rounds": rounds,
        }
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bug", default="clean", help="one planted bug, or clean")
    ap.add_argument("--seed", type=int, default=12346)
    ap.add_argument("--budget", type=float, default=240.0, help="seconds")
    ap.add_argument("--policy", choices=("ucb1", "equal"), default="ucb1")
    ap.add_argument("--arms", default=",".join(DEFAULT_ARMS))
    ap.add_argument("--llm", default="local")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()
    arms = tuple(a for a in args.arms.split(",") if a)
    if any(a not in ARMS for a in arms):
        sys.exit(f"unknown arm; choose from {', '.join(ARMS)}")
    r = run(args.seed, [] if args.bug == "clean" else [args.bug], args.budget, args.policy, arms, args.godot, args.llm)
    print(f"\n{r['condition']} seed {r['seed']}, {r['policy']}: spent {r['spent_seconds']} s of {r['budget_seconds']:.0f} "
          f"(wall clock {r['wall_clock_seconds']} s); caught: {r['first_catch'] or 'no'}")
    for a, s in r["arms_used"].items():
        print(f"  {a:<17} {s['rounds']:3d} rounds, {s['seconds']:6.1f} s, mean reward {s['mean_reward']}")
    print(f"  coverage {r['combined_coverage']}; violations {len(r['violations'])}; suspicions {len(r['suspicions'])} "
          f"in {r['inspector_looks']} looks")
    out = args.out or HARNESS / "out" / f"coordinator_{r['policy']}_{r['condition']}_{r['seed']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(r, indent=2), encoding="utf-8")
    print(f"saved {out}")


if __name__ == "__main__":
    main()
