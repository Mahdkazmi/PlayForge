# out_of_bounds on level_01

**What goes wrong:** ball centre (1639.9, 877.0) is outside the course (x 204-1718, y 205-877): it has passed through a wall

**Game:** seed 12350, build flags wall_gap

## Steps to reproduce (6 shots, cut down from 6)

1. angle 21.35 deg, power 1.000, with the ball at rest
2. angle -45.00 deg, power 1.000, 34 ticks (0.28 s) after shot 1, ball still moving
3. angle -17.69 deg, power 1.000, with the ball at rest
4. angle 45.00 deg, power 1.000, 15 ticks (0.12 s) after shot 3, ball still moving
5. angle 13.05 deg, power 1.000, with the ball at rest
6. angle -65.04 deg, power 1.000, 59 ticks (0.49 s) after shot 5, ball still moving

The rule fires on tick 3677 (30.64 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Small input noise on all shots (angle +-0.5 deg, power +-1%): 0/10
- Medium input noise on all shots (angle +-2.0 deg, power +-4%): 0/10
- Large input noise on all shots (angle +-5.0 deg, power +-10%): 1/10
- Small input noise on last shot only (angle +-0.5 deg, power +-1%): 1/10
- Medium input noise on last shot only (angle +-2.0 deg, power +-4%): 3/10
- Large input noise on last shot only (angle +-5.0 deg, power +-10%): 1/10

## Replay it

    python harness/monitor_trace.py harness/results/bug_reports/20261123_195352_out_of_bounds_level_01/minimal_trace.json --bug wall_gap

## Evidence

![moment of the bug](evidence.png)
