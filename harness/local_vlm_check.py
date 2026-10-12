"""Check a local Ollama vision model on a 2DGolf screenshot (no harness changes).

    python harness/local_vlm_check.py [--model qwen3-vl:4b] [--url http://localhost:11434]

Starts GolfEnv(render=True), resets level 1 (seed 12345), takes a screenshot and the
snapshot (true ball and hole positions), then asks the model where the ball and hole
are and what obstacles lie between them, once with the full-size screenshot and once
shrunk to 960x540. For each it reports the call time, the position errors in game
pixels, whether the diamond obstacle was mentioned, and `ollama ps` (GPU/CPU split).

Two things found while writing it:
- With format="json" and think=False, Ollama 0.32 returns the answer in
  message.thinking and leaves message.content empty; the reply is read from
  whichever has it. (think=False alone is not honoured: the model still thinks
  for ~1,500 tokens.)
- Qwen-VL models answer coordinates on a 0-1000 grid whatever the image size,
  even when asked for pixels, so errors are reported both ways.
"""

import argparse
import base64
import io
import json
import math
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

from PIL import Image

from golf_env import GolfEnv

QUESTION = ("Where is the ball, where is the hole, and what obstacles are between them? "
            "Reply in JSON: {ball_xy, hole_xy, obstacles}.")
COORDS = ("This image is {w}x{h} pixels; give ball_xy and hole_xy as [x, y] pixel coordinates in this "
          "image, with (0, 0) at the top-left.")
DIAMOND = re.compile(r"diamond|rhomb|rotated square|square|kite", re.I)


def ollama_chat(url: str, model: str, png: bytes, prompt: str) -> dict:
    body = {"model": model, "stream": False, "format": "json", "think": False,
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(png).decode()]}]}
    req = urllib.request.Request(f"{url}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read())


def ollama_ps() -> str:
    try:
        return subprocess.run(["ollama", "ps"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"(ollama ps failed: {e})"


def as_xy(v) -> tuple[float, float] | None:
    """Accept [x, y], {"x":..,"y":..} or "x, y"."""
    try:
        if isinstance(v, dict):
            return float(v.get("x")), float(v.get("y"))
        if isinstance(v, (list, tuple)) and len(v) >= 2:
            return float(v[0]), float(v[1])
        if isinstance(v, str):
            nums = re.findall(r"-?\d+(?:\.\d+)?", v)
            return float(nums[0]), float(nums[1])
    except (TypeError, ValueError, IndexError):
        pass
    return None


def resize_png(png: bytes, size: tuple[int, int]) -> bytes:
    img = Image.open(io.BytesIO(png)).convert("RGB").resize(size, Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="qwen3-vl:4b")
    ap.add_argument("--url", default="http://localhost:11434")
    ap.add_argument("--godot", default=None)
    args = ap.parse_args()

    with GolfEnv(godot=args.godot, render=True) as env:
        obs = env.reset(seed=12345, level="level_01")
        png_full = env.screenshot()
        true_ball = tuple(obs["ball_position"])
        true_hole = tuple(env.level_info["hole"])
    full_size = Image.open(io.BytesIO(png_full)).size
    print(f"model {args.model}; screenshot {full_size[0]}x{full_size[1]}; game is 1920x1080")
    print(f"true ball ({true_ball[0]:.1f}, {true_ball[1]:.1f}), true hole ({true_hole[0]:.1f}, {true_hole[1]:.1f}); "
          f"diamond obstacle centred at (960, 540)\n")

    for label, png in (("full size", png_full), ("960x540", resize_png(png_full, (960, 540)))):
        w, h = Image.open(io.BytesIO(png)).size
        scale = 1920 / w  # image px -> game px
        prompt = QUESTION + " " + COORDS.format(w=w, h=h)
        t0 = time.perf_counter()
        try:
            resp = ollama_chat(args.url, args.model, png, prompt)
        except urllib.error.URLError as e:
            sys.exit(f"Ollama request failed: {e}")
        took = time.perf_counter() - t0
        ps = ollama_ps()  # right after the call; the model stays loaded for a few minutes
        msg = resp.get("message", {})
        text = msg.get("content") or msg.get("thinking") or ""
        where = "content" if msg.get("content") else "thinking field" if msg.get("thinking") else "nowhere"
        print(f"===== {label} ({w}x{h})")
        print(f"call time: {took:.1f} s (Ollama: load {resp.get('load_duration', 0) / 1e9:.1f} s, "
              f"prompt {resp.get('prompt_eval_duration', 0) / 1e9:.1f} s, "
              f"generate {resp.get('eval_duration', 0) / 1e9:.1f} s for {resp.get('eval_count', '?')} tokens)")
        print(f"raw reply (from {where}): {' '.join(text.split())[:600]}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            print("reply is not valid JSON\n")
            print(ps + "\n")
            continue
        for name, key, truth in (("ball", "ball_xy", true_ball), ("hole", "hole_xy", true_hole)):
            xy = as_xy(data.get(key))
            if xy is None:
                print(f"{name}: no usable {key} ({data.get(key)!r})")
                continue
            as_px = (xy[0] * scale, xy[1] * scale)
            as_grid = (xy[0] / 1000 * 1920, xy[1] / 1000 * 1080)
            print(f"{name}: model says ({xy[0]:.0f}, {xy[1]:.0f}); true ({truth[0]:.0f}, {truth[1]:.0f}) game px")
            print(f"    read as image pixels  -> ({as_px[0]:.0f}, {as_px[1]:.0f}), error {math.dist(as_px, truth):.0f} game px")
            print(f"    read as 0-1000 grid   -> ({as_grid[0]:.0f}, {as_grid[1]:.0f}), error {math.dist(as_grid, truth):.0f} game px")
        obstacles = json.dumps(data.get("obstacles"))
        print(f"obstacles: {obstacles[:400]}")
        print(f"mentions the diamond: {'yes' if DIAMOND.search(obstacles) else 'no'}")
        print(f"ollama ps:\n{ps}\n")


if __name__ == "__main__":
    main()
