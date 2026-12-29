"""The small floating pill at the bottom of the screen that says what is happening after a
hotkey: a travelling wave while reading, then "Copied 42 words". Never takes focus and
ignores the mouse, so it can't get between you and the app you're in."""
import math
import sys
import time
import tkinter as tk
from tkinter import font as tkfont

from . import monitors, platform_fix
from .ui import px

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
KEY = "#010203"  # colour made transparent around the pill (Windows)
PILL, EDGE, WAVE, TEXT, BAD = "#111216", "#34363f", "#8fa2ff", "#e9e9ee", "#ff8a8f"
BARS = 13


class Pill:
    def __init__(self, root):
        self.root = root
        self.mode = None  # None | "busy" | "message"
        self.text, self.bad = "", False
        self._hide_at = 0.0
        self.height, self.margin, self.width = px(36), px(18), px(132)
        self.font = tkfont.Font(root=root, family=tkfont.nametofont("TkDefaultFont").actual("family"), size=10)
        win = self.win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        background = KEY
        if IS_MAC:
            background = "systemTransparent"
            win.attributes("-transparent", True)
        elif IS_WIN:
            win.attributes("-transparentcolor", KEY)
        win.configure(bg=background)
        self.canvas = tk.Canvas(win, height=self.height, bg=background, highlightthickness=0, borderwidth=0)
        self.canvas.pack(fill="both", expand=True)
        win.update_idletasks()
        if IS_WIN:
            platform_fix.windows_no_activate(int(win.wm_frame(), 16))
        self._tick()

    def busy(self):
        self._show("busy", "", False)

    def message(self, text, bad=False, seconds=3.0):
        text = " ".join(text.split())
        text = text if len(text) <= 90 else text[:89].rstrip() + "\u2026"
        self._hide_at = time.monotonic() + (max(seconds, 5.0) if bad else seconds)
        self._show("message", text, bad)

    def hide(self):
        self.mode = None
        self.win.withdraw()

    def _show(self, mode, text, bad):
        self.mode, self.text, self.bad = mode, text, bad
        self.width = px(132) if mode == "busy" else self.font.measure(text) + px(40)
        x, y, w, h = monitors.active_work_area(self.root)
        self.win.geometry("%dx%d+%d+%d" % (self.width, self.height, x + (w - self.width) // 2,
                                           y + h - self.height - self.margin))
        self._draw()
        self.win.deiconify()
        self.win.lift()

    def _tick(self):
        if self.mode == "message" and time.monotonic() > self._hide_at:
            self.hide()
        elif self.mode == "busy":
            self._draw()
        self.win.after(40 if self.mode == "busy" else 150, self._tick)

    def _shape(self, inset, colour):
        c, h, w = self.canvas, self.height, self.width
        c.create_oval(inset, inset, h - 1 - inset, h - 1 - inset, fill=colour, outline="")
        c.create_oval(w - h + inset, inset, w - 1 - inset, h - 1 - inset, fill=colour, outline="")
        c.create_rectangle(h // 2, inset, w - h // 2, h - 1 - inset, fill=colour, outline="")

    def _draw(self):
        c = self.canvas
        c.delete("all")
        self._shape(0, EDGE)
        self._shape(1, PILL)
        middle = self.height / 2
        if self.mode == "message":
            c.create_text(self.width / 2, middle, text=self.text, fill=BAD if self.bad else TEXT, font=self.font)
            return
        step, now = (self.width - px(40)) / BARS, time.monotonic()
        for i in range(BARS):
            tall = 1 - abs(i - (BARS - 1) / 2) / (BARS / 2)
            size = px(3) + px(9) * (0.5 + 0.5 * math.sin(now * 7 - i * 0.6)) * (0.5 + 0.5 * tall)
            x = px(20) + (i + 0.5) * step
            c.create_line(x, middle - size / 2, x, middle + size / 2, fill=WAVE, width=px(3), capstyle="round")
