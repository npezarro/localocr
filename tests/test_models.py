"""Getting, removing and falling back between the models that read on this computer."""
import hashlib
import http.server
import os
import threading

import pytest
from conftest import picture

from localocr import cli, models, paths
from localocr.engines import local
from localocr.models_ui import differences


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """A tiny model store: two files, one server that counts what is asked for."""
    asked, bodies = [], {"/det.onnx": b"d" * 300_000, "/rec.onnx": b"r" * 500_000}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            body = bodies.get(self.path)
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(models, "URL", "http://127.0.0.1:%d/" % server.server_port)
    monkeypatch.setattr(paths, "models_dir", lambda: str(tmp_path))
    for file, body in (("det.onnx", bodies["/det.onnx"]), ("rec.onnx", bodies["/rec.onnx"])):
        monkeypatch.setitem(models.FILES, file, (len(body), hashlib.sha256(body).hexdigest()))
    both = models.Model("both", "Both", "", ("det.onnx", "rec.onnx"))
    reader = models.Model("reader", "Reader", "", (models.DETECTOR, "rec.onnx"))
    monkeypatch.setattr(models, "CATALOGUE", models.CATALOGUE + [both, reader])
    monkeypatch.setitem(models.MODELS, "both", both)
    monkeypatch.setitem(models.MODELS, "reader", reader)
    yield type("Shop", (), {"asked": asked, "bodies": bodies, "both": both, "reader": reader, "folder": tmp_path})
    server.shutdown()


def test_download_share_and_remove(shop):
    seen = []
    assert not shop.both.installed and shop.both.bytes == 800_000
    models.download("both", lambda done, total: seen.append((done, total)))
    assert shop.both.installed and shop.reader.installed and seen[-1] == (800_000, 800_000)
    models.download("reader")  # already here through the other one
    assert shop.asked == ["/det.onnx", "/rec.onnx"]
    models.remove("both")  # keeps the reader file the other model still uses
    assert os.listdir(shop.folder) == ["rec.onnx"] and shop.reader.installed and not shop.both.installed
    models.remove("reader")
    assert os.listdir(shop.folder) == []


def test_bad_or_missing_download_leaves_nothing(shop):
    shop.bodies["/rec.onnx"] = b"x" * 500_000
    with pytest.raises(models.ModelError, match="incomplete or changed"):
        models.download("reader")
    del shop.bodies["/rec.onnx"]
    with pytest.raises(models.ModelError, match="error 404"):
        models.download("reader")
    assert os.listdir(shop.folder) == [] and not shop.reader.installed


def test_stopping_a_download(shop):
    stop = threading.Event()
    with pytest.raises(models.Stopped):
        models.download("both", lambda *_: stop.set(), stop)
    assert os.listdir(shop.folder) == []


def test_half_a_file_does_not_count(shop):
    (shop.folder / "rec.onnx").write_bytes(b"r" * 1000)
    assert not shop.reader.installed


def test_reading_never_downloads(shop, cfg):
    page = local.read(picture("Total due 1204"), dict(cfg, local_model="reader"))
    assert page.text == "Total due 1204" and page.engine == "Standard" and "isn't downloaded" in page.note
    assert shop.asked == []


def test_catalogue_is_consistent():
    keys = [m.key for m in models.CATALOGUE]
    assert keys[0] == "standard" and len(set(keys)) == len(keys) == len({m.title for m in models.CATALOGUE})
    used = {f for m in models.CATALOGUE for f in m.files or ()} - set(models.BUNDLED)
    assert used == set(models.FILES)  # nothing published that no model uses, or the other way round
    assert all(os.path.exists(models.path(f)) for f in models.BUNDLED + (models.TURNED,))


def test_command_line(shop, capsys, sample):
    assert cli.main(["--get-model", "reader"]) == 0 and shop.reader.installed
    assert cli.main(["--list-models"]) == 0
    listed = capsys.readouterr().out
    assert "standard" in listed and "reader" in listed
    with pytest.raises(SystemExit, match="unknown local model"):
        cli.main([sample("check.png"), "--engine", "local", "--model", "nope"])
    models.remove("both"), models.remove("reader")
    with pytest.raises(SystemExit, match="--get-model reader"):
        cli.main([sample("check.png"), "--engine", "local", "--model", "reader"])


def test_differences():
    marks, lost = differences("Pay 48,250 by March 14", "Pay 48,260 by 14")
    assert ["Pay 48,260 by 14"[a:b] for a, b in marks] == ["48,260"] and lost == 1
    assert differences("same words", "same  words") == ([], 0)
