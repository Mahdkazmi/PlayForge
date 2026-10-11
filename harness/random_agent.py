"""Random agent for 2DGolf, and a determinism check of the live env.

    python harness/random_agent.py [--seed 12345] [--agent-seed 7] [--shots 8] [--godot PATH]

Plays one episode of random shots on level 1 through GolfEnv. After each shot it
either waits for the ball to come to rest, or waits a random 30-180 ticks so the
next shot hits a moving ball. The same episode is run three times:
  run 1: fresh Godot process (its trace is saved to --trace, default harness/out/)
  run 2: another fresh Godot process
  run 3: run 2's process, reset again (checks reset leaves no state behind)
and the state hash after every shot is compared across the runs.
"""

import argparse
import random
import sys

from golf_env import GolfEnv, OUT


def episode(env: GolfEnv, seed: int, agent_seed: int, shots: int, trace_path) -> list[dict]:
    rng = random.Random(agent_seed)
    env.reset(seed=seed, level="level_01", trace_path=trace_path)
    rows = []
    for i in range(1, shots + 1):
        angle, power = rng.uniform(-180.0, 180.0), rng.uniform(0.15, 1.0)
        obs, shot_hash = env.step({"type": "shoot", "angle": angle, "power": power})
        fired = env.last_info["fired"]
        speed_at_shot = None
        if rng.random() < 0.4:
            obs, hash_after = env.step({"type": "wait", "ticks": rng.randint(30, 180)})
            then = "wait"
        else:
            obs, hash_after = env.wait_until_rest()
            then = "rest"
        rows.append({"shot": i, "angle": angle, "power": power, "fired": fired, "then": then,
                     "tick": obs["tick"], "pos": obs["ball_position"], "in_hole": obs["in_hole"],
                     "shot_hash": shot_hash, "hash": hash_after})
        if obs["in_hole"]:
            break
    env.wait_until_rest()  # let the last shot finish so the trace ends at rest
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=12345, help="game seed")
    ap.add_argument("--agent-seed", type=int, default=7, help="seed for the agent's random choices")
    ap.add_argument("--shots", type=int, default=8)
    ap.add_argument("--trace", default=str(OUT / "random_agent_run1.json"),
                    help="where to save run 1's trace (harness/traces/ holds the reference copies)")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    run = lambda env, n, trace: episode(env, args.seed, args.agent_seed, args.shots, trace)
    with GolfEnv(godot=args.godot) as env:
        run1 = run(env, 1, args.trace)
    with GolfEnv(godot=args.godot, fresh_process=False) as env:  # run 3 reuses this process
        run2 = run(env, 2, OUT / "random_agent_run2.json")
        run3 = run(env, 3, OUT / "random_agent_run3.json")

    print(f"{'shot':>4} {'angle':>8} {'power':>5} {'fired':>5} {'then':>4} {'tick':>5}  {'ball position':>20}  "
          f"{'hash after shot':16}  run2  run3")
    all_same = len(run1) == len(run2) == len(run3)
    for a, b, c in zip(run1, run2, run3):
        same2 = a["shot_hash"] == b["shot_hash"] and a["hash"] == b["hash"]
        same3 = a["shot_hash"] == c["shot_hash"] and a["hash"] == c["hash"]
        all_same &= same2 and same3
        pos = f"({a['pos'][0]:.2f}, {a['pos'][1]:.2f})"
        print(f"{a['shot']:>4} {a['angle']:>8.2f} {a['power']:>5.2f} {str(a['fired']):>5} {a['then']:>4} "
              f"{a['tick']:>5}  {pos:>20}  {a['hash'][:16]}  {'same' if same2 else 'DIFF':4}  {'same' if same3 else 'DIFF'}")
    print()
    print("hashes after every shot identical in all 3 runs" if all_same else "RUNS DIFFER")
    print(f"trace saved: {args.trace}")
    sys.exit(0 if all_same else 1)


if __name__ == "__main__":
    main()
