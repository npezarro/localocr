"""Turn recognised lines (text + box) into text a person would type: columns read one after
the other, table cells kept on their row (tab-separated, so they paste into a spreadsheet),
blank lines between paragraphs, wrapped lines optionally joined."""
import math
import statistics
from dataclasses import dataclass


@dataclass
class Item:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    h: float  # text height (less than y1 - y0 when the line is tilted)

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2


def _is_cjk(ch):
    return "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff" \
        or "\uff00" <= ch <= "\uffef" or "\u3000" <= ch <= "\u303f"


def _width(text):
    """Length in Latin-letter widths (a CJK character is about two)."""
    return sum(2 if _is_cjk(c) else 1 for c in text)


def to_items(lines):
    """Lines -> upright boxes, undoing the page's overall tilt so rows line up."""
    angles, weights = [], []
    for line in lines:
        (ax, ay), (bx, by) = line.box[0], line.box[1]
        if bx - ax > 40:
            angles.append(math.atan2(by - ay, bx - ax))
            weights.append(bx - ax)
    tilt = 0.0
    if angles:
        order = sorted(range(len(angles)), key=lambda i: angles[i])
        half, run = sum(weights) / 2, 0.0
        for i in order:  # weighted median
            run += weights[i]
            if run >= half:
                tilt = angles[i]
                break
        if abs(tilt) > math.radians(20) or abs(tilt) < math.radians(0.3):
            tilt = 0.0
    cos, sin = math.cos(-tilt), math.sin(-tilt)
    items = []
    for line in lines:
        if not line.text.strip():
            continue
        pts = [(x * cos - y * sin, x * sin + y * cos) for x, y in line.box]
        side = (math.dist(line.box[0], line.box[3]) + math.dist(line.box[1], line.box[2])) / 2
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        items.append(Item(line.text.strip(), min(xs), min(ys), max(xs), max(ys), max(1.0, side)))
    return items


def _is_prose_column(items):
    """Columns of running text have several longish lines; table columns have short cells."""
    if len(items) < 4:
        return False
    widths = sorted(_width(i.text) for i in items)
    return widths[len(widths) // 2] >= 18


def _strips(items):
    """Items in horizontal strips: groups with clear space above and below them."""
    out, reach = [], None
    for item in sorted(items, key=lambda i: i.y0):
        margin = 0.2 * item.h  # boxes are drawn a little loose
        if reach is None or item.y0 + margin >= reach:
            out.append([])
        out[-1].append(item)
        reach = max(reach or 0.0, item.y1 - margin)
    return out


def _columns_from(strips, start, minimum):
    """The longest run of strips from ``start`` with an empty gutter all the way down
    -> (end, left items, right items), or None if that isn't two columns of running text."""
    spans, taken, end = [], [], None
    for n in range(start, len(strips)):
        merged = []
        for a, b in sorted(spans + [(i.x0, i.x1) for i in strips[n]]):
            if merged and a - merged[-1][1] < minimum:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        if len(merged) < 2 and len(spans) > 1:
            break  # this strip crosses the last gutter
        spans, end = merged, n + 1
        taken += strips[n]
    for (_a, a), (b, _b) in zip(spans, spans[1:]):
        mid = (a + b) / 2
        left, right = [i for i in taken if i.x1 <= mid], [i for i in taken if i.x0 >= mid]
        if _is_prose_column(left) and _is_prose_column(right):
            return end, left, right
    return None


def _split(items):
    """Blocks in reading order: columns one after the other, everything else top to bottom."""
    if len(items) < 8:  # two columns of at least four lines
        return [items]
    minimum = 0.8 * statistics.median(i.h for i in items)
    strips = _strips(items)
    out, plain, n = [], [], 0
    while n < len(strips):
        found = _columns_from(strips, n, minimum)
        if found:
            n, left, right = found
            out += ([plain] if plain else []) + _split(left) + _split(right)
            plain = []
        else:
            plain = plain + strips[n]
            n += 1
    return out + ([plain] if plain else [])


def rows(items):
    """Group a block's items into visual rows, top to bottom, left to right."""
    out = []
    for item in sorted(items, key=lambda i: i.cy):
        for row in reversed(out[-3:]):
            ref = row[0]
            if abs(item.cy - statistics.mean(i.cy for i in row)) < 0.5 * min(item.h, ref.h) + 0.1 * max(item.h, ref.h) \
                    and all(item.x0 >= o.x1 - 0.5 * o.h or item.x1 <= o.x0 + 0.5 * o.h for o in row):
                row.append(item)
                break
        else:
            out.append([item])
    for row in out:
        row.sort(key=lambda i: i.x0)
    return out


def _cells(row):
    """A row's items grouped into cells: neighbours closer than a tab's worth belong together."""
    cells = [[row[0]]]
    for item in row[1:]:
        prev = cells[-1][-1]
        if item.x0 - prev.x1 > 1.5 * min(prev.h, item.h):
            cells.append([item])
        else:
            cells[-1].append(item)
    return cells


def _table_texts(rs):
    """{row number: text} for rows that form a table, with an empty cell kept as an extra tab
    so every value pastes into its own spreadsheet column."""
    out, n = {}, 0
    while n < len(rs):
        run = []
        while n < len(rs) and len(_cells(rs[n])) > 1:
            run.append(n)
            n += 1
        n += 1
        if len(run) < 3:
            continue
        cells = {r: [(c[0].x0, max(i.x1 for i in c), c) for c in _cells(rs[r])] for r in run}
        columns = []  # x spans; cells that overlap sideways share a column
        for a, b, _c in sorted((c for r in run for c in cells[r]), key=lambda c: c[0]):
            if columns and a < columns[-1][1]:
                columns[-1][1] = max(columns[-1][1], b)
            else:
                columns.append([a, b])
        for r in run:
            where = [next(k for k, (a, b) in enumerate(columns) if a <= c[0] <= b) for c in cells[r]]
            if len(set(where)) != len(where):
                break  # columns aren't clean; leave the whole run as it was
        else:
            for r in run:
                texts = [""] * len(columns)
                for (_a, _b, cell) in cells[r]:
                    k = next(k for k, (a, b) in enumerate(columns) if a <= _a <= b)
                    texts[k] = _row_text(cell)
                out[r] = "\t".join(texts).rstrip("\t")
    return out


def _row_text(row):
    text = row[0].text
    for prev, item in zip(row, row[1:]):
        gap, h = item.x0 - prev.x1, min(prev.h, item.h)
        if gap > 1.5 * h:
            text += "\t"
        elif not (_is_cjk(text[-1]) and _is_cjk(item.text[0])):
            text += " "
        text += item.text
    return text


_BULLETS = ("\u2022", "\u25e6", "\u25aa", "\u2023", "\u00b7", "- ", "* ", "\u2013 ", "\u2014 ")


def _starts_item(text):
    head = text.split(" ", 1)[0]
    return text.startswith(_BULLETS) or (len(head) <= 4 and head[-1:] in ".)" and head[:-1].isalnum()
                                         and not head[:-1].isalpha()) or (len(head) == 2 and head[1] == ")")


def _wraps(rs, breaks):
    """For each row but the last: was it cut only because the next word didn't fit?"""
    out, start = [], 0
    for end in [n + 1 for n, b in enumerate(breaks) if b] + [len(rs)]:
        paragraph = rs[start:end]
        right = max(i.x1 for r in paragraph for i in r)
        prose = statistics.median(sum(_width(i.text) for i in r) for r in paragraph) >= 18
        for row, following in zip(paragraph, paragraph[1:]):
            item = following[0]
            word = item.text[:1] if _is_cjk(item.text[0]) else item.text.split()[0]
            needed = (item.x1 - item.x0) * (_width(word) + 1) / _width(item.text)
            out.append(prose and max(i.x1 for i in row) + needed > right)
        out.append(False)  # the paragraph break itself
        start = end
    return out[:-1]


def _block_text(items, join_lines):
    rs = rows(items)
    if not rs:
        return ""
    tops = [min(i.y0 for i in r) for r in rs]
    bottoms = [max(i.y1 for i in r) for r in rs]
    heights = [statistics.median(i.h for i in r) for r in rs]
    gaps = [tops[n + 1] - bottoms[n] for n in range(len(rs) - 1)]
    h = statistics.median(heights)
    typical = statistics.median(gaps) if gaps else 0.0
    breaks = [gap > max(typical + 0.6 * h, 0.9 * h) for gap in gaps]
    table = _table_texts(rs)
    wraps = _wraps(rs, breaks) if join_lines else [False] * len(gaps)
    out = table.get(0) or _row_text(rs[0])
    for n, row in enumerate(rs[1:]):
        text = table.get(n + 1) or _row_text(row)
        if breaks[n]:
            out += "\n\n" + text
            continue
        wrapped = (wraps[n] and "\t" not in text and "\t" not in out.rsplit("\n", 1)[-1]
                   and abs(heights[n + 1] - heights[n]) < 0.35 * h and not _starts_item(text))
        if not wrapped:
            out += "\n" + text
        elif out[-1:] == "-" and out[-2:-1].isalpha() and text[:1].islower():
            out = out[:-1] + text
        elif _is_cjk(out[-1]) and _is_cjk(text[0]):
            out += text
        else:
            out += " " + text
    return out


def to_text(lines, join_lines=False):
    items = to_items(lines)
    blocks = [_block_text(b, join_lines) for b in _split(items) if b]
    return "\n\n".join(b for b in blocks if b)
