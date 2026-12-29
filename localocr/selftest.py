"""Headless checks CI runs on every packaged build. JSON goes to --out (the Windows app has no
console); exit code 1 on failure.

--selftest   the local engine reads the samples with the network cut off, plus PDF, layout,
             clipboard, keychain, HTTPS and hotkey registration
--smoke-ui   the real window: reads a file, saves settings, tries the models and the Paralegal, then
             snips a picture off the screen with the hotkey and the mouse"""
import json
import os
import platform
import sys
import time
import traceback

from . import __version__, config, inputs, llm, models, output, paths, pipeline


def sample(name):
    return os.path.join(paths.bundle_dir(), "samples", name)


class _Offline:
    """Any attempt to connect to another computer inside this block fails, and is counted.
    (Python's event loop, used for Windows OCR, opens a pair of loopback sockets for itself.)"""

    def __enter__(self):
        import socket

        self.attempts, self._socket, self._connect = [], socket.socket, socket.socket.connect

        def refuse(sock, address):
            if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
                return self._connect(sock, address)
            self.attempts.append(str(address))
            raise OSError("network blocked by the self-test")

        socket.socket.connect = refuse
        return self

    def __exit__(self, *_exc):
        self._socket.connect = self._connect


def _try(fn):
    try:
        return fn()
    except Exception as exc:
        return "unavailable: %s" % str(exc)[:200]


def _write(result, out):
    payload = json.dumps(result, indent=2, ensure_ascii=False)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(payload)
    if sys.stdout:
        print(payload.encode("ascii", "replace").decode())
    return 0 if result["ok"] else 1


def run(argv):
    import faulthandler

    if sys.stderr:
        faulthandler.dump_traceback_later(300, exit=True)  # CI: show where a hang is, then fail
    args = dict(zip(argv[::2], argv[1::2]))
    model = args.get("--model", "standard")  # downloaded first, if it isn't here
    cfg = dict(config.DEFAULTS, local_model=model)
    result = {"version": __version__, "platform": platform.platform(), "machine": platform.machine(),
              "model": model, "data_dir": paths.data_dir(), "ok": False}
    try:
        def read(name, **extra):
            source = inputs.Source(name, "file", sample(name))
            return pipeline.read_source(source, dict(cfg, **extra))

        models.download(model)
        with _Offline() as net:
            page = read("check.png")[0]
            pdf = read("sample.pdf")
        result["connections_while_reading"] = net.attempts
        result["text"], result["seconds"] = page.text, round(page.seconds, 2)
        result["confidence"] = page.confidence
        result["error"] = page.error
        result["pdf"] = [{"engine": p.engine, "text": p.text[:300], "error": p.error} for p in pdf]
        checks = {
            "reads the picture": "4827" in page.text,
            "PDF text page": "stored in the PDF" in pdf[0].engine and "Invoice 1043" in pdf[0].text,
            "PDF scanned page": "stored" not in pdf[1].engine and "Delivery note" in pdf[1].text,
            "stays offline": not result["connections_while_reading"],
            "used the model asked for": page.engine == models.get(model).title,
        }

        def clipboard():
            output.set_clipboard(page.text)
            return output.get_clipboard().replace("\r\n", "\n") == page.text

        def https():
            import urllib.request

            with urllib.request.urlopen("https://github.com", timeout=20) as resp:
                return "ok %d" % resp.status

        def hotkey():
            from . import hotkeys

            keys = hotkeys.Hotkeys()
            problems = keys.set({"ctrl+alt+shift+f11": lambda: None})
            keys.stop()
            return "ok" if not problems else str(problems)

        def heic():
            import pi_heif

            return "ok" if pi_heif.libheif_version() else "?"

        def sdk():
            import anthropic

            return "ok " + anthropic.__version__

        def subscriptions():
            from .engines import subscription

            return {n: len(subscription.candidates(n)) for n in subscription.NAMES}

        from . import keystore

        result.update(clipboard=_try(clipboard), https=_try(https), hotkey=_try(hotkey), heic=_try(heic),
                      anthropic_sdk=_try(sdk), subscriptions=_try(subscriptions),
                      keychain=keystore.backend_name() or "none (secrets.json)")
        if sys.platform in ("win32", "darwin"):
            checks["clipboard"] = result["clipboard"] is True
            checks["hotkey"] = result["hotkey"] == "ok"
            checks["https"] = str(result["https"]).startswith("ok")
        checks["heic"] = result["heic"] == "ok"
        checks["anthropic sdk"] = str(result["anthropic_sdk"]).startswith("ok")
        result["checks"] = checks
        result["ok"] = all(checks.values())
    except Exception:
        result["error"] = traceback.format_exc()
    return _write(result, args.get("--out"))


def smoke_ui(app, out):
    """Runs inside the app's own event loop, then ends the process. Screenshots go next to ``out``."""
    result = {"version": __version__, "ok": False, "drag_and_drop": app.can_drop,
              "hotkey_problems": app.hotkey_problems}
    script = _smoke_script(app, result, os.path.splitext(out)[0])

    def step():
        try:
            app.root.after(int(1000 * next(script)), step)
            return
        except StopIteration:
            result["ok"] = all(result["checks"].values())
        except Exception:
            result["error"] = traceback.format_exc()
        code = _write(result, out)
        if sys.stdout:
            sys.stdout.flush()
        os._exit(code)

    step()


def _smoke_script(app, result, shots):
    """Each ``yield`` hands control back to the window for that many seconds."""
    from . import screen

    checks = result["checks"] = {}

    def last_job():
        return list(app.jobs.values())[-1] if app.jobs else None

    def shot(name):
        app.root.update()
        try:
            screen.grab_all().save("%s-%s.png" % (shots, name))
            return "ok"
        except Exception as exc:
            return "failed: %s" % exc

    app.add([sample("check.png")])
    for _ in range(300):
        yield 0.3
        if last_job().finished:
            break
    if app.setup_dialog and app.setup_dialog.win.winfo_exists():  # the first start's question, in the way of the pictures
        app.setup_dialog.win.destroy()
    checks["reads a file"] = "4827" in app.text.get("1.0", "end-1c")
    checks["history"] = len(app.history.items) >= 1
    result["status"], result["window"] = app.status_var.get(), [app.root.winfo_width(), app.root.winfo_height()]
    result["screenshot"] = shot("read")
    checks["screenshot"] = result["screenshot"] == "ok"
    app.nb.select(app.settings_tab)
    app.settings.vars["history_limit"].set("321")
    yield 0.5
    shot("settings")
    checks["settings save"] = bool(app.settings.save()) and config.load()["history_limit"] == 321
    app.nb.select(0)
    app.open_setup("openai")
    yield 0.7
    shot("setup")
    app.setup_dialog.win.destroy()

    yield from _models_script(app, result, checks, shot)
    if llm.supported():
        yield from _paralegal_script(app, result, checks, shot)
    if sys.platform != "darwin":  # macOS uses its own snipping tool, which a script can't drive
        yield from _snip_script(app, result, checks, last_job, shot)
    app.pill.message("Copied 3 words")
    yield 0.3


def _models_script(app, result, checks, shot):
    """Download the smallest model for real, compare it with the others, switch to it, delete it."""
    app.open_models()
    window = app.models_window
    window.tree.selection_set("fast")
    yield 0.3
    window.act()
    for _ in range(300):
        yield 0.2
        if not window.waiting:
            break
    checks["downloads a model"] = models.get("fast").installed
    result["models"] = {"download": window.said.get()}
    window.compare()
    for _ in range(300):
        yield 0.2
        if not window.trying:
            break
    result["models"]["read"] = {k: [p.text, round(p.seconds, 2)] for k, p in window.results.items()}
    checks["compares models"] = (set(window.results) == {m.key for m in models.installed()}
                                 and all("4827" in p.text for p in window.results.values()))
    shot("models")
    window.act()
    checks["switches model"] = app.cfg["local_model"] == "fast" and app.model_var.get() == "Fast"
    app.use_model("standard")
    window.close()
    models.remove("fast")
    checks["removes a model"] = not models.get("fast").installed


def _paralegal_script(app, result, checks, shot):
    """Get the smallest language model for real and have it organize the samples."""
    tab, key = app.paralegal, min(llm.CATALOGUE, key=lambda m: m.bytes).key
    app.nb.select(app.case_tab)
    app.cfg["paralegal_model"] = key
    tab.folder.set(os.path.join(paths.data_dir(), "smoke"))
    tab.words.set("total")
    tab.add([sample(name) for name in ("check.png", "receipt.jpg", "sample.pdf")])
    result["paralegal"] = notes = {}
    yield 0.3

    def wait(seconds):
        for _ in range(seconds):
            yield 1
            if not tab.busy:
                return
    if not llm.ready(key):
        tab.get_model(ask=False)
        yield from wait(600)
        notes["download"] = tab.said.get()
    checks["gets a language model"] = llm.ready(key)
    start = time.monotonic()
    tab.start()
    yield from wait(900)
    notes.update(said=tab.said.get(), seconds=round(time.monotonic() - start), folder=[
        os.path.relpath(os.path.join(d, f), tab.case_folder()) for d, _dirs, files in os.walk(tab.case_folder()) for f in files])
    notes["documents"] = [[i.name, i.doc.type, i.doc.title, i.doc.note or i.doc.error, len(i.doc.findings)]
                          for i in tab.items if i.doc]
    checks["organizes a case"] = bool(tab.done_folder) and not any(i.doc.note or i.doc.error for i in tab.items)
    notes["log"] = _tail(os.path.join(paths.data_dir(), "llm.log"))
    shot("paralegal")
    app.nb.select(0)


def _tail(path, lines=12):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()[-lines:]
    except OSError as exc:
        return [str(exc)]


def _snip_script(app, result, checks, last_job, shot):
    """The main use, for real: press the hotkey, drag a box over a picture, get its text."""
    import tkinter as tk

    from PIL import ImageTk
    from pynput.keyboard import Controller, Key
    from pynput.mouse import Button
    from pynput.mouse import Controller as Mouse

    from .setup_ui import check_picture

    picture = tk.Toplevel(app.root)
    picture.overrideredirect(True)
    picture.geometry("640x200+60+60")
    photo = ImageTk.PhotoImage(check_picture(), master=picture)
    tk.Label(picture, image=photo, borderwidth=0).pack()
    picture.attributes("-topmost", True)
    yield 0.7
    before, keys, mouse = len(app.jobs), Controller(), Mouse()
    if sys.platform == "win32":
        for key in (Key.alt, Key.shift, "s"):
            keys.press(key)
        for key in ("s", Key.shift, Key.alt):
            keys.release(key)
    else:
        app.ui_q.put(("snip",))  # pynput sends letters in a way other listeners don't see on X11
    for _ in range(30):
        yield 0.2
        if app.snipping:
            break
    checks["hotkey opens the overlay"] = app.snipping
    if not app.snipping:
        return
    yield 0.7
    mouse.position = (70, 70)
    yield 0.2
    mouse.press(Button.left)
    for n in range(1, 11):
        yield 0.04
        mouse.position = (70 + 60 * n, 70 + 18 * n)
    yield 0.2
    shot("snip")
    mouse.release(Button.left)
    for _ in range(100):
        yield 0.2
        if len(app.jobs) > before and last_job().finished:
            break
    job = last_job()
    result["snip"] = {"text": job.text, "size": list(job.source.image.size) if job.source.image else None,
                      "status": app.status_var.get()}
    checks["snip"] = len(app.jobs) > before and "4827" in job.text
    checks["snip copied"] = _try(lambda: "4827" in output.get_clipboard())
    yield 0.2
    shot("pill")
    picture.destroy()
