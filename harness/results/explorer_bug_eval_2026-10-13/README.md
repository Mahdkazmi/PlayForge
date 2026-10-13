# Explorer vs random agent on planted bugs (2026-10-13)

Explorer (candidate picking, after the push-zone / failed-spot / hole-path /
leftover-shot fixes) with each bug on alone, 3 runs x 50 shots, clean game otherwise.
Produced by `harness/explorer_bug_eval.py` at commit `b5c4bcf`.

- Model: qwen3-vl:4b via Ollama 0.40.3 (`--llm local`), temperature 0, on a GTX 1660 SUPER
- Seeds: game seeds 12346, 12347, 12348 (the random baseline's runs 1-3)
- Random agent numbers: `random_bug_baseline.json` (`harness/bug_baseline.py`,
  2026-10-11, same seeds, agent seeds 1-3)
- Shots-to-first-catch counts shots from the start of the run

## Catching bugs

| Bug | Explorer caught | Explorer avg shots to first catch | Random caught | Random avg shots to first catch |
|---|---|---|---|---|
| `wall_gap` | 0/3 | - | 0/3 | - |
| `fast_wall_shot` | 0/3 | - | 2/3 | 18.5 (29, 8) |
| `hole_offset` | 3/3 | 11.3 (12, 11, 11) | 3/3 | 18.0 (8, 15, 31) |

## Explorer coverage per run

| Bug | Run | Seed | Level 1 | Level 2 | Level 3 | Level 4 | Overall | Stopped within 60 px |
|---|---|---|---|---|---|---|---|---|
| wall_gap | 1 | 12346 | 28.0% | 30.8% | 20.0% | 18.7% | 24.0% | 49/50 |
| wall_gap | 2 | 12347 | 38.3% | 33.5% | 20.0% | 18.7% | 27.2% | 50/50 |
| wall_gap | 3 | 12348 | 28.0% | 30.8% | 15.9% | 18.4% | 22.8% | 50/50 |
| fast_wall_shot | 1 | 12346 | 37.9% | 30.8% | 20.0% | 19.9% | 26.8% | 50/50 |
| fast_wall_shot | 2 | 12347 | 38.3% | 31.2% | 20.0% | 18.7% | 26.7% | 50/50 |
| fast_wall_shot | 3 | 12348 | 38.3% | 31.6% | 19.5% | 18.4% | 26.6% | 50/50 |
| hole_offset | 1 | 12346 | 32.7% | 29.8% | 20.0% | 18.9% | 25.0% | 50/50 |
| hole_offset | 2 | 12347 | 38.3% | 31.6% | 20.0% | 18.7% | 26.8% | 50/50 |
| hole_offset | 3 | 12348 | 38.3% | 31.8% | 19.5% | 18.4% | 26.6% | 50/50 |

No other violations in any run. Every run: levels 1 and 2 holed after about 11 shots,
levels 3 and 4 used their whole budget; no shots were left over for revisits.
(Random agent, 50 shots, earlier comparison run: 52.2% overall coverage.)

## Why the Explorer misses two bugs

- `fast_wall_shot` needs a shot fired while the ball moves faster than 400 px/s near
  a wall. The Explorer always waits for the ball to rest before shooting, so it cannot
  trigger it; the random agent shoots a moving ball about 40% of the time.
- `wall_gap` needs the ball to hit level 1's bottom wall at x 1600-1650. The Explorer
  rolls gently to stop on cell centres and never hits a wall at speed; its closest stop
  to the gap was 175 px away. Shots like that are the Boundary-Breaker agent's job.
- Level 3 is capped near 20%: its push zone, which covers most of the level and the
  hole, counts as blocked for straight paths. Level 4 is similar (~19%).

## Files

- `summary.json`: per-run results (catch, violations, coverage, level visits)
- `random_bug_baseline.json`: the random agent's baseline these are compared with
- `details/explorer_<bug>_<run>.json`: every shot (candidates, choice, angle, power,
  stop point, miss distance, coverage gained, reasoning)
- `logs/explorer_bug_eval_<bug>_<run>.log`: console log of each run
