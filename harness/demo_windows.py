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


def replay_showing() -> bool:
    """True while a bug-camera replay window is on the main screen: the only game window that is both on screen and
    always-on-top (demo_overlay.gd sets it). Agents' games are off-screen, and their splash is not always-on-top."""
    if os.name != "nt":
        return False
    import ctypes
    import ctypes.wintypes as wt
    user32 = ctypes.windll.user32
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)  # main screen size
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def enum(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value.startswith("Engine") and user32.GetWindowLongW(hwnd, -20) & 0x8:  # GWL_EXSTYLE, WS_EX_TOPMOST
                r = wt.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(r))
                if r.right > 0 and r.bottom > 0 and r.left < sw and r.top < sh:
                    found.append(hwnd)
        return True

    user32.EnumWindows(enum, 0)
    return bool(found)


@contextlib.contextmanager
def pinned_page(enabled: bool = True):
    """Keep the page on top for the run. Checked again every 0.1 s, not only once: a browser may take a while to
    show the page's title (seen 2026-12-02 with Opera: no page found at the start, so nothing was pinned), and the
    page may be opened or reloaded during the run. Not while a bug-camera replay is on screen: re-pinning would put
    the page back over the replay window (seen 2026-12-05 in Opera: the replay was above the page in 2 samples of 15 s),
    and no agent game runs during a replay."""
    if not enabled:
        yield 0
        return
    import threading
    stop = threading.Event()

    def keep():
        while not stop.is_set():
            if not replay_showing():
                pin_page(True)
            stop.wait(0.1)  # some browsers (Opera, 2026-12-02) drop always-on-top when another window opens

    t = threading.Thread(target=keep, name="pin_page", daemon=True)
    t.start()
    try:
        yield 1
    finally:
        stop.set()
        t.join(timeout=3)
        pin_page(False)
