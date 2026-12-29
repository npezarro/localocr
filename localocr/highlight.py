"""Find words of a page's text on the page itself, and write a PDF with them marked.

A PDF keeps its pages as they are and gets ordinary highlight notes, which any PDF reader shows and
can remove. Pictures become a PDF with one marked page each; the originals are never changed."""
import ctypes

from . import inputs

COLOURS = {"key": (255, 221, 51), "word": (120, 220, 255)}  # picked by the model; asked for by the user


def _kept(ch):
    """Characters that survive joining lines: not spaces, and not hyphens that may have been removed."""
    return not ch.isspace() and ch not in "-\u00ad\ufffe"


class Locator:
    """``glyphs``: [(character, line number, box)] in reading order; a box is four corners."""

    def __init__(self, text, glyphs):
        self.glyphs = [g for g in glyphs if _kept(g[0])]
        self.before, count = [], 0  # for each position in the text, how many kept characters precede it
        for ch in text:
            self.before.append(count)
            count += _kept(ch)
        self.before.append(count)
        self.text = text
        self.letters = "".join(g[0] for g in self.glyphs)
        self.aligned = self.letters == "".join(c for c in text if _kept(c))

    def boxes(self, start, end):
        """One box per line that text[start:end] touches."""
        a, b = self.before[start], self.before[end]
        if not self.aligned:
            wanted = "".join(c for c in self.text[start:end] if _kept(c))
            a = self.letters.find(wanted) if wanted else -1
            b = a + len(wanted)
            if a < 0:
                return []
        out, line = [], None
        for _ch, n, box in self.glyphs[a:b]:
            if n == line:
                out[-1] = [out[-1][0], box[1], box[2], out[-1][3]]
            else:
                out.append(list(box))
                line = n
        return out


def _share(ch):
    """Roughly how wide a character is printed, compared with an ordinary small letter."""
    if ch in "iljtfI.,;:'|![]() ":
        return 0.55
    if ch in "mwMW@%":
        return 1.55
    return 1.3 if ch.isupper() else 1.8 if ord(ch) > 0x2e80 else 1.0


def picture_glyphs(lines):
    """A recognised line has one box; share it out over its characters."""
    out = []
    for n, line in enumerate(lines):
        (tl, tr, br, bl), size, f = line.box, sum(map(_share, line.text)), 0.0
        for ch in line.text:
            f, g = min(f, 1.0), min(1.0, f + _share(ch) / size)
            out.append((ch, n, [_between(tl, tr, f), _between(tl, tr, g), _between(bl, br, g), _between(bl, br, f)]))
            f = g
    return out


def _between(p, q, f):
    return [p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f]


def pdf_glyphs(page):
    """The characters stored in a PDF page, with boxes in the page's own coordinates."""
    textpage = page.get_textpage()
    try:
        text, out, n, last = textpage.get_text_range(), [], 0, None
        if len(text) != textpage.count_chars():
            return []
        for i, ch in enumerate(text):
            if not _kept(ch):
                continue
            x0, y0, x1, y1 = textpage.get_charbox(i, loose=True)
            if last and (y1 < last[1] or y0 > last[3] or x0 < last[0]):
                n += 1  # a new line
            last = (x0, y0, x1, y1)
            out.append((ch, n, [[x0, y1], [x1, y1], [x1, y0], [x0, y0]]))
        return out
    finally:
        textpage.close()


def write_pdf(sources, pages, marks, path):
    """``pages``: the Page results of ``sources``, in order. ``marks``: {page index: [(start, end, kind,
    note)]}, positions in the page's joined text."""
    first = 0
    if len(sources) == 1 and inputs.is_pdf(sources[0]):
        _mark_pdf(sources[0], pages, marks, path)
        return
    pictures = []
    for source in sources:
        for item in inputs.pages(source, pdf_text="ocr"):
            pictures.append(_mark_picture(item.image, pages[first], marks.get(first, [])))
            first += 1
    pictures[0].save(path, "PDF", save_all=True, append_images=pictures[1:], resolution=150, quality=80)


def _mark_picture(image, page, marks):
    from PIL import Image, ImageChops, ImageDraw

    image = image.convert("RGB")
    if marks:
        layer = Image.new("RGB", image.size, "white")
        draw, where = ImageDraw.Draw(layer), Locator(page.layouts[True], picture_glyphs(page.lines))
        for start, end, kind, _note in marks:
            for box in where.boxes(start, end):
                draw.polygon([tuple(p) for p in box], fill=COLOURS[kind])
        image = ImageChops.multiply(image, layer)  # like a real highlighter: the ink stays black
    if max(image.size) > 2400:
        image.thumbnail((2400, 2400))
    return image


def _mark_pdf(source, pages, marks, path):
    import pypdfium2.raw as raw

    with inputs.pdf_lock, inputs.open_pdf(source) as doc:
        for index, found in marks.items():
            page, result = doc[pages[index].number - 1], pages[index]
            if result.lines:  # read as a picture: from its pixels to the page's own coordinates
                where, (w, h) = Locator(result.layouts[True], picture_glyphs(result.lines)), result.size

                def place(p):
                    x, y = ctypes.c_double(), ctypes.c_double()
                    raw.FPDF_DeviceToPage(page, 0, 0, w, h, 0, round(p[0]), round(p[1]), x, y)
                    return x.value, y.value
            else:
                where, place = Locator(result.layouts[True], pdf_glyphs(page)), tuple
            for start, end, kind, note in found:
                boxes = [[place(p) for p in box] for box in where.boxes(start, end)]
                if boxes:
                    _add_highlight(raw, page, boxes, COLOURS[kind], note)
            page.close()
        doc.save(path)


def _add_highlight(raw, page, boxes, colour, note):
    annot = raw.FPDFPage_CreateAnnot(page, raw.FPDF_ANNOT_HIGHLIGHT)
    try:
        xs, ys = [p[0] for b in boxes for p in b], [p[1] for b in boxes for p in b]
        raw.FPDFAnnot_SetRect(annot, raw.FS_RECTF(min(xs), max(ys), max(xs), min(ys)))
        raw.FPDFAnnot_SetColor(annot, raw.FPDFANNOT_COLORTYPE_Color, *colour, 255)
        for tl, tr, br, bl in boxes:
            raw.FPDFAnnot_AppendAttachmentPoints(annot, raw.FS_QUADPOINTSF(*tl, *tr, *bl, *br))
        for key, value in ((b"Contents", note or "Marked by the language model"), (b"T", "LocalOCR")):
            text = ctypes.create_string_buffer(value.encode("utf-16-le") + b"\0\0")
            raw.FPDFAnnot_SetStringValue(annot, key, ctypes.cast(text, raw.FPDF_WIDESTRING))
    finally:
        raw.FPDFPage_CloseAnnot(annot)
