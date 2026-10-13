"""Crash-safe JSON saving for long-running evaluations.

    save_json(path, data)        # never leaves a half-written file behind
    data = load_json(path, [])   # falls back to path.bak if the main file is unreadable

save_json writes to <path>.tmp, forces it to disk (fsync), keeps the current file as
<path>.bak, then renames the .tmp over <path>. A rename replaces the file in one step,
so after a power cut <path> is always either the complete old version or the complete
new version; if a step before the rename was cut off, only the .tmp is damaged.
"""

import json
import os
from pathlib import Path


def save_json(path: str | os.PathLike, data) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    if path.exists():
        bak = path.with_name(path.name + ".bak")
        try:
            json.loads(path.read_text(encoding="utf-8"))  # only keep a backup that is itself readable
            os.replace(path, bak)
        except (ValueError, OSError):
            pass
    os.replace(tmp, path)


def load_json(path: str | os.PathLike, default=None):
    """Read path; if it is missing or unreadable, try path.bak; else return default."""
    path = Path(path)
    for candidate in (path, path.with_name(path.name + ".bak")):
        try:
            return json.loads(candidate.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (ValueError, OSError) as e:
            print(f"warning: could not read {candidate} ({e}); trying the backup")
    return default
