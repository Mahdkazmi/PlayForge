"""CI: PLAY FORGE tests the game. The Coordinator plays a build with a planted bug and must catch it; it plays the
clean game and must raise no violation. Headless, no model (the vision inspector needs a GPU and Ollama, which CI
runners do not have, so the inspector arm is left out here; it is tested in the evaluation, not in CI).

    python ci_smoke.py [--out DIR]

The frozen coordinator.run() is called unchanged. One thing differs from the evaluation, for CI only: its games are
started headless instead of rendered. Rendering exists only to give the inspector screenshots (Team(frames=True)), and
test_team.py case 4 shows rendering does not change the physics. Writes each run's result JSON to --out, and the bug
report of the catch (bug_report.build) when there is one, as CI artifacts.
"""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import coordinator  # noqa: E402
import team as team_module  # noqa: E402

CASES = [  # (bug, seed, budget s, expected rule): hole_offset is caught in round 2 (about 23 s) in the evaluation
    ("hole_offset", 12347, 120.0, "hole_mismatch"),
    ("clean", 12346, 40.0, None),
]


class HeadlessTeam(team_module.Team):
    def __init__(self, *a, **k):
        k["frames"] = False  # CI only: no screenshots needed without the inspector
        super().__init__(*a, **k)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE / "out" / "ci")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    coordinator.Team = HeadlessTeam
    failed = []
    for bug, seed, budget, rule in CASES:
        r = coordinator.run(seed, [] if bug == "clean" else [bug], budget, "ucb1", ("boundary_breaker", "explorer_random"))
        (args.out / f"coordinator_{bug}_{seed}.json").write_text(json.dumps(r, indent=1, default=str), encoding="utf-8")
        rules = sorted({v["rule"] for v in r["violations"]})
        if rule:
            ok = rule in rules and r["first_catch"] is not None
            what = f"caught {rule} at {r['first_catch']['seconds']} s" if ok else f"not caught (violations: {rules})"
        else:
            ok = not r["violations"]
            what = "0 violations" if ok else f"false alarms: {rules}"
        print(f"{'PASS' if ok else 'FAIL'}  {bug} seed {seed}, {budget:.0f} s budget: {what}; "
              f"{sum(a['rounds'] for a in r['arms_used'].values())} rounds, coverage {r['combined_coverage']}")
        if not ok:
            failed.append(bug)
    print("smoke:", "all pass" if not failed else f"FAILED: {', '.join(failed)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
