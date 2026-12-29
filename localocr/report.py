"""Index.html and Index.csv of a case folder. The page is one plain file: no scripts, nothing loaded
from anywhere, so it opens on any computer and can be printed."""
import csv
import html
import os
import urllib.parse
from datetime import date

from . import casefile

_CSS = """
:root{--ink:#1d2330;--soft:#667085;--line:#dfe3ea;--bg:#f6f7f9;--card:#fff;--link:#2949c7;--key:#fff0a8;--word:#c4ecff;--warn:#9a5b00}
@media (prefers-color-scheme:dark){:root{--ink:#e7eaf0;--soft:#9aa4b5;--line:#343b49;--bg:#171a21;--card:#1f242e;
--link:#9db2ff;--key:#5b4d10;--word:#17485e;--warn:#f0b45a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,"Segoe UI",sans-serif}
main{max-width:980px;margin:0 auto;padding:32px 20px 80px}h1{margin:0;font-size:28px;line-height:1.2}
h2{margin:40px 0 10px;font-size:20px}h3{margin:28px 0 8px;font-size:15px;color:var(--soft)}
a{color:var(--link)}.soft{color:var(--soft)}.small{font-size:14px}p{margin:8px 0}ul{margin:8px 0;padding-left:22px}li{margin:4px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 18px;margin:10px 0;break-inside:avoid}
.card h4{margin:0;font-size:17px}.wide{overflow-x:auto}table{border-collapse:collapse;width:100%;background:var(--card)}
th,td{text-align:left;vertical-align:top;padding:7px 12px;border:1px solid var(--line)}th{font-size:14px;color:var(--soft)}
td.date{white-space:nowrap;font-variant-numeric:tabular-nums}mark{background:var(--key);color:inherit;padding:1px 3px}
mark.word{background:var(--word)}.warn{color:var(--warn)}
@media print{body{background:#fff}main{max-width:none;padding:0}}
"""


def _e(text):
    return html.escape(str(text))


def _link(case, path, label, page=None):
    if not path:
        return _e(label)
    parts = os.path.relpath(path, case.folder).split(os.sep)
    href = "/".join(urllib.parse.quote(p) for p in parts) + ("#page=%d" % (page + 1) if page is not None else "")
    return '<a href="%s">%s</a>' % (href, _e(label))


def _marked(case, item, label, page=None):
    return _link(case, item.files.get("Highlighted"), label, page)


def _doubt(missing):
    return ' <span class="warn small">Check: %s not found in the document.</span>' % _e(
        ", ".join(missing)) if missing else ""


def _name(item):
    return item.doc.title or item.name


def write(case, page_path, table_path, version):
    items = sorted(case.items, key=lambda i: (i.doc.date or "9999", i.stem.lower()))
    good = [i for i in items if not i.doc.error and not i.doc.duplicate_of]
    by_doc = {id(i.doc): i for i in items}
    with open(page_path, "w", encoding="utf-8") as f:
        f.write(_page(case, items, good, by_doc, version))
    with open(table_path, "w", encoding="utf-8-sig", newline="") as f:
        table = csv.writer(f)
        table.writerow(["Date", "Type", "Title", "Pages", "People", "Summary", "File", "Original name", "Note"])
        for i in items:
            d = i.doc
            table.writerow([_cell(v) for v in (
                d.date, d.type if i in good else "", _name(i), len(d.pages), "; ".join(d.people),
                " ".join(p for p, _page, _missing in d.summary),
                os.path.relpath(i.files["Documents"][0], case.folder), i.name,
                d.error or ("Duplicate of %s" % d.duplicate_of if d.duplicate_of else d.note))])


def _cell(value):
    """Text from a document must not run as a formula when the list is opened in a spreadsheet."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t") else value


def _page(case, items, good, by_doc, version):
    out = ["<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>",
           "<title>%s</title><style>%s</style><main>" % (_e(case.title), _CSS),
           "<h1>%s</h1>" % _e(case.title),
           "<p class=soft>%d document%s, organized on %s by LocalOCR %s on this computer.</p>" % (
               len(items), "s" * (len(items) != 1), date.today().strftime("%B %d, %Y").replace(" 0", " "), version),
           "<p class='small soft'>Types, titles, summaries and the choice of passages come from a small language model "
           "(%s). It can miss or misread things, so check anything important against the original. Quoted passages and "
           "the chronology are the documents' own words, as read by OCR.</p>" % _e(case.model)]
    if case.overview:
        out.append("<h2>Overview</h2><ul>")
        for point, docs, missing in case.overview:
            cited = ", ".join(_marked(case, by_doc[id(d)], _name(by_doc[id(d)])) for d in docs if id(d) in by_doc)
            out.append("<li>%s <span class='small soft'>(%s)</span>%s</li>" % (_e(point), cited, _doubt(missing)))
        out.append("</ul>")
    out += _chronology(case, good)
    out.append("<h2>Documents</h2>")
    for kind in casefile.TYPES:
        same = [i for i in good if i.doc.type == kind]
        if same:
            out.append("<h3>%s (%d)</h3>" % (_e(kind), len(same)))
            out += [_card(case, i) for i in same]
    words = [(i, f) for i in good for f in i.doc.words]
    if case.words.strip():
        out.append("<h2>Words you asked for</h2><p class=soft>%s</p>" % _e(case.words))
        out.append("<ul>%s</ul>" % "".join("<li>%s <span class='small soft'>%s, page %d</span></li>" % (
            _quote(f), _marked(case, i, _name(i), f.page), f.page + 1) for i, f in words[:500])
            if words else "<p>None of them were found.</p>")
    twins, failed = [i for i in items if i.doc.duplicate_of], [i for i in items if i.doc.error]
    if twins:
        out.append("<h2>Duplicates</h2><ul>%s</ul>" % "".join(
            "<li>%s has the same text as %s</li>" % (_e(i.name), _e(i.doc.duplicate_of)) for i in twins))
    if failed:
        out.append("<h2>Could not be read</h2><ul>%s</ul>" % "".join(
            "<li>%s: %s</li>" % (_e(i.name), _e(i.doc.error)) for i in failed))
    return "\n".join(out) + "\n</main></html>\n"


def _quote(f):
    text = _e(f.text)
    word = _e(f.word)
    return text.replace(word, "<mark class=word>%s</mark>" % word, 1)


def _chronology(case, good):
    rows, seen = [], set()
    for i in good:
        for day, page, sentence in i.doc.events:
            if (day, sentence) not in seen:
                seen.add((day, sentence))
                rows.append((day, i, page, sentence))
    if not rows:
        return []
    rows.sort(key=lambda r: r[0])
    body = "".join("<tr><td class=date>%s</td><td>%s</td><td>%s</td></tr>" % (
        day, _e(s if len(s) < 400 else s[:400] + "\u2026"), _marked(case, i, _name(i), page)) for day, i, page, s in rows)
    return ["<h2>Chronology</h2><p class='small soft'>Every sentence with a full date in it. Dates written only in "
            "numbers are read as month/day/year.</p><div class=wide><table><tr><th>Date</th><th>What the document says</th>"
            "<th>Where</th></tr>%s</table></div>" % body]


def _card(case, item):
    d = item.doc
    out = ["<div class=card><h4>%s</h4><p class='small soft'>%s%d page%s, was %s</p>" % (
        _e(_name(item)), (d.date + ", ") if d.date else "undated, ", len(d.pages), "s" * (len(d.pages) != 1), _e(item.name))]
    out.append("<ul>%s</ul>" % "".join("<li>%s%s%s</li>" % (
        _e(point), " <span class='small soft'>p.\u00a0%d</span>" % (page + 1) if page is not None and len(d.pages) > 1 else "",
        _doubt(missing)) for point, page, missing in d.summary) if d.summary else "")
    if d.findings:
        out.append("<p class='small soft'>Marked passages</p><ul>%s</ul>" % "".join(
            "<li><mark>%s</mark> <span class='small'>%s</span></li>" % (
                _e(f.text), _marked(case, item, "page %d" % (f.page + 1), f.page)) for f in d.findings))
    if d.people:
        out.append("<p class=small><span class=soft>Names:</span> %s</p>" % _e(", ".join(d.people)))
    if d.note:
        out.append("<p class='small warn'>%s</p>" % _e(d.note))
    links = [_link(case, path, label) for label, path in (
        ("Highlighted copy", item.files.get("Highlighted")), ("Original", item.files["Documents"][0]),
        ("Text", item.files.get("Text"))) if path]
    return "".join(out) + "<p class=small>%s</p></div>" % " \u00b7 ".join(links)
