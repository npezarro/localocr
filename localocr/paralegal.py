"""The Paralegal: a pile of files in, an organized case folder out, without leaving this computer.

    Case folder/
      Index.html      overview, chronology, every document with its summary and marked passages
      Index.csv       the same list for a spreadsheet
      Documents/      copies of the originals, named and sorted by type
      Highlighted/    each document as a PDF with the important passages marked
      Text/           what each document says
      .localocr.json  what has been worked out, so adding files later only studies the new ones

Pages are always read by a model on this computer and studied by a language model on this computer,
whatever the rest of the app is set to. Originals are only ever read. Making the folder anew replaces
only files made here before and not changed since."""
import dataclasses
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import threading

from . import __version__, casefile, highlight, inputs, llm, pipeline, report

log = logging.getLogger(__name__)
STATE = ".localocr.json"


class Stopped(Exception):
    pass


@dataclasses.dataclass
class Item:
    """One document of the pile: a file, or several pictures that are its pages."""
    name: str
    sources: list
    doc: casefile.Document = None
    pages: list = None  # [Page]
    files: dict = dataclasses.field(default_factory=dict)  # "Documents" etc. -> path in the case folder


def is_case(folder):
    return os.path.exists(os.path.join(folder, STATE))


def _in_a_case(folder, known):
    if folder not in known:
        parent = os.path.dirname(folder)
        known[folder] = is_case(folder) or (parent != folder and _in_a_case(parent, known))
    return known[folder]


def gather(paths, pictures_together=False):
    """Files and folders -> ([Item], problems). ``pictures_together``: loose pictures from one folder
    are the pages of one document, in the order of their names."""
    sources, problems = inputs.expand([p for p in paths if not inputs.is_url(p)])
    items, together, cases = [], {}, {}
    sources = [s for s in sources if not _in_a_case(os.path.dirname(s.path), cases)]  # not our own copies
    for source in sorted(sources, key=lambda s: inputs.natural(s.name)):
        if pictures_together and not inputs.is_pdf(source):
            folder = os.path.dirname(source.path)
            if folder not in together:
                together[folder] = Item("%s and following" % source.name, [])
                items.append(together[folder])
            together[folder].sources.append(source)
        else:
            items.append(Item(source.name, [source]))
    return items, problems


def word_pattern(words):
    """'Smith, late fee' -> a pattern for those words, whole and in any case."""
    parts = [re.escape(" ".join(w.split())).replace(r"\ ", r"\s+") for w in re.split(r"[,;\n]", words) if w.strip()]
    return re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(sorted(parts, key=len, reverse=True)), re.I) if parts else None


class Case:
    def __init__(self, title, folder, items, cfg, words="", on_event=lambda *a: None, cancel=None):
        self.title, self.folder, self.items, self.words = title, folder, items, words
        self.on_event, self.cancel = on_event, cancel or threading.Event()
        self.cfg = dict(cfg, engine="local", format="text", join_lines=True, fallback_local=False)
        self.overview, self.state, self.used = [], self._load(), set()
        self.model = ""

    # ------------------------------------------------------------------ what is already known
    def _load(self):
        try:
            with open(os.path.join(self.folder, STATE), encoding="utf-8") as f:
                state = json.load(f)
            return state if state.get("version") == 1 else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        os.makedirs(self.folder, exist_ok=True)
        path = os.path.join(self.folder, STATE)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.state, f)
        os.replace(path + ".tmp", path)

    def _check(self):
        if self.cancel.is_set():
            raise Stopped()

    # ------------------------------------------------------------------ the work
    def run(self, open_llm):
        """``open_llm()`` -> an llm.Llm. Raises Stopped, llm.LlmError or OSError; what is finished is kept."""
        self.state = {"version": 1, "documents": self.state.get("documents", {}), "made": self.state.get("made", {})}
        total = len(self.items)
        for n, item in enumerate(self.items):
            self._check()
            self.on_event("reading", n, total, item)
            self._read(item, n, total)
        self._find_duplicates()
        with open_llm() as model:
            self.model = model.name
            for n, item in enumerate(self.items):
                self._check()
                self.on_event("studying", n, total, item)
                self._study(item, model, n, total)
                self.on_event("studied", n, total, item)
            self._check()
            self.on_event("overview", total, total, None)
            try:
                self.overview = casefile.overview([i.doc for i in self.items if self._counts(i)], model)
            except llm.LlmGone:
                raise
            except llm.LlmError as exc:  # the rest is still worth having
                log.warning("overview: %s", exc)
        self.on_event("writing", total, total, None)
        self.write()

    @staticmethod
    def _counts(item):
        return not item.doc.error and not item.doc.duplicate_of

    def _read(self, item, n, total):
        item.doc = casefile.Document(item.name)
        item.pages = []
        try:
            for source in item.sources:
                item.pages += pipeline.read_source(
                    source, self.cfg, cancel=self.cancel,
                    on_page=lambda page, of: self.on_event("page", n, total, item, page.number, of))
            for index, page in enumerate(item.pages):
                page.index = index
            item.doc.pages = [p.layouts.get(True, p.text) for p in item.pages]
            failed = [str(p.number) for p in item.pages if p.error]
            if failed and len(failed) == len(item.pages):
                item.doc.error = item.pages[0].error
        except pipeline.Cancelled:
            raise Stopped()
        except inputs.InputError as exc:
            item.doc.error = str(exc)

    def _find_duplicates(self):
        seen = {}
        for item in self.items:
            print_ = re.sub(r"\W+", "", " ".join(item.doc.pages).lower())
            if item.doc.error or len(print_) < 40:
                continue
            if print_ in seen:
                item.doc.duplicate_of = seen[print_].name
            else:
                seen[print_] = item

    def _study(self, item, model, n, total):
        if not self._counts(item):
            return
        known = self.state["documents"]
        key = "%s %s" % (hashlib.sha256("\f".join(item.doc.pages).encode()).hexdigest(), model.name)
        self.used.add(key)
        if key in known:
            item.doc = casefile.from_dict(known[key], item.name)
        else:
            try:
                item.doc = casefile.study(item.name, item.doc.pages, model, lambda part, parts: (
                    self._check(), self.on_event("part", n, total, item, part, parts)))
            except llm.LlmGone:
                raise
            except llm.LlmError as exc:
                log.warning("%s: %s", item.name, exc)
                item.doc.type, item.doc.title = "Other", item.name
                item.doc.note = "Not summarized: %s." % exc
                return
            known[key] = dataclasses.asdict(item.doc)
            self._save()

    # ------------------------------------------------------------------ the case folder
    def write(self):
        pattern, used = word_pattern(self.words), set()
        os.makedirs(self.folder, exist_ok=True)
        self._remove_old()
        for item in sorted(self.items, key=lambda i: (i.doc.date or "9999", inputs.natural(i.name))):
            self._check()
            doc = item.doc
            doc.words = [casefile.Finding(p, m.start(), m.end(), casefile.around(text, m.start(), m.end()), m.group())
                         for p, text in enumerate(doc.pages) for m in pattern.finditer(text)] if pattern else []
            item.stem = _file_name(doc, item.name, used)
            self._copy(item)
            if doc.error:
                continue
            self._text(item)
            if not doc.duplicate_of:
                self._highlight(item)
        self.index = self._path("Index.html")
        self.table = self._path("Index.csv")
        report.write(self, self.index, self.table, __version__)
        for item in self.items:
            for path in item.files.get("Documents", []) + [item.files.get("Text"), item.files.get("Highlighted")]:
                self._made(path)
        self._made(self.index)
        self._made(self.table)
        # A document taken out of the case doesn't leave its text behind.
        self.state["documents"] = {k: v for k, v in self.state["documents"].items() if k in self.used}
        self._save()

    def _made(self, path):
        if path and os.path.exists(path):
            now = os.stat(path)
            self.state["made"][os.path.relpath(path, self.folder).replace(os.sep, "/")] = [now.st_size, now.st_mtime_ns]

    def _remove_old(self):
        """What an earlier run made, unless someone changed it since."""
        for name, stamp in self.state["made"].items():
            path = os.path.join(self.folder, *name.split("/"))
            try:
                now = os.stat(path)
                if [now.st_size, now.st_mtime_ns] == stamp:
                    os.remove(path)
                    os.removedirs(os.path.dirname(path)) if os.path.dirname(path) != self.folder else None
            except OSError:  # gone already, open in another program, or a folder that isn't empty
                pass
        self.state["made"] = {}
        os.makedirs(self.folder, exist_ok=True)

    def _path(self, *parts):
        """A path in the case folder that doesn't exist yet."""
        path = os.path.join(self.folder, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        (stem, end), n = os.path.splitext(path), 1
        while os.path.exists(path):
            n += 1
            path = "%s (%d)%s" % (stem, n, end)
        return path

    def _copy(self, item):
        kind = "Could not be read" if item.doc.error else "Duplicates" if item.doc.duplicate_of else item.doc.type
        item.files = {"Documents": []}
        for n, source in enumerate(item.sources):
            number = " (page %02d)" % (n + 1) if len(item.sources) > 1 else ""
            path = self._path("Documents", kind, item.stem + number + os.path.splitext(source.path)[1].lower())
            shutil.copy2(source.path, path)
            os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)  # Windows can't replace a read-only copy later
            item.files["Documents"].append(path)

    def _text(self, item):
        path = item.files["Text"] = self._path("Text", item.stem + ".txt")
        with open(path, "w", encoding="utf-8") as f:
            pages = item.doc.pages
            f.write("\n\n".join("%s%s" % ("--- page %d ---\n" % (n + 1) if len(pages) > 1 else "", text)
                                for n, text in enumerate(pages)) + "\n")

    def _highlight(self, item):
        marks = {}
        for kind, found in (("key", item.doc.findings), ("word", item.doc.words)):
            for f in found:
                marks.setdefault(f.page, []).append((f.start, f.end, kind, f.word))
        path = self._path("Highlighted", item.stem + ".pdf")
        try:
            highlight.write_pdf(item.sources, item.pages, marks, path)
            item.files["Highlighted"] = path
        except Exception:  # the rest of the case is still worth having
            log.exception("highlighting %s", item.name)
            item.doc.note = "The highlighted copy couldn't be made."


def _file_name(doc, name, used):
    """'2024-06-10 Tidewater invoice'; the original name when there's nothing better."""
    title = doc.title if not (doc.error or doc.duplicate_of) and doc.title else os.path.splitext(name)[0]
    base = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", " ", "%s %s" % (doc.date, title))
    base = " ".join(base.split())[:80].rstrip(". ") or "Document"
    stem, n = base, 1
    while stem.lower() in used:
        n += 1
        stem = "%s (%d)" % (base, n)
    used.add(stem.lower())
    return stem
