"""Small Windows-only helpers (no-ops elsewhere)."""
import sys


def minimize_windows(*title_parts: str) -> int:
    """Minimise every window whose title contains all of `title_parts` (e.g. the Firefox
    window showing the MC Helper tab). Returns how many were minimised."""
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if all(p in buf.value for p in title_parts):
                found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    for hwnd in found:
        user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
    return len(found)
