"""Live demo only (Windows): keep the dashboard page in front of the agents' game windows during a demo run.

On a projector the agents' 1280x720 game windows would cover the page (and they play at ~16x speed, a blur),
so the dashboard runs them off-screen. But Godot cannot open a window off-screen: every new game shows its
splash at the top-left of the screen for about 0.5 s before it moves itself (measured 2026-12-01), and a game
starts at every level change. Moving it from outside does not help (Godot handles no window messages while it
loads; tried with a Windows event hook: still 0.5 s). So during the run the browser window showing the
dashboard is made "always on top": new game windows open behind it and are never seen. The bug camera's
replay window puts itself on top of everything (demo_overlay.gd), so the panel sees it. The page is released
when the run ends (also on Stop or a crash: `with pinned_page():`).

Window order only: nothing in the game or the harness changes.
"""

import contextlib
import os

PAGE_TITLE = "PLAY FORGE"  # dashboard/static/index.html <title>; the browser puts it in its window caption
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOMOVE_NOSIZE_NOACTIVATE = 0x0002 | 0x0001 | 0x0010


def _page_windows() -> list:
    if os.name != "nt":
        return []
    import ctypes
    import ctypes.wintypes as wt
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def enum(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if buf.value.startswith(PAGE_TITLE) and not cls.value.startswith("Engine"):
                found.append(hwnd)
        return True

    user32.EnumWindows(enum, 0)
    return found


def pin_page(on: bool) -> int:
    """Make the browser window(s) showing the dashboard always-on-top (on) or normal again; returns how many."""
    if os.name != "nt":
        return 0
    import ctypes
    import ctypes.wintypes as wt
    swp = ctypes.windll.user32.SetWindowPos
    swp.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    swp.restype = wt.BOOL
    wins = _page_windows()
    for hwnd in wins:  # the special "insert after" handles are -1 / -2 as a full-width HWND (not a 32-bit int)
        swp(hwnd, wt.HWND(HWND_TOPMOST if on else HWND_NOTOPMOST), 0, 0, 0, 0, SWP_NOMOVE_NOSIZE_NOACTIVATE)
    return len(wins)


@contextlib.contextmanager
def pinned_page(enabled: bool = True):
    n = pin_page(True) if enabled else 0
    try:
        yield n
    finally:
        if n:
            pin_page(False)
