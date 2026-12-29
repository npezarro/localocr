import http.server
import io
import os
import threading

import pytest
from conftest import picture
from PIL import Image

from localocr import inputs
from localocr.inputs import InputError, Source


def one(source, **kw):
    return next(inputs.pages(source, **kw))


def test_folder_order_and_filter(tmp_path):
    for name in ("page10.png", "page2.png", ".hidden.png", "notes.txt"):
        picture("x", (40, 40)).save(tmp_path / name, "PNG")
    (tmp_path / "sub").mkdir()
    picture("x", (40, 40)).save(tmp_path / "sub" / "a.jpg")
    sources, problems = inputs.expand([str(tmp_path)])
    assert [s.name for s in sources] == ["page2.png", "page10.png", "a.jpg"] and not problems
    assert len(inputs.expand([str(tmp_path)], recursive=False)[0]) == 2


def test_problems_are_named(tmp_path):
    (tmp_path / "notes.txt").write_text("hello")
    picture("x", (40, 40)).save(tmp_path / "noext", "PNG")
    sources, problems = inputs.expand([str(tmp_path / "notes.txt"), str(tmp_path / "gone.png"), str(tmp_path / "noext"),
                                       str(tmp_path / "noext")])
    assert [s.name for s in sources] == ["noext"]
    assert "not an image" in problems[0] and "not found" in problems[1]


def test_phone_photo_is_turned_upright(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (80, 40)).save(tmp_path / "p.jpg", exif=exif)
    assert one(Source("p", "file", str(tmp_path / "p.jpg"))).image.size == (40, 80)


@pytest.mark.parametrize("ink,back", [("black", 255), ("white", 24)])
def test_transparent_background_keeps_contrast(ink, back):
    img = picture("Hello", (200, 100), fill=ink, back=(0, 0, 0, 0), mode="RGBA")
    assert inputs.normalise(img).getpixel((1, 1)) == (back,) * 3


def test_16_bit_scan_is_stretched():
    img = Image.new("I;16", (4, 1))
    for x, v in enumerate((1000, 20000, 40000, 60000)):
        img.putpixel((x, 0), v)
    out = [inputs.normalise(img).getpixel((x, 0))[0] for x in range(4)]
    assert out[0] == 0 and out[3] >= 254 and out == sorted(out)


def test_multipage_tiff_and_animated_gif(tmp_path):
    frames = [Image.new("RGB", (20 + n, 20), (n, 0, 0)) for n in range(3)]
    frames[0].save(tmp_path / "t.tif", save_all=True, append_images=frames[1:])
    pages = list(inputs.pages(Source("t", "file", str(tmp_path / "t.tif"))))
    assert [(p.number, p.total, p.image.width) for p in pages] == [(1, 3, 20), (2, 3, 21), (3, 3, 22)]
    assert [p.number for p in inputs.pages(Source("t", "file", str(tmp_path / "t.tif")), page_range="2-")] == [2, 3]
    gif = [Image.new("P", (20, 20), n) for n in range(3)]
    gif[0].save(tmp_path / "a.gif", save_all=True, append_images=gif[1:])
    assert len(list(inputs.pages(Source("a", "file", str(tmp_path / "a.gif"))))) == 1


def test_heic():
    path = os.path.join(os.path.dirname(__file__), "data", "photo.heic")
    assert one(Source("p", "file", path)).image.size == (400, 120)


def test_page_ranges():
    assert inputs.parse_page_range("1-3,7", 10) == [0, 1, 2, 6]
    assert inputs.parse_page_range("", 2) == [0, 1]
    assert inputs.parse_page_range("8-", 10) == [7, 8, 9]
    assert inputs.parse_page_range("2-99", 3) == [1, 2]
    for bad in ("x", "3-1", "0", "11"):
        with pytest.raises(InputError):
            inputs.parse_page_range(bad, 10)


def test_pdf_text_page_and_scanned_page(sample):
    source = Source("s", "file", sample("sample.pdf"))
    first, second = inputs.pages(source)
    assert "Invoice 1043" in first.text and first.image is None
    assert second.text is None and second.image.width > 1500
    assert all(p.text is None for p in inputs.pages(source, pdf_text="ocr"))
    assert inputs.count(source) == 2 and inputs.count(source, "auto") == 1


def test_scan_with_hidden_ocr_text_is_read_again(tmp_path):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    from reportlab.lib.utils import ImageReader

    c = canvas.Canvas(str(tmp_path / "s.pdf"), pagesize=(300, 300))
    c.drawString(20, 200, "Bad hidden text from an old scanner program")
    c.drawImage(ImageReader(picture("Real", (600, 600))), 0, 0, 300, 300)
    c.save()
    assert one(Source("s", "file", str(tmp_path / "s.pdf"))).text is None


def test_locked_and_damaged_files(tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.7 nonsense")
    (tmp_path / "bad.png").write_bytes(b"\x89PNG\r\n\x1a\nnonsense")
    whole = io.BytesIO()
    picture("x" * 30).save(whole, "PNG")
    (tmp_path / "cut.png").write_bytes(whole.getvalue()[:900])
    for name in ("bad.pdf", "bad.png", "cut.png"):
        with pytest.raises(InputError):
            list(inputs.pages(Source(name, "file", str(tmp_path / name))))
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    from reportlab.lib import pdfencrypt

    c = canvas.Canvas(str(tmp_path / "locked.pdf"), encrypt=pdfencrypt.StandardEncryption("secret"))
    c.drawString(10, 10, "x")
    c.save()
    with pytest.raises(InputError, match="password"):
        list(inputs.pages(Source("l", "file", str(tmp_path / "locked.pdf"))))


@pytest.fixture
def web(sample):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/missing.png":
                return self.send_error(404)
            html = self.path == "/page"
            with open(sample("check.png"), "rb") as f:
                body = b"<html></html>" if html else f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8" if html else "image/png")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % server.server_port
    server.shutdown()


def test_web_addresses(web):
    sources, _ = inputs.expand([web + "/pic.png?size=big"])
    assert sources[0].kind == "url" and inputs.url_name(sources[0].name) == "pic.png"
    assert one(sources[0]).image.size == (640, 200)
    for path, message in (("/page", "web page"), ("/missing.png", "download")):
        with pytest.raises(InputError, match=message):
            one(inputs.expand([web + path])[0][0])


def test_clipboard(monkeypatch, tmp_path):
    from PIL import ImageGrab

    picture("x", (40, 40)).save(tmp_path / "a.png")
    for grabbed, names in ((picture("x"), ["Clipboard image"]), ([str(tmp_path / "a.png")], ["a.png"]), (None, [])):
        monkeypatch.setattr(ImageGrab, "grabclipboard", lambda g=grabbed: g)
        sources, problems = inputs.from_clipboard()
        assert [s.name for s in sources] == names and bool(problems) == (not names)


def test_file_is_not_modified(tmp_path):
    picture("x").save(tmp_path / "a.png")
    before = (tmp_path / "a.png").read_bytes()
    list(inputs.pages(Source("a", "file", str(tmp_path / "a.png"))))
    assert (tmp_path / "a.png").read_bytes() == before and os.listdir(tmp_path) == ["a.png"]
