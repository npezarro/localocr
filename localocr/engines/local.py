"""OCR on this computer: PP-OCRv6 through ONNX Runtime (nothing leaves the machine), or the
reader built into the operating system (Apple Vision / Windows OCR).

The Standard model is bundled with RapidOCR, so it works offline from the first launch. The
others download once into data/models."""
import logging
import math
import os
import sys
import threading

from .. import layout, paths
from ..result import Line, Page
from . import bands

log = logging.getLogger(__name__)

MODELS = {
    "standard": {"label": "Standard (bundled, 50 languages)", "size": "small"},
    "accurate": {"label": "Accurate (140 MB download, slower)", "size": "medium"},
    "fast": {"label": "Fast (6 MB download, fewer languages)", "size": "tiny"},
    "system": {"label": "Built into the system", "size": None},
}
if sys.platform == "darwin":
    MODELS["system"]["label"] = "Apple Vision (built into macOS)"
elif sys.platform == "win32":
    MODELS["system"]["label"] = "Windows OCR (built into Windows)"
else:
    del MODELS["system"]

# RapidOCR shrinks larger pages to this. Its default of 2000 misread 25 of 56 lines of 12-14 px text
# on a 4K-wide screenshot; 3000 read all 56, and 4000 only took longer.
MAX_SIDE = 3000
_lock = threading.Lock()
_engine = None
_engine_name = None


def _bundled_models():
    import rapidocr

    return os.path.join(os.path.dirname(rapidocr.__file__), "models")


def _params(name):
    from rapidocr import ModelType

    size = MODELS[name]["size"]
    params = {"Global.log_level": "error", "Global.max_side_len": MAX_SIDE, "Global.text_score": 0.5,
              "Det.model_type": ModelType(size), "Rec.model_type": ModelType(size)}
    if name != "standard":
        params["Global.model_root_dir"] = paths.models_dir()
        # The small upside-down check ships with the app; don't download it again.
        params["Cls.model_path"] = os.path.join(_bundled_models(), "ch_ppocr_mobile_v2.0_cls_mobile.onnx")
    return params


def is_downloaded(name):
    if name in ("standard", "system"):
        return True
    size = MODELS[name]["size"]
    return all(os.path.exists(os.path.join(paths.models_dir(), "PP-OCRv6_%s_%s.onnx" % (part, size)))
               for part in ("det", "rec"))


def load(name="standard"):
    """Load (downloading first if needed) and keep one engine."""
    global _engine, _engine_name
    if name not in MODELS:
        name = "standard"
    with _lock:
        if _engine is None or _engine_name != name:
            import onnxruntime

            onnxruntime.disable_telemetry_events()  # "on this computer" means nothing goes out
            onnxruntime.set_default_logger_severity(3)
            from rapidocr import RapidOCR

            engine = RapidOCR(params=_params(name))
            engine._load_det_model(), engine._load_cls_model(), engine._load_rec_model()
            _engine, _engine_name = engine, name
        return _engine


def _run(engine, bgr):
    """One pass -> (lines, quarter turns counter-clockwise that would set the page upright)."""
    with _lock:
        original = engine.load_img(bgr)
        img, record = engine.preprocess_img(original)
        det, cls, rec, crops = engine.run_ocr_steps(img, record)
        flipped = engine.get_rotated_180_flags(cls) or []
        out = engine.build_final_output(original, det, cls, rec, crops, record)
    if getattr(out, "txts", None) is None or getattr(out, "boxes", None) is None:
        return [], 0
    lines = [Line(text, [[float(x), float(y)] for x, y in box], float(score))
             for box, text, score in zip(out.boxes, out.txts, out.scores)]
    if len(lines) < 3:
        return lines, 0  # too little to judge a whole page by
    tall = sum(math.dist(n.box[0], n.box[3]) > 1.5 * math.dist(n.box[0], n.box[1]) for n in lines)
    turns = (1 if tall > 0.6 * len(lines) else 0) + (2 if sum(map(bool, flipped)) > 0.6 * len(flipped) else 0)
    return lines, turns


def _read_ppocr(image, name, may_turn=True):
    """-> (lines in upright coordinates, turns applied)"""
    import numpy as np

    engine = load(name)
    bgr = np.ascontiguousarray(np.asarray(image)[:, :, ::-1])
    lines, turns = _run(engine, bgr)
    if turns and may_turn:
        # Sideways or upside down: the words were read, but their order is wrong. Read it upright,
        # and keep that only if it reads at least as well (vertical Japanese also has tall boxes).
        upright, _ = _run(engine, np.ascontiguousarray(np.rot90(bgr, turns)))
        if upright and _quality(upright) >= _quality(lines) - 0.02:
            return upright, turns
    return lines, 0


def _quality(lines):
    return sum(n.score * len(n.text) for n in lines) / max(1, sum(len(n.text) for n in lines))


def _turn_back(point, turns, width, height):
    """A point on the page after ``turns`` counter-clockwise quarter turns -> on the original."""
    x, y = point
    return {1: [width - y, x], 2: [width - x, height - y], 3: [y, height - x]}.get(turns, [x, y])


def read(image, cfg):
    """PIL image -> Page."""
    name = cfg.get("local_model", "standard")
    if name not in MODELS:
        name = "standard"
    pieces = bands.split(image)
    lines, turns = [], 0
    if name == "system":
        from . import system

        label = system.NAME
        for top, band in pieces:
            lines += _shift(system.read_lines(band), top)
    else:
        label = "PP-OCRv6 %s" % MODELS[name]["size"]
        for top, band in pieces:
            found, turns = _read_ppocr(band, name, may_turn=len(pieces) == 1)
            lines += _shift(found, top)
    layouts = {joined: layout.to_text(lines, joined) for joined in (False, True)}
    if turns:
        for line in lines:
            line.box = [_turn_back(p, turns, image.width, image.height) for p in line.box]
    return Page(layouts[bool(cfg.get("join_lines"))], label, lines=lines, layouts=layouts)


def _shift(lines, top):
    if top:
        for line in lines:
            line.box = [[x, y + top] for x, y in line.box]
    return lines
