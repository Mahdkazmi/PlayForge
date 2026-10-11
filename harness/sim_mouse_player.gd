extends SceneTree
# Plays level 1 like a human would, through Godot's real input pipeline:
# mouse motion/button events -> Ball._input -> begin_shot / finish_shot -> shoot().
# Runs in real time (not fixed-step), so frame timing varies like a real session.
# TestHook records the trace because of the --record argument.
#
#   godot --headless --path games/2DGolf --script harness/sim_mouse_player.gd \
#         -- --record=<absolute path to trace.json>

const LEVEL := "res://scenes/level_01.tscn"
const HOLE := Vector2(1520, 540)
const REST_TIMEOUT := 8.0 # seconds a player waits for the ball before shooting anyway
const DRAG_TIME := 0.25 # seconds the drag takes

# wait: "rest" (ball asleep or slow) or seconds since the previous shot.
# angle: degrees (0 = right, 90 = down) or "hole".
var plan: Array = [
	{"wait": "rest", "angle": -30.0, "power": 0.7},
	{"wait": 1.0, "angle": 90.0, "power": 0.4}, # fired while the ball is still rolling
	{"wait": "rest", "angle": "hole", "power": 0.55},
	{"wait": "rest", "angle": "hole", "power": 0.35},
]

var hook: Node
var ball: Node
var step: int = 0
var phase: String = "wait" # wait -> press -> drag -> hold -> release -> wait ... -> finish
var phase_start: float = 0.0
var last_shot_time: float = 0.0
var drag_from: Vector2
var drag_to: Vector2
var hold_frames: int = 0

func _initialize() -> void:
	Engine.max_fps = 144
	change_scene_to_file(LEVEL)

func now() -> float:
	return Time.get_ticks_msec() / 1000.0

func _process(_delta: float) -> bool:
	if hook == null: hook = root.get_node("TestHook")
	if ball == null:
		if current_scene && current_scene.scene_file_path == LEVEL && current_scene.has_node("Ball") && hook.tick > 30:
			ball = current_scene.get_node("Ball")
			last_shot_time = now()
		return false
	match phase:
		"wait":
			if step >= plan.size():
				phase = "finish"
				phase_start = now()
			elif _ready_for(plan[step]):
				_begin_drag(plan[step])
		"press":
			_send_button(drag_from, true)
			print("press at ", drag_from, " (game sees mouse at ", ball.get_global_mouse_position(), ")")
			phase = "drag"
			phase_start = now()
		"drag":
			var t: float = clampf((now() - phase_start) / DRAG_TIME, 0., 1.)
			_send_motion(drag_from.lerp(drag_to, t))
			if t >= 1.:
				phase = "hold"
				hold_frames = 3
		"hold": # let Ball._process pick up the final drag before releasing
			hold_frames -= 1
			if hold_frames <= 0: phase = "release"
		"release":
			var before: int = hook.get_snapshot().shot_count
			_send_button(drag_to, false)
			print("shot ", step + 1, " released at tick ", hook.tick, ", shot_count ", before, " -> ", hook.get_snapshot().shot_count)
			step += 1
			last_shot_time = now()
			phase = "wait"
		"finish":
			var snap: Dictionary = hook.get_snapshot()
			if snap.in_hole || snap.ball_sleeping || now() - phase_start > 40.:
				print("done at tick ", hook.tick, ": ", JSON.stringify(snap))
				print("trace: ", hook.record_path)
				quit()
	return false

func _ready_for(p: Dictionary) -> bool:
	var waited: float = now() - last_shot_time
	if p.wait is String:
		var snap: Dictionary = hook.get_snapshot()
		return snap.ball_sleeping || ball.linear_velocity.length() < 5. || waited > REST_TIMEOUT
	return waited >= p.wait

func _begin_drag(p: Dictionary) -> void:
	var angle: float = rad_to_deg((HOLE - ball.global_position).angle()) if p.angle is String else p.angle
	# reverse_mouse_draw is on by default: the ball travels in the drag direction.
	var game: Node = root.get_node("Game")
	var dir := Vector2.RIGHT.rotated(deg_to_rad(angle))
	if !game.reverse_mouse_draw: dir = -dir
	drag_from = ball.global_position
	drag_to = drag_from + dir * p.power * game.max_mouse_line_length
	_send_motion(drag_from)
	phase = "press"

func _screen(canvas_pos: Vector2) -> Vector2:
	return root.get_screen_transform() * canvas_pos

func _send_motion(canvas_pos: Vector2) -> void:
	var ev := InputEventMouseMotion.new()
	ev.position = _screen(canvas_pos)
	ev.global_position = ev.position
	ev.button_mask = MOUSE_BUTTON_MASK_LEFT if phase != "wait" else 0
	Input.parse_input_event(ev)

func _send_button(canvas_pos: Vector2, pressed: bool) -> void:
	var ev := InputEventMouseButton.new()
	ev.button_index = MOUSE_BUTTON_LEFT
	ev.pressed = pressed
	ev.position = _screen(canvas_pos)
	ev.global_position = ev.position
	Input.parse_input_event(ev)
