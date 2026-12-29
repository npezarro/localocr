"""Get a file whose size and hash are known in advance: resumes where it stopped, and nothing is put
in place until the hash matches."""
import hashlib
import http.client
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__

KEEP = 100_000_000  # an unfinished download bigger than this is kept, to go on later
TRIES = 4


class FetchError(Exception):
    """Worded for the user."""


class Stopped(Exception):
    pass


def fetch(url, target, size, digest, on_bytes=None, cancel=None):
    """``on_bytes(n)``: n more bytes are here (on resuming, first all that were there already)."""
    site = urllib.parse.urlparse(url).hostname or "the server"
    site = {"github.com": "GitHub", "huggingface.co": "Hugging Face"}.get(site, site)
    name, part = os.path.basename(target), target + ".part"
    os.makedirs(os.path.dirname(target), exist_ok=True)
    on_bytes, keep = on_bytes or (lambda n: None), size > KEEP
    try:
        seen, have = _so_far(part, size, cancel) if keep else (hashlib.sha256(), 0)
        if have:
            on_bytes(have)
        failed = 0  # times in a row that nothing came
        while have < size:
            before = have
            try:
                for block in _rest(url, have):
                    if cancel is not None and cancel.is_set():
                        raise Stopped()
                    if block is None:  # sent from the start after all
                        on_bytes(-have)
                        seen, have = hashlib.sha256(), 0
                        continue
                    with open(part, "ab" if have else "wb") as out:
                        out.write(block)
                    seen.update(block)
                    have += len(block)
                    on_bytes(len(block))
                problem = "the connection to %s ended early" % site
            except urllib.error.HTTPError as exc:
                raise FetchError("%s answered with error %d for %s" % (site, exc.code, name)) from exc
            except urllib.error.URLError as exc:
                problem = "can't reach %s (%s)" % (site, exc.reason)
            except (TimeoutError, ConnectionError, http.client.HTTPException) as exc:  # stalled half way
                problem = "the download stopped: %s" % exc
            if have >= size:
                break
            failed = 1 if have > before else failed + 1
            if failed >= TRIES:
                raise FetchError(problem)
            if cancel.wait(failed) if cancel is not None else time.sleep(failed):
                raise Stopped()
        keep = False
        if seen.hexdigest() != digest:
            raise FetchError("the download of %s was incomplete or changed on the way; try again" % name)
        os.replace(part, target)
    except OSError as exc:  # a full disk
        raise FetchError("the download stopped: %s" % (exc.strerror or exc)) from exc
    finally:
        if not keep and os.path.exists(part):
            os.remove(part)


def _rest(url, have):
    """The file from byte ``have`` on, in blocks; None first if the server only sends it whole."""
    headers = {"User-Agent": "LocalOCR/" + __version__}
    if have:
        headers["Range"] = "bytes=%d-" % have
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
        if have and response.status != 206:
            yield None
        while block := response.read(1 << 18):
            yield block


def _so_far(part, size, cancel):
    """(hash, bytes) of what an earlier try left."""
    seen, have = hashlib.sha256(), 0
    if os.path.exists(part) and os.path.getsize(part) <= size:
        with open(part, "rb") as f:
            while block := f.read(1 << 20):
                if cancel is not None and cancel.is_set():
                    raise Stopped()
                seen.update(block)
                have += len(block)
    return seen, have
