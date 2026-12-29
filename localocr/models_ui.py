"""The Models window: get, remove and choose what reads on this computer, and try the models that
are here on one of your own pages, side by side. Closing it only hides it, so a download goes on."""
import difflib
import logging
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import inputs, models, paths, pipeline, ui
from .engines import local
from .result import Page
from .ui import px

log = logging.getLogger(__name__)


class ModelsWindow:
    def __init__(self, app):
        self.app = app
        self.q, self.work = queue.Queue(), queue.Queue()
        self.cancel = threading.Event()
        self.waiting = {}  # key -> "waiting" / "42%" while downloading
        self.source = self.image = None  # the page to compare on
        self.results = {}  # key -> Page, for that page
        self.trying = False

        win = self.win = tk.Toplevel(app.root)
        win.title("Models on this computer")
        win.transient(app.root)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())
        body = ttk.Frame(win, padding=px(14))
        body.pack(fill="both", expand=True)
        ttk.Label(body, foreground=ui.MUTED, wraplength=px(760), justify="left",
                  text="These all read on this computer; your images never leave it. Get the ones that look useful, "
                       "then compare them on one of your own pages.").pack(anchor="w", pady=(0, px(8)))

        frame = ttk.Frame(body)
        frame.pack(fill="x")
        columns = (("about", "Good for", 280, True), ("status", "Status", 140, False), ("time", "Time", 60, False),
                   ("sure", "Confidence", 95, False))
        tree = self.tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="tree headings",
                                        selectmode="browse", height=8)
        tree.heading("#0", text="Model", anchor="w")
        tree.column("#0", width=px(170), stretch=False)
        for key, title, width, stretch in columns:
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=px(width), stretch=stretch)
        for model in models.CATALOGUE:
            tree.insert("", "end", iid=model.key, text=model.title, values=(model.about, "", "", ""))
        tree.tag_configure("absent", foreground=ui.MUTED)
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", lambda _e: self.refresh())
        tree.bind("<Double-1>", lambda e: tree.identify_row(e.y) and self.act())

        row = ttk.Frame(body)
        row.pack(fill="x", pady=(px(8), 0))
        self.act_btn = ttk.Button(row, text="Use this model", command=self.act, width=18)
        self.act_btn.pack(side="left")
        self.delete_btn = ttk.Button(row, text="Delete", command=self.delete)
        self.delete_btn.pack(side="left", padx=px(6))
        self.stop_btn = ttk.Button(row, text="Stop", command=self.stop)
        self.said = tk.StringVar()
        self.said_label = ttk.Label(row, textvariable=self.said, foreground=ui.MUTED)
        self.said_label.pack(side="left", padx=px(6))
        ttk.Button(row, text="Models folder", command=self.open_folder).pack(side="right")

        ttk.Separator(body).pack(fill="x", pady=px(10))
        row = ttk.Frame(body)
        row.pack(fill="x")
        self.try_btn = ttk.Button(row, text="Compare", command=self.compare, width=18)
        self.try_btn.pack(side="left")
        ttk.Button(row, text="Other page\u2026", command=self.pick).pack(side="left", padx=px(6))
        self.on = tk.StringVar()
        ttk.Label(row, textvariable=self.on, foreground=ui.MUTED).pack(side="left", padx=px(6))
        self.note = tk.StringVar()
        note = ttk.Label(body, textvariable=self.note, foreground=ui.MUTED, justify="left")
        note.pack(side="bottom", fill="x", pady=(px(4), 0))
        note.bind("<Configure>", lambda e: note.configure(wraplength=max(px(200), e.width)))
        frame = ttk.Frame(body)
        frame.pack(fill="both", expand=True, pady=(px(8), 0))
        self.text = tk.Text(frame, wrap="word", relief="flat", padx=px(10), pady=px(8), height=9, width=30,
                            font="TkTextFont", tabs=(px(110),), state="disabled")
        self.text.tag_configure("differs", background=ui.MARK)
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)

        left, top, width, height = app.work_area()
        w, h = min(px(800), width - 20), min(px(640), height - px(50))
        win.geometry("%dx%d+%d+%d" % (w, h, left + (width - w) // 2, top + max(0, (height - h - px(40)) // 2)))
        win.minsize(min(w, px(620)), min(h, px(460)))
        threading.Thread(target=self._work, daemon=True, name="models").start()
        self._poll()
        self.show()

    def show(self):
        if self.win.state() == "withdrawn":
            self.win.deiconify()
        job = self.app.jobs.get(self.app.shown)
        if job and not self.trying and job.source is not self.source:
            self._compare_on(job.source)
        if not self.tree.selection():
            self.tree.selection_set(models.get(self.app.cfg["local_model"]).key)
        self.refresh()
        self.win.lift()
        self.win.focus_force()

    def close(self):
        self.win.withdraw()

    # ------------------------------------------------------------------ what's on screen
    @property
    def selected(self):
        return models.get(next(iter(self.tree.selection()), None))

    def refresh(self):
        using = models.get(self.app.cfg["local_model"])
        for model in models.CATALOGUE:
            page = self.results.get(model.key)
            status = self.waiting.get(model.key) or (
                ("In use" if model is using else "Ready") if model.installed else
                "Download, %s" % models.megabytes(model.bytes))
            sure = page.confidence if page else None
            self.tree.item(model.key, tags=() if model.installed else ("absent",), values=(
                model.about, status, "%.1f s" % page.seconds if page and not page.error else "",
                "" if sure is None else "%d%%" % int(100 * sure)))
        model, busy = self.selected, self.selected.key in self.waiting
        self.act_btn.configure(text="Use this model" if model.installed else "Download",
                               state="disabled" if busy or model is using and model.installed else "normal")
        self.delete_btn.configure(state="normal" if model.installed and not model.built_in and not busy else "disabled")
        self.try_btn.configure(state="disabled" if self.trying else "normal")
        if self.waiting or self.trying:
            self.stop_btn.pack(side="left", before=self.said_label)
        else:
            self.stop_btn.pack_forget()
        self.on.set("Reads page 1 of %s with every model you have" % self.source.name if self.source
                    else "Pick a page, and every model you have reads it")
        self._show_result(model)

    def _show_result(self, model):
        page, using = self.results.get(model.key), models.get(self.app.cfg["local_model"])
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        note = "Confidence is each model's own guess, so go by the text." if self.results else ""
        if page:
            self.text.insert("1.0", page.error or page.text or "(no text found)")
            other = self.results.get(using.key)
            if other and model is not using and not page.error:
                marks, lost = differences(other.text, page.text)
                for start, end in marks:
                    self.text.tag_add("differs", "1.0+%dc" % start, "1.0+%dc" % end)
                note = ("Same words as %s. %s" % (using.title, note) if not marks and not lost else
                        "Marked: words that differ from %s, the model in use (%d here, %d there). %s"
                        % (using.title, len(marks), lost, note))
        elif self.results:
            note = "%s hasn't read this page yet." % model.title
        self.note.set(note)
        self.text.configure(state="disabled")

    def _say(self, text, colour=None):
        self.said.set(text)
        self.said_label.configure(foreground=colour or ui.MUTED)

    # ------------------------------------------------------------------ buttons
    def act(self):
        model = self.selected
        if model.key in self.waiting:
            return
        if model.installed:
            if model.key != self.app.cfg["local_model"] or self.app.cfg["engine"] != "local":
                self.app.use_model(model.key)
                self._say("%s now reads on this computer." % model.title, ui.GREEN)
            self.refresh()
        else:
            self.download(model.key)

    def download(self, key):
        self.waiting[key] = "waiting"
        self.cancel.clear()
        self.work.put(("download", key))
        self.refresh()

    def delete(self):
        model = self.selected
        if not messagebox.askyesno("LocalOCR", "Delete the %s model? You can download it again (%s)." % (
                model.title, models.megabytes(model.bytes)), parent=self.win):
            return
        try:
            models.remove(model.key)
        except OSError as exc:
            self._say("Couldn't delete it: %s" % (exc.strerror or exc), ui.BAD)
            return
        self.results.pop(model.key, None)
        if self.app.cfg["local_model"] == model.key:
            self.app.use_model("standard")
        self._say("Deleted %s." % model.title)
        self.app.models_changed()
        self.refresh()

    def stop(self):
        self.cancel.set()

    def open_folder(self):
        from .settings_ui import open_path

        open_path(paths.models_dir())

    def pick(self):
        patterns = " ".join("*" + e for e in sorted(inputs.EXTS))
        path = filedialog.askopenfilename(parent=self.win, title="Page to compare the models on", filetypes=[
            ("Images and PDFs", patterns), ("All files", "*")])
        if path:
            self._compare_on(inputs.expand([path])[0][0])
            self.compare()

    def _compare_on(self, source):
        self.source, self.image, self.results = source, None, {}
        self.refresh()

    def compare(self):
        if self.trying:
            return
        if not self.source:
            self.pick()
            return
        todo = [m.key for m in models.installed() if m.key not in self.results]
        if not todo:
            self._say("Every model you have has read this page. Pick one above to see its text.")
            return
        self.trying = True
        self.cancel.clear()
        self.work.put(("compare", self.source, todo))
        self.refresh()

    # ------------------------------------------------------------------ background thread
    def _work(self):
        while True:
            task = self.work.get()
            try:
                if task[0] == "download":
                    self._download(task[1])
                else:
                    self._compare(*task[1:])
            except Exception as exc:
                log.exception(task[0])
                self.q.put(("failed", task, str(exc)[:200] or type(exc).__name__))

    def _download(self, key):
        last = 0.0

        def progress(done, total):
            nonlocal last
            if time.monotonic() - last > 0.2:
                last = time.monotonic()
                self.q.put(("progress", key, "%d%% of %s" % (100 * done // total, models.megabytes(total))))

        try:
            if self.cancel.is_set():
                raise models.Stopped()
            models.download(key, progress, self.cancel)
            self.q.put(("downloaded", key, "%s is ready." % models.get(key).title, ui.GREEN))
        except models.Stopped:
            self.q.put(("downloaded", key, "Stopped.", None))
        except models.ModelError as exc:
            self.q.put(("downloaded", key, "%s: %s." % (models.get(key).title, exc), ui.BAD))

    def _compare(self, source, keys):
        cfg = dict(self.app.cfg, engine="local")
        try:
            if self.image is None:
                self.image = next(inputs.pages(source, cfg["pdf_dpi"], "ocr", "1")).image
            for key in keys:
                if self.cancel.is_set():
                    break
                self.q.put(("trying", source, key))
                try:
                    if models.get(key).files:
                        local.load(key)  # so the time shown is reading, not loading
                    page = pipeline.read_image(self.image, dict(cfg, local_model=key))
                except Exception as exc:  # e.g. Windows without an OCR language; the others can still read
                    log.exception("comparing %s", key)
                    page = Page("", models.get(key).title, error=str(exc)[:300] or type(exc).__name__)
                self.q.put(("read", source, key, page))
        finally:
            self.q.put(("compared", source))
            using = models.get(self.app.cfg["local_model"])
            if using.files and using.installed:
                local.load(using.key)  # the next snip shouldn't wait for it

    # ------------------------------------------------------------------ events
    def _poll(self):
        if not self.win.winfo_exists():
            return
        try:
            while True:
                self._handle(self.q.get_nowait())
        except queue.Empty:
            pass
        self.win.after(100, self._poll)

    def _handle(self, event):
        kind = event[0]
        if kind == "progress":
            self.waiting[event[1]] = event[2]
            self.tree.set(event[1], "status", event[2])
            return
        if kind == "downloaded":
            self.waiting.pop(event[1], None)
            self._say(event[2], event[3])
            self.app.models_changed()
        elif kind == "trying":
            self._say("%s is reading\u2026" % models.get(event[2]).title)
        elif kind == "read" and event[1] is self.source:
            self.results[event[2]] = event[3]
        elif kind == "compared":
            self.trying = False
            self._say("Pick a model above to see its text." if self.results else "")
        elif kind == "failed":
            if event[1][0] == "download":
                self.waiting.pop(event[1][1], None)
            self.trying = False
            self._say("Failed: %s" % event[2], ui.BAD)
        self.refresh()


def differences(reference, text):
    """-> ([(start, end)] of the words in ``text`` that differ, how many of the reference's are lost)"""
    theirs, mine = reference.split(), list(re.finditer(r"\S+", text))
    marks, lost = [], 0
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, theirs, [m.group() for m in mine], False).get_opcodes():
        if op != "equal":
            marks += [m.span() for m in mine[b0:b1]]
            lost += max(0, (a1 - a0) - (b1 - b0))
    return marks, lost
