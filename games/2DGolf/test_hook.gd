extends Node

# Read-only view of the game state for external test code. Changes no gameplay.

var tick: int = 0 # physics ticks since the current scene was loaded
var _scene_id: int = 0

func _physics_process(_delta: float) -> void:
	var scene := get_tree().current_scene
	var id: int = scene.get_instance_id() if scene else 0
	if id != _scene_id:
		_scene_id = id
		tick = 0
	tick += 1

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
