import os
import socket
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["LOCALOCR_DATA_DIR"] = tempfile.mkdtemp(prefix="localocr-tests-")
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"  # never touch the real keychain
socket.getfqdn = lambda name="": name or "localhost"  # http.server asks; on a Mac that hangs and raises a prompt

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from localocr import config  # noqa: E402


def picture(lines, size=(900, 300), font=36, fill="black", back="white", mode="RGB"):
    img = Image.new(mode, size, back)
    d = ImageDraw.Draw(img)
    for n, line in enumerate([lines] if isinstance(lines, str) else lines):
        d.text((30, 30 + n * font * 1.6), line, font=ImageFont.load_default(font), fill=fill)
    return img


@pytest.fixture
def cfg():
    return dict(config.DEFAULTS)


@pytest.fixture
def sample():
    return lambda name: os.path.join(ROOT, "samples", name)
