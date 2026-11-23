# Suspected visual bug: ball_drawn_off on level_02

**Status:** suspected by the vision model (the physics rules see nothing wrong). Check the picture.

**What the model reported:** ball seen at [1519.3, 540.8], 188 px from its physics position [1346.7, 465.5]

**Game:** seed 12346, build flags ball_invisible

## Steps to reproduce

Play the 6 shots in minimal_trace.json and stop on tick 7576.

## How reliable

- On the replayed frame: the model raised ball_drawn_off in 1/5 looks
- With the ball placed at rest, no shots: 1/5
- Control, same setup without ball_invisible: 0/5 (the flagged code is the likely cause)

## Evidence

![frame](evidence.png)
