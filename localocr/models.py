"""The models that can read on this computer: what there is, which are here, getting and removing
them. A model is a pair of files: a detector (finds the lines) and a reader (reads them).

Standard ships with the app. The others are attached to this project's own ``models-1`` release on
GitHub and checked against the hashes below. Nothing is downloaded unless the user asks for it here,
and reading never downloads anything."""
import hashlib
import logging
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import __version__, paths

log = logging.getLogger(__name__)
URL = "https://github.com/npezarro/localocr/releases/download/models-1/"
PAGE = "https://github.com/npezarro/localocr/releases/tag/models-1"

# file: (bytes, sha256). scripts/publish_models.py uploads them; never change a file under its name.
FILES = {
    "PP-OCRv6_det_tiny.onnx": (
        1829618, "f42c0fbd294d95eac1a550e131b277dac97462c8025fa4b6c3cec1b7894bd3d5"),
    "PP-OCRv6_rec_tiny.onnx": (
        4489813, "e16e242de5937ad92609223f19bc2aff3727ee40b095f996907c24749bad251b"),
    "PP-OCRv6_det_medium.onnx": (
        62119454, "92078b7355007ccfffcd4c8cd441a3afd4538904d06881b29a155e1e679907c2"),
    "PP-OCRv6_rec_medium.onnx": (
        76629984, "eef444829dbbe18d7fea59a3f6eb75647518d2b3a9568d27c92e42940204894b"),
    "en_PP-OCRv5_rec_mobile.onnx": (
        7872351, "c3461add59bb4323ecba96a492ab75e06dda42467c9e3d0c18db5d1d21924be8"),
    "korean_PP-OCRv5_rec_mobile.onnx": (
        13488748, "cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b"),
    "eslav_PP-OCRv5_rec_mobile.onnx": (
        7911802, "08705d6721849b1347d26187f15a5e362c431963a2a62bfff4feac578c489aab"),
    "cyrillic_PP-OCRv5_rec_mobile.onnx": (
        8074092, "90f761b4bfcce0c8c561c0cb5c887b0971d3ec01c32164bdf7374a35b0982711"),
    "el_PP-OCRv5_rec_mobile.onnx": (
        7832350, "b4368bccd557123c702b7549fee6cd1e94b581337d1c9b65310f109131542b7f"),
    "th_PP-OCRv5_rec_mobile.onnx": (
        7915294, "de541dd83161c241ff426f7ecfd602a0ba77d686cf3ab9a6c255ea82fd08006e"),
    "devanagari_PP-OCRv5_rec_mobile.onnx": (
        7940361, "d6f0a906580e3fa6b324a318718f1f31f268b6ea8ef985f91c2012a37f52c91e"),
    "ta_PP-OCRv5_rec_mobile.onnx": (
        7909926, "a42448808b7dea87597336f12438935f40353f1949e8360acd9e06b4da21bfe1"),
    "te_PP-OCRv5_rec_mobile.onnx": (
        7923102, "a3690451b50028a09a3316a1274f7c05728151ea3f8fd392696397a7fefcbd92"),
}
BUNDLED = ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx")
DETECTOR = BUNDLED[0]  # finds lines in any script
TURNED = "ch_ppocr_mobile_v2.0_cls_mobile.onnx"  # tells upside-down lines; also bundled


@dataclass(frozen=True)
class Model:
    key: str
    title: str
    about: str
    files: tuple = BUNDLED  # (detector, reader); None = the operating system's own reader

    @property
    def built_in(self):
        return self.files is None or all(f in BUNDLED for f in self.files)

    @property
    def bytes(self):
        return 0 if self.files is None else sum(FILES[f][0] for f in self.files if f not in BUNDLED)

    @property
    def installed(self):
        return self.files is None or not self.missing

    @property
    def missing(self):
        return [f for f in self.files or () if not _present(f)]


CATALOGUE = [
    Model("standard", "Standard", "Most pages. 50 languages"),
    Model("accurate", "Accurate", "Small, faint or messy print. Much slower", ("PP-OCRv6_det_medium.onnx", "PP-OCRv6_rec_medium.onnx")),
    Model("english", "English", "Printed English. No stray accents", (DETECTOR, "en_PP-OCRv5_rec_mobile.onnx")),
    Model("fast", "Fast", "Clean pages, in half the time", ("PP-OCRv6_det_tiny.onnx", "PP-OCRv6_rec_tiny.onnx")),
    Model("korean", "Korean", "Korean and English", (DETECTOR, "korean_PP-OCRv5_rec_mobile.onnx")),
    Model("eslav", "Russian, Ukrainian", "Russian, Ukrainian, Belarusian and English",
          (DETECTOR, "eslav_PP-OCRv5_rec_mobile.onnx")),
    Model("cyrillic", "Cyrillic", "Bulgarian, Serbian, Mongolian, Kazakh and others",
          (DETECTOR, "cyrillic_PP-OCRv5_rec_mobile.onnx")),
    Model("greek", "Greek", "Greek and English", (DETECTOR, "el_PP-OCRv5_rec_mobile.onnx")),
    Model("thai", "Thai", "Thai and English", (DETECTOR, "th_PP-OCRv5_rec_mobile.onnx")),
    Model("hindi", "Hindi", "Hindi, Marathi, Nepali and others in Devanagari",
          (DETECTOR, "devanagari_PP-OCRv5_rec_mobile.onnx")),
    Model("tamil", "Tamil", "Tamil and English", (DETECTOR, "ta_PP-OCRv5_rec_mobile.onnx")),
    Model("telugu", "Telugu", "Telugu and English", (DETECTOR, "te_PP-OCRv5_rec_mobile.onnx")),
]
if sys.platform in ("darwin", "win32"):
    CATALOGUE.insert(1, Model("system", "Apple Vision" if sys.platform == "darwin" else "Windows OCR",
                              "Built into %s. Very fast." % ("macOS" if sys.platform == "darwin" else "Windows"), None))
MODELS = {m.key: m for m in CATALOGUE}


class ModelError(Exception):
    pass


class Stopped(Exception):
    pass


def get(key):
    return MODELS.get(key) or MODELS["standard"]


def installed():
    return [m for m in CATALOGUE if m.installed]


def path(file):
    if file in BUNDLED or file == TURNED:
        import rapidocr

        return os.path.join(os.path.dirname(rapidocr.__file__), "models", file)
    return os.path.join(paths.models_dir(), file)


def _present(file):
    if file in BUNDLED:
        return True
    try:
        return os.path.getsize(path(file)) == FILES[file][0]
    except OSError:
        return False


def megabytes(n):
    return "%d MB" % max(1, round(n / 1e6))


def download(key, on_progress=None, cancel=None):
    """Fetch what's missing. ``on_progress(done, total)`` in bytes; ``cancel`` is an Event."""
    missing = get(key).missing
    total, done = sum(FILES[f][0] for f in missing), 0
    for file in missing:
        size, digest = FILES[file]
        target = path(file)
        part = target + ".part"
        try:
            request = urllib.request.Request(URL + file, headers={"User-Agent": "LocalOCR/" + __version__})
            seen = hashlib.sha256()
            with urllib.request.urlopen(request, timeout=30) as response, open(part, "wb") as out:
                while block := response.read(1 << 18):
                    if cancel is not None and cancel.is_set():
                        raise Stopped()
                    out.write(block)
                    seen.update(block)
                    done += len(block)
                    if on_progress:
                        on_progress(done, total)
            if seen.hexdigest() != digest:
                raise ModelError("the download of %s was incomplete or changed on the way; try again" % file)
            os.replace(part, target)
        except urllib.error.HTTPError as exc:
            raise ModelError("GitHub answered with error %d for %s" % (exc.code, file)) from exc
        except urllib.error.URLError as exc:
            raise ModelError("can't reach GitHub (%s)" % exc.reason) from exc
        except OSError as exc:  # includes a connection that stalls half way
            raise ModelError("the download stopped: %s" % (exc.strerror or exc)) from exc
        finally:
            if os.path.exists(part):
                os.remove(part)


def remove(key):
    """Delete a model's files, except ones another downloaded model also uses."""
    model = get(key)
    shared = {f for m in CATALOGUE if m.key != key and m.files and m.installed for f in m.files}
    for file in model.files or ():
        if file not in BUNDLED and file not in shared and os.path.exists(path(file)):
            os.remove(path(file))
