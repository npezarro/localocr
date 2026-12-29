"""Settings tab: scrollable form, always-visible Save/Revert, unsaved-change tracking (the app
asks before you leave the tab or close the window)."""
import os
import subprocess
import sys
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from . import __version__, hotkeys, keystore, paths, ui
from .engines import api
from .ui import px

IS_MAC = sys.platform == "darwin"

FORMATS = [("text", "Plain text"), ("markdown", "Markdown (tables and headings; online engines only)")]
PDF_TEXT = [("auto", "Use the PDF's own text when it has some (exact and instant)"),
            ("ocr", "Always read the page as a picture")]
AUTO_SAVE = [("off", "Off"), ("beside", "Next to the original file"), ("folder", "In the folder below")]
CHOICES = {"format": FORMATS, "pdf_text": PDF_TEXT, "auto_save": AUTO_SAVE}
NUMBERS = {"confirm_pages": ("Ask before sending", 0, 10000), "online_timeout": ("Time limit", 10, 900),
           "pdf_dpi": ("PDF detail", 72, 600), "history_limit": ("Keep in History", 1, 20000)}


class SettingsPanel:
    def __init__(self, parent, app):
        self.app = app
        self.dirty = self._loading = False
        self.vars, self.key_vars = {}, {}

        footer = ttk.Frame(parent, padding=(0, px(8), 0, 0))
        footer.pack(fill="x", side="bottom")
        self.save_btn = ttk.Button(footer, text="Save", command=self.save)
        self.save_btn.pack(side="left")
        ttk.Button(footer, text="Revert", command=self.revert).pack(side="left", padx=px(6))
        self.dirty_var = tk.StringVar(value="All changes saved")
        self.dirty_label = ttk.Label(footer, textvariable=self.dirty_var, foreground=ui.MUTED)
        self.dirty_label.pack(side="left", padx=px(8))
        ttk.Button(footer, text="Quit LocalOCR", command=app.quit).pack(side="right")

        outer = ttk.Frame(parent)
        outer.pack(fill="both", expand=True)
        canvas = self.canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0,
                                         background=ttk.Style().lookup("TFrame", "background") or None)
        bar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        self.body = ttk.Frame(canvas, padding=(px(4), px(4), px(12), px(4)))
        self.body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        window = canvas.create_window((0, 0), window=self.body, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            canvas.bind_all(seq, self._wheel, add="+")
        self._build()
        self._guard_wheel(self.body)
        self.load(app.cfg)

    # ------------------------------------------------------------------ helpers
    def _wheel(self, event):
        widget = event.widget
        while widget is not None and widget is not self.canvas:
            widget = getattr(widget, "master", None)
        if widget is None:
            return
        step = -1 if (getattr(event, "num", 0) == 4 or event.delta > 0) else 1
        self.canvas.yview_scroll(-event.delta if IS_MAC and event.delta else step, "units")

    def _guard_wheel(self, widget):
        """Tk's dropdowns and number boxes change value on the mouse wheel, so scrolling past
        one would silently change a setting. Scroll the page instead."""
        for child in widget.winfo_children():
            if isinstance(child, (ttk.Combobox, ttk.Spinbox)):
                for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                    child.bind(seq, lambda e: (self._wheel(e), "break")[1])
            self._guard_wheel(child)

    def _section(self, title):
        frame = ttk.LabelFrame(self.body, text=title, padding=(px(10), px(6)))
        frame.pack(fill="x", pady=(0, px(10)))
        frame.columnconfigure(1, weight=1)
        frame.next_row = 0
        return frame

    def _row(self, frame, label, widget, note=None):
        ttk.Label(frame, text=label).grid(row=frame.next_row, column=0, sticky="nw", pady=3, padx=(0, px(10)))
        widget.grid(row=frame.next_row, column=1, sticky="ew", pady=3)
        frame.next_row += 1
        if note:
            self._note(frame, note)

    def _note(self, frame, text, colour=None):
        ttk.Label(frame, text=text, foreground=colour or ui.MUTED, wraplength=px(500),
                  justify="left").grid(row=frame.next_row, column=1, sticky="w")
        frame.next_row += 1

    def _var(self, key, kind=tk.StringVar):
        var = self.vars[key] = kind()
        var.trace_add("write", lambda *_: self._changed())
        return var

    def _entry(self, frame, key, **kw):
        return ttk.Entry(frame, textvariable=self._var(key), **kw)

    def _combo(self, frame, key, values=None, readonly=True, width=48):
        values = values if values is not None else [label for _k, label in CHOICES[key]]
        return ttk.Combobox(frame, textvariable=self._var(key), values=values, width=width,
                            state="readonly" if readonly else "normal")

    def _check(self, frame, key, text):
        ttk.Checkbutton(frame, text=text, variable=self._var(key, tk.BooleanVar)).grid(
            row=frame.next_row, column=1, sticky="w", pady=1)
        frame.next_row += 1

    def _number(self, frame, key, step=1):
        _label, low, high = NUMBERS[key]
        holder = ttk.Frame(frame)
        ttk.Spinbox(holder, from_=low, to=high, increment=step, width=8, textvariable=self._var(key)).pack(side="left")
        return holder

    def _folder(self, frame, key):
        holder = ttk.Frame(frame)
        self._entry(holder, key).pack(side="left", fill="x", expand=True)

        def pick():
            folder = filedialog.askdirectory(parent=self.app.root, mustexist=True)
            if folder:
                self.vars[key].set(os.path.normpath(folder))

        ttk.Button(holder, text="Choose\u2026", command=pick).pack(side="left", padx=(px(6), 0))
        return holder

    # ------------------------------------------------------------------ form
    def _build(self):
        s = self._section("Hotkeys")
        self._row(s, "Snip the screen", self._entry(s, "snip_hotkey"))
        self._row(s, "Read the clipboard", self._entry(s, "clip_hotkey"),
                  "Work in every app. For example alt+shift+s, ctrl+alt+r or f8. Blank turns one off.")
        self._note(s, "", ui.BAD)
        self.hotkey_note = s.winfo_children()[-1]
        self.hotkey_note.grid_remove()

        s = self._section("Reading on this computer")
        f = ttk.Frame(s)
        self.model_var = tk.StringVar()
        ttk.Label(f, textvariable=self.model_var).pack(side="left", padx=(0, px(10)))
        ttk.Button(f, text="Choose or download models\u2026", command=self.app.open_models).pack(side="left")
        self._row(s, "Model", f)

        s = self._section("Reading online (optional)")
        f = ttk.Frame(s)
        ttk.Button(f, text="Choose and check\u2026", command=self.app.open_setup).pack(side="left")
        self._row(s, "", f, "Pick a subscription, an API key or your own server. It reads a test picture before "
                            "it's switched on.")
        self._row(s, "Claude model", self._combo(s, "claude_model", ["sonnet", "opus", "haiku"], False),
                  "For the Claude subscription.")
        self._row(s, "Codex model", self._entry(s, "codex_model"), "Blank = your Codex default.")
        self._row(s, "API model", self._entry(s, "api_model"), "Blank = %s." % ", ".join(
            "%s: %s" % (name, p["model"]) for name, p in api.PROVIDERS.items()))
        self._row(s, "Custom server", self._entry(s, "custom_base_url"),
                  "Blank = Ollama on this computer (http://localhost:11434/v1).")
        self._row(s, "Claude command", self._entry(s, "claude_path"))
        self._row(s, "Codex command", self._entry(s, "codex_path"), "Blank = found automatically.")
        self._row(s, "Time limit", self._number(s, "online_timeout", 10), "Seconds per page.")
        self._row(s, "Ask before sending", self._number(s, "confirm_pages", 5),
                  "Ask first when more pages than this would go to an online engine (0 = never ask).")
        self._check(s, "fallback_local", "If the online engine fails, read the page on this computer")

        s = self._section("Result")
        self._row(s, "Format", self._combo(s, "format"))
        self._check(s, "join_lines", "Join wrapped lines into paragraphs")
        self._check(s, "auto_copy", "Copy the text as soon as it's read")
        self._check(s, "auto_paste", "After a hotkey snip, also paste it into the app I was in")
        self._row(s, "Save files as text", self._combo(s, "auto_save"),
                  "For opened or dropped files: scan.pdf is saved as scan.pdf.ocr.txt.")
        self._row(s, "Folder", self._folder(s, "save_folder"))

        s = self._section("PDFs")
        self._row(s, "Text in PDFs", self._combo(s, "pdf_text"),
                  "Scanned pages are always read as pictures.")
        self._row(s, "PDF detail", self._number(s, "pdf_dpi", 50),
                  "Dots per inch when a page is read as a picture. 300 helps with very small print.")

        s = self._section("Watched folder")
        self._check(s, "watch_enabled", "Read new images and PDFs that arrive in this folder")
        self._row(s, "Folder", self._folder(s, "watch_folder"),
                  "The text is saved next to each file (or in the folder chosen above). Files already there are "
                  "left alone. Uses the engine you've chosen, so with an online one every new file is sent to it.")

        s = self._section("API keys")
        for name, preset in api.PROVIDERS.items():
            f = ttk.Frame(s)
            var = self.key_vars[preset["key_name"]] = tk.StringVar()
            var.trace_add("write", lambda *_: self._changed())
            ttk.Entry(f, textvariable=var, show="\u2022").pack(side="left", fill="x", expand=True)
            if preset["key_url"]:
                ttk.Button(f, text="Get a key", command=lambda u=preset["key_url"]: webbrowser.open(u)).pack(
                    side="left", padx=(px(6), 0))
            self._row(s, preset["label"].split(" (")[0], f)
        self._note(s, "Kept in the system keychain." if keystore.backend_name() else
                   "No system keychain found: keys are kept unencrypted in secrets.json in the data folder.")

        s = self._section("Updates")
        f = ttk.Frame(s)
        ttk.Button(f, text="Check for updates", command=lambda: self.app.check_updates(True)).pack(side="left")
        self.update_var = tk.StringVar(value="You have LocalOCR %s." % __version__)
        ttk.Label(f, textvariable=self.update_var).pack(side="left", padx=px(10))
        self._row(s, "", f)
        self._check(s, "update_check", "Also check by itself, once a day")
        self._note(s, "Asks GitHub for the latest version number and sends nothing about you or your pages. "
                      "Nothing is downloaded until you say so.")

        s = self._section("Your data")
        self._row(s, "Keep in History", self._number(s, "history_limit", 100),
                  "Results. Only the text is kept, never the images.")
        f = ttk.Frame(s)
        ttk.Button(f, text="Open data folder", command=open_data_folder).pack(side="left")
        self._row(s, "", f, "LocalOCR %s. Settings, history and downloaded models are plain files in %s."
                  % (__version__, paths.data_dir()))

    def show_hotkey_problems(self, text):
        self.hotkey_note.configure(text=text)
        self.hotkey_note.grid() if text else self.hotkey_note.grid_remove()

    # ------------------------------------------------------------------ values
    def _changed(self):
        if not self._loading:
            self.dirty = True
            self.dirty_var.set("Unsaved changes")
            self.dirty_label.configure(foreground=ui.AMBER)

    def _clean(self, text="All changes saved"):
        self.dirty = False
        self.dirty_var.set(text)
        self.dirty_label.configure(foreground=ui.MUTED)

    def load(self, cfg):
        self._loading = True
        try:
            for key, var in self.vars.items():
                value = cfg[key]
                if key in CHOICES:
                    value = dict(CHOICES[key]).get(value, CHOICES[key][0][1])
                var.set(value)
            for name, var in self.key_vars.items():
                var.set(keystore.get(name))
        finally:
            self._loading = False
        self._clean()

    def collect(self):
        """Form -> new settings. Raises ValueError with a message for the user."""
        new = dict(self.app.cfg)
        for key, var in self.vars.items():
            if isinstance(var, tk.BooleanVar):
                new[key] = bool(var.get())
            elif key in CHOICES:
                new[key] = next(k for k, label in CHOICES[key] if label == var.get())
            elif key in NUMBERS:
                label, low, high = NUMBERS[key]
                try:
                    new[key] = min(high, max(low, int(float(var.get()))))
                except ValueError:
                    raise ValueError("%s must be a number." % label)
            else:
                new[key] = var.get().strip()
        for key, label in (("snip_hotkey", "Snip the screen"), ("clip_hotkey", "Read the clipboard")):
            if new[key]:
                try:
                    hotkeys.parse(new[key])
                except ValueError as exc:
                    raise ValueError("%s: %s." % (label, exc))
        if new["snip_hotkey"] and new["clip_hotkey"] and hotkeys.parse(new["snip_hotkey"]) == hotkeys.parse(
                new["clip_hotkey"]):
            raise ValueError("The two hotkeys must be different.")
        for on, key, label in ((new["watch_enabled"], "watch_folder", "the watched folder"),
                               (new["auto_save"] == "folder", "save_folder", "the folder to save text in")):
            if on and not os.path.isdir(new[key]):
                raise ValueError("Choose %s: %r isn't a folder." % (label, new[key]) if new[key]
                                 else "Choose %s." % label)
        return new

    def save(self):
        try:
            new = self.collect()
        except ValueError as exc:
            messagebox.showerror("LocalOCR", str(exc), parent=self.app.root)
            return False
        for name, var in self.key_vars.items():
            if var.get().strip() != keystore.get(name):
                keystore.set(name, var.get())
        self.app.apply_settings(new)
        self._clean("Saved")
        return True

    def revert(self):
        self.load(self.app.cfg)

    def confirm_leave(self):
        """True if it's fine to leave (saved, discarded, or nothing to do)."""
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel("LocalOCR", "Save your settings changes?", parent=self.app.root)
        if answer is None:
            return False
        if answer:
            return self.save()
        self.revert()
        return True


def open_data_folder():
    open_path(paths.data_dir())


def open_path(path):
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["open" if IS_MAC else "xdg-open", path])
