# never_rests on level_04

**What goes wrong:** ball has been moving for 29.3 s since its last shot (peak 407 px/s); damping should stop it within 18.2 s (limit 29.3 s); now at 44.6 px/s

**Known anomaly level04_zone_bounce:** classified 2026-11-23: original-game behaviour, low severity. The ball is perfectly elastic (bounce 1.0); under a constant push zone it bounces against the wall like a superball until damping stops it. A rest scan of level 4 (ball placed at rest on a 20 px grid, 2390 points, 120 s cap) found no spot where it bounces forever; inside the push zones the ball settles in 10-20 s (travel plus bouncing), at the zones' outer edges (x 564-584 and x 1344-1364) in 20-50 s (bounces up to 220 px high at the bottom wall, up to about 600 px at the top wall). Levels 1-2 settle in under 0.75 s everywhere. The player is never locked out (Game.can_shoot_while_moving is true). Level and ball scenes are identical to the original download. Whether it is a bug or intended is the designer's call; reported as a low-severity physics issue. Bug reports: harness/results/bug_reports/*_never_rests_level_04 (bug_report.py). Traces: harness/traces/anomaly_level04_zone_bounce.json (bottom, from a real shot) and anomaly_level04_zone_bounce_top.json (top, placed ball).

**Game:** seed 12345, build flags none

## Steps to reproduce (0 shots)

0. Start of the level, then place the ball at (584.0, 225.0) at rest (test hook command place)

The rule fires on tick 3523 (29.36 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Start moved up to +-5 px: 6/10
- Start moved up to +-20 px: 2/10
- Start moved up to +-50 px: 0/10

## Replay it

Shortest (from the placed state, if any):

    python harness/monitor_trace.py harness/results/bug_reports/20261127_222324_never_rests_level_04/minimal_trace.json

The recorded evidence (0 shots from a ball placed at (584, 225) with the test-only place command, not from agent play; confirmed by exact replay):

    python harness/monitor_trace.py harness/results/bug_reports/20261127_222324_never_rests_level_04/full_trace.json

## Evidence

![moment of the bug](evidence.png)
