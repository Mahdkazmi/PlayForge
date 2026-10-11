extends Node2D

@export var par_value: int = 2

func _enter_tree() -> void:
	seed(Game.rng_seed)

func _ready() -> void:
	Game.shot_count = 0
	Game.current_par = par_value
