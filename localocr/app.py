"""The app window. Tk is only touched on the main thread; the reader thread, hotkeys, tray and
watched folder talk to it through ``ui_q``."""
import json
import logging
import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import (__version__, config, hotkeys, inputs, models, monitors, output, paths, pipeline, platform_fix, screen,
               ui, update, watch)
from .engines import api, local
from .history import History
from .models_ui import ModelsWindow
from .paralegal_ui import ParalegalTab
from .pill import Pill
from .result import join_pages
from .settings_ui import SettingsPanel
from .setup_ui import SetupDialog, choice_id
from .ui import px

log = logging.getLogger(__name__)
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
PORT = 47223  # loopback only: a second launch hands its files to the running copy
MAX_JOBS = 200
MORE_MODELS = "More models\u2026"

ENGINE_NAMES = [("local", "This computer"), ("claude", "Claude subscription"), ("codex", "ChatGPT subscription")] + [
    (name, p["label"].split(" (")[0]) for name, p in api.PROVIDERS.items()]
SENT_TO = {"claude": "Anthropic", "codex": "OpenAI", "anthropic": "Anthropic", "openai": "OpenAI",
           "gemini": "Google", "mistral": "Mistral"}


class Job:
    count = 0

    def __init__(self, source, cfg, origin, window=None, copy=True):
        Job.count += 1
        self.id = "job%d" % Job.count
        self.source, self.cfg, self.origin, self.window, self.copy = source, cfg, origin, window, copy
        self.status = "waiting"  # waiting | reading | done | failed | cancelled
        self.pages, self.total, self.error, self.saved = [], 0, "", ""
        self.text = ""
        self.cancel = threading.Event()

    @property
    def finished(self):
        return self.status in ("done", "failed", "cancelled")


def words(text):
    n = len(text.split())
    return "%d word%s" % (n, "s" * (n != 1))


class App:
    def __init__(self, files=()):
        self.cfg = config.load()
        self.history = History(self.cfg["history_limit"])
        self.ui_q, self.work_q = queue.Queue(), queue.Queue()
        self.jobs = {}
        self.shown = None  # id of the job in the text box
        self.snipping = False
        self.setup_dialog = self.models_window = self.tray = None

        platform_fix.windows_dpi_aware()
        self.root, self.can_drop = _make_root()
        self.root.title("LocalOCR")
        ui.init(self.root)
        left, top, width, height = self.work_area()
        w, h = min(px(900), width - 20), min(px(660), height - px(50))  # room for the title bar
        self.root.geometry("%dx%d+%d+%d" % (w, h, left + (width - w) // 2, top + max(0, (height - h - px(40)) // 2)))
        self.root.minsize(min(w, px(640)), min(h, px(460)))
        icon = os.path.join(paths.bundle_dir(), "assets", "icon.png")
        if os.path.exists(icon) and not IS_MAC:
            self._icon = tk.PhotoImage(file=icon).subsample(16)
            self.root.iconphoto(True, self._icon)
        self.pill = Pill(self.root)
        self._build()
        self._close_behaviour()

        self.hotkeys = hotkeys.Hotkeys()
        self._register_hotkeys()
        self.watcher = watch.Watcher(lambda path: self.ui_q.put(("watched", path)))
        self._start_watch()
        threading.Thread(target=self._work, daemon=True, name="reader").start()
        threading.Thread(target=self._warm_up, daemon=True, name="warm-up").start()
        self._poll()
        if files:
            self.add(files)
        elif not self.cfg["setup_seen"]:
            self.root.after(900, self.open_setup)
        self._after_update()
        self.root.after(5000, self._daily_update_check)

    # ------------------------------------------------------------------ window
    def _build(self):
        root, style = self.root, ttk.Style(self.root)
        if "clam" in style.theme_names() and not IS_MAC:
            style.theme_use("clam")
        style.configure("Treeview", rowheight=px(24))
        for name in ("TCheckbutton", "TRadiobutton"):
            style.configure(name, indicatorsize=px(12), indicatormargin=(px(2), px(2), px(6), px(2)))
        style.configure("Vertical.TScrollbar", arrowsize=px(14))

        root.configure(background=style.lookup("TFrame", "background") or root.cget("background"))

        top = ttk.Frame(root, padding=(px(14), px(12), px(14), px(2)))
        top.pack(fill="x")
        dot = self.dot = tk.Canvas(top, width=px(14), height=px(14), highlightthickness=0,
                                   background=style.lookup("TFrame", "background") or None)
        dot.pack(side="left")
        self._dot = dot.create_oval(px(2), px(2), px(12), px(12), fill="#3cb371", outline="")
        # Packed before the status, so a long message is cut off rather than hiding the choices.
        self.model_var, self.engine_var = tk.StringVar(), tk.StringVar()
        self.model_box = ttk.Combobox(top, textvariable=self.model_var, state="readonly", width=16,
                                      postcommand=self._list_models)
        self.model_box.bind("<<ComboboxSelected>>", self._model_picked)
        self.engine_box = ttk.Combobox(top, textvariable=self.engine_var, state="readonly", width=21,
                                       values=[label for _k, label in ENGINE_NAMES])
        self.engine_box.pack(side="right")
        self.engine_box.bind("<<ComboboxSelected>>", self._engine_picked)
        ttk.Label(top, text="Read with").pack(side="right", padx=(0, px(6)))
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(top, textvariable=self.status_var, font=("TkDefaultFont", 11, "bold")).pack(side="left", padx=px(8))
        second = ttk.Frame(root, padding=(px(36), 0, px(14), px(6)))
        second.pack(fill="x")
        self.update_btn = ttk.Button(second)  # shown when there is a newer version
        self.hint_var, self.privacy_var = tk.StringVar(), tk.StringVar()
        self.hint = ttk.Label(second, textvariable=self.hint_var, foreground=ui.MUTED)
        self.hint.pack(side="left")
        self.privacy = ttk.Label(second, textvariable=self.privacy_var)
        self.privacy.pack(side="right")

        nb = self.nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=px(10), pady=(0, px(10)))
        read, self.case_tab, past, self.settings_tab = (ttk.Frame(nb, padding=px(8)) for _ in range(4))
        for frame, title in ((read, "Read"), (self.case_tab, "Paralegal"), (past, "History"),
                             (self.settings_tab, "Settings")):
            nb.add(frame, text=title)
        self._build_read(read)
        self.paralegal = ParalegalTab(self.case_tab, self)
        self._build_history(past)
        self.settings = SettingsPanel(self.settings_tab, self)
        self._tab, self._reverting = str(read), False
        nb.bind("<<NotebookTabChanged>>", self._tab_changed)
        for seq in ("<Control-v>",) + (("<Command-v>",) if IS_MAC else ()):
            root.bind(seq, self._paste_key)
        self._refresh_engine()

    def _build_read(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        for text, command in (("Snip screen", self.snip_from_window), ("Paste image", self.read_clipboard),
                              ("Open files\u2026", self.pick_files), ("Open folder\u2026", self.pick_folder),
                              ("Web address\u2026", self.pick_url)):
            ttk.Button(bar, text=text, command=command).pack(side="left", padx=(0, px(6)))
        self.drop = tk.Label(parent, text="Drop images, PDFs or folders here" if self.can_drop else
                             "Open or paste images and PDFs, or snip the screen", relief="groove", borderwidth=2,
                             foreground=ui.MUTED, background=ui.DROP, pady=px(14))
        self.drop.pack(fill="x", pady=px(8))
        if self.can_drop:
            self.root.drop_target_register("DND_Files")
            self.root.dnd_bind("<<Drop>>", lambda e: self._dropped(self.root.tk.splitlist(e.data)))
            self.root.dnd_bind("<<DropEnter>>", lambda e: (self.drop.configure(background=ui.DROP_OVER), e.action)[1])
            self.root.dnd_bind("<<DropLeave>>", lambda e: (self.drop.configure(background=ui.DROP), e.action)[1])

        # Packed first so a small window shrinks the text, never the buttons.
        tools = ttk.Frame(parent)
        tools.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.copy_btn = ttk.Button(tools, text="Copy text", command=self.copy_shown)
        self.copy_btn.pack(side="left")
        self.save_btn = ttk.Button(tools, text="Save as\u2026", command=self.save_shown)
        self.save_btn.pack(side="left", padx=px(6))
        self.again = ttk.Menubutton(tools, text="Read again with")
        self.again_menu = tk.Menu(self.again, tearoff=False, postcommand=self._list_again)
        self.again.configure(menu=self.again_menu)
        self.again.pack(side="left")
        self.join_var = tk.BooleanVar(value=self.cfg["join_lines"])
        ttk.Checkbutton(tools, text="Join wrapped lines", variable=self.join_var, command=self._join_toggled).pack(
            side="left", padx=px(12))
        ttk.Button(tools, text="Clear list", command=self.clear_jobs).pack(side="right")
        self.stop_btn = ttk.Button(tools, text="Stop", command=self.stop_all, state="disabled")
        self.stop_btn.pack(side="right", padx=px(6))
        self.copy_all_btn = ttk.Button(tools, text="Copy all", command=self.copy_all)
        self.copy_all_btn.pack(side="right")

        pane = ttk.PanedWindow(parent, orient="horizontal")
        pane.pack(fill="both", expand=True)
        left = ttk.Frame(pane)
        self.tree = ttk.Treeview(left, columns=("status",), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="Source", anchor="w")
        self.tree.heading("status", text="Status", anchor="w")
        self.tree.column("#0", width=px(170))
        self.tree.column("status", width=px(110), stretch=False)
        self.tree.tag_configure("failed", foreground="#c0392b")
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show(next(iter(self.tree.selection()), None)))
        pane.add(left, weight=1)
        right = ttk.Frame(pane)
        self.meta_var = tk.StringVar()
        meta = ttk.Label(right, textvariable=self.meta_var, foreground=ui.MUTED, justify="left")
        meta.pack(side="bottom", fill="x", pady=(px(4), 0))
        meta.bind("<Configure>", lambda e: meta.configure(wraplength=max(px(200), e.width)))
        self.text = _text_box(right)
        pane.add(right, weight=3)

    def _build_history(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(0, px(6)))
        ttk.Label(bar, text="Search").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.refresh_history())
        ttk.Entry(bar, textvariable=self.search_var).pack(side="left", fill="x", expand=True, padx=px(6))
        ttk.Button(bar, text="Copy", command=self.copy_history).pack(side="left")
        ttk.Button(bar, text="Delete", command=self.delete_history).pack(side="left", padx=px(6))
        ttk.Button(bar, text="Clear all", command=self.clear_history).pack(side="left")
        pane = ttk.PanedWindow(parent, orient="vertical")
        pane.pack(fill="both", expand=True)
        frame = ttk.Frame(pane)
        tree = self.past = ttk.Treeview(frame, columns=("when", "name", "text"), show="headings", selectmode="browse")
        for column, title, width in (("when", "When", 120), ("name", "Source", 170), ("text", "Text", 460)):
            tree.heading(column, text=title, anchor="w")
            tree.column(column, width=px(width), stretch=column == "text")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", lambda _e: self._show_history())
        tree.bind("<Double-1>", lambda _e: self.copy_history())
        pane.add(frame, weight=2)
        lower = ttk.Frame(pane)
        self.past_text = _text_box(lower)
        pane.add(lower, weight=1)
        self.refresh_history()

    def _tab_changed(self, _event):
        new = self.nb.select()
        if self._reverting:
            self._reverting = False
        elif self._tab == str(self.settings_tab) and new != self._tab and not self.settings.confirm_leave():
            self._reverting = True
            self.nb.select(self.settings_tab)
            return
        self._tab = new

    def _close_behaviour(self):
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        if IS_MAC:
            self.root.createcommand("tk::mac::ReopenApplication", self.show)
            self.root.createcommand("tk::mac::Quit", self.quit)
            self.root.createcommand("tk::mac::OpenDocument", lambda *files: self.add(files))
        if IS_WIN:
            try:
                import pystray
                from PIL import Image

                put = self.ui_q.put
                self.tray = pystray.Icon("LocalOCR", Image.open(os.path.join(
                    paths.bundle_dir(), "assets", "icon.png")).resize((64, 64)), "LocalOCR", pystray.Menu(
                        pystray.MenuItem("Show LocalOCR", lambda: put(("show",)), default=True),
                        pystray.MenuItem("Snip the screen", lambda: put(("snip",))),
                        pystray.MenuItem("Read the clipboard", lambda: put(("clip",))),
                        pystray.MenuItem("Check for updates", lambda: put(("check updates",))),
                        pystray.MenuItem("Quit", lambda: put(("quit",)))))
                self.tray.run_detached()
            except Exception:
                log.exception("no tray icon; closing the window will minimise it")
                self.tray = None

    def hide(self):
        if not self.settings.confirm_leave():
            return
        if self.tray or IS_MAC:
            self.root.withdraw()
        elif IS_WIN:
            self.root.iconify()
        else:
            self.quit()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)  # Windows: come over whatever is in front, once
        self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def quit(self):
        if self.settings.dirty and not self.settings.confirm_leave():
            return
        self.stop_all()
        self.paralegal.stop()
        self.hotkeys.stop()
        self.watcher.stop()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    # ------------------------------------------------------------------ updates
    def _after_update(self):
        """The first start after an update: say how it went."""
        wanted, self.cfg["updating_to"] = self.cfg["updating_to"], ""
        if not wanted:
            return
        config.save(self.cfg)
        if update.parse(wanted) == update.parse(update.current_version()):
            self.set_status("Updated to LocalOCR %s" % wanted)
        else:
            self.set_status("The update to %s didn't finish. Try again, or download it from the website."
                            % wanted, "#c0392b")

    def _daily_update_check(self):
        if self.cfg["update_check"] and time.time() - self.cfg["last_update_check"] > 86400:
            self.check_updates(False)

    def check_updates(self, asked):
        if asked:
            self.settings.update_var.set("Checking\u2026")

        def run():
            try:
                self.ui_q.put(("update", asked, update.check(), ""))
            except update.UpdateError as exc:
                log.info("update check: %s", exc)
                self.ui_q.put(("update", asked, None, str(exc)))

        threading.Thread(target=run, daemon=True, name="update-check").start()

    def _update_checked(self, asked, info, error):
        if info:
            self.cfg["last_update_check"] = time.time()
            config.save(self.cfg)
        if error:
            text = "Couldn't check: %s." % error
        elif info["available"]:
            text = "LocalOCR %s is available. You have %s." % (info["latest"], info["current"])
            self.update_btn.configure(text="Update to %s\u2026" % info["latest"], state="normal",
                                      command=lambda: self.offer_update(info))
            self.update_btn.pack(side="left", padx=(0, px(10)), before=self.hint)
        else:
            text = "LocalOCR %s is the latest version." % info["current"]
        if asked or info:
            self.settings.update_var.set(text)
        if asked:
            self.set_status(text, "#c0392b" if error else "#3cb371")
            if info and info["available"]:
                self.offer_update(info)

    def offer_update(self, info):
        problem = update.blocked(info)
        about = "LocalOCR %s is available. You have %s." % (info["latest"], info["current"])
        if problem:
            if messagebox.askyesno("Update LocalOCR", "%s\n\n%s\n\nOpen the download page?" % (about, problem),
                                   parent=self.root):
                webbrowser.open(info["page"])
            return
        notes = "\n".join([n for n in info["notes"].replace("**", "").splitlines() if n.strip()][:8])[:700]
        busy = any(j.status in ("waiting", "reading") for j in self.jobs.values())
        if not messagebox.askyesno("Update LocalOCR", "%s\n\n%s\n\nDownload it (%d MB) and restart now? Your settings, "
                                   "history and models are kept.%s" % (
                                       about, notes, round(info["asset"]["size"] / 1e6),
                                       " What's being read now will stop." if busy else ""), parent=self.root):
            return
        if not self.settings.confirm_leave():
            return
        self.update_btn.configure(state="disabled")
        self.cfg["updating_to"] = info["latest"]
        config.save(self.cfg)
        shown = [-1]

        def progress(done, total):
            percent = 100 * done // max(1, total)
            if percent != shown[0]:
                shown[0] = percent
                self.ui_q.put(("status", "Downloading LocalOCR %s: %d%%" % (info["latest"], percent), "#8fa2ff"))

        def run():
            try:
                update.apply(info, progress)
                self.ui_q.put(("update ready",))
            except Exception as exc:
                log.exception("update")
                self.ui_q.put(("update failed", str(exc)))

        threading.Thread(target=run, daemon=True, name="update").start()

    # ------------------------------------------------------------------ status
    def set_status(self, text, colour="#3cb371"):
        self.status_var.set(text)
        self.dot.itemconfigure(self._dot, fill=colour)

    def _refresh_engine(self):
        choice = choice_id(self.cfg)
        self.engine_var.set(dict(ENGINE_NAMES)[choice])
        self.model_var.set(models.get(self.cfg["local_model"]).title)
        self.settings.model_var.set(self.model_var.get())
        if choice == "local":
            self.model_box.pack(side="right", padx=(px(6), 0), before=self.engine_box)
        else:
            self.model_box.pack_forget()
        if pipeline.is_online(self.cfg):
            self.privacy_var.set("Images are sent to %s" % SENT_TO.get(choice, "your server"))
            self.privacy.configure(foreground=ui.AMBER)
        else:
            self.privacy_var.set("Images stay on this computer")
            self.privacy.configure(foreground=ui.GREEN)

    def _register_hotkeys(self):
        put = self.ui_q.put
        problems = self.hotkeys.set({self.cfg["snip_hotkey"]: lambda: put(("snip",)),
                                     self.cfg["clip_hotkey"]: lambda: put(("clip",))})
        hints = ["%s: %s" % (label, hotkeys.pretty(self.cfg[key])) for key, label in
                 (("snip_hotkey", "Snip"), ("clip_hotkey", "read clipboard"))
                 if self.cfg[key] and self.cfg[key] not in problems]
        self.hint_var.set("   ".join(hints) or "No hotkeys set (Settings)")
        self.hotkey_problems = problems
        self.settings.show_hotkey_problems("  ".join("%s doesn't work: %s." % (hotkeys.pretty(k), v)
                                                     for k, v in problems.items()))
        if problems:
            self.set_status("%s: %s" % next((hotkeys.pretty(k), v) for k, v in problems.items()), "#e0a030")

    def _start_watch(self):
        try:
            self.watcher.start(self.cfg["watch_folder"] if self.cfg["watch_enabled"] else "")
        except OSError as exc:
            self.set_status("Can't watch the folder: %s" % (exc.strerror or exc), "#e0a030")

    # ------------------------------------------------------------------ settings
    def apply_settings(self, new):
        old, self.cfg = self.cfg, new
        config.save(new)
        self.history.limit = new["history_limit"]
        self.join_var.set(new["join_lines"])
        self._refresh_engine()
        if any(old[k] != new[k] for k in ("snip_hotkey", "clip_hotkey")):
            self.set_status("Ready")
            self._register_hotkeys()
        if any(old[k] != new[k] for k in ("watch_enabled", "watch_folder")):
            self._start_watch()
        if old["local_model"] != new["local_model"]:
            threading.Thread(target=self._warm_up, daemon=True, name="warm-up").start()
        if not self.settings.dirty:
            self.settings.load(new)

    def _engine_picked(self, _event):
        choice = next(k for k, label in ENGINE_NAMES if label == self.engine_var.get())
        self.engine_box.selection_clear()
        if choice == "local" or choice in self.cfg["verified"]:
            self.apply_settings(self._with_engine(choice))
        else:
            self._refresh_engine()  # stays on the current one until the check passes
            self.open_setup(choice)

    # ------------------------------------------------------------------ models on this computer
    def _list_models(self):
        self.model_box.configure(values=[m.title for m in models.installed()] + [MORE_MODELS])

    def _model_picked(self, _event):
        title = self.model_var.get()
        self.model_box.selection_clear()
        if title == MORE_MODELS:
            self._refresh_engine()
            self.open_models()
        else:
            self.use_model(next(m.key for m in models.CATALOGUE if m.title == title))

    def use_model(self, key):
        self.apply_settings(dict(self.cfg, engine="local", local_model=key))
        if self.models_window:
            self.models_window.refresh()

    def models_changed(self):
        """One was downloaded or deleted."""
        self._list_models()

    def open_models(self):
        if self.models_window:
            self.models_window.show()
        else:
            self.models_window = ModelsWindow(self)

    def work_area(self):
        return monitors.active_work_area(self.root)

    def _with_engine(self, choice):
        cfg = dict(self.cfg)
        if choice in api.PROVIDERS:
            if cfg["api_provider"] != choice:
                cfg["api_model"] = ""
            cfg.update(engine="api", api_provider=choice)
        else:
            cfg["engine"] = choice
        return cfg

    def open_setup(self, preselect=None, reason=""):
        if self.setup_dialog and self.setup_dialog.win.winfo_exists():
            self.setup_dialog.select(preselect or self.setup_dialog.choice.get())
            return
        self.setup_dialog = SetupDialog(self, preselect, reason)

    def _join_toggled(self):
        self.apply_settings(dict(self.cfg, join_lines=self.join_var.get()))
        shown = self.jobs.get(self.shown)
        before = shown.text if shown else ""
        for job in self.jobs.values():  # all of them: "Copy all" shouldn't mix the two
            for page in job.pages:
                page.relayout(self.cfg["join_lines"])
            job.text = join_pages(job.pages)
        if shown:
            self._show(shown.id)
            if self.cfg["auto_copy"] and before and shown.text != before and output.get_clipboard() == before:
                self._copy(shown.text)  # what was copied when it was read is now out of date

    # ------------------------------------------------------------------ getting things to read
    def snip_from_window(self):
        self.root.withdraw()
        self.root.after(250, lambda: self.snip(restore=True))  # let the window finish disappearing

    def snip(self, restore=False):
        if self.snipping:
            return
        if not platform_fix.macos_screen_access():
            self.show()
            messagebox.showinfo("LocalOCR", "macOS needs your permission before LocalOCR can see the screen.\n\nTurn "
                                            "on LocalOCR in System Settings > Privacy & Security > Screen & System "
                                            "Audio Recording, then quit and reopen LocalOCR.", parent=self.root)
            return
        window = None if restore else output.foreground_window()
        self.snipping = True

        def done(image):
            self.snipping = False
            if restore:
                self.root.deiconify()
            if image is not None:
                source = inputs.Source("Snip %s" % datetime.now().strftime("%H:%M:%S"), "snip", image=image)
                self._queue([source], "button" if restore else "hotkey", window)

        try:
            self.overlay = screen.snip(self.root, done)
        except Exception as exc:
            log.exception("snip")
            done(None)
            self.set_status("Couldn't take the screenshot: %s" % exc, "#e0a030")

    def read_clipboard(self, origin="button"):
        try:
            sources, problems = inputs.from_clipboard()
        except inputs.InputError as exc:
            sources, problems = [], [str(exc)]
        if not sources:
            self.set_status(problems[0], "#e0a030")
            if origin == "hotkey":
                self.pill.message(problems[0], bad=True)
            return
        self._queue(sources, origin)

    def _paste_key(self, event):
        if isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry)) or self.nb.select() == str(self.settings_tab):
            return None
        self.read_clipboard()
        return "break"

    def pick_files(self):
        patterns = " ".join("*" + e for e in sorted(inputs.EXTS))
        self.add(filedialog.askopenfilenames(parent=self.root, title="Open images or PDFs", filetypes=[
            ("Images and PDFs", patterns), ("All files", "*")]))

    def pick_folder(self):
        folder = filedialog.askdirectory(parent=self.root, title="Read every image and PDF in a folder", mustexist=True)
        if folder:
            self.add([folder])

    def pick_url(self):
        url = simpledialog.askstring("LocalOCR", "Address of an image or PDF:", parent=self.root)
        if url and url.strip():
            url = url.strip()
            self.add([url if inputs.is_url(url) else "https://" + url])

    def _dropped(self, items):
        if self.nb.select() == str(self.case_tab):
            self.paralegal.add(items)
        else:
            self.add(items)

    def add(self, items):
        self.drop.configure(background=ui.DROP)
        items = [i for i in items if i]
        if not items:
            return
        sources, problems = inputs.expand(items)
        if problems:
            self.set_status(problems[0] + (" (and %d more)" % (len(problems) - 1) if len(problems) > 1 else ""),
                            "#e0a030")
        self._queue(sources, "files")

    def _queue(self, sources, origin, window=None, cfg=None, suffix=""):
        if not sources:
            return
        cfg = dict(cfg or self.cfg)
        limit = cfg["confirm_pages"]
        if limit and len(sources) > limit and pipeline.is_online(cfg) and not messagebox.askyesno(
                "LocalOCR", "Send %d files to %s?" % (len(sources), pipeline.engine_label(cfg)), parent=self.root):
            return
        for source in sources:
            # Several at once would only overwrite each other on the clipboard.
            job = Job(source, cfg, origin, window, copy=len(sources) == 1)
            self.jobs[job.id] = job
            name = inputs.url_name(source.name) if source.kind == "url" else source.name
            self.tree.insert("", "end", iid=job.id, text=name + suffix, values=("waiting",))
            self.work_q.put(job)
        for old in [j for j in self.jobs.values() if j.finished][:max(0, len(self.jobs) - MAX_JOBS)]:
            self._forget(old)
        self.tree.selection_set(job.id if len(sources) == 1 else self.tree.selection() or job.id)
        self.tree.see(job.id)
        self.stop_btn.configure(state="normal")
        if origin == "hotkey":
            self.pill.busy()

    # ------------------------------------------------------------------ reading (background thread)
    def _warm_up(self):
        """Load the local model now, so the first snip doesn't wait for it."""
        model = models.get(self.cfg["local_model"])
        try:
            if not model.installed:
                self.ui_q.put(("status", "%s isn't downloaded; using Standard" % model.title, "#e0a030"))
                local.load("standard")
                return
            if model.files:
                local.load(model.key)
            self.ui_q.put(("status", "Ready", "#3cb371") if not getattr(self, "hotkey_problems", None) else ("none",))
        except Exception as exc:
            log.exception("loading %s", model.key)
            self.ui_q.put(("status", "Couldn't load %s: %s" % (model.title, str(exc)[:120]), "#c0392b"))

    def _work(self):
        while True:
            job = self.work_q.get()
            if job.cancel.is_set():
                self.ui_q.put(("finished", job, "cancelled"))
                continue
            self.ui_q.put(("started", job))
            try:
                self._limit_online(job)
                pages = pipeline.read_source(job.source, job.cfg, cancel=job.cancel,
                                             on_page=lambda p, total, j=job: self.ui_q.put(("page", j, p, total)))
                errors = [p.error for p in pages if p.error]
                if errors and len(errors) == len(pages):
                    raise inputs.InputError(errors[0])
                target = output.auto_save_path(job.source, job.cfg,
                                               "beside" if job.origin == "watch" and job.cfg["auto_save"] == "off"
                                               else None)
                if target:
                    job.saved = output.write(target, output.render(job.source.name, pages, job.cfg["format"]))
                self.ui_q.put(("finished", job, "done"))
            except pipeline.Cancelled:
                self.ui_q.put(("finished", job, "cancelled"))
            except Exception as exc:
                if not isinstance(exc, inputs.InputError):
                    log.exception("reading %s", job.source.kind)
                job.error = str(exc)[:300] or type(exc).__name__
                self.ui_q.put(("finished", job, "failed"))

    def _limit_online(self, job):
        limit = job.cfg["confirm_pages"]
        if not limit or not pipeline.is_online(job.cfg):
            return
        total = inputs.count(job.source, job.cfg["pdf_text"])
        if total <= limit:
            return
        if job.origin == "watch":  # nobody to ask
            job.cfg = dict(job.cfg, engine="local")
            return
        answer = queue.Queue()
        self.ui_q.put(("ask", job, total, answer))
        choice = answer.get()
        if choice is None:
            raise pipeline.Cancelled()
        if not choice:
            job.cfg = dict(job.cfg, engine="local")

    # ------------------------------------------------------------------ events (main thread)
    def _poll(self):
        try:
            while True:
                event = self.ui_q.get_nowait()
                try:
                    self._handle(event)
                except tk.TclError:
                    if not self._alive():
                        return
                    log.exception("handling %s", event[0])
                except Exception:
                    log.exception("handling %s", event[0])
                if not self._alive():
                    return
        except queue.Empty:
            pass
        self.root.after(40, self._poll)

    def _alive(self):
        try:
            return bool(self.root.winfo_exists())
        except tk.TclError:
            return False

    def _handle(self, event):
        kind = event[0]
        if kind == "snip":
            self.snip()
        elif kind == "clip":
            self.read_clipboard("hotkey")
        elif kind == "show":
            self.show()
        elif kind == "open":
            self.show()
            self.add(event[1])
        elif kind == "quit":
            self.quit()
        elif kind == "check updates":
            self.show()
            self.check_updates(True)
        elif kind == "update":
            self._update_checked(*event[1:])
        elif kind == "update ready":
            self.quit()
        elif kind == "update failed":
            self.cfg["updating_to"] = ""
            config.save(self.cfg)
            self.update_btn.configure(state="normal")
            self.set_status("Update failed: %s" % event[1], "#c0392b")
            if messagebox.askyesno("LocalOCR", "The update didn't work: %s\n\nOpen the download page?" % event[1],
                                   parent=self.root):
                webbrowser.open(update.PAGE)
        elif kind == "status":
            if not any(j.status == "reading" for j in self.jobs.values()):
                self.set_status(event[1], event[2])
        elif kind == "watched":
            self._queue([inputs.Source(os.path.basename(event[1]), "file", event[1])], "watch")
        elif kind == "ask":
            _kind, job, total, answer = event
            answer.put(messagebox.askyesnocancel(
                "LocalOCR", "%s: send %d pages to %s?\n\nNo reads them on this computer instead."
                % (job.source.name, total, pipeline.engine_label(job.cfg)), parent=self.root))
        elif kind == "started":
            event[1].status = "reading"
            self._row(event[1], "reading\u2026")
            self.set_status("Reading %s\u2026" % event[1].source.name[:60], "#8fa2ff")
        elif kind == "page":
            _kind, job, page, job.total = event
            page.relayout(self.cfg["join_lines"])  # it may have been switched while this was being read
            job.pages.append(page)
            job.text = join_pages(job.pages)
            if job.total > 1:
                self._row(job, "page %d of %d" % (len(job.pages), job.total))
            if self.shown == job.id:
                self._show(job.id)
        elif kind == "finished":
            self._finished(event[1], event[2])

    def _row(self, job, status):
        if self.tree.exists(job.id):
            self.tree.item(job.id, values=(status,), tags=("failed",) if job.status == "failed" else ())

    def _finished(self, job, status):
        job.status = status
        if job.id not in self.jobs:
            return  # cleared from the list meanwhile
        hot = job.origin == "hotkey"
        bad_pages = sum(bool(p.error) for p in job.pages)
        if status == "failed":
            self._row(job, "failed")
            self.set_status("%s: %s" % (job.source.name[:40], job.error), "#c0392b")
            if hot:
                self.pill.message(job.error, bad=True)
        elif status == "cancelled":
            self._row(job, "stopped")
            self.set_status("Stopped")
            self.pill.hide()
        else:
            self._row(job, "%d pages failed" % bad_pages if bad_pages else words(job.text) if job.text else "no text")
            said = "No text found"
            if job.text:
                said = "Read " + words(job.text)
                self.history.add(job.source.name, job.text, job.pages[0].engine, len(job.pages), job.source.path)
                self.refresh_history()
                if job.copy and job.origin != "watch" and self.cfg["auto_copy"]:
                    said = self._deliver(job)
            note = next((p.note for p in job.pages if p.note), "")
            self.set_status(note or said, "#e0a030" if note or bad_pages else "#3cb371")
            if hot:
                self.pill.message(note and "%s. %s" % (said, note) or said, bad=bool(note) or not job.text)
        if self.shown == job.id:
            self._show(job.id)
        if all(j.finished for j in self.jobs.values()):
            self.stop_btn.configure(state="disabled")

    def _deliver(self, job):
        try:
            output.set_clipboard(job.text)
        except Exception as exc:
            log.exception("clipboard")
            return "Read %s, but the clipboard is busy (%s)" % (words(job.text), str(exc)[:60])
        if job.origin == "hotkey" and self.cfg["auto_paste"]:
            try:
                if output.paste_into(job.window):
                    return "Pasted " + words(job.text)
            except Exception:
                log.exception("paste")
            return "Copied %s (couldn't paste into that app)" % words(job.text)
        return "Copied " + words(job.text)

    # ------------------------------------------------------------------ the Read tab
    def _show(self, job_id):
        job = self.jobs.get(job_id)
        self.shown = job.id if job else None
        self.text.delete("1.0", "end")
        if not job:
            self.meta_var.set("")
            return
        self.text.insert("1.0", job.text)
        parts = []
        if job.pages:
            engines = list(dict.fromkeys(p.engine for p in job.pages))
            parts.append(" + ".join(engines))
            if len(job.pages) > 1:
                parts.append("%d pages" % len(job.pages))
            parts.append("%.1f s" % sum(p.seconds for p in job.pages))
            sure = [p.confidence for p in job.pages if p.confidence is not None]
            if sure:
                parts.append("confidence %d%%" % int(100 * sum(sure) / len(sure)))  # rounded down: never "100%"
        if job.saved:
            parts.append("saved as " + job.saved)
        problems = [job.error] if job.error else []
        problems += ["page %d: %s" % (p.number, p.error) for p in job.pages if p.error and p.error != job.error]
        problems += list(dict.fromkeys(p.note for p in job.pages if p.note))
        self.meta_var.set("  \u00b7  ".join(parts) + ("\n" if parts and problems else "") + "\n".join(problems[:4]))

    def copy_shown(self):
        text = self.text.get("sel.first", "sel.last") if self.text.tag_ranges("sel") else self.text.get("1.0", "end-1c")
        self._copy(text)

    def copy_all(self):
        self._copy("\n\n".join(j.text for j in self.jobs.values() if j.text))

    def _copy(self, text):
        if text.strip():
            output.set_clipboard(text)
            self.set_status("Copied " + words(text))

    def save_shown(self):
        job = self.jobs.get(self.shown)
        if not job or not job.pages:
            return
        stem = os.path.splitext(inputs.url_name(job.source.name) if job.source.kind == "url" else job.source.name)[0]
        markdown = job.cfg["format"] == "markdown"
        path = filedialog.asksaveasfilename(
            parent=self.root, initialfile=stem.replace(":", ".") + (".md" if markdown else ".txt"),
            defaultextension=".md" if markdown else ".txt",
            filetypes=[("Text", "*.txt"), ("Markdown", "*.md"), ("JSON with positions", "*.json")])
        if not path:
            return
        try:
            if path.lower().endswith(".json"):
                output.write(path, output.render(job.source.name, job.pages, "json"))
            else:
                output.write(path, self.text.get("1.0", "end-1c").rstrip("\n") + "\n")  # with your edits
            self.set_status("Saved " + os.path.basename(path))
        except OSError as exc:
            messagebox.showerror("LocalOCR", "Couldn't save: %s" % (exc.strerror or exc), parent=self.root)

    def _list_again(self):
        menu = self.again_menu
        menu.delete(0, "end")
        for model in models.installed():
            menu.add_command(label=model.title, command=lambda k=model.key: self.read_again("local", k))
        menu.add_command(label="Compare models\u2026", command=self.open_models)
        menu.add_separator()
        for key, label in ENGINE_NAMES[1:]:
            menu.add_command(label=label, command=lambda k=key: self.read_again(k))

    def read_again(self, choice, model=None):
        job = self.jobs.get(self.shown)
        if not job:
            return
        if choice != "local" and choice not in self.cfg["verified"]:
            self.open_setup(choice)
            return
        cfg = dict(self._with_engine(choice), pdf_text="ocr")
        if model:
            cfg["local_model"] = model
        self._queue([job.source], "files", cfg=cfg, suffix=" (%s)" % (
            models.get(model).title if model else dict(ENGINE_NAMES)[choice]))

    def stop_all(self):
        for job in self.jobs.values():
            if not job.finished:
                job.cancel.set()

    def _forget(self, job):
        job.cancel.set()
        self.jobs.pop(job.id, None)
        if self.tree.exists(job.id):
            self.tree.delete(job.id)

    def clear_jobs(self):
        for job in list(self.jobs.values()):
            self._forget(job)
        self._show(None)
        self.stop_btn.configure(state="disabled")

    # ------------------------------------------------------------------ the History tab
    def refresh_history(self):
        self.past.delete(*self.past.get_children())
        needle = self.search_var.get().strip().lower()
        for item in reversed(self.history.items):
            if needle and needle not in item["text"].lower() and needle not in item["name"].lower():
                continue
            when = datetime.fromtimestamp(item["ts"]).strftime("%d %b %H:%M")
            self.past.insert("", "end", iid=item["id"], values=(when, item["name"], " ".join(item["text"].split())[:200]))

    def _selected_history(self):
        return next((self.history.get(i) for i in self.past.selection()), None)

    def _show_history(self):
        item = self._selected_history()
        self.past_text.delete("1.0", "end")
        if item:
            self.past_text.insert("1.0", item["text"])

    def copy_history(self):
        item = self._selected_history()
        if item:
            self._copy(item["text"])

    def delete_history(self):
        item = self._selected_history()
        if item:
            self.history.delete(item["id"])
            self.refresh_history()
            self._show_history()

    def clear_history(self):
        if self.history.items and messagebox.askyesno("LocalOCR", "Delete all %d results from History?"
                                                      % len(self.history.items), parent=self.root):
            self.history.clear()
            self.refresh_history()
            self._show_history()


def _text_box(parent):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True)
    box = tk.Text(frame, wrap="word", relief="flat", padx=px(10), pady=px(8), undo=True, height=6, width=30,
                  font="TkTextFont", tabs=(px(110),))
    scroll = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    box.pack(side="left", fill="both", expand=True)
    return box


def _make_root():
    """-> (Tk root, whether files can be dropped on it)"""
    try:
        from tkinterdnd2 import TkinterDnD

        return TkinterDnD.Tk(), True
    except Exception:
        log.warning("drag and drop isn't available", exc_info=True)
        tk._default_root = None  # a half-made root from the failed attempt
        return tk.Tk(), False


# ---------------------------------------------------------------------- one copy at a time
def _claim_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", PORT))
        sock.listen(4)
        return sock
    except OSError:
        sock.close()
        return None


def _serve(sock, app):
    def run():
        while True:
            try:
                conn, _addr = sock.accept()
            except OSError:
                return  # closed on exit
            with conn:
                try:
                    conn.settimeout(2)
                    request = json.loads(conn.makefile("r", encoding="utf-8").readline(1_000_000))
                    files = [str(f) for f in request["localocr"]]
                    app.ui_q.put(("open", files) if files else ("show",))
                    conn.sendall(b"ok\n")
                except (OSError, ValueError, KeyError, TypeError):
                    pass

    threading.Thread(target=run, daemon=True, name="single-instance").start()


def _hand_over(files):
    """Ask the copy that's already running to come forward (and read ``files``)."""
    if IS_WIN:
        try:
            import ctypes

            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # let it take the focus we were given
        except Exception:
            pass
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=3) as conn:
            conn.sendall(json.dumps({"localocr": files}).encode("utf-8") + b"\n")
            return conn.recv(8).startswith(b"ok")
    except OSError:
        return False


def main(files=(), smoke=None):  # smoke: run the interface check, write its result there
    files = [f if inputs.is_url(f) else os.path.abspath(f) for f in files]
    guard = _claim_port()
    if guard is None and not smoke and _hand_over(files):
        return 0
    # Port taken by something else entirely: run anyway, just without the hand-over.
    log.info("LocalOCR %s starting; data in %s", __version__, paths.data_dir())
    app = App(files)
    if guard:
        _serve(guard, app)
    if smoke:
        from .selftest import smoke_ui

        app.root.after(500, lambda: smoke_ui(app, smoke))
    app.root.mainloop()
    if guard:
        guard.close()
    return 0
