"""Taking a picture of the screen: whole, or the box the user drags.

macOS: the system's own `screencapture -i` (crosshair, every display, Retina). Elsewhere: a
frozen screenshot is shown full screen on every monitor and the user drags a box on it."""
import logging
import os
import subprocess
import sys
import tempfile
import tkinter as tk

log = logging.getLogger(__name__)
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
MIN_SIDE = 6  # smaller drags are slips of the mouse


def _mss():
    import mss

    try:
        return mss.MSS()
    except mss.ScreenShotError:
        if not sys.platform.startswith("linux"):
            raise
        return mss.MSS(backend="xlib")  # some X servers (VNC) only work with the older backend


def _to_image(shot):
    from PIL import Image

    return Image.frombytes("RGB", shot.size, shot.rgb)


def grab_all():
    """Every monitor in one picture."""
    if IS_MAC:
        image = _mac_capture([])
        if image is None:
            raise RuntimeError("macOS didn't allow the screenshot (System Settings > Privacy & Security > "
                               "Screen & System Audio Recording)")
        return image
    with _mss() as sct:
        return _to_image(sct.grab(sct.monitors[0]))


def _mac_command(options):
    fd, path = tempfile.mkstemp(suffix=".png", prefix="localocr-")
    os.close(fd)
    os.remove(path)  # screencapture creates it; still missing afterwards = cancelled
    return ["/usr/sbin/screencapture", "-x"] + options + [path], path


def _mac_result(path):
    from PIL import Image

    try:
        if not os.path.exists(path) or not os.path.getsize(path):
            return None
        with Image.open(path) as image:
            return image.convert("RGB")
    finally:
        if os.path.exists(path):
            os.remove(path)


def _mac_capture(options):
    command, path = _mac_command(options)
    subprocess.run(command, check=False, timeout=60)
    return _mac_result(path)


def snip(root, on_done):
    """Let the user pick a box; ``on_done(image or None)`` is called on the Tk thread."""
    if not IS_MAC:
        return SnipOverlay(root, on_done)
    command, path = _mac_command(["-i"])
    proc = subprocess.Popen(command)

    def wait():
        if proc.poll() is None:
            root.after(80, wait)
            return
        try:
            image = _mac_result(path)
        except Exception:
            log.exception("screencapture")
            image = None
        on_done(image)

    root.after(80, wait)
    return proc


class SnipOverlay:
    """A dimmed, frozen copy of each monitor; the dragged box shows at full brightness."""

    def __init__(self, root, on_done):
        from PIL import ImageEnhance, ImageTk

        self.on_done = on_done
        self.windows = []
        self.start = None
        self._photos = []
        with _mss() as sct:
            shots = [(m, _to_image(sct.grab(m))) for m in (sct.monitors[1:] or sct.monitors[:1])]
        for monitor, image in shots:
            win = tk.Toplevel(root)
            win.withdraw()
            win.overrideredirect(True)
            win.configure(cursor="crosshair", background="black")
            win.geometry("%dx%d+%d+%d" % (monitor["width"], monitor["height"], monitor["left"], monitor["top"]))
            canvas = tk.Canvas(win, highlightthickness=0, borderwidth=0, background="black")
            canvas.pack(fill="both", expand=True)
            # Tk may lay the window out at another size than the picture's (display scaling).
            view = {"win": win, "canvas": canvas, "image": image, "w": monitor["width"], "h": monitor["height"],
                    "bright": image.resize((monitor["width"], monitor["height"]))
                    if image.size != (monitor["width"], monitor["height"]) else image}
            dim = ImageTk.PhotoImage(ImageEnhance.Brightness(view["bright"]).enhance(0.55), master=win)
            self._photos.append(dim)
            canvas.create_image(0, 0, image=dim, anchor="nw")
            canvas.create_text(monitor["width"] // 2, 28, fill="white", font=("TkDefaultFont", 13),
                               text="Drag a box around the text. Esc cancels.", tags="help")
            canvas.bind("<ButtonPress-1>", lambda e, v=view: self._press(v, e))
            canvas.bind("<B1-Motion>", lambda e, v=view: self._drag(v, e))
            canvas.bind("<ButtonRelease-1>", lambda e, v=view: self._release(v, e))
            for seq in ("<ButtonPress-3>", "<ButtonPress-2>"):
                canvas.bind(seq, lambda _e: self.finish(None))
            win.bind("<Escape>", lambda _e: self.finish(None))
            self.windows.append(view)
        for view in self.windows:
            view["win"].deiconify()
            view["win"].lift()
            view["win"].attributes("-topmost", True)
        first = self.windows[0]["win"]
        first.update_idletasks()
        first.focus_force()
        try:
            first.grab_set_global() if sys.platform.startswith("linux") else first.grab_release()
        except tk.TclError:
            pass

    def _press(self, view, event):
        self.start = (event.x, event.y)
        view["canvas"].delete("help")

    def _box(self, view, event):
        x0, x1 = sorted((min(max(self.start[0], 0), view["w"]), min(max(event.x, 0), view["w"])))
        y0, y1 = sorted((min(max(self.start[1], 0), view["h"]), min(max(event.y, 0), view["h"])))
        return x0, y0, x1, y1

    def _drag(self, view, event):
        if not self.start:
            return
        from PIL import ImageTk

        x0, y0, x1, y1 = self._box(view, event)
        canvas = view["canvas"]
        canvas.delete("sel")
        if x1 > x0 and y1 > y0:
            view["photo"] = ImageTk.PhotoImage(view["bright"].crop((x0, y0, x1, y1)), master=view["win"])
            canvas.create_image(x0, y0, image=view["photo"], anchor="nw", tags="sel")
        canvas.create_rectangle(x0, y0, x1, y1, outline="#7c8cff", width=2, tags="sel")

    def _release(self, view, event):
        if not self.start:
            return
        x0, y0, x1, y1 = self._box(view, event)
        self.start = None
        if x1 - x0 < MIN_SIDE or y1 - y0 < MIN_SIDE:
            view["canvas"].delete("sel")
            return
        image = view["image"]
        sx, sy = image.width / view["w"], image.height / view["h"]
        self.finish(image.crop((round(x0 * sx), round(y0 * sy), round(x1 * sx), round(y1 * sy))))

    def finish(self, image):
        if not self.windows:
            return
        for view in self.windows:
            view["win"].destroy()
        self.windows, self._photos = [], []
        self.on_done(image)
