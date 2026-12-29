"""The Paralegal without a real language model: a stand-in answers, everything around it is real."""
import csv
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time

import pytest
from conftest import picture

from localocr import casefile, config, fetch, highlight, inputs, llm, paralegal, pipeline
from localocr.engines import api


class Clerk:
    """Answers like a language model would, and remembers what it was asked."""
    name = "Clerk"

    def __init__(self, **answer):
        self.asked, self.answer = [], answer

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        pass

    def ask(self, system, user, schema, max_tokens=900):
        self.asked.append(user)
        fields = schema["properties"]
        if "overview" in fields:
            return {"overview": [{"point": "The rent was paid late.", "documents": [1, 2, 99]}]}
        if "points" in fields:
            return {"points": [1, 3]}
        first = int(re.search(r"^\[(\d+)\]", user, re.M).group(1))
        out = {"summary": [{"point": "Rent of $1,775.50 was not paid by Zelda.", "sentence": first}],
               "key_sentences": [first + 1, 9999]}
        if "type" in fields:
            out.update(type="Letter or notice", title="Notice about rent", date="August 15, 2024",
                       people=["Lena Brandt", "Nobody Atall"])
        return dict(out, **self.answer)


LETTER = ["NOTICE OF DEFAULT", "August 15, 2024", "Lena Brandt owes rent of $1,775.50.", "Pay within ten days."]


@pytest.fixture
def pile(tmp_path):
    folder = tmp_path / "pile"
    folder.mkdir()
    picture(LETTER).save(folder / "IMG_2.png")
    picture(LETTER).save(folder / "IMG_2 copy.jpg", quality=92)
    picture(["INVOICE 77", "Total due: $640.00 by June 3, 2024", "Lena Brandt"]).save(folder / "IMG_10.png")
    (folder / "broken.pdf").write_bytes(b"%PDF-1.4 nothing here")
    return folder


def run(pile, folder, clerk, **kwargs):
    items, problems = paralegal.gather([str(pile)], kwargs.pop("together", False))
    assert not problems
    case = paralegal.Case("Brandt", str(folder), items, dict(config.DEFAULTS, engine="claude"), **kwargs)
    case.run(lambda: clerk)
    return case


def tree(folder):
    return sorted(os.path.relpath(os.path.join(d, f), folder).replace(os.sep, "/")
                  for d, _dirs, files in os.walk(folder) for f in files)


def test_case_folder(pile, tmp_path):
    before = {f: (pile / f).read_bytes() for f in os.listdir(pile)}
    folder, clerk = tmp_path / "Brandt", Clerk()
    case = run(pile, folder, clerk, words="brandt, total due")
    assert tree(folder) == sorted([
        ".localocr.json", "Index.csv", "Index.html", "Documents/Could not be read/broken.pdf",
        "Documents/Duplicates/IMG_2 copy.jpg", "Documents/Invoice or receipt/2024-06-03 Notice about rent.png",
        "Documents/Letter or notice/2024-08-15 Notice about rent.png", "Highlighted/2024-06-03 Notice about rent.pdf",
        "Highlighted/2024-08-15 Notice about rent.pdf", "Text/2024-06-03 Notice about rent.txt",
        "Text/2024-08-15 Notice about rent.txt", "Text/IMG_2 copy.txt"])
    assert {f: (pile / f).read_bytes() for f in os.listdir(pile)} == before  # originals untouched
    assert len(clerk.asked) == 3  # two documents and the overview; not the duplicate or the broken one

    page = (folder / "Index.html").read_text(encoding="utf-8")
    assert "Check: Zelda not found in the document." in page and "Nobody Atall" not in page
    assert "Pay within ten days" not in re.sub(r"<tr>.*?</tr>", "", page)
    assert "<td class=date>2024-06-03</td>" in page and "<mark class=word>Total due</mark>" in page
    assert "broken.pdf" in page and "has the same text as" in page and "<script" not in page
    for href in re.findall(r'href="([^"#]+)', page):
        assert os.path.exists(os.path.join(folder, *inputs.urllib.parse.unquote(href).split("/"))), href
    with open(folder / "Index.csv", encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.DictReader(f))) == 4
    assert case.overview[0][1] == [i.doc for i in sorted(case.items, key=lambda i: i.doc.date) if i.doc.date]

    # Again with one more file: only that one is studied. A file changed by hand stays.
    note = folder / "Text" / "2024-08-15 Notice about rent.txt"
    note.write_text("my own notes")
    picture(["Lena, I paid the rent today.", "Please confirm."]).save(pile / "IMG_11.png")
    again = Clerk(title="Message about payment", type="Text message or chat", date="")
    run(pile, folder, again)
    assert len(again.asked) == 2 and "I paid the rent" in again.asked[0]
    assert note.read_text() == "my own notes" and "Text/2024-08-15 Notice about rent (2).txt" in tree(folder)
    assert "Documents/Text message or chat/Message about payment.png" in tree(folder)

    # Without a document: nothing of it is left, not even in the notes for next time.
    os.remove(pile / "IMG_10.png")
    last = Clerk()
    run(pile, folder, last)
    assert len(last.asked) == 1 and "INVOICE" not in (folder / ".localocr.json").read_text(encoding="utf-8")
    assert not any("2024-06-03" in f for f in tree(folder))


def test_pictures_as_pages_and_not_reading_itself(pile, tmp_path):
    os.remove(pile / "broken.pdf")
    folder = pile / "My case"
    case = run(pile, folder, Clerk(), together=True)
    assert [s.name for s in case.items[0].sources] == ["IMG_2.png", "IMG_2 copy.jpg", "IMG_10.png"]
    assert len([f for f in tree(folder) if "(page 0" in f]) == 3
    assert len(paralegal.gather([str(pile)])[0]) == 3  # not the copies in the case folder inside it


def test_stop(pile, tmp_path):
    cancel = threading.Event()
    with pytest.raises(paralegal.Stopped):
        run(pile, tmp_path / "c", Clerk(), cancel=cancel, on_event=lambda what, *_a: what == "studying" and cancel.set())
    assert not (tmp_path / "c" / "Index.html").exists()


def test_a_failing_answer_keeps_the_document(pile, tmp_path):
    class Broken(Clerk):
        def ask(self, *args, **kwargs):
            raise llm.LlmError("the language model gave an answer that can't be read")
    os.remove(pile / "broken.pdf")
    case = run(pile, tmp_path / "c", Broken())
    page = (tmp_path / "c" / "Index.html").read_text(encoding="utf-8")
    assert not case.overview and "Not summarized" in page and "Documents/Other/IMG_10.png" in "\n".join(tree(tmp_path / "c"))


def test_a_model_that_ends_stops_the_work_and_what_is_done_is_kept(pile, tmp_path):
    class Dies(Clerk):
        def ask(self, *args, **kwargs):
            if self.asked:
                raise llm.LlmGone("the language model ended unexpectedly")
            return super().ask(*args, **kwargs)
    with pytest.raises(llm.LlmGone):
        run(pile, tmp_path / "c", Dies())
    clerk = Clerk()
    run(pile, tmp_path / "c", clerk)
    assert len(clerk.asked) == 2  # the other document and the overview


def test_a_failed_overview_costs_only_the_overview(pile, tmp_path):
    class Half(Clerk):
        def ask(self, system, user, schema, max_tokens=900):
            if "overview" in schema["properties"]:
                raise llm.LlmError("cut off")
            return super().ask(system, user, schema)
    case = run(pile, tmp_path / "c", Half())
    assert not case.overview and "<h2>Overview" not in (tmp_path / "c" / "Index.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------------- the parts
def test_sentences():
    text = ["Mr. Hale met Dr. A. Cole on Jan. 5, 2024 at 9 a.m. in St. Paul. He owes $1.50. \u201cPay now!\u201d she said.\nNo. 4 is next."]
    found = casefile.sentences(text)
    assert [s.text for s in found] == ["Mr. Hale met Dr. A. Cole on Jan. 5, 2024 at 9 a.m. in St. Paul.", "He owes $1.50.",
                                       "\u201cPay now!\u201d she said.", "No. 4 is next."]
    assert all(text[s.page][s.start:s.end] == s.text for s in found)


def test_dates():
    assert casefile.dates("On March 4, 2024, 5th of May 2023, 2022-01-31, 6/7/24, 31.12.2023 and Jun 19,2024; "
                          "not 13/45/2024 or June 2024") == [
        "2024-03-04", "2023-05-05", "2022-01-31", "2024-06-07", "2023-12-31", "2024-06-19"]


@pytest.mark.parametrize("claim, missing", [
    ("Lena Brandt owes $1,775.50 for July.", []), ("Brandt's rent is 1775.50.", []),
    ("Lena Brandt owes $1,757.50.", ["1,757.50"]), ("The tenant, Lena Grant, owes rent.", ["Grant"]),
    ("Due on August 16, 2024.", ["August 16, 2024"]), ("Due on August 15, 2024.", []),
    ("Signed on July 15, 2024 for $5.", ["July 15, 2024", "5"]), ("Due in June.", ["June"]), ("Then the Tenant and Mrs Vale paid.", ["Mrs", "Vale"])])
def test_what_is_not_in_the_document(claim, missing):
    assert casefile.not_in(claim, "Lena Brandt owes $1,775.50 for July. August 15, 2024.") == missing


def test_a_month_written_as_a_number_counts():
    assert casefile.not_in("Signed on March 4, 2024.", "Date: 3/4/2024") == []


def test_long_documents_are_studied_in_parts_and_shortened():
    clerk = Clerk()
    pages = ["\n".join("Clause %d of page %d says something about the lease of the shop." % (n, p) for n in range(60))
             for p in range(12)]
    doc = casefile.study("long.pdf", pages, clerk)
    parts = [a for a in clerk.asked if "(part " in a]
    assert len(parts) >= 4 and max(map(len, parts)) < casefile.CHUNK * 1.4
    assert all(any(s in a for a in parts) for p in pages for s in p.split("\n"))  # nothing skipped
    assert len(doc.summary) <= casefile.POINTS and len(doc.findings) == len(parts)
    assert len({f.page for f in doc.findings}) > 3


@pytest.mark.parametrize("text, kind", [
    ("COMMERCIAL LEASE AGREEMENT\nThis Lease is made on", "Contract or lease"),
    ("From: A <a@x>\nTo: B <b@x>\nDate: Mon\nSubject: Report on the lease\n\nHello", "Email"),
    ("IN THE SUPERIOR COURT\nCase No. 5\nA INC., Plaintiff, v. B LLC, Defendant.\nCOMPLAINT", "Court document"),
    ("INVOICE No. 7731\nTidewater", "Invoice or receipt"), ("INVOICENo.7731\nTidewater", "Invoice or receipt"), ("Property Inspection Report\nBy", "Report"),
    ("NOTICE OF DEFAULT\nAugust 15", "Letter or notice"), ("March 3, 2024\n\nDear Mr. Hale,\nThe lease", "Letter or notice"),
    ("We signed the lease agreement yesterday and it went well.\nThe report is due.", ""), ("Sunset Pizza\nMenu", "")])
def test_type_the_document_states(text, kind):
    assert casefile.says_it_is(text) == kind


@pytest.mark.parametrize("text, title, answer, kind", [
    ("Corner Cafe\nLatte 4.50", "Receipt for Corner Cafe", "Other", "Invoice or receipt"),
    ("Corner Cafe\nLatte 4.50", "Receipt for Corner Cafe", "Notes", "Notes"),  # a real answer stands
    ("Sunset Pizza\nMenu", "Menu with a note about the lease", "Other", "Other"),
    ("NOTICE OF DEFAULT\nAugust 15", "Report on a default", "Other", "Letter or notice")])
def test_title_helps_when_the_model_gives_up(text, title, answer, kind):
    assert casefile.sort(text, title, answer) == kind


@pytest.mark.parametrize("written, shown", [
    ("It ends in 2029, as stated in sentence [4].", "It ends in 2029."),
    ("He may deduct it within 72 hours, per sentences [6] and [11-12].", "He may deduct it within 72 hours."),
    ("She paid. (Documents: [2], [3])", "She paid."),
    ("The work was urgent. (Sentences: 2, 3 and 4)", "The work was urgent."),
    ("Garlic bread ($5)-[5].", "Garlic bread ($5)."),
    ("A long-term lease, 2024-2029 [3].", "A long-term lease, 2024-2029."),
    ("Section [a] of the lease [sic] in 2024.", "Section [a] of the lease [sic] in 2024."),
    ("He got two sentences (2 years each).", "He got two sentences (2 years each)."),
    ("x" * 80 + " and half a wo", "x" * 80 + " and half a\u2026")])
def test_points_are_tidied(written, shown):
    assert casefile._whole_words(written, 95) == shown


def test_words():
    assert paralegal.word_pattern(" , ") is None
    found = paralegal.word_pattern("Smith, late  fee, C++").findall("smith Smithson LATE\nfee C++ late fees")
    assert found == ["smith", "LATE\nfee", "C++"]


# ---------------------------------------------------------------------- highlighting
def marked(path, page=0):
    """Average colour under each highlight, as a PDF reader shows it."""
    import pypdfium2

    with pypdfium2.PdfDocument(path) as doc:
        return doc[page].render(scale=1).to_pil().convert("RGB")


def test_highlight_pdf_and_picture(sample, tmp_path):
    for name in (n for n in os.listdir(os.path.dirname(sample("check.png"))) if n.endswith((".pdf", ".png"))):
        source = inputs.Source(name, "file", sample(name))
        pages = pipeline.read_source(source, dict(config.DEFAULTS))
        text = pages[0].layouts[True]
        word = re.search(r"[A-Za-z]{4,}", text)
        out = str(tmp_path / (name + ".pdf"))
        highlight.write_pdf([source], pages, {0: [(word.start(), word.end(), "key", "why")]}, out)
        image = marked(out)
        yellow = [(i % image.width, i // image.width) for i, (r, g, b) in enumerate(image.get_flattened_data()
                  if hasattr(image, "get_flattened_data") else image.getdata()) if r > 230 and g > 190 and b < 90]
        assert len(yellow) > 30, name
        xs = [x for x, _y in yellow]
        assert max(xs) - min(xs) < image.width * 0.6, name  # the word, not the page


# ---------------------------------------------------------------------- the language model's server
def test_only_this_computer():
    assert all(map(api.is_loopback, ("http://localhost:1/v1", "http://127.0.0.1/", "http://[::1]:5/v1")))
    assert not any(map(api.is_loopback, ("http://127.example.com/v1", "http://example.com", "", "http://10.0.0.2/v1")))
    with pytest.raises(llm.LlmError):
        llm.open_llm(dict(config.DEFAULTS, paralegal_model="own", paralegal_server="http://example.com/v1"))
    with pytest.raises(llm.LlmError, match="isn't downloaded"):
        llm.open_llm(dict(config.DEFAULTS))


def serve(handler):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_own_server():
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            text = '{"a": 1}' if len(seen) == 1 else '{"a": '
            body = json.dumps({"choices": [{"message": {"content": text}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass
    server = serve(Handler)
    with llm.Llm(url="http://127.0.0.1:%d/v1" % server.server_port, name="m") as model:
        assert model.ask("s", "u", {"type": "object"}) == {"a": 1}
        with pytest.raises(llm.LlmError):
            model.ask("s", "u", {"type": "object"})
        server.shutdown()
        server.server_close()
        with pytest.raises(llm.LlmGone, match="doesn't answer"):
            model.ask("s", "u", {"type": "object"})
    assert seen[0]["model"] == "m" and seen[0]["response_format"]["json_schema"]["schema"] == {"type": "object"}


def test_own_server_is_checked_before_any_reading():
    there, cfg = ["one"], dict(config.DEFAULTS, paralegal_model="own", paralegal_server_model="")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/v1/models"
            body = json.dumps({"data": [{"id": name} for name in there]}).encode()
            self.send_response(200 if there else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass
    server = serve(Handler)
    cfg["paralegal_server"] = "http://127.0.0.1:%d/v1/" % server.server_port
    llm.look(cfg)
    assert llm.open_llm(cfg).name == "one"  # the only one there needs no typing
    there.append("two")
    with pytest.raises(llm.LlmError, match="one, two"):
        llm.look(cfg)
    there.clear()  # a server that keeps no list
    with pytest.raises(llm.LlmError, match="type the name"):
        llm.look(cfg)
    llm.look(dict(cfg, paralegal_server_model="mine"))
    server.shutdown()
    server.server_close()
    with pytest.raises(llm.LlmGone, match="Is it running"):
        llm.look(dict(cfg, paralegal_server_model="mine"))
    with pytest.raises(llm.LlmError, match="on this computer"):
        llm.look(dict(cfg, paralegal_server="http://192.0.2.1/v1"))
    with pytest.raises(llm.LlmError, match="isn't downloaded"):
        llm.look(dict(cfg, paralegal_model="qwen4"))


STANDIN = """import http.server, socket, sys
socket.getfqdn = lambda name="": name or "localhost"  # as in conftest.py, which this process doesn't load
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
http.server.HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Handler).serve_forever()
"""
APP = """import sys, time
from localocr import llm
model = llm.Llm(sys.executable, "standin").__enter__()
print(model.url, flush=True)
time.sleep(120)
"""


def test_the_engine_ends_when_the_app_is_killed(tmp_path):
    """On every system: nobody is left with gigabytes in use after a crash."""
    (tmp_path / "standin.py").write_text(STANDIN)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(tmp_path), root]), LOCALOCR_DATA_DIR=str(tmp_path / "data"))
    app = subprocess.Popen([sys.executable, "-c", APP], env=env, stdout=subprocess.PIPE, text=True)
    try:
        health = app.stdout.readline().strip().replace("/v1", "/health")

        def answers():
            try:
                with llm.LOOPBACK.open(health, timeout=5) as response:
                    return response.status == 200
            except OSError:
                return False
        assert health.startswith("http://127.0.0.1:") and answers()
    finally:
        app.kill()
        app.wait(10)
        app.stdout.close()
    end = time.monotonic() + 15
    while answers() and time.monotonic() < end:
        time.sleep(0.2)
    assert not answers()


def test_download_tries_again_by_itself(tmp_path, monkeypatch):
    data, asked = os.urandom(900_000), []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.headers.get("Range"))
            start = int(asked[-1][6:-1]) if asked[-1] else 0
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start:start + 400_000])  # and hangs up

        def log_message(self, *_a):
            pass
    server = serve(Handler)
    monkeypatch.setattr(fetch.time, "sleep", lambda _s: None)
    url, got = "http://127.0.0.1:%d/m" % server.server_port, []
    fetch.fetch(url, str(tmp_path / "m"), len(data), fetch.hashlib.sha256(data).hexdigest(), got.append)
    assert (tmp_path / "m").read_bytes() == data and sum(got) == len(data) and len(asked) == 3
    server.shutdown()
    server.server_close()
    asked.clear()
    with pytest.raises(fetch.FetchError, match="can't reach"):
        fetch.fetch(url, str(tmp_path / "n"), 5, "0" * 64)
    assert os.listdir(tmp_path) == ["m"]


@pytest.mark.parametrize("ranges", [True, False])
def test_download_goes_on_where_it_stopped(tmp_path, monkeypatch, ranges):
    data = os.urandom(3_000_000)
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.headers.get("Range"))
            start = int(asked[-1][6:-1]) if asked[-1] and ranges else 0
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            try:
                self.wfile.write(data[start:])
            except OSError:
                pass

        def log_message(self, *_a):
            pass
    server = serve(Handler)
    monkeypatch.setattr(fetch, "KEEP", 1_000_000)
    target, cancel, got = str(tmp_path / "m.gguf"), threading.Event(), []
    url, digest = "http://127.0.0.1:%d/m" % server.server_port, fetch.hashlib.sha256(data).hexdigest()

    def count(n):
        got.append(n)
        if sum(got) > 1_500_000:
            cancel.set()
    with pytest.raises(fetch.Stopped):
        fetch.fetch(url, target, len(data), digest, count, cancel)
    left = os.path.getsize(target + ".part")
    assert left > 1_000_000 and not os.path.exists(target)
    got.clear()
    fetch.fetch(url, target, len(data), digest, got.append)
    assert asked == [None, "bytes=%d-" % left] and sum(got) == len(data)
    with open(target, "rb") as f:
        assert f.read() == data
    with pytest.raises(fetch.FetchError, match="changed on the way"):
        fetch.fetch(url, str(tmp_path / "other"), len(data), "0" * 64)
    assert os.listdir(tmp_path) == ["m.gguf"]
    server.shutdown()
