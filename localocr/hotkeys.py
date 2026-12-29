"""System-wide hotkeys.

Windows and macOS each have a call that registers a key combination with the system itself
(RegisterHotKey, Carbon RegisterEventHotKey). Unlike a keyboard hook, that needs no
permission, can't get stuck on a key release it never saw, and keeps the combination from
also reaching the app in front. Linux (running from source) uses pynput."""
import logging
import sys
import threading

log = logging.getLogger(__name__)
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

MODS = ("ctrl", "alt", "shift", "cmd")
ALIASES = {"control": "ctrl", "option": "alt", "opt": "alt", "win": "cmd", "windows": "cmd", "super": "cmd",
           "command": "cmd", "meta": "cmd", "return": "enter", "escape": "esc", "del": "delete", "ins": "insert",
           "pgup": "page_up", "pgdn": "page_down", "prtsc": "print_screen", "printscreen": "print_screen"}
NAMED = ("space", "enter", "tab", "esc", "backspace", "delete", "insert", "home", "end", "page_up", "page_down",
         "left", "right", "up", "down", "print_screen")


def parse(text):
    """'Alt+Shift+S' -> (frozenset({'alt', 'shift'}), 's'). Raises ValueError with a plain message."""
    mods, key = set(), None
    for raw in str(text).lower().replace(" ", "").split("+"):
        token = ALIASES.get(raw, raw)
        if not token:
            continue
        if token in MODS:
            mods.add(token)
        elif key is not None:
            raise ValueError("a hotkey has one ordinary key, e.g. alt+shift+s")
        elif (len(token) == 1 and token.isascii() and token.isalnum()) or token in NAMED or _fkey(token):
            key = token
        else:
            raise ValueError("%r isn't a key LocalOCR can use in a hotkey" % raw)
    if key is None:
        raise ValueError("add an ordinary key to the hotkey, e.g. alt+shift+s")
    if not (mods - {"shift"}) and not _fkey(key) and key != "print_screen":
        raise ValueError("add Ctrl, Alt or %s to the hotkey, or typing would trigger it" % ("Cmd" if IS_MAC else "Win"))
    return frozenset(mods), key


def _fkey(token):
    return token[:1] == "f" and token[1:].isdigit() and 1 <= int(token[1:]) <= 20


def pretty(text):
    try:
        mods, key = parse(text)
    except ValueError:
        return text
    names = {"ctrl": "Control" if IS_MAC else "Ctrl", "alt": "Option" if IS_MAC else "Alt", "shift": "Shift",
             "cmd": "Cmd" if IS_MAC else "Win"}
    return "+".join([names[m] for m in MODS if m in mods] + [key.replace("_", " ").title()])


class Hotkeys:
    """``set({"alt+shift+s": callback})`` replaces all registrations and returns
    {combo: problem} for those that could not be registered. Callbacks run on a background
    thread (macOS: the main thread), so they should only queue work."""

    def __init__(self):
        self._backend = (_Windows if IS_WIN else _Mac if IS_MAC else _Pynput)()

    def set(self, combos):
        problems, parsed = {}, []
        for text, callback in combos.items():
            if not text:
                continue
            try:
                parsed.append((text, parse(text), callback))
            except ValueError as exc:
                problems[text] = str(exc)
        try:
            problems.update(self._backend.set(parsed))
        except Exception as exc:
            log.exception("hotkeys")
            problems.update({text: "hotkeys aren't available (%s)" % exc for text, _p, _c in parsed})
        for text, problem in problems.items():
            log.warning("hotkey %s: %s", text, problem)
        return problems

    def stop(self):
        try:
            self._backend.set([])
        except Exception:
            log.exception("hotkeys stop")


# ---------------------------------------------------------------------- Windows
_WIN_VK = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08, "delete": 0x2E,
           "insert": 0x2D, "home": 0x24, "end": 0x23, "page_up": 0x21, "page_down": 0x22, "left": 0x25,
           "up": 0x26, "right": 0x27, "down": 0x28, "print_screen": 0x2C}


def windows_code(mods, key):
    """-> (RegisterHotKey modifier flags, virtual key)"""
    flags = sum({"alt": 1, "ctrl": 2, "shift": 4, "cmd": 8}[m] for m in mods) | 0x4000  # MOD_NOREPEAT
    if key in _WIN_VK:
        return flags, _WIN_VK[key]
    return flags, 0x6F + int(key[1:]) if _fkey(key) else ord(key.upper())


class _Windows:
    """RegisterHotKey delivers to the thread that registered, so one thread owns them all."""
    WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

    def __init__(self):
        self._thread = None
        self._thread_id = None

    def set(self, parsed):
        import ctypes

        if self._thread:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            self._thread.join(timeout=3)
            self._thread = None
        if not parsed:
            return {}
        ready, problems = threading.Event(), {}
        self._thread = threading.Thread(target=self._run, args=(parsed, problems, ready), daemon=True, name="hotkeys")
        self._thread.start()
        ready.wait(3)
        return problems

    def _run(self, parsed, problems, ready):
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # create this thread's message queue
        callbacks = {}
        for number, (text, (mods, key), callback) in enumerate(parsed, 1):
            flags, vk = windows_code(mods, key)
            if user32.RegisterHotKey(None, number, flags, vk):
                callbacks[number] = callback
            else:
                taken = ctypes.get_last_error() == 1409  # ERROR_HOTKEY_ALREADY_REGISTERED
                problems[text] = "another program already uses it" if taken else "Windows refused it"
        ready.set()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY and msg.wParam in callbacks:
                    try:
                        callbacks[msg.wParam]()
                    except Exception:
                        log.exception("hotkey callback")
        finally:
            for number in callbacks:
                user32.UnregisterHotKey(None, number)


# ---------------------------------------------------------------------- macOS
_MAC_KEYS = dict(zip("asdfhgzxcv", range(10)))
_MAC_KEYS.update({"b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20,
                  "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34,
                  "p": 35, "enter": 36, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46, "tab": 48, "space": 49,
                  "backspace": 51, "esc": 53, "f17": 64, "f18": 79, "f19": 80, "f20": 90, "f5": 96, "f6": 97,
                  "f7": 98, "f3": 99, "f8": 100, "f9": 101, "f11": 103, "f13": 105, "f16": 106, "f14": 107,
                  "f10": 109, "f12": 111, "f15": 113, "insert": 114, "home": 115, "page_up": 116, "delete": 117,
                  "f4": 118, "end": 119, "f2": 120, "page_down": 121, "f1": 122, "left": 123, "right": 124,
                  "down": 125, "up": 126})


def mac_code(mods, key):
    """-> (Carbon modifier flags, virtual key code)"""
    return sum({"cmd": 0x100, "shift": 0x200, "alt": 0x800, "ctrl": 0x1000}[m] for m in mods), _MAC_KEYS[key]


def _fourcc(text):
    return int.from_bytes(text.encode("ascii"), "big")


class _Mac:
    """Carbon events arrive through the app's own event loop, which Tk runs. Call from the main thread."""

    def __init__(self):
        self._carbon = None
        self._refs = []
        self._callbacks = {}

    def _setup(self):
        import ctypes
        import ctypes.util

        carbon = ctypes.CDLL(ctypes.util.find_library("Carbon") or
                             "/System/Library/Frameworks/Carbon.framework/Carbon")

        class EventTypeSpec(ctypes.Structure):
            _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

        class EventHotKeyID(ctypes.Structure):
            _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

        self._id_type = EventHotKeyID
        handler_type = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        carbon.GetEventDispatcherTarget.restype = ctypes.c_void_p
        carbon.InstallEventHandler.argtypes = [ctypes.c_void_p, handler_type, ctypes.c_ulong,
                                               ctypes.POINTER(EventTypeSpec), ctypes.c_void_p, ctypes.c_void_p]
        carbon.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, EventHotKeyID, ctypes.c_void_p,
                                               ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        carbon.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        carbon.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                             ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]

        def handler(_next, event, _data):
            hot = EventHotKeyID()
            carbon.GetEventParameter(event, _fourcc("----"), _fourcc("hkid"), None, ctypes.sizeof(hot), None,
                                     ctypes.byref(hot))
            callback = self._callbacks.get(hot.id)
            if callback:
                try:
                    callback()
                except Exception:
                    log.exception("hotkey callback")
            return 0

        self._handler = handler_type(handler)  # keep a reference: Carbon only holds the pointer
        spec = EventTypeSpec(_fourcc("keyb"), 5)  # kEventClassKeyboard, kEventHotKeyPressed
        status = carbon.InstallEventHandler(carbon.GetEventDispatcherTarget(), self._handler, 1,
                                            ctypes.byref(spec), None, None)
        if status:
            raise OSError("InstallEventHandler: %d" % status)
        self._carbon = carbon

    def set(self, parsed):
        import ctypes

        if self._carbon is None:
            if not parsed:
                return {}
            self._setup()
        for ref in self._refs:
            self._carbon.UnregisterEventHotKey(ref)
        self._refs, self._callbacks, problems = [], {}, {}
        for number, (text, (mods, key), callback) in enumerate(parsed, 1):
            if key not in _MAC_KEYS:
                problems[text] = "this key doesn't exist on a Mac"
                continue
            flags, code = mac_code(mods, key)
            ref = ctypes.c_void_p()
            status = self._carbon.RegisterEventHotKey(code, flags, self._id_type(_fourcc("LOCR"), number),
                                                      self._carbon.GetEventDispatcherTarget(), 0, ctypes.byref(ref))
            if status:
                problems[text] = "another program already uses it" if status == -9878 else "macOS error %d" % status
            else:
                self._refs.append(ref)
                self._callbacks[number] = callback
        return problems


# ---------------------------------------------------------------------- Linux
_X11_MODS = {0xFFE1: "shift", 0xFFE2: "shift", 0xFFE3: "ctrl", 0xFFE4: "ctrl", 0xFFE7: "alt", 0xFFE8: "alt",
             0xFFE9: "alt", 0xFFEA: "alt", 0xFFEB: "cmd", 0xFFEC: "cmd", 0xFE08: "alt"}


class _Pynput:
    """Own matching instead of pynput's GlobalHotKeys: with Shift held, X11 reports the Alt key as
    Meta, which GlobalHotKeys doesn't recognise as Alt."""

    def __init__(self):
        self._listener = None

    def set(self, parsed):
        if self._listener:
            self._listener.stop()
            self._listener = None
        if not parsed:
            return {}
        from pynput import keyboard

        callbacks = {combo: callback for _text, combo, callback in parsed}
        held, down = set(), set()  # modifiers and ordinary keys that are down

        def code(key):
            return getattr(getattr(key, "value", key), "vk", None) or key

        def name(key):
            if isinstance(key, keyboard.Key):
                return key.name
            key = listener.canonical(key)
            return (getattr(key, "char", None) or "").lower()

        def press(key):
            mod = _X11_MODS.get(code(key))
            if mod:
                held.add(mod)
                return
            key = name(key)
            if key and key not in down:
                down.add(key)
                callback = callbacks.get((frozenset(held), key))
                if callback:
                    callback()

        def release(key):
            mod = _X11_MODS.get(code(key))
            if mod:
                held.discard(mod)
                if not held:
                    down.clear()
            else:
                down.discard(name(key))

        listener = self._listener = keyboard.Listener(on_press=press, on_release=release)
        listener.start()
        return {}
