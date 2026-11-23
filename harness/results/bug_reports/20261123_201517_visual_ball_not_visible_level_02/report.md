# Suspected visual bug: ball_not_visible on level_02

**Status:** suspected by the vision model (the physics rules see nothing wrong). Check the picture.

**What the model reported:** ball seen at [1519.3, 540.8], 188 px from its physics position [1346.7, 465.5]

**Game:** seed 12346, build flags ball_invisible

## Steps to reproduce

1. Start the level, place the ball at (1346.7, 465.5) at rest (test hook command place), and look at it.

## How reliable

- On the replayed frame: a suspicion in 5/5 looks {'ball_drawn_off': 1, 'ball_not_visible': 4}
- With the ball placed at rest, no shots: 5/5 {'ball_drawn_off': 1, 'ball_not_visible': 4}
- Control, same setup without ball_invisible: 0/5 (the flagged code is the likely cause)

## Evidence

![frame](evidence.png)
