"""Screen scaling and colours.

Windows builds declare themselves DPI-aware (crisp text), so Tk scales fonts but every
size given in pixels (window size, wrap widths, column widths, the status pill)
must be scaled by hand, or a 150-300 % display gets huge text in a tiny window.
macOS scales Tk apps itself, so the factor there is 1.

Colours are read as ``ui.MUTED`` when a widget is built: a Mac in dark mode gets lighter ones."""
import sys

SCALE = 1.0
MUTED, GREEN, AMBER, BAD = "#6b6f78", "#2e8b57", "#b26a00", "#c0392b"
DROP, DROP_OVER, MARK = "#f4f5fb", "#dfe4ff", "#ffe58a"  # drop area, files held over it, differing words


def init(root):
    global SCALE
    if sys.platform == "darwin":
        SCALE = 1.0
        _dark(root)
        return SCALE
    try:
        SCALE = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
    except Exception:
        SCALE = 1.0
    return SCALE


def _dark(root):
    global MUTED, GREEN, AMBER, BAD, DROP, DROP_OVER, MARK
    try:
        if not int(root.tk.call("tk::unsupported::MacWindowStyle", "isdark", root)):
            return
    except Exception:
        return
    MUTED, GREEN, AMBER, BAD = "#a3a7b0", "#5fcf93", "#e9a63c", "#ff8078"
    DROP, DROP_OVER, MARK = "#2a2c34", "#3b4266", "#6b5a14"


def px(n):
    return int(round(n * SCALE))
