"""Everything LocalOCR can read, turned into page images.

A ``Source`` is one thing the user handed over (a file, a clipboard image, a screen snip, a
web address). ``pages(source)`` yields its pages lazily, so a 400-page PDF never sits in
memory at once."""
import io
import os
import re
import statistics
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from . import joining

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".webp", ".bmp", ".dib", ".gif", ".tif", ".tiff",
              ".heic", ".heif", ".avif", ".ico", ".ppm", ".pgm", ".pbm", ".jp2"}
PDF_EXTS = {".pdf"}
EXTS = IMAGE_EXTS | PDF_EXTS
MAX_DOWNLOAD = 200 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 400_000_000  # large scans are normal here; Pillow still refuses 2x this

pdf_lock = threading.RLock()  # PDFium is not thread-safe
_heif_ready = False


class InputError(RuntimeError):
    """A problem with what was handed over, worded for the user."""


@dataclass
class Source:
    name: str
    kind: str = "file"  # file | clipboard | snip | url | stdin
    path: str = ""
    data: bytes = None
    image: Image.Image = None


@dataclass
class PageImage:
    number: int
    total: int
    image: Image.Image = None  # None when ``text`` is all we need
    text: str = None  # the page's own text (PDFs), when it's good enough to use as is
    joined: str = None  # the same with wrapped lines joined


def is_url(text):
    return str(text).lower().startswith(("http://", "https://"))


def expand(items, recursive=True):
    """Paths, folders and web addresses -> (sources, problems)."""
    sources, problems, seen = [], [], set()

    def add(path):
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            sources.append(Source(os.path.basename(path), "file", os.path.abspath(path)))

    for item in items:
        item = str(item)
        if is_url(item):
            sources.append(Source(item, "url", item))
        elif os.path.isdir(item):
            found = list(walk(item, recursive))
            for path in found:
                add(path)
            if not found:
                problems.append("%s: no images or PDFs in this folder" % item)
        elif os.path.isfile(item):
            if os.path.splitext(item)[1].lower() in EXTS or _sniff(item):
                add(item)
            else:
                problems.append("%s: not an image or a PDF" % os.path.basename(item))
        else:
            problems.append("%s: not found" % item)
    return sources, problems


def walk(folder, recursive=True):
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")) if recursive else []
        for name in sorted(files, key=natural):
            if os.path.splitext(name)[1].lower() in EXTS and not name.startswith("."):
                yield os.path.join(root, name)


def natural(name):
    """page2 before page10, and scan.jpg before scan (1).jpg."""
    stem, end = os.path.splitext(name)
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.split(r"(\d+)", stem) if p], end.lower()


def _sniff(path):
    """Files without a usable extension: look at the first bytes."""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return False
    return (head.startswith((b"%PDF", b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"II*\0", b"MM\0*"))
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP") or head[4:8] == b"ftyp")


def parse_page_range(text, total):
    """'1-3,7' -> [0, 1, 2, 6]. Blank = every page."""
    if not text:
        return list(range(total))
    picked = []
    for part in str(text).replace(" ", "").split(","):
        if not part:
            continue
        first, dash, last = part.partition("-")
        try:
            a = int(first) if first else 1
            b = (int(last) if last else total) if dash else a
        except ValueError:
            raise InputError("can't read the page range %r (use something like 1-3,7)" % text)
        if a < 1 or b < a:
            raise InputError("can't read the page range %r (use something like 1-3,7)" % text)
        picked.extend(i for i in range(a - 1, min(b, total)) if i not in picked)
    if not picked:
        raise InputError("no such page: the document has %d page%s" % (total, "s" * (total != 1)))
    return picked


# ---------------------------------------------------------------------- pages
def _blob(source):
    if source.data is not None:
        return source.data
    if source.kind == "url":
        source.data = download(source.path)
        return source.data
    return None


def _looks_pdf(source, data):
    if data is not None:
        return b"%PDF" in data[:1024]
    try:
        with open(source.path, "rb") as f:
            return b"%PDF" in f.read(1024)
    except OSError as exc:
        raise InputError("can't open it: %s" % (exc.strerror or exc))


def is_pdf(source):
    return source.image is None and _looks_pdf(source, _blob(source))


def open_pdf(source):
    return _open_pdf(source, _blob(source))


def count(source, pdf_text="ocr"):
    """Number of pages that have to be read as pictures, without rendering them."""
    if source.image is not None:
        return 1
    data = _blob(source)
    if _looks_pdf(source, data):
        with pdf_lock:
            doc = _open_pdf(source, data)
            try:
                if pdf_text != "auto":
                    return len(doc)
                need = 0
                for n in range(len(doc)):
                    page = doc[n]
                    need += _own_text(page) is None
                    page.close()
                return need
            finally:
                doc.close()
    with _open_image(source, data) as img:
        return _frames(img)


def pages(source, dpi=200, pdf_text="auto", page_range=""):
    """Yield PageImage for each page."""
    if source.image is not None:
        yield PageImage(1, 1, normalise(source.image))
        return
    data = _blob(source)
    if _looks_pdf(source, data):
        yield from _pdf_pages(source, data, dpi, pdf_text, page_range)
        return
    with _open_image(source, data) as img:
        total = _frames(img)
        for n in parse_page_range(page_range, total):
            try:
                img.seek(n)
                page = normalise(img)
            except (OSError, SyntaxError, ValueError) as exc:
                raise InputError("the image is damaged or cut short (%s)" % exc)
            yield PageImage(n + 1, total, page)


def _open_image(source, data):
    _enable_heif()
    try:
        return Image.open(io.BytesIO(data) if data is not None else source.path)
    except Image.DecompressionBombError:
        raise InputError("this image is too large to read safely")
    except UnidentifiedImageError:
        raise InputError("not an image LocalOCR can open, or the file is damaged")
    except (OSError, SyntaxError, ValueError) as exc:
        raise InputError("can't open this image (%s)" % str(exc)[:120])


def _frames(img):
    """Multi-page TIFFs have pages. An animated GIF/WebP is one picture: read its first frame."""
    return getattr(img, "n_frames", 1) if img.format == "TIFF" else 1


def _enable_heif():
    global _heif_ready
    if not _heif_ready:
        _heif_ready = True
        try:
            import pi_heif

            pi_heif.register_heif_opener()
        except Exception:
            pass  # HEIC photos then fail with a clear "can't open" message


def normalise(img):
    """Upright RGB on white: phone photos carry their rotation in EXIF, and dark text on a
    transparent background would otherwise turn into black on black."""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        img = img.convert("RGBA")
        page = Image.new("RGBA", img.size, _backdrop(img))
        page.alpha_composite(img)
        return page.convert("RGB")
    if img.mode.startswith("I") or img.mode == "F":  # 16-bit / float scans: stretch to 8-bit
        lo, hi = img.convert("F").getextrema()
        scale = 255.0 / ((hi - lo) or 1.0)
        return img.convert("F").point(lambda v: v * scale - lo * scale).convert("L").convert("RGB")
    return img.convert("RGB")


def _backdrop(img):
    """White, unless the visible pixels are themselves light (white text on transparent)."""
    alpha = img.getchannel("A")
    if alpha.getextrema()[0] == 255:
        return (255, 255, 255, 255)
    from PIL import ImageStat

    mask = alpha.point(lambda v: 255 if v > 128 else 0)
    if not mask.getbbox():
        return (255, 255, 255, 255)
    light = ImageStat.Stat(img.convert("L"), mask).mean[0] > 170
    return (24, 24, 24, 255) if light else (255, 255, 255, 255)


# ---------------------------------------------------------------------- PDF
def _open_pdf(source, data):
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(data if data is not None else source.path)
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise InputError("this PDF is password-protected; save an unlocked copy first")
        raise InputError("this PDF is damaged and can't be opened")


def _pdf_pages(source, data, dpi, pdf_text, page_range):
    with pdf_lock:
        doc = _open_pdf(source, data)
    try:
        total = len(doc)
        for n in parse_page_range(page_range, total):
            with pdf_lock:
                page = doc[n]
                try:
                    text = _own_text(page) if pdf_text == "auto" else None
                    if text is not None:
                        out = PageImage(n + 1, total, None, text, _own_text_joined(page, text))
                    else:
                        # Never render past ~40 megapixels (posters, plans).
                        w, h = page.get_size()
                        scale = min(dpi / 72.0, (40e6 / max(1.0, w * h)) ** 0.5)
                        out = PageImage(n + 1, total, page.render(scale=scale).to_pil().convert("RGB"))
                finally:
                    page.close()
            yield out
    finally:
        with pdf_lock:
            doc.close()


def _own_text(page):
    """The text stored in a PDF page, or None when the page has to be read as a picture:
    no text, text that decodes to garbage, or a scan (a picture covering the page, whose
    hidden text is some other program's OCR)."""
    import pypdfium2.raw as raw

    textpage = page.get_textpage()
    try:
        text = textpage.get_text_bounded().replace("\r\n", "\n").replace("\r", "\n")
    finally:
        textpage.close()
    solid = [c for c in text if not c.isspace()]
    if len(solid) < 12:
        return None
    bad = sum(1 for c in solid if c in "\ufffd\ufffe\uffff" or ord(c) < 32 or 0xE000 <= ord(c) <= 0xF8FF)
    if bad > 0.05 * len(solid):
        return None
    w, h = page.get_size()
    covered = 0.0
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=3):
        x0, y0, x1, y1 = obj.get_bounds() if hasattr(obj, "get_bounds") else obj.get_pos()
        covered += max(0.0, min(x1, w) - max(x0, 0.0)) * max(0.0, min(y1, h) - max(y0, 0.0))
    if covered > 0.5 * w * h:
        return None
    return text.replace("\ufffe", "").strip()


def _own_text_joined(page, text):
    """The same text with wrapped lines joined, using where each line sits on the page."""
    textpage = page.get_textpage()
    try:
        chars = textpage.get_text_range()
        same = chars.replace("\r\n", "\n").replace("\r", "\n").replace("\ufffe", "").strip() == text
        if not same or len(chars) != textpage.count_chars():  # positions wouldn't match the text
            return joining.join_plain(text)
        blocks, last = [], None
        for match in re.finditer(r"[^\r\n]+", chars):
            line = match.group().replace("\ufffe", "").strip()
            if not line:
                continue
            boxes = [textpage.get_charbox(match.start() + n, loose=True)
                     for n, c in enumerate(match.group()) if not c.isspace() and c != "\ufffe"]
            h = statistics.median(b[3] - b[1] for b in boxes) or 1.0
            spaces = [b[0] - a[2] for a, b in zip(boxes, boxes[1:]) if b[0] - a[2] > 0.1 * h]
            row = joining.Row(line, min(b[0] for b in boxes), max(b[2] for b in boxes), h,
                              joining.wide_gaps(spaces, h))
            top, bottom = -max(b[3] for b in boxes), -min(b[1] for b in boxes)  # PDF pages count upwards
            if last is None or top < last - h:  # higher up again: the next column
                blocks.append(([], [], []))
            for values, value in zip(blocks[-1], (row, top, bottom)):
                values.append(value)
            last = top
    finally:
        textpage.close()
    return joining.join([(rows, joining.gaps_to_breaks(tops, bottoms, [r.h for r in rows]))
                         for rows, tops, bottoms in blocks])


# ---------------------------------------------------------------------- web + clipboard
def download(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (LocalOCR)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read(MAX_DOWNLOAD + 1)
            kind = resp.headers.get_content_type()
    except (OSError, ValueError) as exc:
        raise InputError("couldn't download it: %s" % getattr(exc, "reason", exc))
    if len(data) > MAX_DOWNLOAD:
        raise InputError("the file is larger than %d MB" % (MAX_DOWNLOAD // 1024 // 1024))
    if kind == "text/html":
        raise InputError("that address is a web page, not an image or PDF; use the address of the file itself")
    return data


def url_name(url):
    return os.path.basename(urllib.parse.urlparse(url).path) or url


def from_clipboard():
    """The image, or image files, on the clipboard -> (sources, problems)."""
    from PIL import ImageGrab

    try:
        grabbed = ImageGrab.grabclipboard()
    except UnidentifiedImageError:  # Linux: something else is on it
        grabbed = None
    except (OSError, NotImplementedError) as exc:
        raise InputError("couldn't read the clipboard (%s)" % str(exc)[:120])
    if isinstance(grabbed, Image.Image):
        grabbed.load()
        return [Source("Clipboard image", "clipboard", image=grabbed)], []
    if isinstance(grabbed, list) and grabbed:
        return expand(grabbed)
    return [], ["There's no image on the clipboard. Copy a picture or an image file first."]
