"""Watched folder: images and PDFs that arrive in it are read and saved as text next to them.

Files already there when watching is turned on are left alone. What has been handled is
remembered (data/watched.json), so files that arrive while LocalOCR is closed are picked up
at the next start, and nothing is read twice."""
import json
import logging
import os
import threading

from . import inputs, paths

log = logging.getLogger(__name__)
INTERVAL = 2.0


class Watcher:
    def __init__(self, on_file, interval=INTERVAL):
        self.on_file = on_file
        self.interval = interval
        self.folder = None
        self._stop = None
        self._state_path = os.path.join(paths.data_dir(), "watched.json")

    def _load(self, folder):
        """{path: [size, mtime]} already handled, or None if this folder wasn't watched before."""
        try:
            with open(self._state_path, encoding="utf-8") as f:
                state = json.load(f)
            return state["seen"] if state.get("folder") == folder else None
        except (OSError, ValueError, KeyError, AttributeError):
            return None

    def _save(self, folder, seen):
        tmp = self._state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"folder": folder, "seen": seen}, f)
        os.replace(tmp, self._state_path)

    @staticmethod
    def _scan(folder):
        found = {}
        for path in inputs.walk(folder, recursive=False):
            try:
                st = os.stat(path)
            except OSError:
                continue
            found[path] = [st.st_size, st.st_mtime]
        return found

    def start(self, folder):
        """(Re)start on ``folder``; blank stops. Raises OSError if the folder can't be read."""
        self.stop()
        if not folder:
            return
        folder = os.path.abspath(folder)
        os.listdir(folder)  # fail here, where the caller can say so
        self.folder = folder
        self._stop = threading.Event()
        threading.Thread(target=self._run, args=(folder, self._stop), daemon=True, name="watch").start()

    def stop(self):
        if self._stop:
            self._stop.set()
        self._stop, self.folder = None, None

    def _run(self, folder, stop):
        seen = self._load(folder)
        if seen is None:
            seen = self._scan(folder)
            self._save(folder, seen)
        pending = {}
        while not stop.wait(self.interval):
            try:
                now = self._scan(folder)
                ready = []
                for path, stamp in now.items():
                    if seen.get(path) == stamp:
                        pending.pop(path, None)
                    elif stamp[0] > 0 and pending.get(path) == stamp:  # unchanged since last look: complete
                        ready.append(path)
                    else:
                        pending[path] = stamp
                gone = [p for p in seen if p not in now]
                for path in gone:
                    del seen[path]
                for path in ready:
                    seen[path] = pending.pop(path)
                if ready or gone:
                    self._save(folder, seen)
                for path in ready:
                    if not stop.is_set():
                        self.on_file(path)
            except OSError as exc:  # unplugged drive, folder renamed: keep looking
                log.warning("watched folder: %s", exc)
            except Exception:
                log.exception("watched folder")
