# Suspected visual bug: ball_drawn_off on level_02

**Status:** suspected by the vision model (the physics rules see nothing wrong). Check the picture.

**What the model reported:** ball seen at [1405.1, 462.7], 58 px from its physics position [1346.7, 465.5]

**Game:** seed 12346, build flags sprite_offset

## Steps to reproduce

1. Start the level, place the ball at (1346.7, 465.5) at rest (test hook command place), and look at it.

## How reliable

- On the replayed frame: a suspicion in 5/5 looks {'ball_drawn_off': 4, 'ball_not_visible': 1}
- With the ball placed at rest, no shots: 5/5 {'ball_drawn_off': 3, 'ball_not_visible': 2}
- Control, same setup without sprite_offset: 0/5 (the flagged code is the likely cause)

## Evidence

![frame](evidence.png)
