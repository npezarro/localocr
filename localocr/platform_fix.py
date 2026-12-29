"""Per-OS startup fixes and permissions."""
import logging
import sys

log = logging.getLogger(__name__)


def windows_dpi_aware():
    """Per-monitor: screen coordinates are then real pixels on every display, which the snip
    overlay needs when monitors have different scaling. Must run before any window exists."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        log.debug("dpi awareness", exc_info=True)


def windows_no_activate(hwnd):
    """Make a window click-through and never take focus (the status pill)."""
    if sys.platform != "win32":
        return
    import ctypes

    GWL_EXSTYLE = -20
    NOACTIVATE, TOOLWINDOW, TRANSPARENT, LAYERED, TOPMOST = 0x08000000, 0x80, 0x20, 0x80000, 0x8
    user32 = ctypes.windll.user32
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | NOACTIVATE | TOOLWINDOW | TRANSPARENT | LAYERED | TOPMOST)


def macos_screen_access(ask=True):
    """May we take pictures of other apps' windows? Without it macOS silently returns only the
    wallpaper. With ``ask`` macOS shows its own prompt the first time."""
    if sys.platform != "darwin":
        return True
    try:
        from Quartz import CGPreflightScreenCaptureAccess, CGRequestScreenCaptureAccess

        return bool(CGPreflightScreenCaptureAccess() or (ask and CGRequestScreenCaptureAccess()))
    except Exception:
        log.debug("screen access check unavailable", exc_info=True)
        return True
