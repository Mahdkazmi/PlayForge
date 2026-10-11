extends Node2D

@export var par_value: int = 2

func _enter_tree() -> void:
	seed(Game.rng_seed)

func _ready() -> void:
	Game.shot_count = 0
	Game.current_par = par_value
	if "wall_gap" in Game.bugs && scene_file_path.ends_with("level_01.tscn"): _cut_wall_gap(1600., 1650.) # planted bug

# Planted bug: the bottom border wall of level 1 loses its collision between x0 and
# x1 (global), as if its collision shape had been split and a piece left out.
func _cut_wall_gap(x0: float, x1: float) -> void:
	var wall: CollisionShape2D = $LevelGeo/rectangle5
	var body: StaticBody2D = wall.get_parent()
	var r: Rect2 = wall.global_transform * (wall.shape as RectangleShape2D).get_rect()
	wall.disabled = true
	for span in [Vector2(r.position.x, x0), Vector2(x1, r.end.x)]:
		var rect := RectangleShape2D.new()
		rect.size = Vector2(span.y - span.x, r.size.y)
		var piece := CollisionShape2D.new()
		piece.shape = rect
		piece.position = body.to_local(Vector2((span.x + span.y) / 2., r.get_center().y))
		body.add_child(piece)
