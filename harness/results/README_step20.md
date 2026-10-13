# Step 20: Explorer bug evaluation

`explorer_bug_eval_step20.json` holds the per-run results (copied from
`harness/out/explorer_bug_eval.json`, produced by `harness/explorer_bug_eval.py`).

## What was run

- Agent: Explorer (picks one of up to 8 candidate destinations; the code computes angle
  and power so the ball stops there), model qwen3-vl:4b via Ollama 0.40.3, temperature 0
- Bugs, each on alone: `wall_gap`, `fast_wall_shot`, `hole_offset`
- 3 seeds x 50 shots per bug: game seeds 12346, 12347, 12348 (the random baseline's
  runs 1-3), Invariant Monitor on every tick, coverage over all four levels
- A bug is caught when its expected rule (`harness/bugs.json`) fires; shots-to-first-catch
  counts shots from the start of the run

## Catch table vs random agent (same seeds)

| Bug | Explorer caught | Explorer avg shots to first catch | Random caught | Random avg shots to first catch |
|---|---|---|---|---|
| `wall_gap` | 0/3 | - | 0/3 | - |
| `fast_wall_shot` | 0/3 | - | 2/3 | 18.5 |
| `hole_offset` | 3/3 | 11.3 | 3/3 | 18.0 |

Explorer coverage was 22.8-27.2% overall per run; no other violations.

## Known limits of the Explorer

- It never shoots a moving ball: it always waits for the ball to rest, so it cannot
  trigger `fast_wall_shot` (a shot fired fast near a wall).
- It never hits walls hard: every shot rolls gently to a stop on a cell centre, so it
  does not reach `wall_gap` (a gap in level 1's bottom wall).
- It does not model push zones: they count as blocked for its straight paths, so most
  of level 3 and parts of level 4 are out of reach, and levels 3 and 4 were never holed.
