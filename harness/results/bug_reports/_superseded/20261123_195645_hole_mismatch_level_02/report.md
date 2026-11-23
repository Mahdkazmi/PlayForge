# hole_mismatch on level_02

**What goes wrong:** ball is marked in the hole but is 13.0 px from it (the game only scores within 6 px)

**Game:** seed 12349, build flags hole_offset

## Steps to reproduce (7 shots, cut down from 7)

1. angle 20.25 deg, power 0.089, with the ball at rest
2. angle 5.71 deg, power 0.109, with the ball at rest
3. angle -164.73 deg, power 0.241, with the ball at rest
4. angle -16.05 deg, power 0.080, with the ball at rest
5. angle 42.39 deg, power 0.174, with the ball at rest
6. angle -45.23 deg, power 0.136, with the ball at rest
7. angle 22.91 deg, power 0.056, with the ball at rest

The rule fires on tick 7866 (65.55 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Small input noise on all shots (angle +-0.5 deg, power +-1%): 9/10
- Medium input noise on all shots (angle +-2.0 deg, power +-4%): 2/10
- Large input noise on all shots (angle +-5.0 deg, power +-10%): 2/10
- Small input noise on last shot only (angle +-0.5 deg, power +-1%): 10/10
- Medium input noise on last shot only (angle +-2.0 deg, power +-4%): 10/10
- Large input noise on last shot only (angle +-5.0 deg, power +-10%): 9/10

## Replay it

    python harness/monitor_trace.py harness/results/bug_reports/20261123_195645_hole_mismatch_level_02/minimal_trace.json --bug hole_offset

## Evidence

![moment of the bug](evidence.png)
