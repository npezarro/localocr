"""Finding, checking and installing a newer version."""
import hashlib
import http.server
import json
import os
import subprocess
import sys
import threading

import pytest

from localocr import update

FILE = b"new version" * 50_000


@pytest.fixture
def github(monkeypatch):
    release = {"tag_name": "v0.10.0", "body": "Better.", "html_url": "https://example.com/r", "assets": []}
    state = {"release": release, "status": 200}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state["agent"] = self.headers["User-Agent"]
            body = json.dumps(state["release"]).encode() if self.path == "/latest" else FILE
            self.send_response(state["status"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.path == "/f" and state.pop("drop", False):
                body = body[:len(body) // 2]
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/" % server.server_port
    monkeypatch.setenv("LOCALOCR_UPDATE_API", base + "latest")
    release["assets"].append({"name": "LocalOCR-windows-x64.zip", "size": len(FILE), "browser_download_url": base + "f",
                              "digest": "sha256:" + hashlib.sha256(FILE).hexdigest()})
    yield state
    server.shutdown()


def test_versions():
    assert update.parse("v0.10.2") == (0, 10, 2) > update.parse("0.9") == (0, 9, 0)
    assert update.parse("models-1") is None  # the models have a release of their own


def test_check(github, monkeypatch):
    monkeypatch.setattr(update, "install_kind", lambda: "portable")
    monkeypatch.setenv("LOCALOCR_PRETEND_VERSION", "0.9.9")
    info = update.check()
    assert info["available"] and info["latest"] == "0.10.0" and info["asset"]["name"] == "LocalOCR-windows-x64.zip"
    assert github["agent"] == "LocalOCR"  # no version, no computer details
    monkeypatch.setenv("LOCALOCR_PRETEND_VERSION", "0.10.0")
    assert not update.check()["available"]
    github["release"] = {"tag_name": "models-1"}
    with pytest.raises(update.UpdateError, match="which version"):
        update.check()
    github["status"] = 403
    with pytest.raises(update.UpdateError, match="in an hour"):
        update.check()


def test_download_is_checked(github, tmp_path):
    asset = github["release"]["assets"][0]
    seen = []
    path = update.download(asset, str(tmp_path), lambda done, total: seen.append(done / total))
    assert open(path, "rb").read() == FILE and seen[-1] == 1
    with pytest.raises(update.UpdateError, match="Nothing was installed"):
        update.download(dict(asset, digest="sha256:" + "0" * 64), str(tmp_path / "new"))
    assert os.listdir(tmp_path / "new") == []
    with pytest.raises(update.UpdateError, match="no checksum"):
        update.download(dict(asset, digest=None), str(tmp_path))


def test_a_dropped_download_is_tried_again(github, tmp_path):
    github["drop"], seen = True, []
    path = update.download(github["release"]["assets"][0], str(tmp_path), lambda done, total: seen.append(done / total))
    assert open(path, "rb").read() == FILE and seen[-1] == 1 and "drop" not in github
    assert os.listdir(tmp_path) == [os.path.basename(path)] and github["agent"] == "LocalOCR"


def test_running_from_source_points_at_the_page(github):
    info = update.check()
    assert info["kind"] == "source" and "source" in update.blocked(info)
    with pytest.raises(update.UpdateError, match="source"):
        update.apply(info)


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script")
@pytest.mark.parametrize("copy_works", [True, False])
def test_mac_swap_puts_the_old_app_back_if_copying_fails(tmp_path, copy_works):
    tools, new, app = tmp_path / "bin", tmp_path / "work dir" / "new", tmp_path / "it's here" / "LocalOCR.app"
    for folder, version in ((tools, None), (new, "new"), (app, "old")):
        folder.mkdir(parents=True)
        if version:
            (folder / "version").write_text(version)
    (tools / "ditto").write_text("#!/bin/sh\n" + ('cp -R "$1" "$2"\n' if copy_works else 'mkdir "$2"; exit 1\n'))
    (tools / "open").write_text('#!/bin/sh\necho "$1" > "%s/opened"\n' % tmp_path)
    for tool in tools.iterdir():
        tool.chmod(0o755)
    gone = subprocess.Popen(["true"])
    gone.wait()
    script = update.mac_script(str(new), str(app), gone.pid, str(tmp_path / "work dir"))
    subprocess.run(["/bin/sh", "-c", script], check=True, env={"PATH": "%s:/usr/bin:/bin" % tools}, timeout=30)
    assert (app / "version").read_text() == ("new" if copy_works else "old")
    assert (tmp_path / "opened").read_text().strip() == str(app)
    assert not (tmp_path / "work dir").exists() and os.listdir(app.parent) == ["LocalOCR.app"]


def test_windows_swap_leaves_your_files_alone():
    script = update.portable_script(r"C:\t\new\LocalOCR", r"D:\it's\LocalOCR", 1234, r"D:\it's\LocalOCR\LocalOCR.exe", r"C:\t")
    assert "-Id 1234" in script and "/MIR" not in script and "/PURGE" not in script
    assert "D:\\it''s\\LocalOCR" in script and "D:\\it's" not in script
