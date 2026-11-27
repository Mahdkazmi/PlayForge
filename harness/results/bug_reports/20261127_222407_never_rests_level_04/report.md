# never_rests on level_04

**What goes wrong:** ball has been moving for 29.3 s since its last shot (peak 406 px/s); damping should stop it within 18.2 s (limit 29.3 s); now at 17.0 px/s

**Known anomaly level04_zone_bounce_top:** classified 2026-11-23: original-game behaviour, low severity. Same mechanism as level04_zone_bounce, at the top wall under level 4's upward push zone: the perfectly elastic ball (bounce 1.0) is pushed into the wall and bounces for up to about 45 s, up to about 600 px high for the first 10 s. Never forever; the player can shoot while the ball moves, so there is no lock-out. Whether it is a bug or intended is the designer's call.

**Game:** seed 12345, build flags none

## Steps to reproduce (0 shots)

0. Start of the level, then place the ball at (1344.0, 845.0) at rest (test hook command place)

The rule fires on tick 3521 (29.34 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Start moved up to +-5 px: 4/10
- Start moved up to +-20 px: 5/10
- Start moved up to +-50 px: 1/10

## Replay it

Shortest (from the placed state, if any):

    python harness/monitor_trace.py harness/results/bug_reports/20261127_222407_never_rests_level_04/minimal_trace.json

The recorded evidence (0 shots from a ball placed at (1344, 845) with the test-only place command, not from agent play; confirmed by exact replay):

    python harness/monitor_trace.py harness/results/bug_reports/20261127_222407_never_rests_level_04/full_trace.json

## Evidence

![moment of the bug](evidence.png)
