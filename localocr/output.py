"""Where the text goes: clipboard, the app you were in, or a file."""
import json
import os
import shutil
import subprocess
import sys
import time

from .result import join_pages

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"


def set_clipboard(text):
    if IS_MAC:
        # AppKit directly: pbcopy mangles non-ASCII when launched from Finder (no LANG).
        from AppKit import NSPasteboard, NSPasteboardTypeString

        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(text, NSPasteboardTypeString)
        return
    if not IS_WIN:
        # These stay running to serve the clipboard. pyperclip lets them inherit our output, so
        # `localocr x.png --copy | less` would never end.
        wayland = [["wl-copy"]] if os.environ.get("WAYLAND_DISPLAY") else []
        for command in wayland + [["xclip", "-selection", "clipboard"], ["xsel", "-ib"]]:
            if shutil.which(command[0]):
                subprocess.run(command, input=text.encode("utf-8"), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=True, timeout=10)
                return
    import pyperclip

    pyperclip.copy(text)


def get_clipboard():
    if IS_MAC:
        from AppKit import NSPasteboard, NSPasteboardTypeString

        return str(NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString) or "")
    import pyperclip

    return pyperclip.paste()


def foreground_window():
    if not IS_WIN:
        return None
    import ctypes

    ctypes.windll.user32.GetForegroundWindow.restype = ctypes.c_void_p
    return ctypes.windll.user32.GetForegroundWindow()


def paste_into(window):
    """Press the paste shortcut in the app that was in front. On Windows, make sure it is in
    front again first and give up (False) if it isn't: never type into the wrong window."""
    from pynput.keyboard import Controller, Key

    if IS_WIN:
        import ctypes

        user32 = ctypes.windll.user32
        if not window:
            return False
        user32.SetForegroundWindow(ctypes.c_void_p(window))
        time.sleep(0.12)
        if foreground_window() != window:
            return False
    keyboard = Controller()
    with keyboard.pressed(Key.cmd if IS_MAC else Key.ctrl):
        keyboard.press("v")
        keyboard.release("v")
    return True


# ---------------------------------------------------------------------- files
def render(name, pages, fmt):
    """fmt: "text", "markdown" or "json"."""
    if fmt == "json":
        return json.dumps({"source": name, "pages": [p.to_dict() for p in pages]}, ensure_ascii=False,
                          indent=2) + "\n"
    return join_pages(pages) + "\n"


def extension(fmt):
    return {"json": ".json", "markdown": ".md"}.get(fmt, ".txt")


def saved_name(source_name, fmt):
    """scan.pdf -> scan.pdf.ocr.txt: can't collide with a scan.txt you already have, nor with
    the result for a scan.png in the same folder."""
    return os.path.basename(source_name) + ".ocr" + extension(fmt)


def write(path, content):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.replace(tmp, path)
    return path


def auto_save_path(source, cfg, mode=None):
    """Where a file's text is saved, or None (off, or the source isn't a file)."""
    mode = mode or cfg.get("auto_save", "off")
    if source.kind != "file" or mode == "off":
        return None
    folder = os.path.dirname(source.path)
    if mode == "folder":
        folder = cfg.get("save_folder") or folder
        os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, saved_name(source.path, cfg.get("format", "text")))
