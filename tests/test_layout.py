import math

from conftest import picture

from localocr import layout
from localocr.engines import bands
from localocr.result import Line


def line(text, x, y, h=20, w=None, tilt=0.0):
    w = w or len(text) * h * 0.5
    box = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    c, s = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
    return Line(text, [[a * c - b * s, a * s + b * c] for a, b in box], 0.9)


LEFT = ["The first column has running", "text that goes on for a few", "lines before it reaches the",
        "bottom of the page and ends."]
RIGHT = ["Then the second column picks", "up where the first one left", "off and carries the story to",
         "its natural conclusion here."]


def columns(tilt=0.0):
    return [line(t, x, 100 + n * 30, tilt=tilt) for x, col in ((20, LEFT), (400, RIGHT)) for n, t in enumerate(col)]


def test_columns_read_one_after_the_other():
    lines = columns()
    text = layout.to_text(lines[::2] + lines[1::2], False)
    assert text.split() == " ".join(LEFT + RIGHT).split()


def test_headline_above_columns_and_tilt():
    for tilt in (0, 3, -4):
        text = layout.to_text([line("A headline across the whole page", 20, 20, 40, tilt=tilt)] + columns(tilt), False)
        assert text.split() == " ".join(["A headline across the whole page"] + LEFT + RIGHT).split(), tilt


TABLE = [("Item", "Qty", "Price"), ("Copper elbow", "14", "3.85"), ("Ball valve", "2", "17.40"), ("Total", "", "95.30")]


def test_table_cells_stay_on_their_row_with_empty_cells():
    lines = [line(t, x, 20 + n * 40) for n, row in enumerate(TABLE) for x, t in zip((20, 300, 420), row) if t]
    assert layout.to_text(lines, False) == "Item\tQty\tPrice\nCopper elbow\t14\t3.85\nBall valve\t2\t17.40\nTotal\t\t95.30"


def test_paragraphs_and_joining():
    para = ["The committee met on Tues-", "day and agreed to close the", "pier until further notice."]
    lines = [line(t, 20, 20 + n * 28, w=280) for n, t in enumerate(para)]
    lines += [line("A second paragraph starts.", 20, 160, w=270)]
    kept = layout.to_text(lines, False)
    assert kept.split("\n") == para + ["", "A second paragraph starts."]
    assert layout.to_text(lines, True) == ("The committee met on Tuesday and agreed to close the pier until further "
                                           "notice.\n\nA second paragraph starts.")


def test_joining_measures_each_paragraph_by_itself():
    rows = [("A headline wider than the column below", 20, 60, 40), ("The harbour committee met on", 20, 160, 20),
            ("Tuesday to review the storm", 20, 188, 20), ("damage and closed the pier.", 20, 216, 20),
            ("Short end.", 20, 244, 20), ("Another sentence starts here", 20, 272, 20)]
    text = layout.to_text([line(t, x, y, h) for t, x, y, h in rows], True)
    assert text == ("A headline wider than the column below\n\nThe harbour committee met on Tuesday to review the storm "
                    "damage and closed the pier. Short end.\nAnother sentence starts here")


def test_short_lines_are_not_joined():
    lines = [line(t, 20, 20 + n * 28) for n, t in enumerate(("Dana Example", "12 High Street", "Springfield"))]
    assert layout.to_text(lines, True) == "Dana Example\n12 High Street\nSpringfield"


def test_joining_chinese_adds_no_spaces():
    lines = [line(t, 20, 20 + n * 28, w=300) for n, t in enumerate(("今天天气很好我们一起去公园", "散步吧然后再去吃一顿晚饭"))]
    assert layout.to_text(lines, True) == "今天天气很好我们一起去公园散步吧然后再去吃一顿晚饭"


def test_text_between_two_sets_of_columns():
    middle = "One sentence that runs across the full width of the whole page and both columns"
    lines = columns() + [line(middle, 20, 260, w=640)] + [line(n.text, n.box[0][0], n.box[0][1] + 220) for n in columns()]
    assert layout.to_text(lines, False).split() == " ".join(LEFT + RIGHT + [middle] + LEFT + RIGHT).split()


def test_long_pages_are_quick():
    import time

    started = time.time()
    plain = [line("Message %03d left the dock" % n, 20, n * 30) for n in range(400)]
    table = [line("cell %d" % n, x, n * 30) for n in range(300) for x in (20, 200, 400)]
    assert layout.to_text(plain, False).count("\n") == 399
    assert layout.to_text(table, False).split("\n")[7] == "cell 7\tcell 7\tcell 7"
    assert time.time() - started < 5


def test_nothing():
    assert layout.to_text([], False) == ""


def test_tall_image_is_cut_between_lines():
    import numpy as np

    img = picture(["Line number %d of a long chat" % n for n in range(120)], (800, 7000))
    pieces = bands.split(img)
    assert len(pieces) > 3 and pieces[0][0] == 0
    assert sum(p.height for _t, p in pieces) == img.height
    for top, _piece in pieces[1:]:
        row = np.asarray(img.convert("L"))[top]
        assert row.min() == 255, "cut through text at %d" % top
    assert bands.split(picture("x", (900, 1200)))[0][1].size == (900, 1200)
