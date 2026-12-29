"""One source in, its pages of text out: pick the engine, fall back to this computer when an
online one fails, keep page order, stop when asked. UI-free so the app, the command line, the
watched folder and the tests all run the same code."""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import inputs, keystore
from .engines import api, bands, local, subscription
from .result import Page

log = logging.getLogger(__name__)
ONLINE_AT_ONCE = 3  # pages sent to an online engine in parallel


class Cancelled(Exception):
    pass


def is_online(cfg):
    """Does reading with these settings send images off this computer?"""
    engine = cfg.get("engine", "local")
    return engine in ("claude", "codex") or (engine == "api" and not api.is_on_this_computer(cfg))


def engine_label(cfg):
    engine = cfg.get("engine", "local")
    if engine == "claude":
        return "Claude subscription"
    if engine == "codex":
        return "ChatGPT subscription"
    if engine == "api":
        return "%s (%s)" % (api.PROVIDERS[cfg["api_provider"]]["label"].split(" (")[0], api.model_name(cfg))
    return "this computer (%s)" % local.MODELS.get(cfg.get("local_model"), local.MODELS["standard"])["label"].split(
        " (")[0]


def _read_online(image, cfg, get_key):
    engine = cfg["engine"]
    texts = []
    for _top, band in bands.split(image):
        if engine == "api":
            texts.append(api.read(band, cfg, get_key(api.PROVIDERS[cfg["api_provider"]]["key_name"])))
        else:
            texts.append(subscription.read(band, engine, cfg))
    if engine == "api":
        label = "%s: %s" % (cfg["api_provider"], api.model_name(cfg))
    else:
        label = {"claude": "Claude subscription", "codex": "ChatGPT subscription"}[engine]
    return Page("\n".join(t for t in texts if t), label, format=cfg.get("format", "text"))


def read_image(image, cfg, get_key=keystore.get):
    """Read one page image. Raises only when nothing could read it."""
    started = time.monotonic()
    if cfg.get("engine", "local") == "local":
        page = local.read(image, cfg)
    else:
        try:
            page = _read_online(image, cfg, get_key)
        except Exception as exc:
            log.warning("%s failed: %s", cfg["engine"], exc)
            if not cfg.get("fallback_local", True):
                raise
            page = local.read(image, cfg)
            page.note = "%s failed (%s). Read on this computer instead." % (
                engine_label(cfg), str(exc)[:160].rstrip("."))
    page.seconds = time.monotonic() - started
    return page


def _read_page(item, cfg, get_key):
    if item.text is not None:
        return Page(item.text, "text stored in the PDF", item.number)
    try:
        page = read_image(item.image, cfg, get_key)
    except Exception as exc:
        log.exception("page %d failed", item.number)
        page = Page("", engine_label(cfg), error=str(exc)[:300] or type(exc).__name__)
    page.number = item.number
    return page


def read_source(source, cfg, on_page=None, cancel=None, page_range="", get_key=keystore.get):
    """-> [Page] in order. ``on_page(page, total)`` is called in order as pages finish.
    A page that fails carries ``error``; a source that can't be opened raises InputError."""
    cancel = cancel or threading.Event()
    done = []
    workers = ONLINE_AT_ONCE if cfg.get("engine", "local") != "local" else 1

    def finish(item, page):
        done.append(page)
        if on_page:
            on_page(page, item.total)

    pool = ThreadPoolExecutor(workers, thread_name_prefix="ocr")
    waiting = []  # [(item, future)] in page order; bounded, so a big PDF isn't rendered all at once
    try:
        for item in inputs.pages(source, cfg.get("pdf_dpi", 200), cfg.get("pdf_text", "auto"), page_range):
            if cancel.is_set():
                raise Cancelled()
            waiting.append((item, pool.submit(_read_page, item, cfg, get_key)))
            while len(waiting) > workers:
                first, future = waiting.pop(0)
                finish(first, future.result())
        for item, future in waiting:
            if cancel.is_set():
                raise Cancelled()
            finish(item, future.result())
        return done
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
