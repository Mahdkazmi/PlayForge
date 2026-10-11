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

`random_agent.py` is an example agent and a determinism check: it plays 8 random
shots three times (two fresh processes, then a reset of the second) and compares the
hash after every shot.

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
levels under the monitor. `python harness/test_invariant_monitor.py` checks each rule
on synthetic ticks.

### Planted bugs

Start the game with `-- --bug=<name>` (or `GolfEnv(bugs=[...])`,
`monitored_agent.py --bug <name>`). Off by default; with no flag the game is unchanged.

| Bug | Effect |
|---|---|
| `wall_speedup` | Ball speed x1.1 on every wall hit |

## Files

| File | Purpose |
|---|---|
| `replay.gd` | Headless replay of one trace; prints final snapshot, hash, shots, collisions |
| `run_replays.py` | Runs `replay.gd` N times and compares the results |
| `golf_env.py` | Live Python interface: `reset` / `step` / `wait_until_rest` / `screenshot` |
| `invariant_monitor.py` | Per-tick rule checks (the bug detector) |
| `monitored_agent.py` | Random agent across all levels under the monitor, optional `--bug` |
| `test_invariant_monitor.py` | Unit tests for each rule |
| `random_agent.py` | Random agent; checks live runs are identical |
| `sim_mouse_player.gd` | Simulated human: plays level 1 via mouse events while recording |
| `traces/level01_4shots.json` | Hand-written test: 4 shots, one while moving, one full power |
| `traces/level01_mouse_sim.json` | Recorded from `sim_mouse_player.gd` |
| `traces/level01_random_agent.json` | Recorded from `random_agent.py` through `golf_env.py` |
| `traces/my_run.json` | Recorded from a real human game of level 1 (13 shots, 12 on a moving ball) |
