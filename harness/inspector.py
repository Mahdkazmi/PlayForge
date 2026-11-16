"""Vision inspector: the model looks at one screenshot of the ball at rest; the code decides.

    from inspector import Inspector
    insp = Inspector(seed=12346)            # needs Ollama and Pillow
    finding = insp.look(frame)              # frame: {"png", "ball", "level", "agent", "tick"}

The design that passed the feasibility check (harness/inspector_check.py --mode crop; CLAUDE.md
section 6d): a zoomed window of the screenshot around the place where the game says the ball is,
randomly shifted, is sent to the model with the question "is a golf ball visible, and where?".
The code compares the answer with the ball's real position. A finding is a SUSPICION, never a
confirmed bug: it goes in its own list, apart from the Invariant Monitor's violations.

Suspicion types: "ball_not_visible" (the model sees no ball) and "ball_drawn_off" (it sees the
ball more than OFF_PX from where the physics puts it). OFF_PX = 40 px, the middle of the
thresholds tested (30, 40 and 50 px gave the same result on 80 frames).
"""

import math
import time

from inspector_check import CROP_FRAME, PROMPT, SCHEMA, crop_around, parse
from llm import DEFAULT_LLM, ShotError, make_shooter

OFF_PX = 40.0


class Inspector:
    def __init__(self, seed: int, llm: str = DEFAULT_LLM, log=print):
        self.shooter = make_shooter(llm, timeout_s=90, log=log, seed_key=f"inspector/{seed}")  # temperature: configs/model.json
        if self.shooter.frame.name != "0-1000 image grid":
            raise ShotError("the inspector's zoomed view needs a model that answers on the 0-1000 grid (the local model)")
        self.prompt = PROMPT.format(frame=CROP_FRAME)
        self.looks: list[dict] = []        # every look, with or without a suspicion
        self.suspicions: list[dict] = []   # the looks that raised one

    def look(self, frame: dict) -> dict:
        """Inspect one frame; returns the look record (with "suspicion": None or a dict)."""
        t0 = time.perf_counter()
        n = len(self.looks)
        png, to_game = crop_around(frame["png"], frame["ball"], n)
        record = {"look": n, "agent": frame["agent"], "level": frame["level"], "tick": frame["tick"],
                  "ball": frame["ball"], "suspicion": None, "error": None}
        try:
            reply = self.shooter.ask(png, self.prompt, parse, SCHEMA)
            if not reply["ball_visible"]:
                record["seen"] = None
                record["suspicion"] = {"type": "ball_not_visible",
                                       "detail": f"no golf ball visible near {frame['ball']}"}
            else:
                seen = [round(v, 1) for v in to_game(*reply["ball_xy"])]
                off = math.dist(seen, frame["ball"])
                record.update(seen=seen, off_px=round(off, 1))
                if off > OFF_PX:
                    record["suspicion"] = {"type": "ball_drawn_off",
                                           "detail": f"ball seen at {seen}, {off:.0f} px from its physics position {frame['ball']}"}
        except ShotError as e:
            record["error"] = str(e)
        record["seconds"] = round(time.perf_counter() - t0, 2)
        self.looks.append(record)
        if record["suspicion"]:
            self.suspicions.append(record)
        return record
