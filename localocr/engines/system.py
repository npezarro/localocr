"""The text reader built into the operating system. Fast and offline; no model to load."""
import sys

from ..result import Line

NAME = {"darwin": "Apple Vision", "win32": "Windows OCR"}.get(sys.platform, "system OCR")


class Unavailable(RuntimeError):
    pass


def _rect(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def _apple(image):
    import io

    import Vision
    from Foundation import NSData

    buf = io.BytesIO()
    image.save(buf, "PNG")
    raw = buf.getvalue()
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
        NSData.dataWithBytes_length_(raw, len(raw)), None)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    if request.respondsToSelector_("setAutomaticallyDetectsLanguage:"):
        request.setAutomaticallyDetectsLanguage_(True)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError("Apple Vision failed: %s" % error)
    w, h = image.size
    lines = []
    for item in request.results() or []:
        best = item.topCandidates_(1)
        if not best:
            continue
        # Corners come normalised with the origin at the bottom left.
        box = [[p.x * w, (1 - p.y) * h] for p in (item.topLeft(), item.topRight(),
                                                 item.bottomRight(), item.bottomLeft())]
        lines.append(Line(str(best[0].string()), box, float(best[0].confidence())))
    return lines


def _windows(image):
    import asyncio

    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise Unavailable("Windows has no OCR language installed (Settings > Time & language > Language & "
                          "region > your language > Language options > Optical character recognition)")
    limit = OcrEngine.max_image_dimension
    scale = min(1.0, limit / max(image.size))
    if scale < 1.0:
        image = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))))
    writer = DataWriter()
    writer.write_bytes(image.convert("RGBA").tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.RGBA8,
                                                    image.width, image.height)

    async def go():
        return await engine.recognize_async(bitmap)

    lines = []
    for line in asyncio.run(go()).lines:
        rects = [w.bounding_rect for w in line.words]
        x0, y0 = min(r.x for r in rects), min(r.y for r in rects)
        x1, y1 = max(r.x + r.width for r in rects), max(r.y + r.height for r in rects)
        lines.append(Line(line.text, [[v / scale for v in p] for p in _rect(x0, y0, x1 - x0, y1 - y0)]))
    return lines


def read_lines(image):
    if sys.platform == "darwin":
        return _apple(image)
    if sys.platform == "win32":
        return _windows(image)
    raise Unavailable("no built-in OCR on this system")
