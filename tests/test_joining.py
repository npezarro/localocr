"""Join wrapped lines: same rules for pictures, text stored in PDFs and plain text."""
import pytest
from test_layout import line

from localocr import inputs, joining, layout
from localocr.inputs import Source

RENT = ["The tenant shall pay the monthly rent on or before the", "first day of each month, without any",
        "deduction, and in the manner that the landlord directs", "from time to time."]
REPAIR = ["The landlord shall keep the building in good repair and", "pay every charge."]
HANG = 27

CASES = {
    "one line breaks early": (RENT, 1),
    "two lines": ([RENT[0], "first day of each month."], 1),
    "narrow": (["The tenant shall", "pay the rent on", "or before the first", "day of each month,",
                "without deduction."], 1),
    "first lines indented": ([(30, RENT[0])] + RENT[1:] + [(30, REPAIR[0]), REPAIR[1]], 2),
    "short last line": (RENT + REPAIR, 2),
    "1.": (["1. " + RENT[0]] + [(HANG, t) for t in RENT[1:]] + ["2. " + REPAIR[0], (HANG, REPAIR[1])], 2),
    "(a)": (["(a) " + RENT[0]] + [(HANG, t) for t in RENT[1:]] + ["(b) " + REPAIR[0], (HANG, REPAIR[1])], 2),
    "(i)": (["(i) " + REPAIR[0], (HANG, REPAIR[1]), "(ii) " + REPAIR[0], (HANG, REPAIR[1])], 2),
    "12.3": (["12.3 " + REPAIR[0], (HANG, REPAIR[1]), "12.4 " + REPAIR[0], (HANG, REPAIR[1])], 2),
    "bullets": (["\u2022 " + REPAIR[0], (18, "pay every charge"), "\u2022 " + REPAIR[0], (18, "pay every charge")], 2),
    "number inside a sentence": (["The tenant shall pay the monthly rent on or before May",
                                  "12. After that date a late fee is added to the amount due", "for the month."], 1),
    "heading": (["TERMS OF THE AGREEMENT"] + RENT, 2),
    "address": (["Attorney General", "30 East Broad Street", "Columbus, Ohio 43215"], 3),
    "place names": (["Lake Superior", "Mount Kilimanjaro", "Strait of Gibraltar", "Cape Horn", "Rio Grande"], 5),
    "lower-case list": (["copper elbow", "ball valve", "pipe", "olives"], 4),
    "labels": (["Name: Dana Example of the Harbour Office", "address: 12 High Street, Springfield",
                "phone: 555 0100 between nine and five"], 3),
}


def spread(rows):
    return [line(t, 20 + x, 20 + n * 28, h=20, w=len(t) * 9)
            for n, (x, t) in enumerate(r if isinstance(r, tuple) else (0, r) for r in rows)]


@pytest.mark.parametrize("name", CASES)
def test_pictures(name):
    rows, want = CASES[name]
    text = layout.to_text(spread(rows), True)
    assert len(text.split("\n")) == want, text
    assert text.split() == " ".join(r[1] if isinstance(r, tuple) else r for r in rows).split()


@pytest.mark.parametrize("name", [n for n in CASES if "indented" not in n])
def test_plain_text(name):
    rows, want = CASES[name]
    text = joining.join_plain("\n".join(r[1] if isinstance(r, tuple) else r for r in rows))
    assert len(text.split("\n")) == want, text


def test_plain_text_keeps_blank_lines_and_tables():
    table = "Item\tQty\tPrice\nCopper elbow\t14\t3.85"
    assert joining.join_plain("\n".join(RENT) + "\n\n" + table) == " ".join(RENT) + "\n\n" + table
    assert joining.join_plain("") == ""


def test_sentence_carries_on_in_the_next_column():
    left = ["The first column has running", "text that goes on for a few", "Lines before it reaches the", "bottom of the page and then"]
    right = ["carries on in the second one", "where the first one left off", "and takes the story on to its",
             "natural conclusion."]
    lines = [line(t, x, 100 + n * 30) for x, col in ((20, left), (400, right)) for n, t in enumerate(col)]
    assert layout.to_text(lines, True) == " ".join(left + right)


def test_text_stored_in_a_pdf(tmp_path):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    c = canvas.Canvas(str(tmp_path / "p.pdf"), pagesize=(600, 500))
    y = 460
    for t in RENT + [None, "(a) " + REPAIR[0], REPAIR[1], None]:
        if t:
            c.setFont("Helvetica", 11)
            c.drawString(40, y, t)
        y -= 14
    for row in (("Copper elbow", "14", "3.85"), ("Ball valve", "2", "17.40"), ("Olive ring", "9", "0.95")):
        for x, t in zip((40, 300, 420), row):
            c.drawString(x, y, t)
        y -= 14
    c.save()
    page = next(inputs.pages(Source("p", "file", str(tmp_path / "p.pdf"))))
    assert page.text.split("\n")[:4] == RENT
    joined = page.joined.split("\n")
    assert joined[0] == " ".join(RENT) and "(a) " + " ".join(REPAIR) in joined
    assert [t.split()[0] for t in joined[-3:]] == ["Copper", "Ball", "Olive"]
