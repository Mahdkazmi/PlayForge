extends SceneTree
# Replays a trace headlessly and reports the final state.
#
#   godot --headless --fixed-fps 120 --path games/2DGolf --script harness/replay.gd \
#         -- <trace.json> [--out=<result.json>] [--max-ticks=36000]
#
# Use absolute paths: Godot resolves relative ones from the game folder.
#
# Loads the trace's level with its seed, fires each shot via Ball.shoot() on its
# exact tick (done by TestHook), and stops once all shots are fired and the ball is
# asleep, or the ball is in the hole. TestHook records a state hash every 60 ticks.
# If the trace has checkpoints from its recording, they are compared too.

var trace_path: String = ""
var out_path: String = ""
var max_ticks: int = 36000

var hook: Node
var trace: Dictionary
var ball: Node
var collisions: Array = [] # tick of each ball collision

func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--out="): out_path = arg.trim_prefix("--out=")
		elif arg.begins_with("--max-ticks="): max_ticks = int(arg.trim_prefix("--max-ticks="))
		elif !arg.begins_with("--"): trace_path = arg
	if !FileAccess.file_exists(trace_path):
		printerr("replay: trace not found: '", trace_path, "' (use an absolute path; relative paths resolve from the game folder)")
		quit(2)
		return
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(trace_path))
	if !(parsed is Dictionary):
		printerr("replay: cannot read trace '", trace_path, "'")
		quit(2)
		return
	trace = parsed
	hook = root.get_node("TestHook")
	hook.start_replay(trace)
	change_scene_to_file(trace.level)

# Runs at the start of each physics frame, before TestHook and the game nodes.
func _physics_process(_delta: float) -> bool:
	if hook == null: return false
	if ball == null:
		var scene := current_scene
		if scene && scene.scene_file_path == trace.level && scene.has_node("Ball"):
			ball = scene.get_node("Ball")
			ball.body_entered.connect(func(_b): collisions.append(hook.tick))
		return false
	var snap: Dictionary = hook.get_snapshot()
	var last_fired: int = hook.replay_log[-1].fired_on if !hook.replay_log.is_empty() else 0
	if snap.in_hole:
		_finish("in_hole", snap)
	elif hook.replay_queue.is_empty() && hook.tick - last_fired >= 2 && snap.ball_sleeping:
		_finish("asleep", snap)
	elif hook.tick >= max_ticks:
		_finish("timeout", snap)
	return false

func _finish(reason: String, snap: Dictionary) -> void:
	var cps: Dictionary = hook.checkpoints_as_json()
	var result: Dictionary = {
		"trace": trace_path,
		"reason": reason,
		"end_tick": hook.tick,
		"final_snapshot": snap,
		"final_hash": hook.get_state_hash(),
		"checkpoints": cps,
		"shots": hook.replay_log,
		"unfired_shots": hook.replay_queue.size(),
		"collisions": collisions,
	}
	if trace.has("checkpoints"):
		result["vs_recording"] = _compare(trace.checkpoints, cps)

	print("reason:      ", reason, " at tick ", hook.tick)
	for s in hook.replay_log:
		print("shot @", s.tick, " (", s.phase, "): ", "fired" if s.fired else "REFUSED", ", ball speed before ", snappedf(s.speed_before, 0.01), " px/s")
	if hook.replay_queue.size() > 0: print("unfired shots: ", hook.replay_queue.size())
	print("collisions:  ", collisions.size(), " at ticks ", collisions)
	print("snapshot:    ", JSON.stringify(snap))
	print("final hash:  ", result.final_hash)
	print("checkpoints: ", cps.size())
	if result.has("vs_recording"): print("vs recording: ", JSON.stringify(result.vs_recording))
	if out_path != "":
		var f := FileAccess.open(out_path, FileAccess.WRITE)
		f.store_string(JSON.stringify(result, "  ", false, true))
	quit()

# Compares recorded checkpoints with this replay's, on the ticks both have.
static func _compare(recorded: Dictionary, replayed: Dictionary) -> Dictionary:
	var ticks: Array = []
	for k in recorded:
		if replayed.has(k): ticks.append(int(k))
	ticks.sort()
	var first_mismatch: Variant = null
	var mismatches: int = 0
	for t in ticks:
		if recorded[str(t)] != replayed[str(t)]:
			mismatches += 1
			if first_mismatch == null: first_mismatch = t
	return {"compared": ticks.size(), "mismatches": mismatches, "first_mismatch_tick": first_mismatch}
