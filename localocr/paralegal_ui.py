"""The Paralegal tab: pick the documents, the language model and a folder, press Start."""
import logging
import os
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import config, fetch, inputs, llm, paralegal, ui
from .settings_ui import open_path
from .ui import px

log = logging.getLogger(__name__)
OWN_TITLE = "Your own server (Ollama, LM Studio\u2026)"


def documents_folder():
    home = os.path.join(os.path.expanduser("~"), "Documents")
    return home if os.path.isdir(home) else os.path.expanduser("~")


def gigabytes(n):
    return "%.1f GB" % (n / 1e9) if n >= 1e8 else "%d MB" % round(n / 1e6)


class ParalegalTab:
    def __init__(self, parent, app):
        self.app, self.q = app, queue.Queue()
        self.paths, self.items = [], []
        self.cancel, self.busy, self.model, self.done_folder = None, "", None, ""

        about = ttk.Label(parent, foreground=ui.MUTED, justify="left", text=(
            "Give it a pile of documents. It reads them, sorts and names copies of them, summarizes each one, marks the "
            "passages that matter and lines up the dates. Everything happens on this computer, whatever is chosen "
            "at the top of the window."))
        about.pack(fill="x", pady=(0, px(8)))
        about.bind("<Configure>", lambda e: about.configure(wraplength=max(px(200), e.width)))

        # Packed from the bottom first, so a small window shrinks the list and never the buttons.
        foot = ttk.Frame(parent)
        foot.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.start_btn = ttk.Button(foot, text="Start", command=self.start, width=14)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(foot, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=px(6))
        self.open_btn = ttk.Button(foot, text="Open the case", command=self.open_case, state="disabled")
        self.open_btn.pack(side="right")
        self.said = tk.StringVar()
        self.said_label = said = ttk.Label(foot, textvariable=self.said, foreground=ui.MUTED, justify="left")
        said.pack(side="left", fill="x", expand=True, padx=px(6))
        said.bind("<Configure>", lambda e: said.configure(wraplength=max(px(150), e.width)))
        self.bar = ttk.Progressbar(parent, maximum=1000)
        self.bar.pack(side="bottom", fill="x", pady=(px(8), 0))

        form = ttk.Frame(parent)
        form.pack(side="bottom", fill="x", pady=(px(8), 0))
        form.columnconfigure(1, weight=1)
        self.title, self.words = tk.StringVar(value="My case"), tk.StringVar()
        self.folder = tk.StringVar(value=app.cfg["paralegal_folder"] or documents_folder())
        self.together = tk.BooleanVar(value=False)
        self._row(form, 0, "Case name", ttk.Entry(form, textvariable=self.title))
        self._row(form, 1, "Also mark", ttk.Entry(form, textvariable=self.words))
        ttk.Label(form, text="names or terms, with commas", foreground=ui.MUTED).grid(row=1, column=2, sticky="w")
        self._row(form, 2, "Save in", ttk.Entry(form, textvariable=self.folder))
        ttk.Button(form, text="Choose\u2026", command=self.pick_folder).grid(row=2, column=2, sticky="w")
        self.model_var = tk.StringVar()
        self.model_box = ttk.Combobox(form, textvariable=self.model_var, state="readonly")
        self.model_box.bind("<<ComboboxSelected>>", lambda _e: self._picked())
        self._row(form, 3, "Language model", self.model_box)
        buttons = ttk.Frame(form)
        buttons.grid(row=3, column=2, sticky="w")
        self.get_btn = ttk.Button(buttons, command=self.get_model)
        self.delete_btn = ttk.Button(buttons, text="Delete", command=self.delete_model)
        self.own = ttk.Frame(form)
        self.server, self.server_model = tk.StringVar(value=app.cfg["paralegal_server"]), tk.StringVar(
            value=app.cfg["paralegal_server_model"])
        ttk.Label(self.own, text="Address").pack(side="left")
        ttk.Entry(self.own, textvariable=self.server, width=30).pack(side="left", padx=(px(6), px(12)))
        ttk.Label(self.own, text="Model").pack(side="left")
        ttk.Entry(self.own, textvariable=self.server_model, width=20).pack(side="left", padx=px(6))

        tools = ttk.Frame(parent)
        tools.pack(fill="x")
        self.add_btns = [ttk.Button(tools, text=text, command=command) for text, command in (
            ("Add files\u2026", self.pick_files), ("Add folder\u2026", self.pick_dir), ("Clear", self.clear))]
        for button in self.add_btns:
            button.pack(side="left", padx=(0, px(6)))
        self.together_box = ttk.Checkbutton(tools, text="Pictures are pages of one document",
                                            variable=self.together, command=self.relist)
        self.together_box.pack(side="left", padx=px(8))

        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True, pady=(px(8), 0))
        self.tree = ttk.Treeview(frame, columns=("status",), show="tree headings", selectmode="browse", height=4)
        self.tree.heading("#0", text="Document", anchor="w")
        self.tree.heading("status", text="Status", anchor="w")
        self.tree.column("#0", width=px(330))
        self.tree.column("status", width=px(400))
        self.tree.tag_configure("failed", foreground=ui.BAD)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.refresh()

    @staticmethod
    def _row(form, row, label, widget):
        ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=(0, px(10)), pady=px(2))
        widget.grid(row=row, column=1, sticky="ew", padx=(0, px(8)), pady=px(2))

    # ------------------------------------------------------------------ what's on screen
    def say(self, text, colour=None):
        self.said.set(text)
        self.said_label.configure(foreground=colour or ui.MUTED)

    @property
    def choice(self):
        return self.app.cfg["paralegal_model"]

    def _titles(self):
        built_in = {m.key: "%s (%s), %s" % (m.title, m.about.lower(), "ready" if llm.ready(m.key) else "%s download" % gigabytes(
            llm.to_download(m.key))) for m in llm.CATALOGUE} if llm.supported() else {}
        return dict(built_in, **{llm.OWN: OWN_TITLE})

    def refresh(self):
        titles = self._titles()
        if self.choice not in titles:
            self.app.cfg["paralegal_model"] = next(iter(titles))
        self.model_box.configure(values=list(titles.values()),
                                 state="disabled" if self.busy else "readonly")
        self.model_var.set(titles[self.choice])
        own = self.choice == llm.OWN
        self.get_btn.pack_forget()
        self.delete_btn.pack_forget()
        if own:
            self.own.grid(row=4, column=1, columnspan=2, sticky="w", pady=px(2))
        else:
            self.own.grid_forget()
            if llm.ready(self.choice):
                self.delete_btn.pack(side="left")
            else:
                self.get_btn.configure(text="Download")
                self.get_btn.pack(side="left")
        idle = "disabled" if self.busy else "normal"
        for widget in self.add_btns + [self.together_box, self.get_btn, self.delete_btn]:
            widget.configure(state=idle)
        ready = own or llm.ready(self.choice)
        self.start_btn.configure(state="normal" if ready and self.items and not self.busy else "disabled")
        self.stop_btn.configure(state="normal" if self.busy else "disabled")
        self.open_btn.configure(state="normal" if self.done_folder and not self.busy else "disabled")
        if not self.busy and not self.said.get():
            self.say("" if self.items and ready else "Add the documents." if ready else
                     "Get the language model first: once, then it works offline.")

    def _picked(self):
        titles = {v: k for k, v in self._titles().items()}
        self.app.cfg["paralegal_model"] = titles[self.model_var.get()]
        config.save(self.app.cfg)
        self.say("")
        self.refresh()

    # ------------------------------------------------------------------ the pile
    def add(self, paths):
        if self.busy:
            return
        self.paths += [p for p in paths if p and p not in self.paths]
        self.relist()

    def relist(self):
        self.items, problems = paralegal.gather(self.paths, self.together.get())
        self.tree.delete(*self.tree.get_children())
        for n, item in enumerate(self.items):
            pages = len(item.sources)
            self.tree.insert("", "end", iid=str(n), text=item.name,
                             values=("%d pictures" % pages if pages > 1 else "",))
        self.say(problems[0] if problems else "%d document%s" % (len(self.items), "s" * (len(self.items) != 1))
                 if self.items else "", ui.AMBER if problems else None)
        self.bar.configure(value=0)
        self.refresh()

    def clear(self):
        self.paths = []
        self.relist()

    def pick_files(self):
        kinds = " ".join("*" + e for e in sorted(inputs.EXTS))
        self.add(filedialog.askopenfilenames(parent=self.app.root, title="Documents of the case",
                                             filetypes=[("Images and PDFs", kinds), ("All files", "*")]))

    def pick_dir(self):
        self.add([filedialog.askdirectory(parent=self.app.root, title="Folder with the documents")])

    def pick_folder(self):
        chosen = filedialog.askdirectory(parent=self.app.root, title="Where case folders go",
                                         initialdir=self.folder.get())
        if chosen:
            self.folder.set(chosen)

    # ------------------------------------------------------------------ the language model
    def get_model(self, ask=True):
        model = llm.get(self.choice)
        if ask and not messagebox.askokcancel("Paralegal", "Download %s (%s)?\n\nIt comes from Hugging Face, and the program "
                                      "that runs it from GitHub. After that, nothing here needs the internet." % (
                                          model.title, gigabytes(llm.to_download(model.key))), parent=self.app.root):
            return
        self._begin("download")
        self.say("Downloading %s\u2026" % model.title)

        def run(cancel):
            last = -1

            def progress(done, total):
                nonlocal last
                if int(1000 * done / total) != last:
                    last = int(1000 * done / total)
                    self.q.put(("bar", last, "Downloading: %s of %s" % (gigabytes(done), gigabytes(total))))
            llm.download(model.key, progress, cancel)
            return "%s is ready. It works offline from here on." % model.title
        self._run(run)

    def delete_model(self):
        model = llm.get(self.choice)
        if messagebox.askokcancel("Paralegal", "Delete %s from this computer? You can download it again." % model.title,
                                  parent=self.app.root):
            llm.remove(model.key)
            self.say("")
            self.refresh()

    # ------------------------------------------------------------------ the work
    def case_folder(self):
        name = " ".join(re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", " ", self.title.get()).split()).rstrip(". ") or "My case"
        return os.path.join(self.folder.get().strip() or documents_folder(), name)

    def start(self):
        folder, cfg = self.case_folder(), self.app.cfg
        if os.path.isdir(folder) and os.listdir(folder) and not paralegal.is_case(folder):
            messagebox.showwarning("Paralegal", "%s already exists and isn't a case folder. Choose another name."
                                   % folder, parent=self.app.root)
            return
        if paralegal.is_case(folder) and not messagebox.askokcancel(
                "Paralegal", "Update the case folder %s?\n\nIt will hold the documents listed here. Files in it that "
                "you added or changed yourself stay as they are." % folder, parent=self.app.root):
            return
        base = self.folder.get().strip()
        cfg.update(paralegal_server=self.server.get().strip(), paralegal_server_model=self.server_model.get().strip(),
                   paralegal_folder="" if base == documents_folder() else base)
        config.save(cfg)
        self.items, _problems = paralegal.gather(self.paths, self.together.get())
        case_cfg, title, words, items = dict(cfg), self.title.get().strip() or "My case", self.words.get(), self.items
        self._begin("work")

        def run(cancel):
            def event(*args):
                self.q.put(("event",) + args)

            def open_llm():
                self.q.put(("say", "Starting the language model\u2026"))
                self.model = llm.open_llm(case_cfg)
                return self.model
            llm.look(case_cfg)
            case = paralegal.Case(title, folder, items, case_cfg, words, event, cancel)
            case.run(open_llm)
            self.done_folder = case.index
            return "Done: %s" % folder
        self._run(run)

    def _begin(self, what):
        self.busy, self.cancel, self.done_folder, self.since = what, threading.Event(), "", 0
        self.bar.configure(value=0)
        self.refresh()
        self.app.root.after(100, self._poll)

    def _run(self, work):
        cancel = self.cancel

        def run():
            try:
                self.q.put(("end", work(cancel), None))
            except (paralegal.Stopped, fetch.Stopped):
                self.q.put(("end", "Stopped. Start again to go on from here.", ui.AMBER))
            except (llm.LlmError, fetch.FetchError) as exc:
                text = str(exc)
                self.q.put(("end", "Stopped. Start again to go on from here." if cancel.is_set() else
                            text[:1].upper() + text[1:] + ("" if text[-1:] in ".?!" else "."), ui.AMBER if cancel.is_set() else ui.BAD))
            except Exception as exc:
                log.exception("paralegal")
                self.q.put(("end", "It stopped: %s" % str(exc)[:200], ui.BAD))
        threading.Thread(target=run, daemon=True, name="paralegal").start()

    def stop(self):
        if self.cancel:
            self.cancel.set()
            self.say("Stopping\u2026")
        if self.model:
            self.model.stop()  # don't wait for the answer it is writing

    def _poll(self):
        try:
            while True:
                kind, *rest = self.q.get_nowait()
                if kind == "bar":
                    self.bar.configure(value=rest[0])
                    self.say(rest[1])
                elif kind == "say":
                    self.say(rest[0])
                elif kind == "event":
                    self._event(*rest)
                elif kind == "end":
                    self.busy, self.model = "", None
                    if rest[1] is None:
                        self.bar.configure(value=1000)
                    self.say(*rest)
                    self.refresh()
                    return
        except queue.Empty:
            pass
        self.app.root.after(100, self._poll)

    def _event(self, what, n, total, item, part=0, parts=1):
        """Reading is the first quarter of the bar, studying the rest."""
        row = str(self.items.index(item)) if item in self.items else None
        done = {"reading": 250 * n / total, "page": 250 * (n + part / max(1, parts)) / total,
                "studying": 250 + 700 * n / total, "part": 250 + 700 * (n + part / max(1, parts)) / total,
                "studied": 250 + 700 * (n + 1) / total, "overview": 950, "writing": 985}[what]
        self.bar.configure(value=done)
        if what in ("reading", "page"):
            pages = "%d page%s" % (parts, "s" * (parts != 1))
            self._status(row, "reading" if what == "reading" else "read, " + pages if part == parts else
                         "reading, %d of %s" % (part, pages))
            self.say("Reading %d of %d" % (n + 1, total))
        elif what in ("studying", "part"):
            if not item.doc.error and not item.doc.duplicate_of:
                self._status(row, "studying" + (", part %d of %d" % (part + 1, parts) if parts > 1 else ""))
            self.say("Studying %d of %d%s" % (n + 1, total, self._left(n + part / max(1, parts), total)))
        elif what == "studied":
            doc = item.doc
            self._status(row, doc.error or ("same as %s" % doc.duplicate_of if doc.duplicate_of else doc.note or
                                            "%s: %s" % (doc.type, doc.title or "no text")), bool(doc.error))
        else:
            self.say({"overview": "Writing the overview\u2026", "writing": "Making the case folder\u2026"}[what])

    def _left(self, done, total):
        """", about 12 min left", from how long it took so far."""
        if not self.since:
            self.since = time.monotonic()
        minutes = (time.monotonic() - self.since) / max(done, 0.01) * (total - done) / 60
        return "" if done < 1 else ", about %d min left" % round(minutes) if minutes >= 1.5 else ", almost done"

    def _status(self, row, text, failed=False):
        if row and self.tree.exists(row):
            self.tree.item(row, values=(text,), tags=("failed",) if failed else ())
            self.tree.see(row)

    def open_case(self):
        open_path(self.done_folder)
