"""CI: game regression checks (needs Godot 4.7.2 in $GODOT; runs the game headless, no model).

    python ci_regression.py

1. Each committed reference trace replays to its known final hash (the values in CLAUDE.md, "Reference final
   hashes"): a change to the game, the hook or the physics settings that alters play shows up here.
2. The recorded level-4 anomaly replays with all 81 checkpoints matching the original recording.
Both use run_replays.py, which already fails on any difference between replays or against a recording.
Exit code 0 only if everything matches.
"""

import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REFERENCE = {  # trace -> final hash (first 16 hex digits, as run_replays.py prints them)
    "level01_4shots": "7719e1f6b5ec6549",
    "level01_mouse_sim": "68ffe91fd2c40c93",
    "level01_random_agent": "850e8342e005c602",
    "my_run": "dba3dd19e3d21875",
}
ANOMALY = ("anomaly_level04_zone_bounce", 81)


def replay(trace: str, n: int) -> tuple[int, str]:
    p = subprocess.run([sys.executable, "run_replays.py", f"traces/{trace}.json", "-n", str(n)],
                       cwd=HERE, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def main() -> None:
    failed = []
    for trace, want in REFERENCE.items():
        code, out = replay(trace, 2)
        got = set(re.findall(r"hash ([0-9a-f]{16})", out))
        ok = code == 0 and got == {want}
        print(f"{'PASS' if ok else 'FAIL'}  {trace}: final hash {', '.join(sorted(got)) or 'none'} (expected {want})")
        if not ok:
            failed.append(trace); print(out)
    trace, n = ANOMALY
    code, out = replay(trace, 1)
    ok = code == 0 and f"all {n} match" in out
    print(f"{'PASS' if ok else 'FAIL'}  {trace}: {n} checkpoints against the original recording")
    if not ok:
        failed.append(trace); print(out)
    print("regression:", "all pass" if not failed else f"FAILED: {', '.join(failed)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
