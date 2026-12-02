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
#
# Live control: run with  --fixed-fps 120 ... -- --control-port=<port>  and connect
# over TCP (see harness/golf_env.py). Messages are one JSON object per line. The game
# only advances while a command needs ticks; otherwise it waits in _process, between
# physics frames, which is where shots fire (the "idle" phase).

const CHECKPOINT_EVERY: int = 60

var tick: int = 0 # physics ticks since the current scene was loaded
var _scene_id: int = 0
var _ball: Node = null
var _shots_fired: int = 0
var _level_shots: int = 0 # shot_fired signals since the level loaded
var _shot_power_since_sample: float = 0.0
var _shot_impulse_since_sample: Vector2 = Vector2.ZERO # nominal shot vectors since the last row
var _shot_v0: Variant = null # ball velocity at the moment of a controller shot (from the physics server)

var recording: bool = false
var record_path: String = ""
var trace: Dictionary = {}

var replaying: bool = false
var replay_queue: Array = [] # shots not yet fired, sorted by tick
var replay_log: Array = [] # one entry per fired-or-refused replay shot

var checkpoints: Dictionary = {} # tick -> state hash, while recording or replaying

var _peer: StreamPeerTCP = null # live control connection
var _inbox: PackedByteArray = []
var _pending: Dictionary = {} # command waiting for ticks to pass
var _closing: bool = false # "close" received: stop reading the socket so the game can quit at once
var _wait_start_tick: int = 0
var _last_shot_tick: int = -100 # tick on which the last controller shot was fired
var _shot_meta: Dictionary = {} # extra fields from the controller to store with the next recorded shot
var _hit_speed: float = 0.0 # fastest wall/obstacle contact since the last row (0 = none)
var _hit_pos: Vector2 = Vector2.ZERO # ball centre at that contact
# Per-tick rows for the controller (one per physics tick, sent with each reply).
const SAMPLE_COLUMNS: Array = ["tick", "x", "y", "vx", "vy", "sleeping", "in_hole", "shot_count", "shots_fired",
	"shot_power", "shot_ix", "shot_iy", "shot_v0x", "shot_v0y", "hit_speed", "hit_x", "hit_y"]
var _samples: Array = []
var _overlay: Node = null # bug camera (demo_overlay.gd), created by the "overlay" command
var _raise_on_shot: bool = false # --demo-window=x,y (live demo only): bring this window to the front when it shoots

func _ready() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--record="): start_recording(arg.trim_prefix("--record="))
		elif arg.begins_with("--demo-window="): _place_demo_window(arg.trim_prefix("--demo-window="))
		elif arg.begins_with("--control-port="): _start_control(int(arg.trim_prefix("--control-port=")))

func _physics_process(_delta: float) -> void:
	var scene := get_tree().current_scene
	var id: int = scene.get_instance_id() if scene else 0
	if id != _scene_id:
		_scene_id = id
		tick = 0
		_on_scene_loaded(scene)
	tick += 1
	_fire_due_shots("physics", tick)
	if _peer != null && is_instance_valid(_ball): _samples.append(_sample())
	if (recording || replaying) && tick % CHECKPOINT_EVERY == 0:
		checkpoints[tick] = get_state_hash()
		if recording && !trace.is_empty(): _save_trace()

func _process(_delta: float) -> void:
	var scene := get_tree().current_scene
	if scene && scene.get_instance_id() == _scene_id: _fire_due_shots("idle", tick + 1)
	if _peer != null: _control()

func _exit_tree() -> void:
	if recording && !trace.is_empty(): _save_trace()

# --- Recording ---

func start_recording(path: String) -> void:
	recording = true
	record_path = path

func _on_scene_loaded(scene: Node) -> void:
	checkpoints = {}
	_level_shots = 0
	_shot_power_since_sample = 0.0
	_shot_impulse_since_sample = Vector2.ZERO
	_shot_v0 = null
	_samples = []
	_last_shot_tick = -100
	_hit_speed = 0.0
	_ball = scene.get_node_or_null("Ball") if scene else null
	if !(_ball is Ball):
		_ball = null
		trace = {}
		return
	_ball.shot_fired.connect(_on_shot_fired)
	_ball.body_entered.connect(_on_ball_contact)
	if recording:
		trace = {"seed": Game.rng_seed, "level": scene.scene_file_path, "shots": []}
		if !Game.bugs.is_empty(): trace["bugs"] = Array(Game.bugs) # replay must run with the same bugs
		_save_trace()

# The ball touched a wall or obstacle (a new contact). Kept for the next per-tick row.
func _on_ball_contact(_body: Node) -> void:
	var speed: float = _ball.linear_velocity.length()
	if speed >= _hit_speed:
		_hit_speed = speed
		_hit_pos = _ball.global_position

func _on_shot_fired(angle_degrees: float, power: float) -> void:
	_shots_fired += 1
	_level_shots += 1
	_shot_power_since_sample += power
	# The impulse the shot is supposed to apply, from its requested angle and power.
	_shot_impulse_since_sample += Vector2.RIGHT.rotated(deg_to_rad(angle_degrees)) * Game.shot_power * power
	if !recording || trace.is_empty(): return
	# A shot fired outside a physics frame (mouse input) takes effect on the next tick.
	var in_physics: bool = Engine.is_in_physics_frame()
	var shot: Dictionary = {"tick": tick if in_physics else tick + 1, "angle_degrees": angle_degrees,
		"power": power, "phase": "physics" if in_physics else "idle"}
	shot.merge(_shot_meta) # e.g. which agent backend/model chose it; replay ignores extra fields
	_shot_meta = {}
	trace.shots.append(shot)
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

# --- Live control ---

# Live demo only (--demo-window=x,y): every game window opens with its game area's top-left corner at (x, y)
# on the main screen, and the one that shoots comes to the front (several agents' games share the spot).
# Always-on-top on and off raises the window without taking keyboard focus. Placement and order only:
# the size, the game, its physics and its screenshots are unchanged. (Godot's own --position cannot be
# used: it keeps the window at the top of the screen, sized by the project's 1620 px default height.)
func _place_demo_window(xy: String) -> void:
	var p := xy.split(",")
	if p.size() != 2: return
	# (x, y) counts from the main screen's top-left; Godot counts from the top-left of all screens together
	get_window().position = DisplayServer.screen_get_position(DisplayServer.get_primary_screen()) + Vector2i(int(p[0]), int(p[1]))
	_raise_on_shot = true

func _raise_window() -> void:
	var w := get_window()
	if w.always_on_top: return
	w.always_on_top = true
	w.always_on_top = false

func _start_control(port: int) -> void:
	# The harness owns the game: ignore mouse and keyboard on the window, so a stray click cannot
	# fire an extra shot (seen in a live demo run, 2026-11-28: stroke_mismatch) and Escape cannot
	# quit the game. Only under --control-port; normal play and --record keep their input.
	get_tree().root.gui_disable_input = true
	var server := TCPServer.new()
	if server.listen(port, "127.0.0.1") != OK:
		push_error("TestHook: cannot listen on port %d" % port)
		get_tree().quit(1)
		return
	var deadline: int = Time.get_ticks_msec() + 30000
	while !server.is_connection_available():
		if Time.get_ticks_msec() > deadline:
			push_error("TestHook: no controller connected on port %d" % port)
			get_tree().quit(1)
			return
		OS.delay_msec(10)
	_peer = server.take_connection()
	server.stop()

# Called every idle frame in control mode. Finishes the pending command once its
# ticks have passed, then blocks on the socket until a command needs ticks again.
func _control() -> void:
	if !_pending.is_empty():
		if !_pending_done(): return
		var cmd: Dictionary = _pending
		_pending = {}
		var reply: Dictionary = {"ok": true}
		if cmd.cmd == "wait_until_rest": reply["ticks"] = tick - _wait_start_tick
		if cmd.cmd == "reset": reply["level_info"] = _level_info(int(cmd.get("coverage_cell", 40)))
		if cmd.has("fired"): reply["fired"] = cmd.fired
		_reply_state(reply)
	while _pending.is_empty() && !_closing:
		var line: String = _read_line()
		if line == "":
			get_tree().quit()
			return
		var cmd: Variant = JSON.parse_string(line)
		if cmd is Dictionary: _handle(cmd)
		else: _send({"ok": false, "error": "invalid JSON"})

func _handle(cmd: Dictionary) -> void:
	match cmd.get("cmd", ""):
		"reset":
			Game.rng_seed = int(cmd.get("seed", Game.rng_seed))
			replaying = false
			recording = false
			if cmd.get("record", "") != "": start_recording(cmd.record)
			var level: String = cmd.get("level", "res://scenes/level_01.tscn")
			if !ResourceLoader.exists(level):
				_send({"ok": false, "error": "no such level: " + level})
				return
			var scene := get_tree().current_scene
			cmd["old_scene"] = scene.get_instance_id() if scene else 0
			get_tree().change_scene_to_file(level)
			_pending = cmd
		"shoot":
			if !is_instance_valid(_ball):
				_send({"ok": false, "error": "no ball: call reset first"})
				return
			var before: int = _shots_fired
			_shot_meta = cmd.get("meta", {}) if cmd.get("meta") is Dictionary else {}
			var was_sleeping: bool = _ball.sleeping
			var v0: Vector2 = PhysicsServer2D.body_get_state(_ball.get_rid(), PhysicsServer2D.BODY_STATE_LINEAR_VELOCITY)
			_ball.shoot(float(cmd.angle), float(cmd.power))
			if _shots_fired > before: _shot_v0 = v0
			cmd["fired"] = _shots_fired > before
			_shot_meta = {}
			if cmd.fired: _last_shot_tick = tick
			if cmd.fired && _raise_on_shot: _raise_window()
			# Advance until the shot shows in the ball's state: one tick, or two if the
			# ball was asleep (a sleeping body only reports its new velocity a tick later).
			cmd["until"] = tick + (2 if was_sleeping && cmd.fired else 1)
			_pending = cmd
		"wait":
			cmd["until"] = tick + maxi(1, int(cmd.get("ticks", 1)))
			_pending = cmd
		"wait_until_rest":
			_wait_start_tick = tick
			cmd["until"] = tick + int(cmd.get("max_ticks", 36000))
			if _at_rest(): _reply_state({"ok": true, "ticks": 0})
			else: _pending = cmd
		"place":
			# Test only (like setting a variable in a debugger): put the ball at a position with a velocity,
			# so a bug report can start from the state just before the shots that trigger the bug. Recorded
			# in the trace as "start", so a replay starts from the same state.
			if !is_instance_valid(_ball):
				_send({"ok": false, "error": "no ball: call reset first"})
				return
			var rid: RID = _ball.get_rid()
			var p := Vector2(float(cmd.x), float(cmd.y))
			var v := Vector2(float(cmd.get("vx", 0.0)), float(cmd.get("vy", 0.0)))
			PhysicsServer2D.body_set_state(rid, PhysicsServer2D.BODY_STATE_TRANSFORM, Transform2D(0.0, p))
			PhysicsServer2D.body_set_state(rid, PhysicsServer2D.BODY_STATE_LINEAR_VELOCITY, v)
			PhysicsServer2D.body_set_state(rid, PhysicsServer2D.BODY_STATE_ANGULAR_VELOCITY, 0.0)
			PhysicsServer2D.body_set_state(rid, PhysicsServer2D.BODY_STATE_SLEEPING, false)
			if recording && !trace.is_empty():
				trace["start"] = {"tick": tick, "x": p.x, "y": p.y, "vx": v.x, "vy": v.y}
				_save_trace()
			cmd["until"] = tick + 1
			_pending = cmd
		"state":
			_reply_state({"ok": true})
		"overlay":
			# Bug camera for replays of bug reports (demo_overlay.gd); draws and zooms only, sent only by
			# harness/replay_window.py. Needs a window.
			if DisplayServer.get_name() == "headless":
				_send({"ok": false, "error": "the overlay needs rendering"})
				return
			if _overlay == null:
				_overlay = load("res://demo_overlay.gd").new() # loaded only when asked for
				_overlay.hook = self
				add_child(_overlay)
			_overlay.apply(cmd.get("config", {}))
			_send({"ok": true})
		"clear_paths":
			# For each point: how far (0..1) the ball can travel in a straight line toward it
			# before touching a wall, an obstacle or (unless "zones": false) a push zone
			# (1.0 = clear). Read-only.
			if !is_instance_valid(_ball):
				_send({"ok": false, "error": "no ball: call reset first"})
				return
			_send({"ok": true, "fractions": _clear_paths(cmd.get("points", []), bool(cmd.get("zones", true)))})
		"screenshot":
			if DisplayServer.get_name() == "headless":
				_send({"ok": false, "error": "screenshots need rendering: start the env with render=True"})
				return
			RenderingServer.force_draw(true, 0.0)
			var png: PackedByteArray = get_viewport().get_texture().get_image().save_png_to_buffer()
			_send({"ok": true, "png_base64": Marshalls.raw_to_base64(png)})
		"close":
			_send({"ok": true})
			_closing = true
			get_tree().quit()
		var other:
			_send({"ok": false, "error": "unknown command: " + str(other)})

# Push zones (gravity areas other than the hole) count as blocked: a straight roll through
# one does not end where planned. If the ball is already inside a zone they are ignored,
# or every direction would be blocked.
func _clear_paths(points: Array, zones: bool = true) -> Array:
	var shape := CircleShape2D.new()
	shape.radius = (_ball.get_node("CollisionShape2D").shape as CircleShape2D).radius
	var query := PhysicsShapeQueryParameters2D.new()
	query.shape = shape
	query.transform = Transform2D(0.0, _ball.global_position)
	query.collide_with_bodies = true
	var exclude: Array[RID] = [_ball.get_rid()]
	var in_zone := false
	var has_zone := false
	for node in get_tree().current_scene.find_children("*", "Area2D", true, false):
		var area := node as Area2D
		if area.gravity_space_override == Area2D.SPACE_OVERRIDE_DISABLED || area.name == "Goal":
			exclude.append(area.get_rid())  # the hole's pull and plain areas do not block
		else:
			has_zone = true
			if area.overlaps_body(_ball): in_zone = true
	query.collide_with_areas = zones && has_zone && !in_zone
	query.exclude = exclude
	var space: PhysicsDirectSpaceState2D = _ball.get_world_2d().direct_space_state
	var out: Array = []
	for pt in points:
		query.motion = Vector2(float(pt[0]), float(pt[1])) - _ball.global_position
		var r: PackedFloat32Array = space.cast_motion(query)
		out.append(r[0] if r.size() > 0 else 1.0)
	return out

func _pending_done() -> bool:
	if _pending.cmd == "reset":
		var scene := get_tree().current_scene
		return scene != null && scene.get_instance_id() != _pending.old_scene 			&& scene.get_instance_id() == _scene_id && tick >= 1
	if _pending.cmd == "wait_until_rest" && _at_rest(): return true
	return tick >= _pending.until

# Right after a shot on a sleeping ball, `sleeping` is still true for a tick, so it
# only counts as rest two ticks after the last shot.
func _at_rest() -> bool:
	return is_instance_valid(_ball) && (_ball.freeze || (_ball.sleeping && tick - _last_shot_tick >= 2))

func _reply_state(reply: Dictionary) -> void:
	reply["snapshot"] = _json_safe(get_snapshot())
	reply["sample_columns"] = SAMPLE_COLUMNS
	reply["samples"] = _samples
	_samples = []
	reply["hash"] = get_state_hash()
	_send(reply)

# State at the start of this physics frame (after the previous step), like the hash.
# shot_power / shot_ix, shot_iy: total power and nominal impulse vector (what the
# requested angle and power should apply) of shots fired since the previous row.
# For shots fired between frames (env, mouse, replay "idle"), the impulse is already
# in this row's velocity (a row later if the ball was asleep).
# shot_v0x, shot_v0y: for a controller shot, the ball's real velocity at the moment it
# was fired. A physics step runs between the previous row and the shot, so this can
# differ from the previous row (e.g. after a bounce). null if not known.
# hit_speed, hit_x, hit_y: the fastest new wall/obstacle contact since the previous row
# (ball speed and centre at that moment); hit_speed 0 if there was none.
func _sample() -> Array:
	var v0: Variant = _shot_v0
	var row: Array = [tick, _num(_ball.global_position.x), _num(_ball.global_position.y),
		_num(_ball.linear_velocity.x), _num(_ball.linear_velocity.y), int(_ball.sleeping), int(_ball.freeze),
		Game.shot_count, _level_shots, _shot_power_since_sample,
		_shot_impulse_since_sample.x, _shot_impulse_since_sample.y,
		_num(v0.x) if v0 != null else null, _num(v0.y) if v0 != null else null,
		_hit_speed, _hit_pos.x, _hit_pos.y]
	_hit_speed = 0.0
	_shot_power_since_sample = 0.0
	_shot_impulse_since_sample = Vector2.ZERO
	_shot_v0 = null
	return row

# Facts about the loaded level that invariant checks need, read from the game itself.
func _level_info(cell: int = 40) -> Dictionary:
	var scene := get_tree().current_scene
	var goal: Node2D = scene.get_node_or_null("Goal")
	var radius: float = (_ball.get_node("CollisionShape2D").shape as CircleShape2D).radius
	# Course = inside of the four long border walls (static rectangles >= 1000 px long).
	var centre := Vector2(960, 540)
	var bounds := {"left": -INF, "right": INF, "top": -INF, "bottom": INF}
	var max_gravity: float = 0.0
	for node in scene.find_children("*", "", true, false):
		if node is CollisionShape2D && node.get_parent() is StaticBody2D && node.shape is RectangleShape2D:
			var r: Rect2 = node.global_transform * (node.shape as RectangleShape2D).get_rect()
			if r.size.y >= 1000: # vertical wall
				if r.get_center().x < centre.x: bounds.left = maxf(bounds.left, r.end.x)
				else: bounds.right = minf(bounds.right, r.position.x)
			elif r.size.x >= 1000: # horizontal wall
				if r.get_center().y < centre.y: bounds.top = maxf(bounds.top, r.end.y)
				else: bounds.bottom = minf(bounds.bottom, r.position.y)
		if node is Area2D && node.gravity_space_override != Area2D.SPACE_OVERRIDE_DISABLED:
			max_gravity += node.gravity
	return {
		"level": scene.scene_file_path.get_file(),
		"par": Game.current_par,
		"hole": [goal.global_position.x, goal.global_position.y] if goal else null,
		"course": bounds,
		"ball_radius": radius,
		"shot_power": Game.shot_power,
		"linear_damp": _ball.linear_damp,
		"max_area_gravity": max_gravity,
		"physics_ticks_per_second": Engine.physics_ticks_per_second,
		"sleep_threshold_linear": ProjectSettings.get_setting("physics/2d/sleep_threshold_linear"),
		"time_before_sleep": ProjectSettings.get_setting("physics/2d/time_before_sleep"),
		"max_distance_to_score": Game.max_distance_to_score,
		"reset_velocity_on_shot": Game.reset_velocity_on_shot,
		# The ball's damping mode is COMBINE at runtime, so the project default adds to it.
		"linear_damp_mode": "combine" if _ball.linear_damp_mode == RigidBody2D.DAMP_MODE_COMBINE else "replace",
		"default_linear_damp": ProjectSettings.get_setting("physics/2d/default_linear_damp"),
		"effective_linear_damp": _ball.linear_damp + (ProjectSettings.get_setting("physics/2d/default_linear_damp")
			if _ball.linear_damp_mode == RigidBody2D.DAMP_MODE_COMBINE else 0.0),
		"bugs": Array(Game.bugs),
		"coverage_grid": _coverage_grid(bounds, cell),
		"walls": _wall_geometry(bounds, radius),
	}

# Wall geometry for agents that aim at walls: every static collision shape's edges, split
# into pieces of about piece_len px, keeping only faces the ball can touch (points 1.5 px
# and one ball radius off the face are inside the course and not inside any shape), each
# with the normal pointing to the open side; plus reachable corners (shape vertices and
# the course's four inner corners). A segment's "kind" is "border" if it lies on the course
# boundary (within 1.5 px of the course bounds) facing into the course, else "obstacle";
# this goes by position, not by the size of the shape.
func _wall_geometry(bounds: Dictionary, radius: float, piece_len: float = 100.0) -> Dictionary:
	var scene := get_tree().current_scene
	var space: PhysicsDirectSpaceState2D = _ball.get_world_2d().direct_space_state
	var pq := PhysicsPointQueryParameters2D.new()
	pq.collide_with_areas = false
	pq.collide_with_bodies = true
	pq.exclude = [_ball.get_rid()]
	var is_open := func(pt: Vector2) -> bool:
		if pt.x <= bounds.left || pt.x >= bounds.right || pt.y <= bounds.top || pt.y >= bounds.bottom:
			return false
		pq.position = pt
		return space.intersect_point(pq, 1).is_empty()
	var segments: Array = []
	var corners: Array = []
	var shape_id := 0
	for node in scene.find_children("*", "CollisionShape2D", true, false):
		var cs := node as CollisionShape2D
		if !(cs.get_parent() is StaticBody2D) || cs.disabled || cs.shape == null:
			continue
		var local: PackedVector2Array = []
		var closed := true
		if cs.shape is RectangleShape2D:
			var r: Rect2 = (cs.shape as RectangleShape2D).get_rect()
			local = [r.position, Vector2(r.end.x, r.position.y), r.end, Vector2(r.position.x, r.end.y)]
		elif cs.shape is ConvexPolygonShape2D:
			local = (cs.shape as ConvexPolygonShape2D).points
		elif cs.shape is SegmentShape2D:
			local = [(cs.shape as SegmentShape2D).a, (cs.shape as SegmentShape2D).b]
			closed = false
		else:
			continue
		var pts: PackedVector2Array = []
		for v in local: pts.append(cs.global_transform * v)
		var centroid := Vector2.ZERO
		for v in pts: centroid += v / pts.size()
		var n := pts.size()
		for e in (n if closed else 1):
			var a: Vector2 = pts[e]
			var b: Vector2 = pts[(e + 1) % n]
			var length := a.distance_to(b)
			if length < 1.0: continue
			var dir := (b - a) / length
			var pieces := maxi(1, roundi(length / piece_len))
			for k in pieces:
				var pa := a.lerp(b, float(k) / pieces)
				var pb := a.lerp(b, float(k + 1) / pieces)
				var mid := (pa + pb) / 2.0
				for side in [1.0, -1.0]:
					var normal: Vector2 = Vector2(-dir.y, dir.x) * side
					if is_open.call(mid + normal * 1.5) && is_open.call(mid + normal * (radius + 2.0)):
						var on_bounds: bool = (absf(mid.x - bounds.left) <= 1.5 && normal.x > 0.5) 							|| (absf(mid.x - bounds.right) <= 1.5 && normal.x < -0.5) 							|| (absf(mid.y - bounds.top) <= 1.5 && normal.y > 0.5) 							|| (absf(mid.y - bounds.bottom) <= 1.5 && normal.y < -0.5)
						segments.append({"id": segments.size(), "shape": shape_id, "kind": "border" if on_bounds else "obstacle",
							"a": [pa.x, pa.y], "b": [pb.x, pb.y], "mid": [mid.x, mid.y], "normal": [normal.x, normal.y]})
		for v in pts:
			var out := (v - centroid).normalized() if closed else Vector2.ZERO
			if closed && is_open.call(v + out * 1.5) && is_open.call(v + out * (radius + 2.0)):
				corners.append({"id": corners.size(), "shape": shape_id, "kind": "obstacle", "point": [v.x, v.y],
					"normal": [out.x, out.y]})
		shape_id += 1
	for c in [Vector2(bounds.left, bounds.top), Vector2(bounds.right, bounds.top),
			Vector2(bounds.right, bounds.bottom), Vector2(bounds.left, bounds.bottom)]:
		var inward: Vector2 = (Vector2(960, 540) - c).normalized()
		if is_open.call(c + inward * (radius + 2.0) * 1.5):
			corners.append({"id": corners.size(), "shape": -1, "kind": "course corner", "point": [c.x, c.y],
				"normal": [inward.x, inward.y]})
	return {"piece_length": piece_len, "segments": segments, "corners": corners}

# A grid of cell x cell squares over the course, for coverage tracking. A cell is
# blocked if its centre is inside a static obstacle (the ball can never be there).
func _coverage_grid(bounds: Dictionary, cell: int) -> Dictionary:
	var cols: int = ceili((bounds.right - bounds.left) / cell)
	var rows: int = ceili((bounds.bottom - bounds.top) / cell)
	var query := PhysicsPointQueryParameters2D.new()
	query.collide_with_areas = false
	query.collide_with_bodies = true
	query.exclude = [_ball.get_rid()]
	var space: PhysicsDirectSpaceState2D = _ball.get_world_2d().direct_space_state
	var blocked: Array = []
	for j in rows:
		for i in cols:
			query.position = Vector2(bounds.left + (i + .5) * cell, bounds.top + (j + .5) * cell)
			if !space.intersect_point(query, 1).is_empty(): blocked.append([i, j])
	return {"cell": cell, "origin": [bounds.left, bounds.top], "cols": cols, "rows": rows, "blocked": blocked}

# JSON has no NaN or infinity: send them as strings.
func _num(v: float) -> Variant:
	if is_nan(v): return "nan"
	if is_inf(v): return "inf" if v > 0 else "-inf"
	return v

func _json_safe(v: Variant) -> Variant:
	match typeof(v):
		TYPE_FLOAT: return _num(v)
		TYPE_ARRAY: return v.map(_json_safe)
		TYPE_DICTIONARY:
			var out: Dictionary = {}
			for k in v: out[k] = _json_safe(v[k])
			return out
	return v

func _send(msg: Dictionary) -> void:
	_peer.put_data((JSON.stringify(msg, "", false, true) + "
").to_utf8_buffer())

func _read_line() -> String:
	while true:
		var i: int = _inbox.find(10)
		if i >= 0:
			var line: String = _inbox.slice(0, i).get_string_from_utf8()
			_inbox = _inbox.slice(i + 1)
			return line
		_peer.poll()
		if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED: return ""
		var n: int = _peer.get_available_bytes()
		if n > 0: _inbox.append_array(_peer.get_data(n)[1])
		else: OS.delay_usec(200)
	return ""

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
