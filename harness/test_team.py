"""Regression test for the shared agent interface (harness/team.py). Needs the game ($GODOT), no model.

    python harness/test_team.py

An agent run through a Team must give exactly the results stored for the same agent, seed and
bug in the baseline files, however its budget is sliced and whether or not another agent plays
at the same time:
1. Boundary-Breaker, fast_wall_shot, seed 12346: one grant of all 25 shots.
2. The same, granted 3 shots at a time (paused 8 times).
3. Boundary-Breaker and the random-picker Explorer together on hole_offset, seed 12346, the first
   granted 5 seconds at a time and the second 2 shots at a time.
4. Boundary-Breaker as in 2, but with a game window and a screenshot every time the ball rests
   (Team(frames=True), what the vision inspector needs): rendering and screenshots must not
   change the physics.
Compared with results/bb_only_followup_speed50.json and results/explorer_random_only.json:
shots, coverage per level, and every violation (rule, tick, shot number).
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from team import Team  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"
STORED = {"boundary_breaker": "bb_only_followup_speed50.json", "explorer_random": "explorer_random_only.json"}


def stored(kind: str, condition: str, seed: int) -> dict:
    data = json.loads((RESULTS / STORED[kind]).read_text(encoding="utf-8"))
    run = next(r for r in data["runs"] if r["condition"] == condition and r["seed"] == seed)
    return run["agents"][0]


def differences(agent, condition: str, seed: int) -> list[str]:
    want = stored(agent.kind, condition, seed)
    got = {"shots": agent.monitor.total_shots,
           "cell_coverage": {n: round(agent.cells.percent(n), 1) for n in agent.cells.levels},
           "wall_coverage": {n: round(agent.walls.percent(n), 1) for n in agent.walls.levels},
           "violations": [(v["rule"], v["level"], v["tick"], v["shots_total"]) for v in agent.monitor.violations]}
    exp = {"shots": want["shots"], "cell_coverage": want["cell_coverage"], "wall_coverage": want["wall_coverage"],
           "violations": [(v["rule"], v["level"], v["tick"], v["shots_into_agent"]) for v in want["violations"]]}
    out = [f"{k}: got {got[k]}, stored {exp[k]}" for k in got if got[k] != exp[k]]
    if agent.error:
        out.append(f"agent error: {agent.error}")
    return out


def play(team: Team, grants: dict) -> int:
    """Grant every agent its slice again and again until all have finished; returns the number of rounds."""
    team.start()
    rounds = 0
    while any(a.alive() for a in team.agents):
        for a in team.agents:
            if a.alive():
                a.grant(**grants[a.kind])
        team.wait_idle()
        rounds += 1
    return rounds


def case(name: str, condition: str, seed: int, kinds: list[str], grants: dict, frames: bool = False) -> bool:
    with Team(seed=seed, bugs=[condition], frames=frames) as team:
        for k in kinds:
            team.add(k, shots=25)
        rounds = play(team, grants)
        bad = {a.kind: d for a in team.agents if (d := differences(a, condition, seed))}
        times = ", ".join(f"{a.kind} {a.gate.used_shots} shots in {a.gate.used_seconds:.0f} s" for a in team.agents)
        extra = f"; {len(team.frames)} screenshots kept" if frames else ""
        print(f"{'FAIL' if bad else 'ok  '} {name}: {rounds} rounds; {times}; combined {team.combined_coverage()}{extra}")
        for kind, diffs in bad.items():
            for d in diffs:
                print(f"       {kind}: {d}")
        return not bad


def main() -> None:
    ok = [
        case("Boundary-Breaker, one grant of 25 shots", "fast_wall_shot", 12346, ["boundary_breaker"],
             {"boundary_breaker": {"shots": 25}}),
        case("Boundary-Breaker, 3 shots at a time", "fast_wall_shot", 12346, ["boundary_breaker"],
             {"boundary_breaker": {"shots": 3}}),
        case("Boundary-Breaker (5 s at a time) and random-picker Explorer (2 shots at a time) together",
             "hole_offset", 12346, ["boundary_breaker", "explorer_random"],
             {"boundary_breaker": {"seconds": 5.0}, "explorer_random": {"shots": 2}}),
    ]
    if os.environ.get("PLAYFORGE_NO_RENDER"):  # CI runners have no GPU to render the game; run this case locally
        print("SKIP  rendered case (PLAYFORGE_NO_RENDER set: no GPU on this machine)")
    else:
        ok.append(case("Boundary-Breaker, 3 shots at a time, rendered with screenshots at rest", "fast_wall_shot", 12346,
                       ["boundary_breaker"], {"boundary_breaker": {"shots": 3}}, frames=True))
    sys.exit(0 if all(ok) else 1)


if __name__ == "__main__":
    main()
