extends Node

# Read-only view of the game state for external test code, plus shot recording
# and replay. Changes no gameplay.
#
# Recording: run the game with  -- --record=<path.json>  (or call start_recording).
# Every shot (mouse or scripted) is logged with the physics tick it takes effect on
# and its phase, plus a state hash every CHECKPOINT_EVERY ticks. Each level load starts a new
# trace, overwriting the file, so record one level per run.
#
# Replay: call start_replay(trace) and then load trace.level. Shots fire on their
# exact tick and phase:
#   "idle"    (default) between physics frames, like mouse input: from _process just
#             before the tick, so Ball._integrate_forces sees the new velocity.
#   "physics" inside the tick's physics frame (a shot fired from _physics_process),
#             after _integrate_forces has already run for that frame.

const CHECKPOINT_EVERY: int = 60

var tick: int = 0 # physics ticks since the current scene was loaded
var _scene_id: int = 0
var _ball: Node = null
var _shots_fired: int = 0

var recording: bool = false
var record_path: String = ""
var trace: Dictionary = {}

var replaying: bool = false
var replay_queue: Array = [] # shots not yet fired, sorted by tick
var replay_log: Array = [] # one entry per fired-or-refused replay shot

var checkpoints: Dictionary = {} # tick -> state hash, while recording or replaying

func _ready() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--record="): start_recording(arg.trim_prefix("--record="))

func _physics_process(_delta: float) -> void:
	var scene := get_tree().current_scene
	var id: int = scene.get_instance_id() if scene else 0
	if id != _scene_id:
		_scene_id = id
		tick = 0
		_on_scene_loaded(scene)
	tick += 1
	_fire_due_shots("physics", tick)
	if (recording || replaying) && tick % CHECKPOINT_EVERY == 0:
		checkpoints[tick] = get_state_hash()
		if recording && !trace.is_empty(): _save_trace()

func _process(_delta: float) -> void:
	var scene := get_tree().current_scene
	if scene && scene.get_instance_id() == _scene_id: _fire_due_shots("idle", tick + 1)

func _exit_tree() -> void:
	if recording && !trace.is_empty(): _save_trace()

# --- Recording ---

func start_recording(path: String) -> void:
	recording = true
	record_path = path

func _on_scene_loaded(scene: Node) -> void:
	checkpoints = {}
	_ball = scene.get_node_or_null("Ball") if scene else null
	if !(_ball is Ball):
		_ball = null
		trace = {}
		return
	_ball.shot_fired.connect(_on_shot_fired)
	if recording:
		trace = {"seed": Game.rng_seed, "level": scene.scene_file_path, "shots": []}
		_save_trace()

func _on_shot_fired(angle_degrees: float, power: float) -> void:
	_shots_fired += 1
	if !recording || trace.is_empty(): return
	# A shot fired outside a physics frame (mouse input) takes effect on the next tick.
	var in_physics: bool = Engine.is_in_physics_frame()
	trace.shots.append({"tick": tick if in_physics else tick + 1, "angle_degrees": angle_degrees,
		"power": power, "phase": "physics" if in_physics else "idle"})
	_save_trace()

func _save_trace() -> void:
	var out: Dictionary = trace.duplicate()
	out["checkpoints"] = checkpoints_as_json()
	var f := FileAccess.open(record_path, FileAccess.WRITE)
	if f == null:
		push_error("TestHook: cannot write trace to " + record_path)
		return
	f.store_string(JSON.stringify(out, "  ", false, true))

func checkpoints_as_json() -> Dictionary:
	var out: Dictionary = {}
	for t in checkpoints: out[str(t)] = checkpoints[t]
	return out

# --- Replay ---

func start_replay(t: Dictionary) -> void:
	Game.rng_seed = int(t.seed)
	replay_queue = []
	for s in t.shots:
		replay_queue.append({"tick": int(s.tick), "angle_degrees": float(s.angle_degrees),
			"power": float(s.power), "phase": s.get("phase", "idle")})
	# On the same tick, "idle" shots come before "physics" ones.
	replay_queue.sort_custom(func(a, b): return a.tick < b.tick || (a.tick == b.tick && a.phase == "idle" && b.phase != "idle"))
	replay_log = []
	replaying = true

# Fires queued shots of this phase that are due by the_tick. A shot fires late
# (fired_on > tick) only if its moment was skipped, e.g. without --fixed-fps.
func _fire_due_shots(phase: String, the_tick: int) -> void:
	if !replaying || !is_instance_valid(_ball): return
	while !replay_queue.is_empty() && replay_queue[0].phase == phase && replay_queue[0].tick <= the_tick:
		var s: Dictionary = replay_queue.pop_front()
		var speed: float = _ball.linear_velocity.length()
		var before: int = _shots_fired
		_ball.shoot(s.angle_degrees, s.power)
		replay_log.append({"tick": s.tick, "phase": phase, "fired_on": the_tick, "fired": _shots_fired > before, "speed_before": speed})

# --- State ---

func get_snapshot() -> Dictionary:
	var scene := get_tree().current_scene
	var ball: Node = scene.get_node_or_null("Ball") if scene else null
	var snap: Dictionary = {
		"tick": tick,
		"level": scene.scene_file_path.get_file() if scene else "",
		"ball_position": null,
		"ball_velocity": null,
		"ball_sleeping": null,
		"can_shoot": null,
		"in_hole": null,
		"shot_count": Game.shot_count,
		"par": Game.current_par,
	}
	if ball is Ball:
		snap.ball_position = [ball.global_position.x, ball.global_position.y]
		snap.ball_velocity = [ball.linear_velocity.x, ball.linear_velocity.y]
		snap.ball_sleeping = ball.sleeping
		snap.can_shoot = ball.can_shoot
		snap.in_hole = ball.freeze
	return snap

func get_state_hash() -> String:
	return _canonical(get_snapshot()).sha256_text()

# Stable text form: sorted keys, floats rounded to 4 decimals, no "-0.0000".
func _canonical(v: Variant) -> String:
	match typeof(v):
		TYPE_DICTIONARY:
			var keys: Array = v.keys()
			keys.sort()
			var parts: PackedStringArray = []
			for k in keys: parts.append(str(k) + ":" + _canonical(v[k]))
			return "{" + ",".join(parts) + "}"
		TYPE_ARRAY:
			var parts: PackedStringArray = []
			for e in v: parts.append(_canonical(e))
			return "[" + ",".join(parts) + "]"
		TYPE_FLOAT:
			var s: String = "%.4f" % v
			return "0.0000" if s == "-0.0000" else s
		TYPE_NIL:
			return "null"
		_:
			return str(v)
