# hole_mismatch on level_02

**What goes wrong:** ball is marked in the hole but is 13.0 px from it (the game only scores within 6 px)

**Game:** seed 12349, build flags hole_offset

## Steps to reproduce (1 shot, cut down from 7)

0. Start of the level, then place the ball at (1346.3, 466.6) at rest (test hook command place)
1. angle 22.91 deg, power 0.056, with the ball at rest

The rule fires on tick 629 (5.24 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Small input noise on all shots (angle +-0.5 deg, power +-1%): 10/10
- Medium input noise on all shots (angle +-2.0 deg, power +-4%): 10/10
- Large input noise on all shots (angle +-5.0 deg, power +-10%): 10/10
- Control: the same input on the game without hole_offset does not fire the rule: the flagged code is the cause

## Replay it

Shortest (from the placed state, if any):

    python harness/monitor_trace.py harness/results/bug_reports/20261123_201633_hole_mismatch_level_02/minimal_trace.json --bug hole_offset

In normal play from the level start (7 shots, as the agent played them; confirmed by exact replay):

    python harness/monitor_trace.py harness/results/bug_reports/20261123_201633_hole_mismatch_level_02/full_trace.json --bug hole_offset

## Evidence

![moment of the bug](evidence.png)
