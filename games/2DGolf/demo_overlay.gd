extends CanvasLayer
# PLAY FORGE "bug camera": drawn over a replayed bug report so a panel can see the bug on a projector.
# Created only by the "overlay" command of test_hook.gd, which only harness/replay_window.py sends (never
# the agents: their screenshots go to the vision inspector and must stay the plain game). It draws and
# zooms only: no physics, no game node, no input. The footer says it is our overlay, not the game.
#
# Config (all optional; the latest overlay command replaces the keys it sends):
#   follow: true          ring at the ball's physics position, labelled ("ball_label")
#   trail: true           the ball's path since the overlay started
#   speed: true           the ball's speed next to it (px/s), large
#   marks: [{kind: "circle"|"rect", x, y, r | w, h, color, label}]   in level coordinates
#   zoom: 2.5             zoom on the ball (1 = whole level); eased over ~0.5 s of game frames
#   banner: {title, sub, color}  large text at the top
#   footer: "..."         small line at the bottom

var hook: Node
var cfg: Dictionary = {}
var _trail: PackedVector2Array = []
var _zoom: float = 1.0
var _peak: float = 0.0 # fastest speed since the overlay started ("speed")
var _world_layer: CanvasLayer
var _world: Node2D
var _banner: PanelContainer
var _title: Label
var _sub: Label
var _footer: Label

func _ready() -> void:
	layer = 101
	# The replay is the moment the panel sees the bug: keep this window above everything, including the dashboard
	# page, which a demo run keeps on top of the agents' games (harness/demo_windows.py).
	get_window().always_on_top = true
	_world_layer = CanvasLayer.new()
	_world_layer.layer = 100
	_world_layer.follow_viewport_enabled = true # level coordinates, follows the zoom
	add_child(_world_layer)
	_world = Node2D.new()
	_world.draw.connect(_draw_world)
	_world_layer.add_child(_world)

	_banner = PanelContainer.new()
	var box := StyleBoxFlat.new()
	box.bg_color = Color(0, 0, 0, 0.82)
	box.set_corner_radius_all(14)
	box.content_margin_left = 34; box.content_margin_right = 34
	box.content_margin_top = 18; box.content_margin_bottom = 20
	_banner.add_theme_stylebox_override("panel", box)
	_banner.position = Vector2(60, 40)
	_banner.custom_minimum_size = Vector2(1800, 0)
	var v := VBoxContainer.new()
	_title = Label.new(); _title.add_theme_font_size_override("font_size", 62)
	_sub = Label.new(); _sub.add_theme_font_size_override("font_size", 36)
	_sub.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_sub.custom_minimum_size = Vector2(1730, 0)
	v.add_child(_title); v.add_child(_sub)
	_banner.add_child(v)
	_banner.visible = false
	add_child(_banner)

	_footer = Label.new()
	_footer.add_theme_font_size_override("font_size", 26)
	_footer.add_theme_color_override("font_color", Color(1, 1, 1, 0.85))
	_footer.add_theme_color_override("font_outline_color", Color(0, 0, 0))
	_footer.add_theme_constant_override("outline_size", 8)
	_footer.position = Vector2(40, 1080 - 56)
	add_child(_footer)

func apply(c: Dictionary) -> void:
	if c.get("clear", false):
		cfg = {}
		_trail.clear()
		_peak = 0.0
	for k in c: cfg[k] = c[k]
	var b: Variant = cfg.get("banner")
	_banner.visible = b is Dictionary
	if b is Dictionary:
		_title.text = str(b.get("title", ""))
		_title.add_theme_color_override("font_color", Color(str(b.get("color", "#ff5a4f"))))
		_sub.text = str(b.get("sub", ""))
	_footer.text = str(cfg.get("footer", ""))

func _ball_pos() -> Variant:
	if hook == null || !is_instance_valid(hook._ball): return null
	return (hook._ball as Node2D).global_position # the physics body; a drawing bug moves only its sprite

func _process(delta: float) -> void:
	var p: Variant = _ball_pos()
	if p != null && cfg.get("trail", false):
		if _trail.is_empty() || _trail[_trail.size() - 1].distance_to(p) > 2.0: _trail.append(p)
		if _trail.size() > 4000: _trail = _trail.slice(_trail.size() - 4000)
	var want: float = float(cfg.get("zoom", 1.0))
	_zoom = lerpf(_zoom, want, clampf(delta * 6.0, 0.0, 1.0)) if absf(_zoom - want) > 0.01 else want
	var vp := get_viewport()
	var size: Vector2 = vp.get_visible_rect().size
	if _zoom > 1.001 && p != null:
		var origin: Vector2 = size / 2.0 - (p as Vector2) * _zoom
		# keep the level filling the window: no black beyond its 1920x1080 edges
		origin.x = clampf(origin.x, size.x - 1920.0 * _zoom, 0.0)
		origin.y = clampf(origin.y, size.y - 1080.0 * _zoom, 0.0)
		vp.canvas_transform = Transform2D(0.0, Vector2(_zoom, _zoom), 0.0, origin)
	else:
		vp.canvas_transform = Transform2D.IDENTITY
	_world.queue_redraw()

func _text(at: Vector2, s: String, color: Color, size: int) -> void:
	var f: Font = ThemeDB.fallback_font
	var k: float = 1.0 / maxf(_zoom, 1.0) # same size on screen whatever the zoom
	_world.draw_set_transform(at, 0.0, Vector2(k, k))
	_world.draw_string_outline(f, Vector2.ZERO, s, HORIZONTAL_ALIGNMENT_LEFT, -1, size, 10, Color(0, 0, 0))
	_world.draw_string(f, Vector2.ZERO, s, HORIZONTAL_ALIGNMENT_LEFT, -1, size, color)
	_world.draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)

func _draw_world() -> void:
	var k: float = 1.0 / maxf(_zoom, 1.0)
	if _trail.size() > 1: _world.draw_polyline(_trail, Color(0.37, 0.85, 0.95, 0.75), 4.0 * k, true)
	for m in cfg.get("marks", []):
		var col := Color(str(m.get("color", "#ffd84d")))
		var at := Vector2(float(m.get("x", 0)), float(m.get("y", 0)))
		if m.get("kind", "circle") == "rect":
			_world.draw_rect(Rect2(at, Vector2(float(m.get("w", 0)), float(m.get("h", 0)))), col, false, 6.0 * k)
			_text(at + Vector2(10, -14) * k, str(m.get("label", "")), col, 34)
		else:
			var r: float = float(m.get("r", 20))
			_world.draw_arc(at, r, 0.0, TAU, 64, col, 5.0 * k, true)
			_text(at + Vector2(r + 10 * k, -r), str(m.get("label", "")), col, 34)
	var p: Variant = _ball_pos()
	if p != null && cfg.get("follow", false):
		var r2: float = 30.0 * k + 12.0
		_world.draw_arc(p, r2, 0.0, TAU, 48, Color("#ff5a4f"), 5.0 * k, true)
		_text(p + Vector2(r2 + 8 * k, r2 + 30 * k), str(cfg.get("ball_label", "ball (physics position)")), Color("#ff8a80"), 32)
	if p != null && cfg.get("speed", false):
		var v: float = PhysicsServer2D.body_get_state(hook._ball.get_rid(), PhysicsServer2D.BODY_STATE_LINEAR_VELOCITY).length()
		_peak = maxf(_peak, v)
		_text(p + Vector2(40, -40) * k, "%d px/s" % int(round(v)), Color("#ffffff"), 46)
		_text(p + Vector2(40, -40) * k + Vector2(0, 46) * k, "peak %d px/s" % int(round(_peak)), Color("#ffd84d"), 36)
