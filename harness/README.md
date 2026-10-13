# Record & replay harness

Tools for recording a 2DGolf session as a trace and replaying it headlessly to check
that the game is deterministic. Uses the `TestHook` autoload in `games/2DGolf`.

Requires Godot 4.7.2 (physics is only reproducible on the same engine build) and
Python 3. Set `GODOT` to the console executable, or pass `--godot`:

```
set GODOT=C:\path\to\Godot_v4.7.2-stable_win64_console.exe
```

## Trace format

```json
{
  "seed": 12345,
  "level": "res://scenes/level_01.tscn",
  "shots": [
    { "tick": 10, "angle_degrees": 0.0, "power": 0.5, "phase": "idle" }
  ],
  "checkpoints": { "60": "<sha256>", "120": "<sha256>" }
}
```

- `tick`: the physics tick (since the level loaded) the shot takes effect on.
- `angle_degrees`: direction of travel, 0 = right, 90 = down. `power`: 0.0 to 1.0.
- `phase` (optional, default `"idle"`): `"idle"` = fired between physics frames, as
  mouse input is; `"physics"` = fired inside a physics frame. The two give different
  results on a moving ball, because `Ball._integrate_forces` runs between them.
- `checkpoints` (only in recorded traces): `TestHook.get_state_hash()` every 60 ticks
  during the recording. Replays are compared against them.

## Record

Play a level with the mouse while recording (windowed, real time):

```
godot --path games/2DGolf -- --record=C:/abs/path/harness/traces/my_run.json
```

Pick a level, play it, close the window. Each level load starts a new trace in the
same file, so record one level per run. Use absolute paths.

Or record the simulated player, which drives the real mouse input pipeline headlessly:

```
godot --headless --path games/2DGolf --script C:/abs/path/harness/sim_mouse_player.gd -- --record=C:/abs/path/harness/traces/level01_mouse_sim.json
```

## Replay

Once:

```
godot --headless --fixed-fps 120 --path games/2DGolf --script C:/abs/path/harness/replay.gd -- C:/abs/path/to/trace.json [--out=result.json]
```

N times in fresh processes, comparing final hashes, per-60-tick hashes, and (if the
trace has them) the recording's checkpoints:

```
python harness/run_replays.py harness/traces/level01_4shots.json -n 10
```

Exits non-zero if anything differs. Per-run results are written to `harness/out/`.

## Live control from Python

`golf_env.py` starts a Godot process and drives it over a local TCP socket. The game
only advances when Python asks, and shots fire between physics frames (the "idle"
phase), so a live episode is as reproducible as a replay.

```python
from golf_env import GolfEnv   # run from harness/, or add it to sys.path

with GolfEnv() as env:                       # GolfEnv(render=True) for screenshots
    obs = env.reset(seed=12345, level="level_01")
    obs, state_hash = env.step({"type": "shoot", "angle": 0.0, "power": 0.5})
    obs, state_hash = env.step({"type": "wait", "ticks": 60})
    obs, state_hash = env.wait_until_rest()
    png = env.screenshot()                   # needs render=True
```

- `reset()` returns the first snapshot. `step()` and `wait_until_rest()` return
  `(snapshot, state_hash)`.
- A `shoot` step fires the shot and advances 1 tick. `env.last_info["fired"]` is
  False if the game refused it (ball in the hole, or `can_shoot` false).
- Every episode is written as a trace in the format above (default
  `harness/out/env_traces/`, or pass `trace_path=` to `reset()`), so any episode can
  be replayed with `run_replays.py`.
- Headless by default. `render=True` opens a 1280x720 window; results are identical.
- **Each `reset()` starts a fresh Godot process** (`fresh_process=True`). Godot's
  physics keeps hidden state across levels within one process: the same level-4
  episode gives different hashes if levels 1-3 were played first in that process.
  Fresh processes make every episode match a replay of its trace exactly.
  `fresh_process=False` is faster; reloading the same level that way has matched so
  far, but switching levels does not.
- After a shot on a sleeping ball the env advances 2 ticks instead of 1 (a sleeping
  body reports its new velocity a tick late), and `wait_until_rest()` never treats
  the ball as resting straight after a shot.
- When the ball is holed, `wait_until_rest()` keeps the game running 1 s more
  (`after_hole_s`) so the scoring animation plays out; some bugs only show there.

`random_agent.py` is an example agent and a determinism check: it plays 8 random
shots three times (two fresh processes, then a same-process reset of the second) and
compares the hash after every shot. It saves its trace to `harness/out/`.

## Invariant Monitor (bug detector)

`invariant_monitor.py` checks fixed rules on every physics tick, with no AI:
`invalid_state`, `impossible_speed`, `out_of_bounds`, `never_rests`,
`hole_mismatch`, `stroke_mismatch`. The thresholds, and the game numbers they come
from, are explained at the top of the file. Attach it to the env and every tick is
checked, including ticks inside a long `wait`:

```python
monitor = InvariantMonitor()
with GolfEnv(monitor=monitor) as env:
    ...
print(monitor.summary(), monitor.violations)
```

`python harness/monitored_agent.py --shots 50` plays random shots across all four
levels under the monitor. `python harness/monitor_trace.py <trace>` replays a trace
under the monitor (to reproduce a reported violation).
`python harness/test_invariant_monitor.py` checks each rule on synthetic ticks.

### Planted bugs

Start the game with `-- --bug=<name>` (or `GolfEnv(bugs=[...])`,
`monitored_agent.py --bug <name>`). Off by default; with no flag the game is unchanged.

Several can be combined. `bugs.json` is the answer key: trigger, location, code, and
the rule that should catch each one.

| Bug | Kind | Effect |
|---|---|---|
| `wall_speedup` | easy, physics | Ball speed x1.1 on every wall hit |
| `power_overflow` | easy, physics | Shots above 80% power push 50% harder |
| `wall_gap` | location | Level 1 bottom wall has no collision for x 1600-1650 |
| `fast_wall_shot` | condition | Shot fired at >400 px/s within 40 px of a wall pushes twice as hard |
| `hole_offset` | hole / scoring | A holed ball is animated to a spot 60 px below the hole |

`python harness/bug_baseline.py` measures how often a random agent plus the monitor
finds each bug (5 runs x 50 shots per bug, plus a clean control).

### Known pre-existing anomalies

`bugs.json` also lists `known_anomalies`: behaviour of the unmodified game that
makes a rule fire, such as a ball bouncing for ~50 s under a level-4 push zone
(`never_rests`). They are counted neither as planted bugs nor as false positives;
deciding whether they are real bugs is left to the Verifier, and each has a
reproduction trace.

## Vision-language models (local Ollama or Gemini)

Agents pick a backend with `--llm local|gemini` (default `local`; no automatic
switching):

- **local**: Ollama at `$OLLAMA_URL` (default `http://localhost:11434`), model
  `$OLLAMA_MODEL` (default `qwen3-vl:4b`). JSON mode with thinking off; the model is
  loaded once and kept loaded (the first call after loading takes ~90 s). Each call
  with a new screenshot then takes ~14 s on a GTX 1660 SUPER, almost all of it
  encoding the image; shrinking to 960x540 saves only ~6%, so screenshots are sent
  at full size. Qwen-VL works on a 0-1000 grid over the image, so positions in prompts are
  given on that grid and the target it returns is converted back to game pixels.
  Angles are computed by the code in game pixels, so the grid's stretching (1.92 px
  across, 1.08 px down per unit) does not matter.
- **gemini**: see below.

The backend and model are logged for every shot and stored with it in the trace.
`local_vlm_check.py` is the check that measured the local model (accuracy, speed,
GPU use).

`vlm_smoke_test.py` lets Gemini take one shot on level 1: it sends the screenshot and
game state, asks for `{"angle_degrees", "power", "reasoning"}` as JSON, validates it
(one retry), fires it and reports the result. Rate limits (429) and temporary
server errors are retried with backoff.

```
pip install -r harness/requirements.txt
set GEMINI_API_KEY=...          (never commit the key)
python harness/vlm_smoke_test.py [--model NAME]
```

The model comes from `--model`, else the `GEMINI_MODEL` environment variable, else
`gemini-3.8-flash`. Model names change often (gemini-2.5-flash is already closed to
new users), so override the name rather than editing the code.

`llm.py` holds the shared Gemini code (`GeminiShooter`): per-request timeout,
visible retries for 429 / 500 / 503 / timeouts (the SDK's own silent retries are off),
and JSON validation with one retry.

## Coverage and the Explorer agent

`coverage.py` splits each level's course into 40x40 px cells (the game reports
which cells are inside obstacles) and marks every cell the ball passes through, from
the per-tick rows. Attach it like the monitor: `GolfEnv(observers=[coverage])`.
`coverage.percent(level)`, `coverage.overall()`, `coverage.summary(level)` (text for
a prompt) and `coverage.ascii_map(level)`.

`agents/explorer.py` is a vision-language-model agent that explores. **The model does
not aim**: before each shot `shot_planner.py` builds up to 8 candidate destinations
(unvisited cells the ball can reach in a straight line without touching a wall or
obstacle, spread over the least-covered regions, plus "go for the hole" when the hole
is in a clear line). The model gets the screenshot, the numbered candidates, the
coverage summary and its last 3 shots, and replies `{"choice": n, "reasoning"}`; the
code shoots with the angle and power that stop the ball on the chosen spot. Budget and
finishing rule: the shot budget is shared across levels; once a level is 50% covered
or 3 shots are left, the model is told to go for the hole. Every run logs the backend,
model and Ollama version; every shot logs the candidates, choice, angle, power, where
the ball stopped (and how far from the chosen spot), coverage gained and reasoning,
to the console and `harness/out/explorer_<time>.json`.

`shot_planner.py` holds the distance-to-power formula, derived from the game's code:
damping multiplies the velocity by (1 - c/120) each tick (c = 0.4: the ball's 0.3
plus the project default 0.1, because the ball's damping mode is COMBINE at runtime)
and `Ball._integrate_forces` brakes by about a = 1 px/s^2 more, so from launch speed
v0 = 1578 x power the ball rolls

    d = v0 (1/c - 1/120) - (a / c^2) ln(1 + c v0 / a)

`power_for_distance` inverts it by bisection. Checked on open ground: shots aimed at
297, 474 and 917 px stopped 0.0, 0.3 and 1.0 px from the target. `GolfEnv.clear_paths`
answers whether the ball can roll straight to a point without touching anything, using
the level's real collision shapes.

The smoke test (`vlm_smoke_test.py`) still lets the model aim by target:
`{"target": [x, y], "power", "reasoning"}`, with the angle computed by the code.

`compare_agents.py` runs agents (random, explorer) with the monitor and coverage
attached and reports coverage per level and overall, levels reached, violations,
run time and average API time.

## Files

| File | Purpose |
|---|---|
| `replay.gd` | Headless replay of one trace; prints final snapshot, hash, shots, collisions |
| `run_replays.py` | Runs `replay.gd` N times and compares the results |
| `golf_env.py` | Live Python interface: `reset` / `step` / `wait_until_rest` / `screenshot` |
| `monitor_trace.py` | Replay a trace under the monitor |
| `invariant_monitor.py` | Per-tick rule checks (the bug detector) |
| `monitored_agent.py` | Random agent across all levels under the monitor, optional `--bug` |
| `vlm_smoke_test.py` | Gemini takes one shot from a screenshot (needs `GEMINI_API_KEY`) |
| `llm.py` | Shared Gemini client (timeouts, retries, JSON validation) |
| `coverage.py` | Coverage grid per level |
| `shot_planner.py` | Candidate destinations and distance-to-power formula |
| `agents/explorer.py` | Gemini Explorer agent |
| `compare_agents.py` | Compare agents on coverage, violations, time |
| `requirements.txt` | Python packages for the harness |
| `bugs.json` | Answer key for the planted bugs |
| `bug_baseline.py` | Random-agent detection baseline for each bug |
| `test_invariant_monitor.py` | Unit tests for each rule |
| `random_agent.py` | Random agent; checks live runs are identical |
| `sim_mouse_player.gd` | Simulated human: plays level 1 via mouse events while recording |
| `traces/level01_4shots.json` | Hand-written test: 4 shots, one while moving, one full power |
| `traces/level01_mouse_sim.json` | Recorded from `sim_mouse_player.gd` |
| `traces/level01_random_agent.json` | Recorded from `random_agent.py` through `golf_env.py` |
| `traces/my_run.json` | Recorded from a real human game of level 1 (13 shots, 12 on a moving ball) |
