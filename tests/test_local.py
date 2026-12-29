"""The real local engine: accuracy on known text, and proof that it works offline."""
import socket

import pytest
from conftest import picture

from localocr.engines import local
from localocr.inputs import Source
from localocr.pipeline import read_source

LINES = ["The quick brown fox jumps", "over 13 lazy dogs at 07:45", "Total due: $1,204.50"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(_sock, address):
        raise AssertionError("tried to connect to %s" % (address,))

    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_reads_exactly(cfg):
    page = local.read(picture(LINES), cfg)
    assert page.text.split("\n") == LINES and page.confidence > 0.9


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_sideways_and_upside_down(cfg, turn):
    img = picture(LINES).rotate(turn, expand=True)
    page = local.read(img, cfg)
    assert page.text.split("\n") == LINES
    for line in page.lines:  # positions refer to the image as given
        assert all(-5 <= x <= img.width + 5 and -5 <= y <= img.height + 5 for x, y in line.box)


def test_dark_mode_and_blank(cfg):
    assert local.read(picture(LINES, fill=(220, 220, 220), back=(30, 30, 34)), cfg).text.split("\n") == LINES
    assert local.read(picture("", (300, 200)), cfg).text == ""


def test_long_screenshot_keeps_every_line(cfg):
    lines = ["Message %02d left dock %d" % (n, n % 7) for n in range(60)]
    page = local.read(picture(lines, (800, 60 * 58 + 60)), cfg)
    assert [t for t in page.text.split("\n") if t] == lines


def test_sample_receipt_photo(cfg, sample):
    text = read_source(Source("r", "file", sample("receipt.jpg")), cfg)[0].text
    assert "Flat white\t2\t9.00" in text and "Tax\t\t1.64" in text
