# CLAUDE.md: PLAY FORGE

Context for Claude Code working in this repo. Read it fully before making changes.
Facts below were checked against the code on 2026-10-18; results and status updated 2026-10-19; dashboard, Live Run, demo options and known loose ends updated 2026-10-21; independent review, fixes and post-Mid-1 plan added 2026-11-15 (§6a, §9). If the code says otherwise, the code wins: fix this file.
Many facts here (versions, settings, results, status, design choices) are **a snapshot as of mid-Oct 2026** and are expected to change. Treat them as the current state, not permanent truths, and update this file when they change.

---

## 1. What this project is

**PLAY FORGE** is a Final Year Project (BS Data Science, FAST-NUCES Islamabad, School of Computing). It is a **coordinated multi-agent exploratory QA system for Godot games**: AI agents play a game, automatic invariant checks catch bugs, and the system produces minimal, replayable bug reports for indie developers.

- **Stream B** (real-world product), so it must be a working, deployable system with systematic evaluation, not just results.
- **Primary novelty:** closed-loop, budget-coordinated multi-agent testing. A Coordinator splits a limited exploration budget between agents every round, using live signals (coverage gain, a shared suspicion map), and redirects them. Comparison point: naive "parallel independent agents".
- **Secondary novelty:** reproducibility-confidence scoring (replay each bug N times and report how often it comes back).
- **Tertiary novelty:** save/load persistence invariant check.
- **Also in scope:** a Verifier Agent that screens candidate violations for contextual validity before escalation (LLM false-positive filtering, borrowed from static security analysis), and delta-debug minimisation of bug traces.
- **No training or fine-tuning in the committed scope.** Bug detection uses deterministic invariant rules. Models are used zero-shot for exploration decisions (and later the Verifier), and no bug dataset is needed. Fine-tuning (for example on our own run logs) is an optional future extension, only if zero-shot performance proves insufficient. The planned Coordinator's UCB1 bandit adapts online during a run; that is not training.
- **Game-agnostic by design (goal):** ideally only the Engine Test Hook and the per-game config change when a new game is added. Keep game-specific logic out of the core.

## 2. Test game

- **Current test game: 2DGolf** by Sidremus. Made in Godot 4.2; currently run in **Godot 4.7.2**. Mouse-drag shots, 4 levels, par 2 each. The original game scripts were 279 lines of GDScript (commit `d60fd56`); with the planted bugs (five rule-detectable, two visual-only added 2026-11-15) they are now 340 lines, plus our 563-line `test_hook.gd`.
- **At the last check, the 2DGolf repo had no license.** The author gave permission for use in this FYP; keep that reply on record. Don't redistribute or publish a modified version beyond what that permission covers. (Not checkable from the code. Note that the PlayForge repo, which includes the modified game, is public on GitHub.)
- Game facts below describe the current (modified) version and can change if the game is edited.
- Physics: RigidBody2D, no gravity, bounce 1.0, continuous collision on, **120 physics ticks/s** (`project.godot`; the harness also starts Godot with `--fixed-fps 120`). Damping: the ball has `linear_damp = 0.3` (`scenes/ball.tscn`), which combines at runtime with the project default 0.1 to an **effective 0.4** (reported as `level_info["effective_linear_damp"]`, measured 0.408). On top of that, `ball.gd` `_integrate_forces` (~line 137) brakes the ball a little more each tick. A full-power shot takes about 10–20 s of game time to come to rest.
- A shot is one vector: power = drag length / 450 px (max 1.0, `Game.max_mouse_line_length`), impulse = direction × 1578 × power (`Game.shot_power = 1998 - 420`). Shots add to the current velocity, so >1578 px/s can be legitimate after several quick shots.
- **Shooting while moving is on by default** (`Game.can_shoot_while_moving = true`), so `can_shoot` is always true; only if that option is turned off is it `speed ≤ 50 px/s` (`Game.min_shooting_velocity`). The Boundary-Breaker's follow-up shots rely on this.
- Scoring (`goal.gd`): the ball must stay in the goal area 0.6 s, be within 6 px of the hole centre and move ≤ 10 px/s. Then `Ball.score()` sets `freeze = true` (in hole = `Ball.freeze == true`).
- Playable area x 204–1718, y 205–877 on every level (game resolution 1920×1080; the harness window is 1280×720). Ball node: `/root/Level/Ball`.
- When the code was reviewed, the only gameplay randomness was the ball's random start offset of up to 15 px (`start_offset_range = 15` in `game.gd`, applied in `ball.gd` ~lines 169–170). Sound pitch is also random but doesn't affect play.
- **Determinism rules:** use the same Godot build and the same machine for exact replays (physics isn't guaranteed to repeat across versions or computers); a fresh game process per run, and per level (the window closes and reopens at each level change); the seed is applied at startup and on every level load. Shots are fired between physics frames ("idle" phase), like mouse input, so traces replay exactly. A sleeping ball reports a shot's new velocity one tick late.
- **Keyboard and mouse are NOT disabled in test mode.** `game.gd` `_input` (~lines 50–55) still handles Esc (`ui_cancel`: quits the game), R (`reload`: reloads the level) and Alt+Enter (`toggle_fullscreen`), and `ball.gd` still takes mouse shots (`shoot` action) and right-click (`cancel_shot`). Don't click or press keys in the game window during a run or a demo recording: it can end the run or add an unrecorded shot.

## 3. Repo layout

```
PlayForge/
├── CLAUDE.md
├── README.md
├── documents/                 # SRS.pdf (PLAY FORGE Software Requirements Specification, 16 pages, updated 2026-10-18)
├── diagrams/                  # use case, ERD, sequence, architecture (PNG/PDF)
├── forms/                     # FYP forms (Form10.pdf, Form13.pdf)
├── dashboard/                 # local web dashboard (FastAPI + one static page, no build step)
│   ├── app.py                 # Results tab API (read-only, from harness/results) + serves the page
│   ├── live.py                # Live Run tab: runs harness/demo_mid1.py --events, streams events (SSE), stop, replay
│   ├── static/                # index.html, style.css, app.js, live.js, Chart.js + Inter bundled (offline)
│   └── recordings/            # one .jsonl per live run (complete runs are replayable); .log ignored
├── games/2DGolf/              # the Godot project: 2DGolf + test hook
│   ├── project.godot          # autoloads Game (game.gd) and TestHook (test_hook.gd); 120 ticks/s
│   ├── test_hook.gd           # autoload; TCP command server on 127.0.0.1 only; record/replay;
│   │                          #   stores Game.rng_seed on reset (~line 214); level_info incl. wall geometry
│   ├── game.gd                # settings; seeds global RNG from rng_seed (~line 44); start_offset_range;
│   │                          #   reads planted bugs from --bug=name[,name]
│   ├── level.gd               # re-seeds RNG on every level load (~line 6); wall_gap bug
│   ├── ball.gd                # start offset (~lines 169-170), shot logic, extra braking (~line 137);
│   │                          #   wall_speedup, power_overflow, fast_wall_shot bugs
│   ├── goal.gd                # hole check; hole_offset bug
│   └── scenes/                # level_01..04.tscn, ball.tscn, goal.tscn, menus
└── harness/                   # Python side (requirements.txt)
    ├── golf_env.py            # gym-style env; starts Godot (needs $GODOT); reset(seed) sends the seed (~line 131)
    ├── invariant_monitor.py   # the 6 invariant rules (see §4)
    ├── test_invariant_monitor.py  # monitor unit tests (plain script, no pytest)
    ├── bugs.json              # answer key: planted bugs + expected rule; known_anomalies
    ├── coverage.py            # cell coverage (40 px grid)
    ├── wall_coverage.py       # wall coverage (segments hit faster than 600 px/s)
    ├── shot_planner.py        # builds candidate shots for the Explorer (deterministic)
    ├── llm.py                 # Ollama + Gemini calls; model_settings() ~74, model_seed() ~80,
    │                          #   one-retry logic in Shooter.ask() ~232-248, seed sent ~322 (Ollama), ~372 (Gemini)
    ├── agents/
    │   ├── explorer.py        # Explorer agent (VLM); temperature from configs/model.json (~line 120)
    │   ├── boundary_breaker.py# Boundary-Breaker (heuristic picker by default; own seeded RNG; --picker vlm = ablation)
    │   └── common.py          # LEVELS, shared level schedule (run_levels), save_run_log
    ├── random_agent.py        # random agent (one level)
    ├── monitored_agent.py     # random agent over all 4 levels under the monitor
    ├── bug_baseline.py        # random-agent bug baseline (all planted bugs + clean)
    ├── independent_baseline.py# crash-safe baseline runner, both agents, no Coordinator (~line 94 passes seed)
    ├── explorer_bug_eval.py   # older Explorer-only bug evaluation (Step 20)
    ├── compare_agents.py      # random vs Explorer coverage comparison
    ├── demo_mid1.py           # Mid-1 demo (game window, real speed); --events FILE writes JSON-line events for the dashboard
    ├── wall_gap_check.py      # standalone check: is wall_gap hard to reach or undetectable? (see §9)
    ├── team.py                # shared agent interface: agents side by side, paused/resumed by grants of shots or seconds (§4)
    ├── coordinator.py         # the Coordinator: UCB1 over boundary_breaker / explorer_random / inspector, time budget (§4)
    ├── inspector.py           # vision inspector agent (zoomed look at a screenshot at rest; suspicions, not bugs)
    ├── test_team.py           # its regression test: sliced and parallel runs reproduce the stored results exactly
    ├── coordinator_headroom.py# what any budget split could gain over 25/25 (§6b)
    ├── inspector_check.py     # vision inspector feasibility check (§6d)
    ├── run_replays.py         # replay a trace N times, compare hashes and checkpoints
    ├── monitor_trace.py       # replay a trace under the monitor (also a placed "start" state)
    ├── bug_report.py          # caught bug -> report: minimal reproduction, reliability, control, screenshot
    ├── replay.gd, sim_mouse_player.gd  # headless replay / simulated mouse player
    ├── safe_io.py             # crash-safe JSON save (temp file + rename, keeps .bak)
    ├── vlm_smoke_test.py, local_vlm_check.py  # old model diagnostics
    ├── configs/
    │   ├── model.json         # model settings, incl. "temperature": 0.7
    │   ├── independent_baseline.json  # agents, budgets, conditions, seeds for the baseline
    │   └── bb_only.json       # Boundary-Breaker alone, same conditions/seeds (quick re-measure, no model, ~17 min)
    ├── traces/                # committed reference traces (hashes tracked; never write test runs here)
    ├── results/               # result JSON files (committed)
    ├── evidence/              # copies of the logs and traces behind the results (originals in out/)
    └── out/                   # logs and run outputs, e.g. demo_mid1_part1..3.log (git-ignored)
notes/ (local, git-ignored)    # Obsidian notes, hub notes/PlayForge.md
report_facts/ (local)          # fact files, verification.md, review_fable.md (the 2026-11-15 review)
```

Line numbers are approximate and will drift.

## 4. Architecture

**Built so far:**
- **Harness:** our own **TCP test hook** inside the game (autoload, listens on 127.0.0.1 only) plus a Python gym-style env. We currently don't use Open Godot MCP; older docs that mention it are outdated.
- **Explorer Agent (VLM):** gets a screenshot and a numbered menu of candidate targets from the shot planner, picks one, and gives a short reason; the code computes angle and power. In the temp-0 runs it played gentle shots and headed for the hole early.
- **Boundary-Breaker Agent:** currently a **rules-based heuristic** (full-power shots at course-outline pieces, obstacle edges and corners, random aim point along each target, follow-up shots with probability 0.5) that doesn't call the model. A VLM-picker version (`--picker vlm`) exists as an **ablation**. Its parameters must not be tuned to the planted bugs.
- **Invariant Monitor** (`invariant_monitor.py`): deterministic checks on every physics tick. The full list of rules:
  `invalid_state`, `impossible_speed`, `out_of_bounds`, `never_rests`, `hole_mismatch`, `stroke_mismatch`.
- **Planted bugs** (`harness/bugs.json`, switched on with `--bug=`; the answer key for evaluation), with the rule expected to catch each:
  `wall_speedup` → `impossible_speed`, `power_overflow` → `impossible_speed`, `fast_wall_shot` → `impossible_speed`, `wall_gap` → `out_of_bounds`, `hole_offset` → `hole_mismatch`; plus `clean` (no bug) as the false-alarm control.
- **Known pre-existing anomaly** (original game behaviour, not a planted bug, not counted as a false alarm): `level04_zone_bounce` (`never_rests` near level 4's push zones), with an extra observed case in `observed_cases`.
- **Random agent:** `random_agent.py` / `monitored_agent.py`; the bug baseline is `bug_baseline.py` (50 random shots over all 4 levels, game seed 12345+i, agent seed i). The committed random results are `harness/results/explorer_bug_eval_2026-10-13/random_bug_baseline.json`.
- **Independent baseline runner:** both agents with no Coordinator, 25 shots each (50 total, the same as random). Crash-safe.

- **Shared agent interface (`team.py`, built 2026-11-15).** A `Team` runs the existing agents side by side, each in its own thread with its own game, monitor and coverage. The agents' code is unchanged: each agent's game connection is a gated env that asks for permission before every shot, and the Coordinator hands out grants of shots or seconds (`agent.grant(...)`, `team.wait_idle()`), then reads `agent.progress()` (shots, seconds, cells, walls, holes, violations), `team.combined_coverage()` and `team.violations()`. Why this design instead of rewriting the agents as step functions: the game only advances while a command needs ticks, so a paused agent's game is frozen and its results cannot depend on how it was paused; the measured agents stay exactly as measured; and parallel game instances come for free. Verified by `test_team.py`: one 25-shot grant, 3 shots at a time, and two agents in parallel with seconds/shots grants all reproduce the stored Boundary-Breaker and random-picker Explorer results exactly (shots, coverage per level, every violation). Kinds so far: `boundary_breaker`, `explorer_random`. Open-ended budgets (added 2026-11-16): `team.add(kind)` with no shot total plays visits of 7 shots (what each level gets in the 25-shot baselines), then the agent's least-covered level, until stopped (`agents.common.run_levels(visit_shots=...)`; the default plan is unchanged). `Team(frames=True)` renders the games and keeps a screenshot whenever a ball rests outside the hole, for the inspector; `test_team.py` case 4 shows rendering and screenshots do not change the physics (identical to the stored results).
- **Coordinator (`coordinator.py`, built 2026-11-16; first working version, not yet evaluated).** Arms: `boundary_breaker`, `explorer_random` (cheap, play the game) and `inspector` (one model look at the newest unseen screenshot, about 12 s). Each round it picks one arm: a playing arm gets 10 s of play (it finishes the shot in progress, so rounds take about 13-17 s), the inspector one look. Budget = total seconds actually used. Reward per round in [0,1] = (0.5 x found something new: a (rule, level) violation or a (suspicion type, level) the team had not seen + 0.5 x mean of new cells / new wall segments / a new level holed, all counted for the team) x min(1, 10 s / round cost). Why this reward: each kind of progress counts on its own so the Boundary-Breaker's large cell gains cannot drown out a rare finding (the headroom check showed a coverage-per-shot reward starves the Explorer). Policies: `ucb1` (each arm once, then mean + sqrt(2 ln N / n)) and `equal` (arms in turn, the no-learning control). Rule-confirmed bugs and model suspicions are reported in separate lists. Smoke tests (seed 12346 sprite_offset, 90 s: caught by the inspector at 42.8 s, round 3; seed 12347 clean, 120 s: 0 violations, 0 suspicions in 3 looks, the inspector's mean reward fell to 0). Known issue: with the model loaded and two game windows open the GPU is nearly full (5.7 of 6.1 GB) and a game window sometimes never comes up; `GolfEnv` now retries a failed start (3 attempts, fresh process each time, so results cannot change). Wall clock is about 1.4x the budget (game start-ups, level probing). Open question (2026-11-16): an inspector look normally takes about 12 s (measured: the model generates only 21 tokens; about 1,264 prompt tokens, so the time is image processing), but in one clean smoke run all 3 looks took 0.57 s with correct answers (ball found within 4 px). Cause not found; the Coordinator uses each round's measured cost, so it adapts either way, but report look costs from the runs themselves, not as a constant.

**Planned (not built as of mid-Oct 2026):**
- **Coordinator (as designed):** Budget Allocator (UCB1 bandit) + Shared Suspicion Map + Coverage Tracker; re-splits the budget every round. *This is the main novelty: highest priority after Mid-1.*
- **Verifier Agent:** upholds or dismisses candidate violations, writes a dismissed log with reasons.
- **Delta-Debug Minimiser**, **Reproducibility Scorer**, **Replay Engine**, **Bug Report Store**, **Dashboard** (coverage heatmap, suspicion map, budget split, bug reports with confidence %, dismissed candidates). Exact replay of a single trace already works (`run_replays.py`).
- **Save/load persistence invariant.**
- Decided against for now: a third exploration agent (it dilutes the budget and has no clean role). Revisit only with a clear reason.

Diagrams that already exist (`diagrams/`): use case, ERD, sequence, architecture (PLAY FORGE, 8 layers). Their names may still say "Open Godot MCP" or other old terms; see §8.

## 5. Model setup

- **Current local model:** `qwen3-vl:4b` via **Ollama 0.40.3** on the dev PC (Ryzen 5 3600, 16 GB RAM, GTX 1660 Super). The model and versions may change; check `configs/model.json` and the versions recorded in the results. On this setup an Explorer model call takes about 15–17 s with a new screenshot (17 s on average in the temp-0.7 baseline; about 2–3 s if the same image was sent before). Ollama doesn't start by itself after a reboot: run `ollama serve`. The harness loads the model at start and asks Ollama to keep it loaded for 30 min (`OLLAMA_KEEP_ALIVE` in `llm.py`); after that it unloads and the next first call is slow.
- **Gemini** path exists in `llm.py` as an alternative; it's currently unused because of API costs. The key is read only from the `GEMINI_API_KEY` environment variable (the code doesn't load a `.env` file). **The API key must never be committed or written to a file.** Note: there is no `.gitignore` entry for `.env` at the moment (only `games/2DGolf/.gitignore`: `.godot/`, and `harness/.gitignore`: `out/`, `__pycache__/`); add one before ever creating a `.env` file.
- **Temperature: one setting only**, in `configs/model.json` (currently `"temperature": 0.7`), read by `llm.model_settings()` and used by every agent that calls the model, in baseline and coordinated modes alike. Don't hard-code temperatures in agent code. (`vlm_smoke_test.py` and `local_vlm_check.py` are old diagnostics that set their own; leave them.)
- **Model seed:** derived from `"<agent>/<run seed>"`, e.g. `explorer/12346` (`llm.model_seed`, a SHA-256 of the key), and sent in the Ollama request options and to Gemini (best effort there). Different seeds gave different Explorer runs. The same seed gave identical Explorer shots within a session, but across days they differed (seed 12346: the same shots in both runs on 2026-10-15, and the same shots in both runs on 2026-10-21, but different from 10-15), with no code, model or Ollama change. The cause is not confirmed; GPU non-determinism in Ollama is one possibility. So don't claim exact reproducibility for the Explorer across sessions; the Boundary-Breaker (no model) and the game physics do repeat exactly.
- **Invalid model replies:** currently one retry; if both attempts fail, that agent's run stops. Every rejected reply is logged (question number, attempt, problem, reply text), and results count questions asked, invalid replies and failed questions. In the temp-0.7 baseline there were 0 invalid replies in 450 Explorer questions.
- Each run's results record temperature, model seed and how the seed was made.
- Why temperature 0.7 was chosen: at temperature 0 with no seed sent, the Explorer was deterministic. Its three seeds were near-copies (only the 15 px start offset differed), which made the baseline effectively a single run.

## 6. Evaluation

- Current setup (may be extended, e.g. more seeds; set in `configs/independent_baseline.json`):
- **Seeds:** 12346, 12347, 12348. **Conditions:** `clean`, `wall_speedup`, `power_overflow`, `hole_offset`, `fast_wall_shot`, `wall_gap` → 6 × 3 = 18 runs. About 9 min per run at temp 0.7 (8 min at temp 0), so about 2 h 45 min for all 18.
- **Budget (current):** 25 shots per agent (50 combined) vs random 50. Always compare **total** budget; don't say "half the shots per agent" as if it were a win.
- **Metrics:** bug caught (y/n), shot of first catch, false alarms in clean runs, other/unexplained violations, coverage (% grid cells, % walls) per agent and combined, invalid replies.
- **Shot-0 convention:** `power_overflow` is caught during the first shot, before the counter goes up, so results record it as shot 0 (the demo prints shot 1). Random results use the same convention.
- **Comparing shot of first catch with random: use parallel-equivalent total shots.** The design runs the agents in parallel on separate game instances with equal budgets, so a catch on an agent's own shot k costs about 2k system shots (shot 0 stays 0). The results files record each agent's **own** shot; the baseline executed the agents one after another, which doesn't change any agent's own shots (separate processes and monitors, nothing shared). When both agents catch a bug, the first catch is the one with the lower own shot. Never compare an agent's own shot directly with random's shot number (that flatters us), and don't add the Explorer's 25 shots in front of the Boundary-Breaker's (that is the sequential execution order, not the design). The dashboard's Results tab uses this convention.
- **Bugs that separated the systems in the temp-0 results:** `hole_offset`, `fast_wall_shot` and `wall_gap`. `wall_speedup` and `power_overflow` were caught almost immediately by everything, random included; they prove the detectors work, not that the agents are smart.
- **Results files: never overwrite or delete old results.**
  - `b499af3`: temperature-0 baseline, `harness/results/independent_baseline.json` + `independent_baseline_runs/` (historic record; the Explorer seeds are near-duplicates).
  - Temperature 0.7: `results/independent_baseline_temp0.7.json` and its own runs folder (`independent_baseline_temp0.7_runs/`). Complete (18/18, finished 2026-10-19 on Ollama 0.40.3); committed and pushed (`0098419`). The file name follows the temperature in `configs/model.json`.
  - Currently the runner refuses to mix results made with different settings, never reuses runs from another temperature, and `--report` only reads. Keep these protections.
  - Older results: `results/explorer_bug_eval_step20.json` (Explorer alone, Step 20), `results/explorer_bug_eval_2026-10-13/` (incl. the random baseline), `results/bb_quick_check_step23.json` (Boundary-Breaker quick check).
- **Temp-0.7 findings (current numbers; use these in the report):** 4/5 planted bugs caught in all 3 seeds, 0 false alarms in clean runs, no other violations, 0 invalid model replies. Own shots per seed, then the parallel-equivalent average against random:
  - `wall_speedup` 3/3 (Boundary-Breaker, own shots 1, 2, 1 → **2.7** parallel-equivalent); random 3/3, avg shot **1.0** (random numbers here use its seeds 12346–12348).
  - `power_overflow` 3/3 (Boundary-Breaker, own shot 0 each → **0**); random 3/3, avg shot **1.0**.
  - `hole_offset` 3/3 (Explorer, own shots 5, 5, 6 → **10.7**; Boundary-Breaker also at 20 and 23 in two runs); random 3/3, avg shot **18.0** (individual catches 8, 15, 31).
  - `fast_wall_shot` 3/3 (Boundary-Breaker, own shots 11, 16, 2 → **19.3**); random 2/3, avg shot **18.5**.
  - `wall_gap` 0/3; random 0/3.
  - How to say it: the easy bugs (`wall_speedup`, `power_overflow`) are caught within a few shots by everyone, which shows the detectors work, not that one approach is faster. `hole_offset` is found about 1.7× sooner than by random (10.7 vs 18.0), the only speed advantage, and a modest one with 3 seeds. `fast_wall_shot` takes about the same number of shots (19.3 vs 18.5); the gain there is reliability (3/3 vs 2/3), not speed.
  - Coverage combined 48–58% cells, 9–17% walls; Boundary-Breaker alone 41–52% cells and all wall coverage; Explorer 13–16% cells, 0% walls.
- **Temp 0 vs temp 0.7:** at temp 0, 5–9 of the Explorer's 25 shots had exactly the same angle and power across the 3 seeds (6–12 had the same menu choice); at 0.7, none had the same angle and power (one menu choice, shot 21, still matched in 5 of 6 conditions), so the seeds are now real independent samples. Catch results are the same apart from `hole_offset` (Explorer shot 6, 6, 6 → 5, 5, 6; with 3 runs, call that "about the same"). The Boundary-Breaker's results are identical in all 18 runs at both temperatures: it doesn't use the model and its own randomness comes from the run seed.
- **How to describe the samples:** the model seed depends on the agent and the run seed, not on the condition, so for one seed the Explorer plays nearly the same game in every condition until the planted bug changes what happens (e.g. seed 12346 gives 13.1% Explorer coverage in four conditions). That keeps the conditions comparable, but it means **3 independent samples per condition, not 18**. The random agent uses the same seeds across conditions too.
- **Temp-0 findings (b499af3), for reference:** 4/5 planted bugs caught, 0 false alarms, no other violations. `wall_gap` 0/3 (random 0/3 too). `hole_offset`: Explorer own shot 6 in every seed (parallel-equivalent 12) vs random avg ~18. `fast_wall_shot`: 3/3 vs random 2/3. Coverage combined 49–60% cells, 9–17% walls; Boundary-Breaker alone 41–52% cells and all wall coverage; Explorer ~15% cells, 0% walls.
- The coordinated runs must use the **same** setup (seeds, budgets, temperature, conditions) so the comparison stays fair.

## 6a. Independent review, 2026-11-15 (full text: `report_facts/review_fable.md`, local)

Verdict: the engineering base is sound (exact replay, monitor, hook, crash-safe runner; every recomputed number matches the result files), but the evaluation claims were weaker than written above. Read this before quoting any result.

- **A tuned constant (fixed).** `FOLLOW_UP_MIN_SPEED` was 400 px/s, exactly the `fast_wall_shot` trigger speed in `ball.gd:118`, and the follow-up ("a second shot while fast and near a wall") mirrors that bug's trigger. All three `fast_wall_shot` catches were follow-up shots; 46 of 144 fired follow-ups in the temp-0.7 baseline met the bug's exact trigger. **Decision 2026-11-15:** the threshold is now 50 px/s, the game's own "ball is moving" limit (`Game.min_shooting_velocity`, `game.gd:20`). Why this value: it comes from the game, not from a bug, and it keeps the order of the agent's random draws unchanged. The old baseline files are kept as history; they were made with the tuned value. **Re-measured 2026-11-15** (`results/bb_only_followup_speed50.json`, Boundary-Breaker alone, 18 runs, config `configs/bb_only.json`): every run is identical to the Boundary-Breaker half of the old baselines (same catches 11, 16, 2 for fast_wall_shot, same violations, coverage and follow-ups). So the 400 value was never what produced the catches: full-power shots reach a wall well above 400 px/s anyway. What does catch fast_wall_shot is the follow-up mechanism itself (a second shot while the ball is moving near a wall), which stays a design choice to state openly; the hidden bugs (R-B) are the real test of it.
- **`hole_offset` timing is a scheduling artefact.** The Explorer's prompt switches to "go for the hole" when 3 or fewer shots are left on a level (`FINISH_SHOTS_LEFT`, `explorer.py:47`); with 25 shots the level budget is 7, so the hole shot is shot 5 or 6 in every seed at both temperatures. "Own shot 5, 5, 6" shows the planner can hole the ball on demand, not that the model finds the bug faster. Don't present it as a speed advantage.
- **No speed claim is statistically supported.** hole_offset [10, 10, 12] vs random [8, 15, 31]: one-sided exact permutation p = 0.20 (0.07 against all five random seeds). Three seeds are too few; use at least 10 and report every seed.
- **Explorer not reproducible across sessions, visible in the committed results:** the temp-0.7 clean runs (2026-10-18) and bug runs (2026-10-19) diverge for the same seed at shots 4, 3 and 14. Compare systems only within one session, interleaved by seed.
- **Sequential accounting**, for honesty: in the order actually executed the first catches are wall_speedup 26, 27, 26; power_overflow 25, 25, 25; fast_wall_shot 36, 41, 27; hole_offset 5, 5, 6. The parallel-equivalent convention needs the parallel run to exist, and it cannot be used for the Coordinator.
- **No ablation shows what the vision model adds** (Explorer: 13-16% of cells, 0% of walls). Planned: an Explorer with a random picker.
- Monitor blind spots: the push-zone gravity allowance is granted everywhere; no teleport (position-continuity) rule; a ball inside an obstacle is not detected; the tolerance calibration data ("142,000 clean ticks") is not in the repo. A "catch" only requires the rule name to match (`independent_baseline.py` `classify`).
- Also fixed 2026-11-15: `run_boundary_breaker` now defaults to the rule-based picker (only the CLI did before); a crashed or hung game is recorded as a run error instead of ending the batch; each run result stores `godot_version`.

## 6b. Coordinator headroom check, 2026-11-15 (`harness/coordinator_headroom.py`, `results/coordinator_headroom.json`)

Question: with 50 shots in total, how much could any budget split gain over the fixed 25/25 split? Compared, per bug and seed: fixed split (agents take turns, catch at 2 x own shot), all-BB (Boundary-Breaker with all 50 shots, measured in `results/bb_only_50shots.json`), and the better single agent (Explorer known only up to 25 shots).
- **Catches out of 15 bug runs: fixed split 12, all-BB 12, best single agent 13.** A perfect Coordinator gains at most one extra catch (wall_gap seed 12348, caught at shot 11 when level 1 gets 13 shots instead of 7) and at most halves the shots to a catch. With 3 seeds that is inside the noise.
- **All-BB trades one bug for another:** it gains that wall_gap catch but hole_offset gets worse (2/3, mean 31.5 shots, against 3/3 at 10.7 for the fixed split). The agents are complementary by bug type: only the Explorer holes the ball reliably.
- **Coverage per shot:** Boundary-Breaker 7.43 points of cells and 1.98 of walls per shot, Explorer 2.25 and 0. **Time per 25 shots:** 53.6 s against 493.3 s. A Coordinator that rewards new coverage per shot (the UCB1 design in the SRS) would move almost all budget to the Boundary-Breaker, become all-BB, and not beat the fixed split on these bugs.
- **Consequence for the design (to decide):** in shots there is little to win. The real difference between the agents is cost (about 9x in time) and kind of finding. Options: (a) budget in time (AR-1), where the Coordinator decides how much expensive model play is worth; (b) a reward that counts different kinds of progress separately (cells, walls, holes reached) so the Explorer is not starved; (c) keep the shot budget and report honestly that coordination gives no clear gain on this game. (a)+(b) is recommended; (c) is the fallback result if they also show nothing.
- **Decision (Mahd, 2026-11-15): do (a) and (b) together, with (c) as the fallback.** The Coordinator splits a time budget, and its reward counts different kinds of progress separately so the Explorer is not starved. If that also shows no gain, report it honestly as the result. The SRS still describes a shot budget and a single coverage reward; that wording is not a blocker: the change will be presented as an improvement at the next evaluation and the SRS updated then. This also settles AR-1 (accepted).
- Limits: 3 seeds; Explorer never run beyond 25 shots; an agent's path changes with its total budget through the level schedule (fast_wall_shot seed 12346: shot 11 with 25 shots, shot 21 with 50), so these are bounds, not a simulation.

## 6c. Explorer ablation: random picker instead of the model, 2026-11-15 (`results/explorer_random_only.json`, config `configs/explorer_random_only.json`)

Same candidates, level schedule and finish rule as the Explorer; only the choice among candidates is a seeded random draw (`agents/explorer.py --picker random`, headless, no model). 18 runs, same conditions and seeds, compared with the Explorer half of the temp-0.7 baseline:
- **hole_offset:** random picker 3/3 at own shots 6, 6, 6; model 3/3 at 5, 5, 6. No other bug caught by either. 0 false alarms, 0 other violations in both.
- **Cell coverage:** random 14.4% (13.4-15.1), model 14.2% (13.1-16.2). Walls 0% for both. Holes: 2 per run for both.
- **Time per 25 shots:** random 46.6 s, model 493.3 s (about 10.6x).
- **Conclusion: as a target picker the model adds nothing measurable on this game.** The Explorer's results come from the shot planner and the finish rule. Do not claim otherwise. What this means for the design: the "Explorer" role (gentle, planned shots that hole the ball) is useful and cheap without the model; the model's place, if any, is elsewhere (the vision inspector proof of concept, describing findings). Whether the Coordinator should run the Explorer with the random picker (10x cheaper) is open; decide before the comparison.
- Limit: 3 seeds, one game, one small model; a stronger model or a harder game could differ.
- **Decision (Mahd, 2026-11-15): the vision inspector is the model's role.** The Coordinator's cheap agents are the Boundary-Breaker and the Explorer with the random picker; the costly agent it rations is the vision inspector (model calls on screenshots). Why: the model adds nothing as a target picker, and with two cheap agents a time budget has no real trade-off; the inspector gives the model a job nothing else does. Condition: the inspector must pass its feasibility check (§6d).

## 6d. Vision inspector feasibility check, 2026-11-15 (`harness/inspector_check.py`): PASSED in zoomed mode

Design: the model is a sensor, the code decides. For a screenshot of the ball at rest the model is asked only whether a golf ball is visible and where; the code compares that with the ball's physics position and flags the frame if no ball is seen or it is more than a threshold away. Two visual-only planted bugs (physics untouched, so no monitor rule fires; `visual_bugs` in `bugs.json`, flags in `ball.gd`): `sprite_offset` (ball drawn 60 px to the right) and `ball_invisible`. Each frame is a fresh game on levels 1-4 with 0-2 gentle random shots; 20 clean + 10 + 10 frames per run.
- **Whole screenshot (`results/inspector_check.json`): fails.** Bugs flagged 10/10 and 10/10, but 7/20 clean frames flagged (35% false alarms): the model pointed at the hole instead of the ball (often when the ball sat on the start-marker ring), and it never answered "no ball" (0/10 on invisible-ball frames).
- **Zoomed window (`--mode crop`: a 240 px window around the ball's reported position, randomly shifted, enlarged 3x): passes.** Same 40 frames (`inspector_check_crop.json`): 0/20 false alarms, 10/10, 10/10, clean error median 2.4 px (max 5.1). **40 fresh frames with other seeds and positions (`inspector_check_crop_from100.json`, the result to quote): 0/20 false alarms, 10/10 sprite_offset, 10/10 ball_invisible (answered "no ball" on all 10), clean error median 2.0 px (max 4.3), 0 invalid replies, 11.7 s per frame.** Results are the same at thresholds 30, 40 and 50 px.
- Honest limits: 0 false alarms in 40 clean frames only bounds the false-alarm rate below about 7%; two bug types, both about the ball; ball always at rest and never in the hole; one game; the prompt describes this game's three round objects (start marker, hole, ball), written after looking at one clean screenshot, so a new game needs its own description; the first prompt without that description pointed at the hole every time.
- Consequence: the inspector is viable as the costly agent (about 12 s per look). Its findings stay in a separate "suspected (model)" list, never mixed with rule-confirmed bugs. Needs Pillow.

## 6e. First Coordinator comparison: UCB1 vs equal turns, 2026-11-16 (`harness/coordinated_comparison.py`, `results/coordinated_comparison_runs/`, 36 runs)

Setup: all three arms (Boundary-Breaker, random-picker Explorer, vision inspector), 180 s budget, 6 conditions (clean, hole_offset, fast_wall_shot, wall_gap, sprite_offset, ball_invisible) x seeds 12346-12348 x 2 policies, one session, policies interleaved and alternating order. 36/36 runs, no failures, no agent errors. About 14-15 rounds per run; 187 s spent on average (the last round runs over), 230 s wall clock.
- **Catches (both policies the same):** hole_offset 3/3 (random-picker Explorer, about 31 s); fast_wall_shot 3/3 (Boundary-Breaker, 15-97 s); sprite_offset 3/3 and ball_invisible 3/3 (inspector, 31-44 s, round 3); wall_gap 0/3. Clean: 0 rule false alarms, 0 model suspicions.
- **UCB1 vs equal: no measurable difference.** Over the 12 paired catches UCB1 was faster in 3, equal in 4, tied within 1 s in 5 (mean difference +1.7 s, against UCB1). Inspector rounds per run: 4.3 (UCB1) vs 4.6 (equal); on the clean game both gave the inspector 4 looks. With about 14 rounds a bandit has almost nothing to learn from: this is what the headroom check (§6b) predicted. **Per the decision in §6b this is the fallback result (c): on this game and budget, learning the split gives no clear gain over equal turns; report it as such.**
- **Inspector false alarms inside the loop: 3 in 101 looks** in runs without a visual bug (all "ball_not_visible": fast_wall_shot 12347 equal, fast_wall_shot 12348 ucb1, hole_offset 12347 ucb1). In the standalone check it was 0/40; the frames are not saved, so the cause is not known. Report as about 3% model false alarms.
- **Rule "other" violations:** only the known anomaly level04_zone_bounce (never_rests at (561, 867), Boundary-Breaker, seed 12348, in 6 runs), correctly labelled.
- Inspector look time again varied: mean 7.6 s per look (UCB1 runs) vs 4.5 s (equal runs), against about 12 s in the standalone check (open question in §4).
- What is worth saying: the coordinated system (three agents sharing a time budget) found 4 of the 5 planted bugs plus both visual bugs within 180 s, with about 60% cell coverage, at a far lower cost than the independent baseline (about 550 s of machine time per run, mostly model calls). That is a cost comparison of systems, not evidence for the bandit. Limits: 3 seeds; the visual bugs show from the first frame; no hidden bugs yet.

## 6f. Final-1 comparison: analysis written BEFORE the runs (2026-11-16)

Written and committed before the overnight run, so the analysis cannot be fitted to the results.
- **Systems** (`coordinated_comparison.py`): `ucb1` (Boundary-Breaker + random-picker Explorer + inspector, UCB1 split), `equal` (same agents, arms in turn: fixed equal split, no learning = the independent baseline), `random` (the random player alone, `agents/random_player.py`, same shot distribution as the random baseline). All render and keep screenshots, so a second of budget costs the same in every system.
- **Setup:** 180 s budget; seeds 12346-12350; conditions clean, hole_offset, fast_wall_shot, wall_gap, sprite_offset, ball_invisible; later the hidden bugs. One session, systems interleaved per seed and condition with rotating order. The 36 ucb1/equal runs of 2026-11-16 (seeds 12346-12348) are reused: the agents and the Coordinator's choices are unchanged (the suspicion map only records).
- **Primary metrics:** catches per condition and system (out of 5 seeds); seconds of budget to the first catch.
- **Secondary:** cell and wall coverage; rule false alarms and model suspicions on the clean game; model suspicions on rule-bug runs (model false alarms); inspector looks and seconds.
- **Tests:** every seed shown (no averages without the seeds). For seconds to first catch, paired by seed and condition: count of wins / losses / ties (within 1 s) and a two-sided exact sign test. No system is called "faster" unless p < 0.05. Catch-rate differences reported as counts (e.g. 5/5 vs 3/5), with no test claimed for 5 seeds.
- **Expectations stated in advance:** (H1) the coordinated system catches at least as many bugs as random in every condition; (H2) UCB1 and equal split do not differ (the headroom check, §6b, found little to gain at this budget); (H3) only systems with the inspector catch the visual bugs; (H4) no rule false alarms on the clean game. Results are reported whether or not these hold.

## 6g. Final-1 comparison: results, 2026-11-17 (90 runs, analysed exactly as written in §6f)

90/90 runs (36 from 2026-11-16 + 54 new; the session was paused once after run 44 and resumed, losing only the run in progress, which was redone; logs `out/coordinated_comparison_final1.log`, `_part1.log`, `_part2.log`), no failures, no agent errors. Seconds to first catch, seeds 12346-12350 ("-" = not caught in 180 s):

| condition | ucb1 | equal | random |
|---|---|---|---|
| hole_offset | 5/5: 30.6, 31.6, 30.7, 29.3, 30.1 | 5/5: 30.4, 32.5, 30.4, 29.4, 30.0 | 4/5: 109.6, 30.4, -, 28.0, 124.1 |
| fast_wall_shot | 5/5: 61.8, 97.0, 15.2, 110.5, 140.8 | 5/5: 45.6, 80.5, 15.3, 110.4, 139.9 | 4/5: 62.1, 30.7, -, 90.8, 45.4 |
| wall_gap | 1/5: -, -, -, -, 14.5 | 1/5: -, -, -, -, 14.8 | 0/5 |
| sprite_offset | 5/5: 31.3, 31.6, 42.0, 30.0, 41.6 | 5/5: 31.2, 43.8, 31.0, 40.9, 30.5 | 0/5 |
| ball_invisible | 5/5: 30.8, 42.1, 31.3, 40.5, 41.0 | 5/5: 41.7, 31.7, 41.8, 29.7, 30.4 | 0/5 |

- **Paired sign tests (wins/losses/ties within 1 s, all 5 bug conditions):** ucb1 vs equal 4/7/10, p = 0.55; ucb1 vs random 15/5/1, p = 0.041; equal vs random 16/5/0, p = 0.027. **Rule bugs only** (hole_offset, fast_wall_shot, wall_gap): ucb1 vs random 5/5/1, p = 1.0; equal vs random 6/5/0, p = 1.0; ucb1 vs equal 0/2/9, p = 0.5.
- **Honest reading:** the p < 0.05 against random comes entirely from the visual bugs, which random cannot see by design (no inspector). On the rule bugs our agents are **not faster** than random; they are **more reliable**: 5/5 vs 4/5 on hole_offset and fast_wall_shot, 1/5 vs 0/5 on wall_gap (counts only, no test with 5 seeds). Random was faster on some fast_wall_shot seeds (30.7 vs 97 s).
- **Expectations:** H1 holds (coordinated system ≥ random in every condition); H2 holds (UCB1 = equal split, p = 0.55); H3 holds (only systems with the inspector catch visual bugs); H4 holds (0 rule false alarms on clean in all 15 clean runs).
- **wall_gap caught for the first time:** seed 12350, round 1, Boundary-Breaker, out_of_bounds on level_01 at 14.5 s (ucb1) and 14.8 s (equal), the same shots in both (round 1 is identical). One seed in five: it is reachable by directed play but rare.
- **Model false alarms (suspicions in runs without a visual bug):** 11 in 168 inspector looks (≈ 6.5%), all "ball_not_visible" (ucb1 2 in 74, equal 9 in 94). Higher than §6e's 3/101 and the standalone 0/40. Kept in the separate "suspected (model)" list, never counted as bugs.
- **Other violations:** only the known level04_zone_bounce anomaly (never_rests, 6 runs each for ucb1 and equal), correctly labelled.
- **Inspector cost:** 7.6 s per look (ucb1, 128 looks) vs 4.9 s (equal, 135 looks); the variance is still unexplained (§4 open question).
- **What to say in the report:** the coordinated agents + monitor catch all rule bugs except wall_gap reliably and both visual bugs, with no rule false alarms; learning the budget split (UCB1) gives no gain over equal turns at this budget (fallback result, §6b); against random play the gain is reliability and visual detection, not speed. Limits: 5 seeds, one game, planted bugs written by us (the hidden bugs test this next).

## 6h. Bug reports and the 10-second close stall, 2026-11-23 (`harness/bug_report.py`, `results/bug_reports/`)

- **Close stall found and fixed.** Every game process hung 10 s on close: after "close" the test hook kept polling the socket (on Windows a closed peer still reads as connected), so `GolfEnv` waited 10 s and killed it. Agents start a fresh process per level visit, so **every level visit lost about 10 s of budget**. Fix: the hook stops reading after "close" (`_closing` in `test_hook.gd`). Close 10.0 s -> 0.1 s; a level restart 11 s -> 0.85 s; `test_team.py` 4 min -> 1 min; a 40 s team run now fires about 48 shots (the 2026-11-17 runs: Boundary-Breaker 31 shots in 76 s). Game unchanged: 16/16 monitor checks, replay hash `7719e1f6b5ec6549`, `test_team.py` ok. **Consequence: the 90-run comparison (§6g) is still fair (every system had the same stall), but its catch times are pessimistic: the agents had roughly a third of the playing time the budget suggests.**
- **Evidence capture (`golf_env.py`):** when the monitor flags a new violation, the trace so far is saved with it in `out/evidence/`; when the inspector raises a suspicion, the frame, the zoomed window and the frame's replay context are saved there too (`GolfEnv.screenshot()` keeps the context; `frame_context(png)`). Neither changes play. Frozen agent files untouched.
- **Test-only hook command `place`** (`GolfEnv.place(x, y, vx, vy)`): puts the ball at a state right after reset, like setting a variable in a debugger; recorded in the trace as `"start"`; observers start a new episode so the jump is not checked as motion.
- **`bug_report.py` (rule bugs):** (1) exact replay of the evidence confirms the rule; (2) minimise: shortest final stretch of shots from the placed state just before it (falls back to delta debugging over shots, then the exact trace); (3) record the minimal trace, 3 exact replays must hit the same tick; (3b) **control**: the same input without the build flags must not fire the rule; (4) robustness: 10 noisy replays at +-0.5/2/5 deg and +-1/4/10% power; (5) screenshot at the violation tick with the physics position ringed. Report folder: report.md, report.json, minimal_trace.json, full_trace.json (the agent's play from the level start), evidence.png.
- **Why placed states:** delta debugging over shots removed nothing (6->6, 3->3, 7->7): agents play at most 7 shots per level visit and every earlier shot positions the ball. From a placed state every rule bug reduces to 1 shot.
- **Visual suspicions:** replay to the frame, 5 inspector looks with the flags, 5 with the ball placed at rest, 5 without the flags (control); any suspicion counts and the types are listed (the model sometimes takes the hole for an invisible ball).
- **First reports (short 40-50 s team runs, then the tool):**

| bug | rule / suspicion | reduced to | deterministic | control | noise +-0.5 / 2 / 5 deg |
|---|---|---|---|---|---|
| wall_gap | out_of_bounds, level 1 | 1 shot from a placed state (from 6) | 3/3 | no fire | 6/10, 1/10, 3/10 (fragile) |
| fast_wall_shot | impossible_speed, level 1 | 1 shot (from 3) | 3/3 | no fire | 10/10, 10/10, 10/10 |
| hole_offset | hole_mismatch, level 2 | 1 shot (from 7) | 3/3 | no fire | 10/10, 10/10, 10/10 |
| sprite_offset | visual suspicion | ball placed at rest, no shots | 5/5 looks | 0/5 | - |
| ball_invisible | visual suspicion | ball placed at rest, no shots | 5/5 looks | 0/5 | - |

Earlier iterations of these reports are kept in `results/bug_reports/_superseded/`.
- **Dashboard Bug Reports tab (2026-11-23):** list of reports (planted rule bugs, visual suspicions, then issues found in the unmodified game) and the selected report: plain-words title, what went wrong, our classification for known anomalies (from `bugs.json`, matched by `bug_report.py` like the evaluation does), the screenshot, steps to reproduce, how reliable (exact replays, control, noise bars), the replay command and the files. Read-only; files served only from known report folders. Each report now also stores where the ball was when the rule fired (`position`) and any matching known anomaly.

## 6i. level04_zone_bounce classified: a real low-severity issue in the original game, 2026-11-23 (`harness/rest_scan.py`, `results/rest_scan_level0*.json`)

- **Question:** is the known never_rests anomaly on level 4 a real bug of the original game? Method: a rest scan (ball placed at rest on a grid with the test-only `place` command, time to settle, 120 s cap): levels 1-2 every 40 px (646 points each), levels 3-4 every 20 px (about 2400 points each).
- **Result:** levels 1-2 settle everywhere within 0.75 s (median 0.5 s). Level 3: median 13 s, max 17 s (the push zones carry the ball across; level design). Level 4: inside the push zones 10-20 s; at the **outer edges of both zones** (x 564-584, downward zone; x 1344-1364, upward zone) 20-50 s: the ball is pushed into the wall and, being perfectly elastic (bounce 1.0), bounces like a superball until damping stops it (bottom wall: bounces up to 220 px high, top wall: up to about 600 px for 10 s). **No spot traps the ball forever.** The monitor flags both spots (never_rests after about 29 s); reports reproduce 3/3 on the unmodified game; moving the start by +-50 px mostly removes it (narrow strips, about 1.6% of the course).
- **Severity: low.** The player can shoot while the ball moves (`Game.can_shoot_while_moving = true`), so there is no lock-out; the cost is a ball visibly bouncing for up to 50 s. Level 4 and the ball scene are identical to the original download, and our changes do not touch the ball's physics, so this is the original game. **Whether it is a bug or intended is the designer's call; we report it as a real, reproducible low-severity physics issue that nobody planted.**
- **The top-wall spot was already seen once (2026-10-14, `observed_cases`) but left outside the anomaly's match region.** Added as its own entry `level04_zone_bounce_top` in `bugs.json` **before the rerun** of the comparison, so a hit there on the clean game is labelled as a known anomaly instead of an unexplained false alarm; the region of the first entry is unchanged, so earlier results keep their labels.
- Reports: `results/bug_reports/*_never_rests_level_04` (rebuilt 20:54 with the classification attached; rebuilt again 2026-11-27 to fix the wording, §6j); traces `harness/traces/anomaly_level04_zone_bounce.json` (bottom) and `anomaly_level04_zone_bounce_top.json` (top). `bug_report.py` now also handles evidence that starts from a placed ball with no shot (robustness: the start moved by +-5/20/50 px).

## 6j. Rerun of the Final-1 comparison after the close-stall fix: plan written BEFORE the run (2026-11-23)

Written and committed before the run, like §6f, so the analysis cannot be fitted to the results.
- **Why:** the 90 runs of §6g lost about 10 s of budget per level visit to the close stall (§6h). They stay as the record "before the fix"; the rerun measures the system as it now is. Decided with Mahd 2026-11-23.
- **Only change:** the harness fix (hook stops reading after "close"), evidence capture (writes files only) and the `level04_zone_bounce_top` label in `bugs.json` (classification only). Agent code identical to tag `final1-agents-frozen` (checked: `git diff final1-agents-frozen` on `harness/agents`, `team.py`, `coordinator.py`, `shot_planner.py` is empty). Same systems (ucb1, equal, random), seeds 12346-12350, 6 conditions, 180 s budget, all systems rendering, same rotating order. Runs in `results/coordinated_comparison_runs_rerun/` (`--runs-dir`).
- **Analysis:** exactly §6f (catches out of 5, seconds to first catch for every seed, paired wins/losses/ties within 1 s, two-sided exact sign test, "faster" only if p < 0.05, rule bugs reported separately from visual bugs as in §6g; false alarms, inspector looks and seconds). Also reported: the same numbers before vs after the fix, per system.
- **Expectations stated in advance:** H1-H4 as in §6f. (H5) catches come earlier than in §6g for the rule bugs, because each second of budget buys more play. (H6) UCB1 still does not differ from equal turns (the fix gives more shots per round, not more rounds to learn from). (H7) wall_gap is caught in at least as many seeds as in §6g (1/5). Reported whether or not they hold.

- **Run log and corrections, 2026-11-26 01:31 (added after the run started, with only 2 clean runs seen; the plan above is unchanged):** started 2026-11-26 01:24 at commit `60a0660`, log `out/coordinated_comparison_rerun.log`. (a) §6h's "roughly a third of the playing time" / "about 3x more play" was an estimate from headless and short runs; measured on clean seed 12346, the players fire 136 and 144 shots per run against 62 and 69 before: **about 2.1-2.2x**. Quote this (or the full-set figure), not 3x. (b) H6's reason is partly wrong: there ARE more rounds (17-18 against 13-14), because rounds overrun less; H6 itself stands as written. (c) "Only change" was incomplete: `GolfEnv.screenshot()` also makes one extra state call and reads the trace file per frame, inside the timed budget; it does not change the game and applies to every system, but the before/after difference is the net effect of all harness changes, not of the stall fix alone.
- **Wording bug (fixed 2026-11-27):** the two level-4 bug reports come from balls placed during the rest scan, but report.md said "as the agent played them". `bug_report.py` now stores `original.placed_start` and says "from a ball placed at (x, y) with the test-only place command, not from agent play"; the dashboard shows the same note. Both reports were rebuilt from the same evidence (`20261127_222324`, bottom, placed at (584, 225); `20261127_222407`, top, placed at (1344, 845)), with identical results (tick, determinism, robustness, position); the old folders are in `_superseded/`. The agents' own sightings are the 2026-10 runs listed in `bugs.json`.

## 6k. Rerun results, 2026-11-26 (90 runs, analysed exactly as planned in §6j / §6f)

90/90 runs, 01:24-06:04 at commit `60a0660`, one session, no failures, no agent errors, no inspector errors (log `out/coordinated_comparison_rerun.log`, runs `results/coordinated_comparison_runs_rerun/`). The 90 runs of §6g are kept unchanged as "before the fix". Seconds to first catch, seeds 12346-12350:

| condition | ucb1 | equal | random |
|---|---|---|---|
| hole_offset | 5/5: 21.5, 20.8, 21.6, 21.6, 24.8 | 5/5: 21.4, 20.8, 21.5, 21.7, 21.0 | 5/5: 47.6, 10.4, 151.0, 10.0, 42.9 |
| fast_wall_shot | 5/5: 10.1, 52.4, 11.2, 53.3, 55.8 | 5/5: 10.1, 31.5, 11.0, 57.4, 55.5 | 5/5: 22.7, 10.7, 77.0, 32.0, 21.1 |
| wall_gap | 1/5: -, -, -, -, 10.5 | 1/5: -, -, -, -, 10.5 | 1/5: -, -, -, 83.8, - |
| sprite_offset | 5/5: 22.1, 31.4, 32.9, 26.1, 31.8 | 5/5: 33.0, 21.0, 22.3, 32.7, 21.3 | 0/5 |
| ball_invisible | 5/5: 32.6, 31.4, 22.0, 32.6, 32.1 | 5/5: 21.9, 31.8, 32.7, 33.4, 31.9 | 0/5 |

- **Paired sign tests (all 5 bug conditions):** ucb1 vs equal 4/6/11, p = 0.75; ucb1 vs random 16/6/0, p = 0.052; equal vs random 16/6/0, p = 0.052. **Rule bugs only:** ucb1 vs random 6/6/0, p = 1.0; equal vs random 6/6/0, p = 1.0; ucb1 vs equal 1/2/8, p = 1.0.
- **Expectations:** H1 holds, but only just: the counts are equal in every rule condition (5/5, 5/5, 1/5 for all three systems). H2 holds (p = 0.75). H3 holds. H4 holds (0 rule false alarms in 15 clean runs, 0 unexplained violations in all 90). **H5 holds:** every rule-bug catch came earlier than before, for every system (11 earlier / 0 later each, p = 0.001); hole_offset about 30 -> 21 s, fast_wall_shot about 80 -> 35 s (ucb1/equal means). H6 holds. H7 holds (1/5, again seed 12350, round 1, Boundary-Breaker, now 10.5 s).
- **What changed against §6g, honestly:** (1) **the "more reliable than random on rule bugs" claim of §6g is gone.** With the stall removed, random also catches hole_offset and fast_wall_shot 5/5 and wall_gap 1/5 (seed 12349, 83.8 s; the first random wall_gap catch). The 4/5 and 0/5 before came from the lost budget. (2) **Against random, the overall result is p = 0.052: under our own rule (p < 0.05) we cannot call the system faster.** All the wins come from the visual bugs, which random cannot see. (3) What still holds: our system's catches are much more consistent (hole_offset 20.8-24.8 s in every seed against random's 10-151 s). That is a statement about spread, not a tested claim. Random is faster on some seeds.
- **Before -> after per system (mean per run, all 30 runs):** shots ucb1 64 -> 155, equal 68 -> 158, random 82 -> 222 (about 2.3-2.7x); rounds 14.1 -> 18.1, 14.9 -> 19.4, 12.0 -> 17.1; cell coverage 61 -> 87%, 62 -> 86%, 63 -> 89%; wall coverage 16 -> 35%, 17 -> 33%, 23 -> 47%. Random plays the most and covers the most walls, because it does not spend about 40 s of every run on inspector looks.
- **Model false alarms:** 10 in 218 looks (4.6%), all "ball_not_visible" (ucb1 7/88, equal 3/130); before: 11/168 (6.5%). Kept in the separate suspected list, never counted as bugs.
- **Inspector cost:** 8.3 s per look (ucb1, 147 looks), 6.5 s (equal, 184 looks); before: 7.6 and 4.9. The difference between the two systems remains unexplained (§4).
- **Other violations:** only the known level04_zone_bounce anomaly (never_rests; ucb1 16, equal 14, random 1), all at the bottom spot; `level04_zone_bounce_top` was never hit.
- **Dashboard (2026-11-27):** the Results tab opens on this comparison (`/api/comparison`, `dashboard/static/comparison.js`), with a switch to the first run (`/#results/before`) and to the Mid-1 baseline (`/#results/mid1`). It shows: the table above, the six planned tests with their verdicts, per-system numbers (first run in grey), sentences worded from the numbers, and a "bugs caught by second" chart for rule and visual bugs. The chart is labelled descriptive: every budget is shown and none is picked (see the shorter-budget discussion: choosing a budget after seeing the times would be fitting). Every number matches this section and §6g.
- **What to say in the report (replaces §6g's last bullet):** the system catches every planted rule bug except wall_gap in 5/5 seeds, and both visual bugs in 5/5, with no rule false alarms in 90 runs. Rule-bug catches arrive in about 10-57 s of a 180 s budget, with a narrow spread. Learning the split (UCB1) gives no gain over equal turns. On rule bugs, random play is as reliable and not slower on average; our system's added value is the visual inspector plus consistent, reproducible catches, followed by bug reports. wall_gap stays rare for every system (1 seed in 5). Limits: 5 seeds, one game, planted bugs we wrote ourselves.

## 6l. Inspector false alarms: what they are, 2026-11-27 (`harness/inspector_false_alarms.py`, `results/inspector_false_alarms/`)

Diagnosis only; the inspector is unchanged (frozen for Final-1).
- **All 10 rerun false alarms are "ball_not_visible", and in every frame the ball is plainly visible where the physics puts it** (frames and crops in `results/inspector_false_alarms/`). They are model misses, not rendering problems and not crop or position errors.
- **They are 5 mistakes, not 10.** Same seed means same play, so the same frame comes up in several conditions; the crop's random shift depends on the look number and the model seed is fixed per run seed (`inspector/<seed>`, configs/model.json). Repeats had byte-identical screenshots and crops, and got the same answer (one frame on level 4, seed 12349, counted 4 times). **The same holds for all looks:** the rerun's 218 non-visual looks are 107 distinct questions (first run: 168 -> 58). Per distinct question the false-alarm rate is 5/107 = 4.7% (rerun) and 5/58 = 8.6% (first run). Asked twice, the same question got a different answer in 1 case per run, so the model is nearly but not fully deterministic. Consequence: the ucb1 vs equal difference in false alarms (7/88 vs 3/130) means nothing, and quote rates per distinct question.
- **Probe (105 model calls, about 11 min):** for each of the 5 frames, (A) the same crop asked with 10 other model seeds, (B) the frame cropped 10 other ways with the original seed:

| frame | same question again | A: other seeds, missed | B: other crops, missed |
|---|---|---|---|
| level 4, seed 12349, open field near the hole (4 repeats) | missed | 1/10 | 1/10 |
| level 2, seed 12347, ball beside a diagonal wall | found | 2/10 | 4/10 |
| level 1, seed 12350, open field | missed | 9/10 | 0/10 |
| level 4, seed 12347, near a corner | missed | 9/10 | 0/10 |
| level 4, seed 12350, at a push-zone colour edge | missed | 8/10 | 4/10 |

- **Reading:** two kinds of miss. Mostly the exact crop is the problem (3 of 5 crops fail with 8-9 of 10 seeds, while other crops of the same frame mostly work); once it was an unlucky seed (1/10 with other seeds or crops). Nothing visible explains it: the ball is clear in all crops (open field, wall, corner, colour edge). A different crop of the same frame misses 9/50 (18%), much less than the same crop with another seed (29/50, 58%). With 10 tries per frame these are indications, not rates.
- **What it suggests (FYP-2, not done):** before raising "ball_not_visible", look again with a differently shifted crop and keep the suspicion only if that misses too. From the probe, a second crop would have cleared most of these misses. It is generic (no knowledge of the planted bugs), costs one extra look only when a look flags (about 5% of looks), and should not lose the visual bugs (an invisible ball is missing in every crop; an offset ball is off in every crop), but that must be tested on fresh runs with the plan written first. It would change the frozen system, so not for Final-1. `bug_report.py` already does this for reports (5 looks).
- **For the report:** the model misses a clearly visible ball in about 5% of distinct looks; these misses are kept in a separate "suspected" list and never counted as bugs; most are tied to the exact zoomed view, so a second look should remove them (FYP-2). Also a method limit: same-seed runs repeat the same model questions, so the inspector's looks are fewer independent samples than the counts suggest.

## 7. Common commands (Windows, from `harness/`, Ollama running for anything that uses the model)

Every script that starts the game needs the `GODOT` environment variable (or `--godot PATH`), pointing at the Godot 4.7.2 console exe:
`C:/Users/PC/Downloads/Godot_v4.7.2-stable_win64.exe/Godot_v4.7.2-stable_win64_console.exe`.

```
# Final-1 demo (~3 min + pauses; Godot + Ollama, warm the model first; game windows open). Normally from the dashboard's Live Run tab.
python demo_final1.py                    # flags: --parts 1,2,3,4,5  --events FILE  --godot PATH
# Mid-1 demo (~3-4 min; seed 12346; game window visible, real speed)
python demo_mid1.py                      # flags: --explorer-seed N, --parts 1,2,3, --godot PATH, --events FILE

# Dashboard (from the repo root; needs: pip install fastapi uvicorn)
python dashboard/app.py                  # http://127.0.0.1:8000 · Results / Live Run / Bug Reports tabs · /#replay plays the last run
#   Results: Final-1 comparison by default (/#results = rerun, /#results/before = first run), Mid-1 baseline at /#results/mid1.
#   Coordinator: one comparison run round by round + suspicion map on the levels; /#coordinator/<after|before>/<system>/<bug>/<seed>.
#   Bug Reports: "Replay in the game" opens a game window (harness/replay_window.py; 1x, 1/2x, 1/4x); shares the Live Run slot.
python dashboard/make_level_images.py    # once, needs the game: level pictures + grids for the Coordinator tab (dashboard/static/levels/)
#   Bug Reports: every folder in harness/results/bug_reports/ (not _superseded/); /#reports/<folder> opens one report.
#   Live Run needs Ollama (ollama serve) and Godot ($GODOT, or the default path in dashboard/live.py).
#   Keys: 1-4 tabs, P present mode. Only one live run at a time; Stop closes the game.
#   Live Run starts demo_mid1.py with --clean-shots 2 (CLEAN_SHOTS in dashboard/live.py), ~3 min in all.

# Independent baseline (18 runs, ~2.5 h)
python independent_baseline.py           # fresh start; refuses if results already exist (temp-0.7 results now exist)
python independent_baseline.py --resume  # continue after an interruption (skips complete runs)
python independent_baseline.py --report --out results/independent_baseline.json   # table only, read-only
#   other flags: --conditions a,b  --seeds 12346,12347  --shots-per-agent N (dry runs)
#                --out PATH  --config PATH  --godot PATH
#   dry run example: --conditions fast_wall_shot --seeds 12346 --shots-per-agent 4 --out <scratch file>

# Random agent
python bug_baseline.py                   # random bug baseline; flags --runs 5 --shots 50 --jobs 4 (writes out/bug_baseline.json)
python monitored_agent.py --bug hole_offset --seed 12346 --agent-seed 1 --shots 50   # one random run under the monitor
python random_agent.py --seed 12345 --agent-seed 7 --shots 8   # random shots on one level, writes a trace

# Single-agent quick checks
python agents/explorer.py --bug hole_offset --seed 12346 --shots 6          # flags: --llm local|gemini
python agents/boundary_breaker.py --picker heuristic --bug fast_wall_shot --seed 12346 --shots 50
#   (--picker vlm = the VLM ablation; --llm local|gemini)

# wall_gap reachability check (agents untouched)
python wall_gap_check.py                 # ~30 s: bank shot with and without the bug; flags --seed --angle --power
python wall_gap_check.py --scan --random 1000   # adds the 360-degree scan and 1000 random shots, ~1 h 20 min

# Tests and replays
python test_team.py                      # shared agent interface vs stored results (3 cases, ~4 min, needs the game)
python test_invariant_monitor.py         # monitor unit tests (16 checks, all pass)
python run_replays.py traces/level01_4shots.json -n 3   # exact-replay check (hashes + checkpoints)
python monitor_trace.py traces/anomaly_level04_zone_bounce.json   # replay a trace under the monitor
python bug_report.py --latest            # newest evidence in out/evidence/ -> results/bug_reports/<name>/ (~30 s rule bug)
python bug_report.py out/evidence/<file>.json   # a given catch; visual suspicions need Ollama (~2-3 min)
python replay_window.py results/bug_reports/<folder>/minimal_trace.json --bug <flag> --expect-rule R --expect-tick N [--speed 0.5]   # the same replay in a game window, real time
```

Reference final hashes (must not change; replay each with `run_replays.py`): `level01_4shots` 7719e1f6b5ec6549, `level01_mouse_sim` 68ffe91fd2c40c93, `level01_random_agent` 850e8342e005c602, `my_run` dba3dd19e3d21875; `anomaly_level04_zone_bounce` must match all 81 recorded checkpoints.

Demo details (from the test runs; recheck if agents or settings change): Part 1 Boundary-Breaker catches power_overflow on shot 1 (~27 s); Part 2 Explorer catches hole_offset on shot 2 (two runs on 2026-10-15, ~36 s) or on shot 3 (three runs on 2026-10-21, identical to each other, ~90 s with fresh model calls); Part 3 Boundary-Breaker on clean, no false alarms: `--clean-shots` shots (default 5, ~2 min; the dashboard's Live Run uses 2, ~51 s). Parts 1 and 3 don't use the model and repeat exactly. The same seed gave identical Explorer shots within a session, but across days they differed; the cause is not confirmed (see §5). Full run from the dashboard (2 clean shots): 175.5 s (~3 min) on 2026-10-21; from the command line with the default 5 clean shots: ~4 min. For a guaranteed-identical showing, use the dashboard's replay of the committed recording (`dashboard/recordings/20261021_191719.jsonl`).

## 8. Outdated terms: fix wherever they appear (docs, slides, diagrams, comments)

| Old | Correct |
|---|---|
| racing game | golf test game (2DGolf) |
| Open Godot MCP | our own TCP test hook / harness |
| Qwen2.5-VL-7B | qwen3-vl:4b |
| Boundary-Breaker (VLM) | rules-based; VLM picker is an ablation |
| Anthropic API in `vlm_agent.py` (old scaffold) | Ollama (local), Gemini optional |

## 9. Status and next steps (updated 2026-11-15; update as work progresses)

FYP stages: Proposal ✅ → Mid-1 ✅ (evaluation done, per Mahd 2026-11-15) → **Final-1 (current)** → Mid-2 → Final-2.

**Timeline (Mahd, 2026-11-16):** this semester ends with the FYP-1 final (Final-1): submission and presentation in about one week (around 2026-11-23). FYP-2 (Mid-2, Final-2) starts next semester. So the Iteration 2 promises below are what Final-1 is judged on; the black-box agents proposal (`docs/blackbox_proposal.md`, 12-28 working days by its own estimate) is not viable before Final-1 and belongs to the FYP-2 plan.

**Deadline extended (Mahd, 2026-11-23): Final-1 submission is due 2026-12-06; finishing earlier is welcome if the work stays strong. The day-by-day dates below are superseded; the order of work still applies.**

**Final-1 check and presentation work (2026-11-28).** Checked against the Mid-1 report's Iteration 2 promises: Coordinator, comparison with independent and random, replay and minimisation, bug-report view and 5 seeds are done; regression checks pass (16/16 monitor tests, the 4 reference hashes, the level-4 anomaly 81/81 checkpoints, `test_team.py`). Gaps: (a) the shared suspicion map is recorded in every run but shown nowhere (the week plan said "logged and shown in the dashboard"); (b) "bugs that need directed play" rests on wall_gap only, since no hidden bugs arrived (no teammate commits since 2026-10-14): reported as a limit. **Why the Bug Reports tab had a copyable command instead of one-click replay:** not a recorded decision at the time (a miss): Claude kept the report tab read-only like Results, `monitor_trace.py` replays headless only, and it was first on the plan's cut list. **Decided with Mahd 2026-11-28:** before documentation, in this order: (1) a dashboard view of one Coordinator run (each round's agent, time and reward, and the suspicion map with each finding at its exact position on the level); (2) one-click visual replay from the Bug Reports tab (a window option for the replay, run through the Live Run process handling so only one game runs at a time); (3) a Final-1 demo script. Why: the panel judges the work through what it sees in the presentation. Rule for all three: display real results only, nothing staged; every screen must survive "where does that come from?". Frozen agent code and results untouched.
- **(1) done 2026-11-28: Coordinator tab** (`dashboard/static/coordinator.js`, `/api/runs`, `/api/run/...`): pick system, bug, seed and run set; timeline of rounds (agent, time, reward as fill, catch marker), UCB scores before each choice (ucb1) or rewards (equal), time split per agent, rounds table, and the shared suspicion map: each violation and suspicion at its exact game position on the real level picture (`dashboard/make_level_images.py`), the Coordinator's 3x3 regions shaded by its own counts, and for drawn-off suspicions a line to where the model saw the ball. Shows the adaptation honestly: e.g. ucb1 fast_wall_shot 12347 gives the inspector 13% of the time, ucb1 sprite_offset 12346 gives it 36%. Also visible there: an inspector false alarm earns reward (novelty), a known weakness of the reward.
- **(2) done 2026-11-28: one-click replay** (`harness/replay_window.py`, `/api/live/replay`, button on each report, speed 1x / 1/2x / 1/4x, Stop). Same replay as `monitor_trace.py` but in a window paced to the clock; checked on all 5 rule reports: the monitor flags the rule on the report's exact tick in each (a first version paused by advancing the game, which shifted every tick and broke exactness; now it waits on the wall clock, since the game is lockstepped). Visual reports: the ball is shown where it was flagged. One game at a time (shares the Live Run slot; a second start is refused with 409); replays are written to `dashboard/recordings/replays/` and never listed as Live Run recordings; Stop closes the game (checked: no Godot process left).
- **(3) done 2026-11-28: Final-1 live demo** (`harness/demo_final1.py`; Live Run tab, "Final-1 demo", the default; the Mid-1 demo stays behind the switch at `/#live/mid1`). Presentation format (Mahd): 5-7 min talk, then a separate live demonstration; a recorded video is only the fallback. Five parts, about 2 min 40 s plus pauses: (1) Coordinator UCB1 on hole_offset, seed 12347; (2) bug report from that catch, live (`bug_report.build`, written to `harness/out/demo_reports/`, git-ignored, so rehearsals never add to `results/bug_reports/`); (3) that report replayed in a game window (same tick as the report); (4) Coordinator on sprite_offset, seed 12346: the zoomed view the model saw, with where the physics puts the ball and where the model sees it; (5) Coordinator on the clean game, seed 12346, 30 s. **Honesty:** parts 1, 4, 5 call the frozen `coordinator.run()` unchanged; the demo only wraps the functions it calls (choose, reward_of, team_state, Inspector.look) to report rounds, and ends a part 3 s after its catch (the page says the evaluation plays the full 180 s). The page shows, before each choice, every agent's UCB score as average reward + exploration bonus. Finished parts are clickable to look back; pauses after each part (8 s after the report) leave time to explain. `/#live/play` plays the last complete recording (no game or model): the in-page fallback.
  - **Measured reliability (2026-11-28):** part 1 caught at 20.4, 20.5, 22.0 s (round 2, Explorer; evaluation 20.8 s). Part 4 caught in 7 of 7 runs: "ball drawn off" 6 times, "ball not visible" once. **Correction:** Claude first said part 4 plays out identically every time; it does not: rounds are 10 s of wall-clock time, so the number of shots per round and the screenshot the inspector looks at vary with the PC's speed (round-2 new cells 13 to 75). Inspector look time: usually under 2 s when warm, sometimes about 16 s (the known variance, §4). Warm the model first (button on the page).
  - **Found while testing: a stray click on a game window fires a real shot.** In one demo run the clean part showed `stroke_mismatch` (game 7 strokes, harness 6 accepted). The 7 recorded shots replayed exactly fire nothing; the extra shot (tick 6200) had none of the agent's fields: it came from the game's own mouse input on the visible window (a click at about 15:28). Reproduced on purpose with synthetic drag-clicks (3 clicks -> 3 strokes); Escape on a game window also quit the game (`game.gd` ui_cancel). **Fix in `test_hook.gd`:** under `--control-port` the root viewport ignores input (`gui_disable_input`); normal play and `--record` keep input. After the fix: 0 strokes from clicks, the game survives Escape; regression all pass (16/16 monitor tests, the 4 reference hashes, level-4 anomaly 81/81, `test_team.py` 4/4, every rule report fires on its own tick); a full demo run then had 0 violations on the clean part. The monitor did its job: it flagged input the test driver had not sent. Evaluation results are unaffected: 0 unexplained violations in all 180 runs, so no stray input reached them.

**Plan for the Final-1 week (revised by Claude 2026-11-16 at Mahd's request; Mahd to confirm). Submission about Mon 2026-11-23; code freeze Thu 2026-11-19 evening.**
Goal: deliver every Iteration 2 promise, plus three additions chosen because they answer the panel's most likely questions. Black-box agents are not built this week (12-19 working days; would invalidate every result being presented).
- **Tue 17 (Claude):** (a) agent code frozen with a git tag before any hidden bug exists; (b) a `random` agent kind in `team.py` (random angle and power, like the random baseline) so all systems share one time budget; (c) the comparison runner extended to three systems: Coordinator (UCB1), fixed equal split (= the independent baseline: no learning, no hints) and random, seeds 12346-12350; the 36 existing UCB1 and equal-turn runs stay valid, so only about 54 new runs (about 3.5 h, overnight); (d) analysis written down BEFORE the run (metrics: catch rate, seconds to first catch, coverage, false alarms, inspector calls; all seeds shown; medians and a paired test; no claim of "faster" unless the test supports it); (e) shared suspicion map: where violations and suspicions happened (level and region), kept by the Coordinator, logged and shown in the dashboard. It does not steer the agents yet (hints are FYP-2), so the existing runs stay comparable.
- **Wed 18 (Claude):** bug-report pipeline. Minimal trace by delta debugging: drop shots from the recorded level trace while the same rule still fires when replayed under the monitor (`monitor_trace.py` already replays through the live env). Reproducibility score made meaningful: exact replays always reproduce (deterministic), so also replay the minimal trace under small changes (other seeds, so the ball starts up to 15 px elsewhere; shots one tick early or late) and report the share that still triggers the bug, i.e. how robust the bug is for a developer. One JSON report per caught bug: rule, plain-words explanation, original and minimal shot counts (shrink ratio), reproducibility, evidence screenshot at the violation tick (replay in a game window).
- **Thu 19 (Claude):** dashboard: Bug Reports tab (list, report detail with evidence image, minimal trace, one-click replay in a game window) and the Results tab updated with the three-system comparison (every seed as a dot) and the Coordinator's time split per round. Hidden-bug runs overnight (three systems x hidden bugs x 5 seeds, about 3 h). Code freeze.
- **Decision (Mahd, 2026-11-17): Mahd and Claude do the Final-1 work themselves.** Why: the PC is shared and the teammates work on it only when they can, so no Final-1 item may wait on them. The Bug Reports tab is ours. Hidden bugs stay optional: they only count if written by someone who did not build the agents (never by Mahd or Claude); if none arrive, the report states "all bugs were written by the agents' authors" as a limit and the hidden-bug protocol moves to FYP-2.
- **In parallel (teammates, superseded by the decision above):** Abdullah (not involved in the agents) plants 3 hidden bugs after the freeze tag, in a separate file the agents' authors do not open: at least one that needs directed play (a later level or a sequence of shots) and one situational visual bug; this brings forward the hidden-bug promise and answers "you tuned the agents to your own bugs" with a verifiable protocol (agents frozen at tag X before bugs were written at commit Y). Azmat reviews the Bug Reports tab and owns the reproducibility explanation (both his FYP-2 items). Report writing starts in parallel.
- **Fri 20 - Sun 22:** results, report (Claude drafts: results with all seeds, the design-evolution story "we measured where the AI helps and moved it there" (ablation, then inspector), the bug-report pipeline, and the 1-2 page black-box FYP-2 proposal), slides, a recorded demo run as the safe fallback (dashboard replay), rehearsal. Each member presents the part they own.
- **Demo story (about 3 min):** Coordinator run on a hidden bug, time split adapting per round, bug caught, report generated (e.g. 25 shots to 2), one-click replay shows the bug, reproducibility score, the inspector catching a visual bug the rules cannot see.
- **Cut first if behind:** evidence screenshot and visual replay (keep the command-line replay), then the perturbation reproducibility (keep exact replay), then the time-split chart, then the optional black-box spike. Never cut: the three-system comparison, the minimal trace, the Bug Reports tab, the hidden bugs (if Abdullah is available).
- **Operational:** Ollama can stop on its own (auto-update) and the GPU is near full; the runners save every run and skip failures, so check the logs each morning and re-run to fill gaps.

**Commitments in the submitted Mid-1 report (read 2026-11-16; file `F26_199_i232587_i232603_i232651.pdf.pdf`, kept outside the repo in `Downloads/2DGolf-main/2DGolf-main/`).** These are promises to the panel; change them only through the supervisor.
- Iteration 2 (towards Final-1): Coordinator with UCB1 and a shared suspicion map, compared with the independent and random baselines on the same bugs, budgets and seeds; first replay and minimisation; first bug-report view; more seeds; bugs that need directed play.
- Iteration 3 (towards Mid-2): Verifier, reproducibility scorer, persistence invariant (save/load state consistency), hidden bugs; Unity adapter design in the Mid-2 report (action A1, deferred).
- Iteration 4 (towards Final-2): second indie game of another genre (objective O10, panel action A5), final evaluation with more seeds, documentation, demo. Final deliverables: working system with documentation, benchmark results and scripts, dashboard, final report, demo; Unity adapter only if time remains.
- FYP-2 owners (report Table 3.2, the team's own statement): Mahd: Coordinator, Verifier, trace minimiser. Azmat: reproducibility scorer, persistence invariant, Bug Reports tab. Abdullah: second indie game, Unity adapter design. Hidden bugs have no named owner; they must come from someone who did not build the agents.
- Proposed final success criteria (to be confirmed with the supervisor): the Coordinator catches at least as many planted bugs as the independent baseline in every seed; fewer system shots than the baseline on hole_offset (10.7) and fast_wall_shot (19.3); no false alarms on the clean game after the Verifier; wall_gap caught in at least one seed or reported as open with evidence. No dates: "to be placed on the School's FYP-2 calendar".
- **Conflicts to take to the supervisor:** (1) the shot-based success criteria no longer fit the time-budget Coordinator, and the 10.7 baseline figure comes from the Explorer's finish rule (§6a), not model skill; (2) the persistence invariant is defined as save/load, but 2DGolf has no save or load, so it needs redefining (e.g. state consistency across level changes); (3) the second game cannot be dropped (earlier recommendation withdrawn): it is a panel commitment; (4) the report cites an updated SRS of 21 October (11 pages), but every SRS copy on this PC and in the repo is the 14 October version (16 pages; e.g. NFR-3 still says 15-16 s): find it and commit it; (5) statements to correct in the next report: "an Explorer driven by a local vision model" (§6c ablation), hole_offset as the agents' clear advantage (§6a), the parallel-equivalent count; (6) the black-box agents proposal (`docs/blackbox_proposal.md`, not committed) would change the iteration plan if adopted.

**Plan toward Final-1 (decided 2026-11-15 after the review in §6a; the order matters):**
1. Explorer ablation: a random picker over the same candidate menu and finish rule (no model). Shows what the model adds. About 2-3 h; runs take minutes.
2. Round-based agent interface: each agent becomes an object with `step(k)` that keeps its game open and returns shots used, coverage gain and new violations. Regression test first: one 25-shot round must reproduce the stored Boundary-Breaker-only results exactly. About 8-12 h.
3. Evaluation protocol and statistics script, before any Coordinator code: 10+ seeds, all systems in one session interleaved by seed, total shots fired as the budget measure, medians with ranges, paired tests, all seeds reported. About 4-6 h.
4. Near-miss signals in the monitor (SRS FR-3.6) and hidden bugs planted by a teammate who has not read the agents (FR-11.2).
5. Coordinator (UCB1 budget split, suspicion map, coverage tracker), then the coordinated vs independent vs random comparison under the protocol of step 3.
6. Then delta-debug, reproducibility scoring, Verifier, bug reports in the dashboard.
**Scope decision (Mahd, 2026-11-15): this is a prototype, not an industrial system.** The goal is to show that the approach works at small scale with the resources we have (one test game, one PC, a small local model). Why: FYP time and hardware. How to apply: build the smallest version of each part that demonstrates the idea, state claims modestly ("demonstrates feasibility on one game"), list the rest as future work, and don't add infrastructure for generality or scale. Detection design agreed in the same discussion: deterministic rules decide confirmed bugs; a vision-model inspector may raise *suspected* issues that rules cannot see, kept in a separate, clearly labelled list, and only after a small measured test of its false alarms.

**Ranking for the prototype (2026-11-15, by importance; supersedes the "Suggested order" below where they differ):**
1. Coordinator in its simplest form + one honest comparison (coordinated vs independent vs random; 5 seeds, one session, all seeds reported, "feasibility on one game"). The main novelty; everything else serves it.
2. Shared agent interface and state (AR-3), with the regression test. Without it there is no multi-agent system and no Coordinator.
3. Coordinator headroom check (R-A). A few hours; decides whether and how item 1 can work. Done first in time.
4. Hidden bugs from a teammate (R-B), 3-4 bugs including 1-2 visual ones. The credibility of every result depends on it.
5. Explorer ablation (random picker). Answers "what does the AI add" and decides the model's role.
6. Hybrid detection, in three parts: (a) deterministic rules stay the only source of confirmed bugs; (b) cheap deterministic additions: drawn-vs-physics check, position-jump and inside-obstacle rules (R-D); (c) vision inspector as a proof of concept: measure on ~40 screenshots first, then report suspected issues in a separate list.
7. Minimal replayable trace (R-C). Makes the demo and the product story.
8. Optional if time allows: comparing two builds by replaying recorded runs; engine-error check (AR-2); time-based budget (AR-1, needs the supervisor).
Future work, not built: per-game adapter (AR-4), second game, model-based Verifier, save/load check.
Order of work: 3 -> 5 -> 2 -> 1; item 4 in parallel by a teammate; 6b any time; 6c after the visual bugs of item 4 exist; 7 after 2.

**Recommendations to improve the project (made 2026-11-15, after the review in §6a; PROPOSED by Claude, not yet decided by Mahd; mark each accepted/rejected here with the reason):**

*Project improvements (cheap, high value):*
- **R-A. Coordinator headroom check (a few hours, before building the Coordinator).** Risk: the main novelty may give a null result, because with 50 shots and two agents a bandit gets few rounds to learn and one agent catches 3 bugs while the other catches 1. From the existing per-shot logs, compute what the best possible budget split would have achieved against the fixed 25/25 split. If the headroom is small, change the setup (more rounds, bigger budget, reward on new coverage) before building.
- **R-B. Hidden bugs planted by a teammate (FR-11.2).** Best credibility gain: answers "you designed the agents around your own bugs". Ask for bugs that hit rules no planted bug tests today (three of the five fire impossible_speed; never_rests, stroke_mismatch, invalid_state have none). Also gives a teammate a part to own.
- **R-C. Minimal replayable trace (about 1-2 days).** Exact replay already works, so shrinking a failing run to the few shots that reproduce it is cheap and is the most demo-friendly product feature. Do it before the Verifier.
- **R-D. Two small monitor rules (a few hours):** position-jump (teleport) check and ball-inside-an-obstacle check; both close blind spots from the review.
- **Drop or shrink:** the save/load persistence invariant (the golf game has no save/load; redefine as "state consistent across level changes" or drop); a model-based Verifier (the 4B model's judgement is weak, start rule-based); a second game (largest hassle, leave until the Coordinator result exists).

*Architecture recommendations (to support the claim "multi-agent bug finding and QA system for indie games"):*
- **AR-1. Budget in time, not shots.** Measured in the temp-0.7 baseline: a 25-shot Boundary-Breaker run takes 47-69 s (mean 54 s); a 25-shot Explorer run takes 436-530 s (mean 493 s), because each model call is about 17 s. Counting both as "25 shots" hides the biggest difference between the agents. The Coordinator should split a time budget ("test my game for 10 minutes") between a cheap rule-based agent and an expensive model agent; indie developers think in minutes, and it gives the Coordinator a real trade-off to learn. Changes how the Coordinator is defined in the SRS: needs Mahd's and the supervisor's decision.
- **AR-2. Engine-error check that needs no game knowledge (about half a day).** The harness saves Godot's console output to a log and never reads it. Parse it for script errors, null references, crashes and hangs. Works on any Godot game unchanged, unlike the golf-specific rules.
- **AR-3. One shared agent interface and shared state.** Today the agents are separate functions that never see each other's findings (two testers run one after the other). Make each agent a component with the same small interface (take a budget, play, report) and a shared coverage map, violation log and suspicion map. This is the planned round-based refactor, done with that goal; a new agent (e.g. a reproducer that retries a violation in fewer shots, which is also the bug-report feature R-C) then becomes a small plug-in.
- **AR-4. Draw the game boundary in one place.** Put the action format, the rule set and the planner behind one per-game adapter; rename the hook commands to the generic reset/act/step the SRS promises (FR-1.5). No second game is needed yet.
- **Not recommended:** a message-passing agent framework or agents talking in natural language (more complexity and model calls, no more bugs found); using the 4B vision model as a visual bug detector (too weak to trust).
- **Suggested order:** AR-2 first (independent, quick); fold AR-1 and AR-3 into the round-based interface; do AR-4 while touching those files; R-A before the Coordinator design is fixed; R-B in parallel by a teammate; R-C and R-D after.

Old Mid-1 list below is kept for the record.

Mid-1 = requirements + design baseline (SRS approved, design recorded, riskiest subsystem prototyped). Done: SRS (in `documents/`), 4 diagrams, harness + both agents + invariants + planted bugs + random agent + baseline runner, temperature/seed fix, demo script, full 18-run baseline at temperature 0.7 (2026-10-19; see §6).

Left for Mid-1:
1. Record and edit the demo video (OBS Display Capture, because the game window reopens per level; speed Part 3 up 4× with a label; warm up Ollama first; don't touch the game window while recording). Postponed for now.
2. ~~Rerun the full 18-run baseline at temperature 0.7~~ Done 2026-10-19 (results in §6, committed and pushed).
3. Mid-1 report and slides, using the temp-0.7 numbers and the §8 wording fixes. Check with the supervisor whether a separate SDS (design spec) is required.
4. Team ownership split (who owns what; each member must be able to defend their part).
5. Optional: Coordinator skeleton.

Planned after Mid-1, toward Final-1 (working core end to end); the order may change: Coordinator → coordinated-vs-independent comparison → delta-debug → basic bug report/dashboard → then Verifier, reproducibility scoring, persistence invariant.

Known loose ends (found 2026-10-21, not fixed yet; the code wins over these places):
- ~~`--picker` default was `vlm`~~ Fixed: `boundary_breaker.py` now defaults to `--picker heuristic`, matching the SRS (FR-5.6). The heuristic picker always shoots at power 1.0 (the VLM picker chooses 0.8/0.9/1.0).
- The random baseline file (`explorer_bug_eval_2026-10-13/random_bug_baseline.json`) holds 5 seeds (12346–12350); the comparison numbers above use only the first 3. Over all 5: `hole_offset` avg 28.8, `fast_wall_shot` 3/5.
- Explorer model calls average about 17.1 s in the temp-0.7 baseline (14.6 s at temp 0); the SRS NFR-3 says 15–16 s.
- SRS FR-1.5 names the hook commands "reset, act, step"; the hook has `reset`, `shoot`, `wait`, `wait_until_rest`, `state`, `clear_paths`, `screenshot`, `close` (`step()` exists only as the Python `GolfEnv.step`). Fix the SRS wording at the next revision (vault note: [[SRS vs code]]).
- SRS NFR-1's 221/221 checkpoints come from an untracked Boundary-Breaker trace in `harness/out/`, not the committed traces; the `wall_gap` scan numbers (0.273 %, 50/7200) are only in the untracked `harness/out/wall_gap_check.log`.
- VLM-picker vs rule-based comparison: **no matched comparison exists.** The only VLM-picker runs are two 10-shot smoke runs (fast_wall_shot, seed 12346, 2026-10-14; `harness/evidence/boundary_breaker_vlm_*.json`): 0 and 1 follow-ups, wall coverage 6.9% and 8.7%, 160.6 s and 76.4 s of model time, bug not caught. The heuristic ran 25/50 shots, so the numbers aren't comparable. A fair ablation needs the same seeds, conditions and budget (do that after Mid-1).
- Logs and traces that back the results are copied to `harness/evidence/` (the original `harness/out/` stays git-ignored). Full claim check: `report_facts/verification.md` (local only).
- ~~stale "temperature 0" text~~ Fixed in `configs/independent_baseline.json` and the `explorer.py` docstring. The result files made earlier still contain the old text in their copied `config` (results are never edited); the real temperature is in `model_temperature` / `configs/model.json`.
- `dashboard/app.py` module docstring says the dashboard "never runs the agents and never writes to the repo"; that is only true for the Results tab (the Live Run tab runs the demo and writes recordings).
- Pillow is now listed in `harness/requirements.txt` (only `local_vlm_check.py` needs it); it was installed on the dev PC on 2026-10-21 and `local_vlm_check.py` now runs to the end (exit 0; it has no pass/fail check, it only prints measurements). Result at full size (1280x720): the model answers on a 0-1000 grid and its ball/hole positions are about 20 px off in game pixels (ball 25, hole 19); at 960x540 they were 108 and 129 px off, so don't shrink the screenshot. One call took 53-57 s with thinking on (the agents prefill an empty think block, ~17 s). `google-genai` and `httpx` are only needed for the Gemini path.
- Two stray tracked files, `games/2DGolf/scenes/levBB40.tmp` and `levCDED.tmp` (added in `d60fd56`); purpose unknown.
- The Inter font version isn't recorded in the repo (licence only).
- `report_facts/` (facts for the report, with file:line quotes) exists only on the owner's PC and is deliberately not committed; regenerate it if the code changes.

Open issue in both baselines (temp 0 and temp 0.7): `wall_gap` wasn't caught by any agent or by random (it was caught 1/3 in an earlier 50-shot Boundary-Breaker-only quick check). It's a key test for the Coordinator.

Why `wall_gap` is missed (checked 2026-10-19 with `harness/wall_gap_check.py`, level 1, game seed 12346): **detection works, the gap is just hard to reach.** The gap is x 1600–1650 in the bottom wall (the ball's centre must cross between x 1610 and 1640). From the level-1 start the straight line to it is blocked by an obstacle, so only bank shots get there. A full-power shot at 32.2° bounces 5 times and goes through: `out_of_bounds` fires with the bug planted, and nothing fires on the clean game. Over all 360° at full power (0.05° steps) only 50 of 7,200 angles go through, in six windows 0.1–0.7° wide (around −39°, −35.5°, 32°, 34.5°, 134.5°, 137.3°); the widest need power ≥ 0.45, the 32°/34.5° ones power 0.9–1.0. About 0.3% of random first shots from the start go through (1 in ~370; 1 of 1,000 in a direct test). These numbers are for one start position only.

## 9b. Black-box agents: proposed design change for FYP-2 (2026-11-16; awaiting supervisor approval)

Full assessment: `docs/blackbox_proposal.md` (local, not committed; labels each claim verified / estimate / unknown). Not built before Final-1 (see §9 timeline); presented in the FYP-1 final report as the planned FYP-2 change.

- **The change:** agents perceive the game only through pixels and act only through mouse input (a real drag: press, drag, release; 300 screen px of drag = full power at 1280x720). The test hook stays, but only as the referee: the Invariant Monitor, coverage and bug grading keep reading exact state from it; agents must never read it. Why: removes the "agents use privileged information" objection and moves the agents toward game-agnostic.
- **What the agents read today and would lose** (verified): level geometry from `level_info`, physics raycasts (`clear_paths`), physics constants for distance-to-power, exact ball position/velocity every tick, rest and hole flags (`wait_until_rest`), coverage from per-tick rows. The inspector crops around the ball's physics position, so under this rule it is a referee-side check, not an agent.
- **Recommended: the smaller version.** Pixels from the hook's screenshot command and mouse events injected through Godot's own input pipeline (`Input.parse_input_event`, as `harness/sim_mouse_player.gd` already does), with the harness keeping the game clock (lockstep). Keeps exact repeatability for the same seed, exact replay, parallel agents (`team.py`), current speed and unattended runs. The full version (OS-level `SendInput` on a free-running window, `mss` capture) is an optional adapter at the end, shown on a few runs only. Why not the full version: the monitor's data today arrives only in replies to the agents' own commands, so it needs a new streaming referee mode in the hook; runs stop being repeatable; rule-based agents get about 4x slower (real time: about 7-8.5 s of game time per Boundary-Breaker shot); the PC cannot be used during runs; one window at a time; risk of stray clicks.
- **Steps (each leaves the system working and testable):** 0 spike: screenshot cost, one shot by injected drag equals the scripted shot; 1 `pixel_env.py` + hook `input` command (agents get only screenshot, mouse events, advance ticks; the referee still gets every row; `test_team.py` still passes); 2 `perception.py` ball position (validate on the 80 saved inspector frames: median error <= 2 px, no misses); 3 rest and holed detection from frames (vs the hook's flags); 4 random agent on pixels; 5 course and obstacle outlines from pixels (vs the referee's wall segments); 6 Boundary-Breaker on pixels; 7 Explorer (random picker) on pixels, own raycasts and power calibration; 8 Team and Coordinator on pixels, re-run the baselines into new result files; 9 optional OS-level adapter; 10 log layer (scan Godot's output for errors; independent, any time).
- **Effort (estimate):** smaller version about 12-19 working days plus 1-2 nights of runs; full version about 17-28 days plus 2-3 nights. Cut first: OS-level input, the model-picker Explorer port, push-zone perception. Never cut the perception validation.
- **Effects on results:** every experiment must be re-run (all stored results come from agents with privileged information); old results stay unchanged as the "with privileged information" comparison. Recorded episodes still replay exactly (a human mouse game already does: `traces/my_run.json`, 78/78).
- **Main risks:** schedule; weaker agents from perception errors (geometry, push zones, follow-up timing); in the full version unattended runs failing on focus or covered windows. Unknowns to settle first: whether push zones are visible on screen, the hook screenshot cost (over about 100 ms would make frame-based rest detection the bottleneck), whether perception validation passes.
- **Conditions if approved:** build it first in FYP-2, before the hidden-bug experiments and the final evaluation, so those runs happen only once. Claim wording: "the agents perceive only pixels and act only through mouse events; the test harness controls the clock and referees from the engine's exact state". Needs numpy and opencv-python (not installed yet).

## 10. Rules for working in this repo

- **Don't push unless asked.** Committing is fine when the task says so. End commit messages with the attribution lines the session provides. Teammates also push to the repo, so fetch before pushing.
- **Keep this file current.** After every important decision (what was chosen, what was rejected, and **why**) and every real step of progress, update CLAUDE.md in the same working session: results, status in §9, and new rules. Write the reason, not just the outcome. If a past decision's reason isn't recorded anywhere, say so here instead of guessing (example: why we built our own TCP test hook instead of using Open Godot MCP is not recorded; ask Mahd).
- **Use and update the graph (Mahd's instruction, 2026-11-15):** at the start of a session read `notes/PlayForge.md`, and before working on a part read its note and the notes it links to (they show related decisions, results and open questions). After any change, update the affected notes in the same session: facts, new notes for new parts, and links in both directions; never leave a link unresolved. Hub note: [[PlayForge]]. Report in one line which notes changed. The notes are a lookup layer; if a note and the code disagree, the code wins, fix the note.
- **Obsidian graph (set up 2026-11-15):** the PlayForge folder is an Obsidian vault (`.obsidian/` is git-ignored). `notes/` holds short linked notes (hub: `notes/PlayForge.md`; tags hub, component, agent, bug, result, decision, planned, open) that map components, agents, bugs, results and decisions to each other. When a decision or result changes, update the matching note too and keep its wikilinks valid. Chosen so the project's structure and decision reasons are visible as a graph and quick to look up; `notes/` stays local and is git-ignored (decided by Mahd 2026-11-15; the repo is public and the facts are already in this file and the SRS).
- **Never commit secrets** (`.env`, API keys).
- **Never overwrite or delete results or logs**; new settings get new result files. Never write test runs into `harness/traces/`.
- **Read-only first** for investigations: report findings with file paths and lines, then wait before changing code.
- Keep the agents and baseline code unchanged when building demos or tools around them; wrap, don't edit.
- Keep the core game-agnostic: game specifics go in the test hook and per-game config.
- Determinism matters: any new randomness must come from the run seed; log seeds and settings in every result.
- One config source for shared settings (temperature, model, budgets). No hidden per-file overrides.
- Before a long run, say roughly how long it will take (use earlier logged timestamps).

## 11. How to talk to Mahd (owner)

- Direct, concise and in plain language. Avoid jargon, or explain it.
- Give **one step at a time** for implementation work and wait for him to finish it.
- Act as a partner: when he proposes something, give pros and cons and recommend the best option instead of just doing it. He's a beginner, so he wants honest critique.
- Flag anything that would weaken the evaluation in front of an FYP panel (unfair comparisons, duplicate runs, cherry-picking).
- **FYP and product (Mahd, 2026-11-23):** PlayForge is to be both an FYP and a practical product. Never stretch work or run long experiments to fill time: use the smallest run that gives the evidence; a long run only when it clearly and substantially improves the findings (say why before starting it). Finishing ahead of a deadline is welcome. If Mahd heads in a non-optimal direction, say so with reasons.
