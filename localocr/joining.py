"""Undo line wrapping: decide which line breaks are only there because the next word didn't fit.

Used for every kind of page: lines found by a local model, text stored in a PDF (both come with
positions), and plain text from an online engine (positions guessed from the character count).

A break is undone when the next word wouldn't have fitted, or when the sentence plainly runs on
(the next line starts in lower case). List items, first-line indents, table rows, headings and short
lines such as addresses keep theirs."""
import re
import statistics
from dataclasses import dataclass


@dataclass
class Row:
    text: str
    x0: float
    x1: float
    h: float
    cells: bool = False  # a table row, or anything else with wide gaps in it


_BULLET = re.compile(r"[\u2022\u25e6\u25aa\u2023\u00b7\u25cf\u25cb\u25a0\u25a1]|[-*\u2013\u2014]\s")
_NUMBER = re.compile(r"(\(?)(\d{1,3}(?:\.\d{1,3})*|[A-Za-z]|[ivxlc]{1,6}|[IVXLC]{1,6})([.)]?)(?=\s)")
_CLOSERS = "\"'\u201d\u2019)]\u00bb"
_ENDS = (".", "!", "?", ":", ";", "\u3002", "\uff01", "\uff1f")


def is_cjk(ch):
    return "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff" \
        or "\uff00" <= ch <= "\uffef" or "\u3000" <= ch <= "\u303f"


def width(text):
    """Length in Latin-letter widths (a CJK character is about two)."""
    return sum(2 if is_cjk(c) else 1 for c in text)


def _marker(text):
    """'(b) the ...' -> (style, value, may also be read as a roman numeral); None if it isn't one."""
    m = _NUMBER.match(text)
    if not m or not (m[3] or "." in m[2]) or (m[1] and m[3] != ")"):
        return None
    style, body = m[1] + m[3], m[2]
    if body[0].isdigit():
        parts = [int(n) for n in body.split(".")]
        return style + "9" * len(parts), {(tuple(parts[:-1]), parts[-1])}
    values = set()
    if len(body) == 1:
        values.add(("letter", ord(body.lower()) - 96))
    if set(body.lower()) <= set("ivxlc"):
        digits = [{"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}[c] for c in body.lower()]
        values.add(("roman", sum(-d if d < max(digits[n:]) else d for n, d in enumerate(digits))))
    return style + ("a" if body.islower() else "A"), values


def _ended(text):
    return text.rstrip(_CLOSERS).endswith(_ENDS)


def _runs_on(text):
    """Does this line start in the middle of a sentence? ("name: Ada" is a label, not that.)"""
    first = next((c for c in text if c.isalpha()), "")
    return first.islower() and not text[:1].isdigit() and ":" not in " ".join(text.split()[:3])


def _caseless(text):
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.lower() == c.upper() for c in letters) > 0.5 * len(letters)


class _Paragraph:
    """Rows without a gap between them, and what they have in common."""

    def __init__(self, rows, slack):
        self.rows, self.slack = rows, slack
        plain = [r for r in rows if not r.cells] or rows
        edges = sorted(r.x1 for r in plain)
        self.right = edges[-2] if len(edges) >= 5 else edges[-1]  # one line may stick out
        self.left = min(r.x0 for r in plain)
        widths = [width(r.text) for r in plain]
        self.typical = statistics.median(widths)
        self.words = sum(len(r.text.split()) for r in plain) / len(plain)
        pairs = list(zip(rows, rows[1:]))
        self.filled = sum(self.full(a, b) for a, b in pairs) / len(pairs) if pairs else 0.0
        # Prose, rather than a list of short things?
        self.prose = self.typical >= 18 or (self.words >= 3 and self.filled >= 0.7)
        self.flows = self.typical >= 40 or any(_runs_on(b.text) for _a, b in pairs) or (
            self.typical >= 18 and _caseless("".join(r.text for r in rows)))

    def full(self, a, b, right=None):
        """The first word of ``b`` wouldn't have fitted at the end of ``a``."""
        right = self.right if right is None else right
        word = b.text[:1] if is_cjk(b.text[0]) else b.text.split()[0]
        letter = (b.x1 - b.x0) / max(1, width(b.text))
        centred = abs((a.x0 + a.x1) - (b.x0 + b.x1)) < a.h and abs(a.x0 - b.x0) > a.h
        end = self.left + (a.x1 - a.x0) if centred else a.x1
        return end + letter * (width(word) + 1.5) > right - self.slack * (right - self.left)


def _glue(out, text):
    if out[-1:] == "\u00ad" or (out[-1:] == "-" and out[-2:-1].isalpha() and text[:1].islower()):
        return out[:-1] + text
    return out + ("" if is_cjk(out[-1]) and is_cjk(text[0]) else " ") + text


def _wrapped(p, n, items, column_right, flows):
    """Was row ``n`` of paragraph ``p`` cut only because the page ended there?"""
    a, b = p.rows[n], p.rows[n + 1]
    if a.cells or b.cells or not p.prose or abs(a.h - b.h) >= 0.35 * max(a.h, b.h) or _BULLET.match(b.text):
        return False
    # Lines far shorter than the column were ended on purpose (an address in a letter).
    right = column_right if p.right - p.left < 0.75 * (column_right - p.left) else p.right
    full, ended, runs_on = p.full(a, b, right), _ended(a.text), _runs_on(b.text)
    if n + 1 in items:
        return False
    if n in items or any(i < n and p.rows[n].x0 > p.rows[i].x0 + 0.5 * a.h for i in items):
        # Inside a list item: what follows is indented under its text.
        first = p.rows[max(i for i in items if i <= n)]
        if b.x0 > first.x0 + 0.5 * a.h:
            return full or runs_on or not ended
    elif b.x0 > a.x0 + 0.8 * a.h and b.x0 > p.left + 0.8 * a.h and abs((a.x0 + a.x1) - (b.x0 + b.x1)) >= a.h:
        return runs_on and not ended  # a first-line indent starts a paragraph
    if runs_on and not ended:
        return full or (p.filled >= 0.5 and a.x1 - a.x0 >= 0.45 * (p.right - p.left))
    return full and (p.flows or flows)


def _items(p):
    """Numbers of the rows that start a list item or a numbered clause."""
    marks = {n: m for n, m in ((n, _marker(r.text)) for n, r in enumerate(p.rows)) if m}
    found = set()
    for n, row in enumerate(p.rows):
        if _BULLET.match(row.text):
            found.add(n)
        elif n in marks:
            style, values = marks[n]
            before = p.rows[n - 1] if n else None
            neighbours = {(kind, value + step) for kind, value in values for step in (-1, 1)}
            in_order = any(k != n and s == style and v & neighbours and abs(p.rows[k].x0 - row.x0) < row.h
                           for k, (s, v) in marks.items())
            if before is None or in_order or _ended(before.text) or not p.full(before, row) \
                    or re.search(r"[;,] (and|or)$", before.text):
                found.add(n)  # and not the tail of "... on or before May / 12. After that ..."
    return found


def join(blocks, slack=0.0):
    """Text with one line per paragraph. ``blocks``: the page's columns, each ([Row], [for each row but
    the last, whether there's a gap after it]). ``slack``: how far off the positions may be, as a share
    of the width."""
    paragraphs = []
    for rows, breaks in blocks:
        usual = statistics.median(r.h for r in rows)
        column_right = max([r.x1 for r in rows if not r.cells and r.h < 1.35 * usual] or [0.0])
        start = 0
        for end in [n + 1 for n, b in enumerate(breaks) if b] + [len(rows)]:
            paragraphs.append((_Paragraph(rows[start:end], slack), column_right))
            start = end
    flows = any(p.flows for p, _right in paragraphs)
    out, last = "", None
    for p, column_right in paragraphs:
        items = _items(p)
        first = p.rows[0]
        if last is None:
            out = first.text
        elif continues(last, p):
            out = _glue(out, first.text)
        else:
            out += "\n\n" + first.text
        for n, row in enumerate(p.rows[1:]):
            out = _glue(out, row.text) if _wrapped(p, n, items, column_right, flows) else out + "\n" + row.text
        last = p
    return out


def continues(p, following):
    """A sentence that carries on after a gap, or at the top of the next column."""
    a, b = p.rows[-1], following.rows[0]
    return (p.prose and len(p.rows) > 1 and not a.cells and not b.cells and _runs_on(b.text) and not _ended(a.text)
            and not _marker(b.text) and not _BULLET.match(b.text) and abs(a.h - b.h) < 0.35 * max(a.h, b.h)
            and p.full(a, b) and following.typical >= 0.5 * p.typical)


def gaps_to_breaks(tops, bottoms, heights):
    """Where the space between lines is clearly larger than usual -> [bool] between rows."""
    gaps = [tops[n + 1] - bottoms[n] for n in range(len(tops) - 1)]
    if not gaps:
        return []
    limit = statistics.median(gaps) + 0.5 * statistics.median(heights)
    return [gap > limit for gap in gaps]


def wide_gaps(gaps, h):
    """Do these spaces between a line's words separate table cells? In a narrow justified column
    they can be just as wide, but then they are all alike."""
    wide = max(gaps, default=0.0)
    return wide > 1.5 * h and not (len(gaps) >= 3 and wide < 4 * h and wide < 1.6 * statistics.median(gaps))


def join_plain(text):
    """The same for text without positions: blank lines separate paragraphs."""
    rows, breaks, blank = [], [], False
    for line in text.split("\n"):
        if not line.strip():
            blank = True
            continue
        if rows:
            breaks.append(blank)
        blank = False
        x0 = len(line) - len(line.lstrip(" "))
        body = line.strip()
        rows.append(Row(body, x0, x0 + width(body), 1.0, "\t" in body or "   " in body or body.count("|") > 1))
    return join([(rows, breaks)], slack=0.12) if rows else ""
