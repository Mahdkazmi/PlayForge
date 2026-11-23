# never_rests on level_04

**What goes wrong:** ball has been moving for 29.3 s since its last shot (peak 406 px/s); damping should stop it within 18.2 s (limit 29.3 s); now at 17.0 px/s

**Known anomaly level04_zone_bounce_top:** classified 2026-11-23: same mechanism as level04_zone_bounce, at the top wall under level 4's upward push zone; see its status. Added as its own entry (match region below) before the 2026-11-23 rerun of the comparison, so a hit there is not counted as an unexplained false alarm. Earlier evaluations are unchanged (the region of level04_zone_bounce is untouched).

**Game:** seed 12345, build flags none

## Steps to reproduce (0 shots, cut down from 0)

0. Start of the level, then place the ball at (1344.0, 845.0) at rest (test hook command place)

The rule fires on tick 3521 (29.34 s into the level).

## How reliable

- Exact replay: same tick in 3 of 3 fresh games (deterministic)
- Start moved up to +-5 px: 4/10
- Start moved up to +-20 px: 5/10
- Start moved up to +-50 px: 1/10

## Replay it

Shortest (from the placed state, if any):

    python harness/monitor_trace.py harness/results/bug_reports/20261123_205500_never_rests_level_04/minimal_trace.json

In normal play from the level start (0 shots, as the agent played them; confirmed by exact replay):

    python harness/monitor_trace.py harness/results/bug_reports/20261123_205500_never_rests_level_04/full_trace.json

## Evidence

![moment of the bug](evidence.png)
