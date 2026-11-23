# out_of_bounds on level_01

**What goes wrong:** ball centre (1639.9, 877.0) is outside the course (x 204-1718, y 205-877): it has passed through a wall

**Game:** seed 12350, build flags wall_gap

## Steps to reproduce (1 shot, cut down from 6)

0. Start of the level, then place the ball at (951.6, 753.0) moving at (1265.6, 293.7) px/s (test hook command place)
1. angle -65.04 deg, power 1.000, immediately

The rule fires on tick 381 (3.17 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Small input noise on all shots (angle +-0.5 deg, power +-1%): 6/10
- Medium input noise on all shots (angle +-2.0 deg, power +-4%): 1/10
- Large input noise on all shots (angle +-5.0 deg, power +-10%): 3/10
- Control: the same input on the game without wall_gap does not fire the rule: the flagged code is the cause

## Replay it

Shortest (from the placed state, if any):

    python harness/monitor_trace.py harness/results/bug_reports/20261123_201533_out_of_bounds_level_01/minimal_trace.json --bug wall_gap

In normal play from the level start (6 shots, as the agent played them; confirmed by exact replay):

    python harness/monitor_trace.py harness/results/bug_reports/20261123_201533_out_of_bounds_level_01/full_trace.json --bug wall_gap

## Evidence

![moment of the bug](evidence.png)
