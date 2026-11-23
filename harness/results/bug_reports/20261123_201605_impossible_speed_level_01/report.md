# impossible_speed on level_01

**What goes wrong:** speed reached 2667.7 px/s after a shot of 1578 px/s at 90 deg on a ball moving at 1563.4 px/s; damping, area gravity (350 px/s^2) and the shot allow at most 1564.4 px/s

**Game:** seed 12348, build flags fast_wall_shot

## Steps to reproduce (1 shot, cut down from 3)

0. Start of the level, then place the ball at (832.3, 851.0) moving at (1324.4, -840.6) px/s (test hook command place)
1. angle 90.00 deg, power 1.000, immediately

The rule fires on tick 3 (0.03 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Small input noise on all shots (angle +-0.5 deg, power +-1%): 10/10
- Medium input noise on all shots (angle +-2.0 deg, power +-4%): 10/10
- Large input noise on all shots (angle +-5.0 deg, power +-10%): 10/10
- Control: the same input on the game without fast_wall_shot does not fire the rule: the flagged code is the cause

## Replay it

Shortest (from the placed state, if any):

    python harness/monitor_trace.py harness/results/bug_reports/20261123_201605_impossible_speed_level_01/minimal_trace.json --bug fast_wall_shot

In normal play from the level start (3 shots, as the agent played them; confirmed by exact replay):

    python harness/monitor_trace.py harness/results/bug_reports/20261123_201605_impossible_speed_level_01/full_trace.json --bug fast_wall_shot

## Evidence

![moment of the bug](evidence.png)
