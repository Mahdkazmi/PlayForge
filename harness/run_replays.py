"""Replay a trace N times in fresh Godot processes and check they all agree.

    python harness/run_replays.py <trace.json> [-n 10] [--godot PATH]

The Godot executable comes from --godot, else the GODOT environment variable,
else `godot` on PATH. Each run's full result is written to harness/out/.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HARNESS = Path(__file__).resolve().parent
REPO = HARNESS.parent
GAME = REPO / "games" / "2DGolf"
OUT = HARNESS / "out"


def replay_once(godot: str, trace: Path, out_file: Path) -> dict:
    cmd = [
        godot, "--headless", "--fixed-fps", "120",
        "--path", str(GAME), "--script", str(HARNESS / "replay.gd"),
        "--", str(trace.resolve()), f"--out={out_file}",
    ]
    bugs = json.loads(trace.read_text()).get("bugs")
    if bugs:  # the trace was recorded with planted bugs on: replay with the same ones
        cmd.append("--bug=" + ",".join(bugs))
    if out_file.exists():
        out_file.unlink()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if not out_file.exists():
        sys.exit(f"replay failed (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    return json.loads(out_file.read_text())


def first_divergence(a: dict, b: dict):
    """First checkpoint tick where two runs' hashes differ (or one is missing)."""
    for t in sorted(set(a) | set(b), key=int):
        if a.get(t) != b.get(t):
            return int(t)
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("trace", type=Path)
    ap.add_argument("-n", type=int, default=10, help="number of replays (default 10)")
    ap.add_argument("--godot", default=os.environ.get("GODOT", "godot"))
    args = ap.parse_args()

    OUT.mkdir(exist_ok=True)
    runs = []
    for i in range(1, args.n + 1):
        r = replay_once(args.godot, args.trace, OUT / f"{args.trace.stem}_run{i:02d}.json")
        runs.append(r)
        vs = r.get("vs_recording")
        vs_txt = f"  vs recording: {vs['compared'] - vs['mismatches']}/{vs['compared']} match" if vs else ""
        print(f"run {i:2d}: {r['reason']:7s} tick {r['end_tick']:5d}  "
              f"checkpoints {len(r['checkpoints']):3d}  hash {r['final_hash'][:16]}{vs_txt}")

    ref = runs[0]
    final_same = sum(r["final_hash"] == ref["final_hash"] for r in runs)
    diverged = [(i + 1, first_divergence(ref["checkpoints"], r["checkpoints"])) for i, r in enumerate(runs)]
    diverged = [(i, t) for i, t in diverged if t is not None]

    print()
    print(f"final hashes matching run 1: {final_same}/{len(runs)}")
    if diverged:
        for i, t in diverged:
            print(f"run {i} checkpoints diverge from run 1 at tick {t}")
    else:
        print(f"per-60-tick checkpoint hashes: identical in all {len(runs)} runs "
              f"({len(ref['checkpoints'])} checkpoints each)")
    bad = []
    if "vs_recording" in ref:
        bad = [i + 1 for i, r in enumerate(runs) if r["vs_recording"]["mismatches"]]
        if bad:
            print(f"checkpoints vs original recording: mismatch in runs {bad}, "
                  f"first at tick {ref['vs_recording']['first_mismatch_tick']}")
        else:
            print(f"checkpoints vs original recording: all {ref['vs_recording']['compared']} match in every run")
    sys.exit(0 if final_same == len(runs) and not diverged and not bad else 1)


if __name__ == "__main__":
    main()
