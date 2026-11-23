# impossible_speed on level_01

**What goes wrong:** speed reached 2667.7 px/s after a shot of 1578 px/s at 90 deg on a ball moving at 1563.4 px/s; damping, area gravity (350 px/s^2) and the shot allow at most 1564.4 px/s

**Game:** seed 12348, build flags fast_wall_shot

## Steps to reproduce (3 shots, cut down from 3)

1. angle 21.08 deg, power 1.000, with the ball at rest
2. angle -32.41 deg, power 1.000, with the ball at rest
3. angle 90.00 deg, power 1.000, 3 ticks (0.03 s) after shot 2, ball still moving

The rule fires on tick 1889 (15.74 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Small input noise on all shots (angle +-0.5 deg, power +-1%): 2/10
- Medium input noise on all shots (angle +-2.0 deg, power +-4%): 1/10
- Large input noise on all shots (angle +-5.0 deg, power +-10%): 4/10
- Small input noise on last shot only (angle +-0.5 deg, power +-1%): 10/10
- Medium input noise on last shot only (angle +-2.0 deg, power +-4%): 10/10
- Large input noise on last shot only (angle +-5.0 deg, power +-10%): 10/10

## Replay it

    python harness/monitor_trace.py harness/results/bug_reports/20261123_195513_impossible_speed_level_01/minimal_trace.json --bug fast_wall_shot

## Evidence

![moment of the bug](evidence.png)
