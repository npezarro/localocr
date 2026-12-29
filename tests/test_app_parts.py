"""Pipeline, output files, history, settings, hotkeys, watched folder."""
import json
import os
import stat
import sys
import threading
import time

import pytest
from conftest import picture

from localocr import config, hotkeys, inputs, keystore, output, pipeline, watch
from localocr.engines import local, subscription
from localocr.history import History
from localocr.result import Line, Page, join_pages


@pytest.fixture
def engines(monkeypatch):
    """Stand-ins: the local engine answers "local", Claude is whatever the test sets."""
    monkeypatch.setattr(local, "read", lambda _img, _cfg: Page("local", "fake local"))

    def claude(reader):
        monkeypatch.setattr(subscription, "read", lambda img, _name, _cfg: reader(img))
    return claude


def tiff(tmp_path, pages=6):
    from PIL import Image

    frames = [Image.new("RGB", (100 + n, 50)) for n in range(pages)]
    frames[0].save(tmp_path / "t.tif", save_all=True, append_images=frames[1:])
    return inputs.Source("t.tif", "file", str(tmp_path / "t.tif"))


def test_online_failure_falls_back_and_says_so(cfg, engines):
    def fail(_img):
        raise RuntimeError("usage limit reached")

    engines(fail)
    cfg["engine"] = "claude"
    source = inputs.Source("x", "snip", image=picture("x"))
    page = pipeline.read_source(source, cfg)[0]
    assert page.text == "local" and "usage limit" in page.note and "this computer" in page.note
    page = pipeline.read_source(source, dict(cfg, fallback_local=False))[0]
    assert page.text == "" and "usage limit" in page.error


def test_pages_stay_in_order_when_read_in_parallel(cfg, engines, tmp_path):
    running, most = [], []

    def slow(img):
        running.append(1)
        most.append(len(running))
        time.sleep(0.2 if img.width % 2 == 0 else 0.02)
        running.pop()
        return "w%d" % img.width

    engines(slow)
    seen = []
    pages = pipeline.read_source(tiff(tmp_path), dict(cfg, engine="claude"), on_page=lambda p, t: seen.append((p.number, t)))
    assert [p.text for p in pages] == ["w%d" % (100 + n) for n in range(6)]
    assert seen == [(n, 6) for n in range(1, 7)] and 1 < max(most) <= pipeline.ONLINE_AT_ONCE


def test_stop(cfg, engines, tmp_path):
    cancel, read = threading.Event(), []

    def reader(img):
        read.append(1)
        cancel.set()
        return "x"

    engines(reader)
    with pytest.raises(pipeline.Cancelled):
        pipeline.read_source(tiff(tmp_path, 12), dict(cfg, engine="claude"), cancel=cancel)
    assert len(read) < 12


def test_what_counts_as_online(cfg):
    assert not pipeline.is_online(cfg)
    assert pipeline.is_online(dict(cfg, engine="codex"))
    assert pipeline.is_online(dict(cfg, engine="api"))
    assert not pipeline.is_online(dict(cfg, engine="api", api_provider="custom"))


def test_confidence_only_when_the_engine_gives_one():
    box = [[0, 0], [1, 0], [1, 1], [0, 1]]
    assert Page("", "x", lines=[Line("ab", box, 0.5), Line("abcdef", box, 0.9)]).confidence == pytest.approx(0.8)
    assert Page("", "x", lines=[Line("ab", box)]).confidence is None
    assert join_pages([Page("a\n", ""), Page("", ""), Page("b", "")]) == "a\n\nb"


# ---------------------------------------------------------------------- output
def test_saving_never_replaces_your_own_files(cfg, tmp_path):
    source = inputs.Source("scan.pdf", "file", str(tmp_path / "scan.pdf"))
    assert output.auto_save_path(source, cfg) is None
    assert output.auto_save_path(source, dict(cfg, auto_save="beside")) == str(tmp_path / "scan.pdf.ocr.txt")
    path = output.auto_save_path(source, dict(cfg, auto_save="folder", save_folder=str(tmp_path / "out"), format="markdown"))
    assert path == str(tmp_path / "out" / "scan.pdf.ocr.md") and os.path.isdir(tmp_path / "out")
    assert output.auto_save_path(inputs.Source("s", "snip"), dict(cfg, auto_save="beside")) is None


def test_json():
    data = json.loads(output.render("a.png", [Page("héllo", "e", lines=[Line("héllo", [[0, 0]] * 4, 0.9)])], "json"))
    assert data["source"] == "a.png" and data["pages"][0]["lines"][0]["score"] == 0.9


# ---------------------------------------------------------------------- history + settings + keys
def test_history():
    h = History(3)
    h.clear()
    for n in range(5):
        h.add("f%d" % n, "text %d" % n, "e")
    assert [i["name"] for i in History(3).items] == ["f2", "f3", "f4"]
    h.delete(h.items[0]["id"])
    assert len(History(3).items) == 2
    with open(h.path, "a", encoding="utf-8") as f:
        f.write('{"broken')
    assert len(History(3).items) == 2


def test_settings_survive_a_bad_file():
    config.save(dict(config.DEFAULTS, pdf_dpi=300))
    assert config.load()["pdf_dpi"] == 300
    with open(config.config_path(), "w") as f:
        f.write('{"pdf_dpi": 150, "old_setting": 1}')
    assert config.load()["pdf_dpi"] == 150 and "old_setting" not in config.load()
    with open(config.config_path(), "w") as f:
        f.write("{oops")
    assert config.load() == config.DEFAULTS
    os.remove(config.config_path())


def test_keys_without_a_keychain():
    assert keystore.backend_name() is None
    assert keystore.set("openai_api_key", " sk-1 ") == "file" and keystore.get("openai_api_key") == "sk-1"
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(keystore._fallback_path()).st_mode) == 0o600
    keystore.set("openai_api_key", "")
    assert keystore.get("openai_api_key") == ""


# ---------------------------------------------------------------------- hotkeys
def test_hotkey_parsing():
    assert hotkeys.parse("Alt + Shift+S") == (frozenset({"alt", "shift"}), "s")
    assert hotkeys.parse("option+PrtSc") == (frozenset({"alt"}), "print_screen")
    assert hotkeys.parse("f8") == (frozenset(), "f8")
    for bad in ("", "s", "shift+s", "ctrl+alt", "ctrl+a+b", "ctrl+ü", "ctrl+f99"):
        with pytest.raises(ValueError):
            hotkeys.parse(bad)


def test_hotkey_codes():
    assert hotkeys.windows_code(*hotkeys.parse("alt+shift+s")) == (0x4005, 0x53)
    assert hotkeys.windows_code(*hotkeys.parse("ctrl+f12")) == (0x4002, 0x7B)
    assert hotkeys.mac_code(*hotkeys.parse("alt+shift+s")) == (0xA00, 1)
    assert hotkeys.mac_code(*hotkeys.parse("cmd+5")) == (0x100, 23)
    keys = [k for k in "abcdefghijklmnopqrstuvwxyz0123456789"] + ["f%d" % n for n in range(1, 21)]
    assert len({hotkeys._MAC_KEYS[k] for k in keys}) == len(keys)


# ---------------------------------------------------------------------- watched folder
def wait_for(check, seconds=5):
    end = time.time() + seconds
    while time.time() < end and not check():
        time.sleep(0.02)
    return check()


def test_watched_folder(tmp_path):
    (tmp_path / "old.png").write_bytes(b"old")
    got = []
    w = watch.Watcher(got.append, interval=0.4)  # longer than a slow disk takes between two writes
    w.start(str(tmp_path))
    assert wait_for(lambda: os.path.exists(w._state_path))
    with open(tmp_path / "new.png", "wb") as f:  # arrives slowly
        for _ in range(6):
            f.write(b"x" * 10)
            f.flush()
            os.fsync(f.fileno())
            time.sleep(0.03)
    (tmp_path / "notes.txt").write_text("not an image")
    assert wait_for(lambda: got)
    time.sleep(1)
    assert got == [str(tmp_path / "new.png")]
    w.stop()
    time.sleep(0.5)
    (tmp_path / "while-closed.png").write_bytes(b"y")
    again = []
    w2 = watch.Watcher(again.append, interval=0.05)
    w2.start(str(tmp_path))
    assert wait_for(lambda: again) and again == [str(tmp_path / "while-closed.png")]
    w2.stop()
    with pytest.raises(OSError):
        w2.start(str(tmp_path / "missing"))
