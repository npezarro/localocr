"""Setup assistant: choose what reads your images and check that it works on this computer.
It says in plain words what is wrong and offers the fix (install link, a terminal running the
sign-in, an API key box). Nothing is switched on until it has read a test picture."""
import os
import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import ttk

from . import keystore, paths, ui
from .engines import api, subscription
from .ui import px

EXPECT = "4827"  # printed in samples/check.png

CHOICES = [
    ("local", "On this computer", "Free, private and offline. Several models to choose from: pick or download them at the "
                                  "top right of the window."),
    ("claude", "Claude subscription", "Uses your Claude Pro/Max plan through Claude Code. Better on handwriting, "
                                      "photos and complex pages."),
    ("codex", "ChatGPT subscription", "Uses your ChatGPT plan through the Codex CLI."),
    ("anthropic", "Claude API key", "Pay for what you use, billed by Anthropic."),
    ("openai", "OpenAI API key", "Pay for what you use, billed by OpenAI."),
    ("gemini", "Google Gemini API key", "Pay for what you use, billed by Google."),
    ("mistral", "Mistral OCR API key", "A dedicated document reader, billed per page by Mistral."),
    ("custom", "Your own server", "Ollama, LM Studio, vLLM or anything that speaks the OpenAI chat format. On this "
                                  "computer it stays private."),
]
STATUS_TEXT = {
    "ok": "works",
    "signed_out": "installed but not signed in",
    "limit": "signed in, but your plan's usage limit is reached; try again later",
    "timeout": "installed but not responding (an old or broken install; update it or use another)",
    "error": "failed",
}


def choice_id(cfg):
    return cfg["api_provider"] if cfg["engine"] == "api" else cfg["engine"]


def check_picture():
    from PIL import Image

    with Image.open(os.path.join(paths.bundle_dir(), "samples", "check.png")) as image:
        return image.convert("RGB")


class SetupDialog:
    def __init__(self, app, preselect=None, reason=""):
        self.app = app
        self.q = queue.Queue()
        self.passed = None  # {settings} once a check passes
        win = self.win = tk.Toplevel(app.root)
        win.title("Choose what reads your images")
        win.transient(app.root)
        win.geometry("+%d+%d" % (app.root.winfo_rootx() + px(60), max(0, app.root.winfo_rooty())))
        win.resizable(False, False)
        background = ttk.Style(win).lookup("TFrame", "background") or win.cget("background")
        body = ttk.Frame(win, padding=px(16))
        body.pack(fill="both", expand=True)
        if reason:
            ttk.Label(body, text=reason, foreground=ui.BAD, wraplength=px(540), justify="left").pack(
                anchor="w", pady=(0, px(8)))
        ttk.Label(body, wraplength=px(540), justify="left", foreground=ui.MUTED,
                  text="LocalOCR reads on this computer unless you choose otherwise. The other options send each "
                       "image to the service you pick.").pack(anchor="w", pady=(0, px(8)))
        self.choice = tk.StringVar(value=preselect or choice_id(app.cfg))
        for key, title, _note in CHOICES:
            ttk.Radiobutton(body, text=title, value=key, variable=self.choice, command=self._changed).pack(
                anchor="w", pady=1)
        # Only the chosen option's note: all eight made the window taller than a 1080p screen at 150 %.
        self.note = tk.StringVar()
        ttk.Label(body, textvariable=self.note, foreground=ui.MUTED, wraplength=px(540), justify="left").pack(
            anchor="w", pady=(px(6), 0))

        self.fields = ttk.Frame(body)
        self.key_var, self.url_var, self.model_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.key_label = ttk.Label(self.fields, text="API key")
        self.key_entry = ttk.Entry(self.fields, textvariable=self.key_var, show="\u2022", width=44)
        self.key_link = ttk.Button(self.fields, text="Get a key")
        self.url_label = ttk.Label(self.fields, text="Server address")
        self.url_entry = ttk.Entry(self.fields, textvariable=self.url_var, width=44)
        self.model_label = ttk.Label(self.fields, text="Model")
        self.model_box = ttk.Combobox(self.fields, textvariable=self.model_var, width=42)
        self.fields.columnconfigure(1, weight=1)

        self.check_btn = ttk.Button(body, text="Check", command=self.check)
        self.check_btn.pack(anchor="w", pady=(px(8), px(4)))
        self.status = tk.Text(body, height=5, width=70, wrap="word", relief="flat", padx=6, pady=4,
                              font="TkDefaultFont", background=background, highlightthickness=0, state="disabled")
        for tag, colour in (("ok", ui.GREEN), ("bad", ui.BAD), ("muted", ui.MUTED)):
            self.status.tag_configure(tag, foreground=colour)
        self.status.pack(fill="x")
        self.actions = ttk.Frame(body)
        self.actions.pack(fill="x", pady=(px(4), 0))
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(px(10), 0))
        self.use_btn = ttk.Button(footer, text="Use this", command=self.use)
        self.use_btn.pack(side="right")
        ttk.Button(footer, text="Not now", command=self.close).pack(side="right", padx=px(6))
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())
        self._changed()
        self._poll()
        if reason and self.choice.get() in subscription.NAMES:
            win.after(300, self.check)
        win.lift()
        win.focus_force()

    def select(self, choice):
        self.choice.set(choice)
        self._changed()
        self.win.lift()

    # ------------------------------------------------------------------ form
    def _say(self, text, tag=None):
        self.status.configure(state="normal")
        self.status.insert("end", text + "\n", tag)
        self.status.see("end")
        self.status.configure(state="disabled")

    def _clear(self):
        self.status.configure(state="normal")
        self.status.delete("1.0", "end")
        self.status.configure(state="disabled")
        for child in self.actions.winfo_children():
            child.destroy()

    def _changed(self):
        choice = self.choice.get()
        self.passed = None
        self.note.set(next(note for key, _title, note in CHOICES if key == choice))
        self._clear()
        for widget in self.fields.winfo_children():
            widget.grid_forget()
        if choice in api.PROVIDERS:
            preset = api.PROVIDERS[choice]
            same = self.app.cfg["api_provider"] == choice
            self.key_var.set(keystore.get(preset["key_name"]))
            self.model_var.set((same and self.app.cfg["api_model"]) or preset["model"])
            self.url_var.set(self.app.cfg["custom_base_url"] or api.PROVIDERS["custom"]["base_url"])
            self.model_box.configure(values=preset["models"])
            rows = [(self.key_label, self.key_entry), (self.model_label, self.model_box)]
            if choice == "custom":
                rows.insert(0, (self.url_label, self.url_entry))
            self.key_label.configure(text="API key (if it needs one)" if choice == "custom" else "API key")
            for n, (label, entry) in enumerate(rows):
                label.grid(row=n, column=0, sticky="w", padx=(0, px(8)), pady=2)
                entry.grid(row=n, column=1, sticky="ew", pady=2)
            if preset["key_url"]:
                self.key_link.configure(command=lambda: webbrowser.open(preset["key_url"]))
                self.key_link.grid(row=0, column=2, padx=(px(6), 0))
            self.fields.pack(fill="x", pady=(px(4), 0), before=self.check_btn)
        else:
            self.fields.pack_forget()
        local = choice == "local"
        self.check_btn.configure(state="disabled" if local else "normal")
        self.use_btn.configure(state="normal" if local else "disabled")
        if not local:
            self._say("Press Check: it reads a small test picture.", "muted")

    def _cfg_for(self, choice):
        cfg = dict(self.app.cfg, format="text", join_lines=False, fallback_local=False, online_timeout=60)
        if choice in api.PROVIDERS:
            preset = api.PROVIDERS[choice]
            model = self.model_var.get().strip()
            cfg.update(engine="api", api_provider=choice, api_model="" if model == preset["model"] else model)
            if choice == "custom":
                cfg["custom_base_url"] = self.url_var.get().strip()
        else:
            cfg.update(engine=choice)
        return cfg

    # ------------------------------------------------------------------ checking
    def check(self):
        choice = self.choice.get()
        self._clear()
        self.check_btn.configure(state="disabled")
        self.use_btn.configure(state="disabled")
        threading.Thread(target=self._run_check, args=(choice, self._cfg_for(choice), self.key_var.get().strip()),
                         daemon=True, name="setup-check").start()

    def _run_check(self, choice, cfg, key):
        try:
            if choice in api.PROVIDERS:
                if not key and choice != "custom":
                    self.q.put(("line", choice, "Paste an API key first.", "bad"))
                    return
                self.q.put(("line", choice, "Reading the test picture with %s\u2026" % api.model_name(cfg), "muted"))
                text = api.read(check_picture(), cfg, key)
                if EXPECT not in text:
                    self.q.put(("line", choice, "It answered, but misread the test picture: %r. This model may not "
                                                "read images." % text[:120], "bad"))
                    return
                self.q.put(("passed", choice, {"api_model": cfg["api_model"], "api_provider": choice, "engine": "api",
                                               "custom_base_url": cfg["custom_base_url"]}, key))
            else:
                report = subscription.diagnose(choice, cfg, check_picture(), EXPECT,
                                               lambda m: self.q.put(("line", choice, m, "muted")))
                self.q.put(("report", choice, report))
        except Exception as exc:
            self.q.put(("line", choice, "Failed: %s" % str(exc)[:300], "bad"))
        finally:
            self.q.put(("done", choice))

    def _poll(self):
        if not self.win.winfo_exists():
            return
        try:
            while True:
                event = self.q.get_nowait()
                if event[1] == self.choice.get():  # else: the user moved on while it was checking
                    self._handle(event)
                elif event[0] == "done" and self.choice.get() != "local":
                    self.check_btn.configure(state="normal")
        except queue.Empty:
            pass
        self.win.after(100, self._poll)

    def _handle(self, event):
        kind = event[0]
        if kind == "line":
            self._say(event[2], event[3])
        elif kind == "done":
            self.check_btn.configure(state="normal")
        elif kind == "passed":
            self.passed = (event[2], event[3])
            self._say("It works. Press Use this to switch to it.", "ok")
            self.use_btn.configure(state="normal")
        elif kind == "report":
            self._show_report(event[1], event[2])

    def _show_report(self, name, report):
        app_name = subscription.NAMES[name]

        def link(text):
            ttk.Button(self.actions, text=text,
                       command=lambda: webbrowser.open(subscription.INSTALL_URLS[name])).pack(side="left", padx=(0, px(6)))

        if not report:
            self._say("%s isn't installed on this computer." % app_name, "bad")
            self._say("Install it, sign in once, then press Check again.", "muted")
            link("How to install %s" % app_name)
            return
        for item in report:
            good = item["status"] == "ok"
            self._say("%s %s: %s" % ("\u2713" if good else "\u2717", item["label"], STATUS_TEXT[item["status"]]),
                      "ok" if good else "bad")
            if item["status"] == "error":
                self._say("   " + item["detail"], "muted")
        works = next((i for i in report if i["status"] == "ok"), None)
        if works:
            self._say("Press Use this to switch to it.", "ok")
            self.passed = ({"engine": name, name + "_path": works["label"]}, "")
            self.use_btn.configure(state="normal")
            return
        signed_out = next((i for i in report if i["status"] == "signed_out"), None)
        if signed_out:
            self._say("Sign in: a terminal opens; follow its prompts, close it, then press Check.", "muted")
            ttk.Button(self.actions, text="Sign in to %s" % app_name,
                       command=lambda: subscription.open_login(name, signed_out["prefix"])).pack(side="left", padx=(0, px(6)))
        link("How to install or update")

    # ------------------------------------------------------------------ finish
    def use(self):
        choice = self.choice.get()
        new = dict(self.app.cfg, setup_seen=True)
        if choice == "local":
            new["engine"] = "local"
        elif self.passed:
            changes, key = self.passed
            if key:
                keystore.set(api.PROVIDERS[choice]["key_name"], key)
            new.update(changes, verified=sorted(set(new["verified"]) | {choice}))
        else:
            return
        self.win.destroy()
        self.app.apply_settings(new)

    def close(self):
        self.win.destroy()
        if not self.app.cfg["setup_seen"]:
            self.app.apply_settings(dict(self.app.cfg, setup_seen=True))
