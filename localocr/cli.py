"""Command line: LocalOCR scan.pdf photos/ --engine claude --format markdown --out texts/"""
import argparse
import os
import sys

from . import __version__, config, fetch, inputs, keystore, llm, models, output, paralegal, pipeline
from .engines import api
from .result import join_pages

ENGINES = ["local", "claude", "codex"] + list(api.PROVIDERS)


def parser():
    p = argparse.ArgumentParser(
        prog="localocr", description="Get the text out of images, PDFs, folders, web addresses, the clipboard "
                                     "or the screen. Without arguments the app window opens.",
        epilog="Settings not given here come from the app's own settings.")
    p.add_argument("inputs", nargs="*", metavar="INPUT",
                   help="image, PDF, folder or http(s) address; - reads one image or PDF from standard input")
    p.add_argument("--clipboard", action="store_true", help="read the image on the clipboard")
    p.add_argument("--screen", action="store_true", help="read the whole screen")
    p.add_argument("-e", "--engine", choices=ENGINES,
                   help="local = on this computer; claude / codex = your subscription; the rest use an API key")
    p.add_argument("-m", "--model", help="model for the chosen engine (local: see --list-models)")
    p.add_argument("--list-models", action="store_true", help="show the models that read on this computer")
    p.add_argument("--get-model", metavar="MODEL", help="download one of them (reading never downloads anything)")
    p.add_argument("--base-url", help="server address for --engine custom, e.g. http://localhost:11434/v1")
    p.add_argument("-f", "--format", choices=["text", "markdown", "json"], help="output format")
    p.add_argument("-o", "--out", help="output file, or a folder (one file per input)")
    p.add_argument("--pages", default="", help="PDF/TIFF pages, e.g. 1-3,7")
    p.add_argument("--join-lines", action="store_true", default=None, help="undo line wrapping inside paragraphs")
    p.add_argument("--force-ocr", action="store_true", help="read PDF pages as pictures even if they contain text")
    p.add_argument("--no-fallback", action="store_true", help="fail instead of falling back to this computer")
    p.add_argument("--no-recursive", action="store_true", help="don't look inside subfolders")
    p.add_argument("-c", "--copy", action="store_true", help="also copy the text to the clipboard")
    p.add_argument("--paralegal", metavar="FOLDER", help="organize the inputs into this case folder: sorted and named "
                   "copies, summaries, marked passages, a chronology (all on this computer)")
    p.add_argument("--mark", metavar="WORDS", default="", help="with --paralegal: names or terms to mark, with commas")
    p.add_argument("--pictures-together", action="store_true",
                   help="with --paralegal: loose pictures are the pages of one document, in order of name")
    p.add_argument("--language-model", choices=list(llm.MODELS) + [llm.OWN], help="with --paralegal: which one to use")
    p.add_argument("--get-language-model", metavar="MODEL", nargs="?", const=llm.CATALOGUE[0].key,
                   choices=list(llm.MODELS), help="download what --paralegal needs")
    p.add_argument("--version", action="version", version="LocalOCR " + __version__)
    return p


def settings(args):
    cfg = config.load()
    if args.engine:
        if args.engine in api.PROVIDERS:
            if cfg["api_provider"] != args.engine:
                cfg["api_model"] = ""
            cfg.update(engine="api", api_provider=args.engine)
        else:
            cfg["engine"] = args.engine
    if args.base_url:
        cfg["custom_base_url"] = args.base_url
    if args.model:
        key = {"local": "local_model", "claude": "claude_model", "codex": "codex_model", "api": "api_model"}
        if cfg["engine"] == "local":
            known_model(args.model)
            if not models.get(args.model).installed:
                raise SystemExit("localocr: %s isn't downloaded; run: localocr --get-model %s" % (args.model, args.model))
        cfg[key[cfg["engine"]]] = args.model
    if args.format:
        cfg["format"] = "text" if args.format == "json" else args.format
    if args.join_lines is not None:
        cfg["join_lines"] = args.join_lines
    if args.force_ocr:
        cfg["pdf_text"] = "ocr"
    if args.no_fallback:
        cfg["fallback_local"] = False
    return cfg


def known_model(key):
    if key not in models.MODELS:
        raise SystemExit("localocr: unknown local model %r (choose from %s)" % (key, ", ".join(models.MODELS)))


def list_models():
    for m in models.CATALOGUE:
        print("%-12s %-22s %-18s %s" % (m.key, m.title, "ready" if m.installed else
                                        "download, " + models.megabytes(m.bytes), m.about))
    return 0


def get_model(key, say):
    known_model(key)
    try:
        models.download(key)
    except models.ModelError as exc:
        say(str(exc))
        return 1
    say("%s is ready" % key)
    return 0


def get_language_model(key, say):
    last = 0

    def progress(done, total):
        nonlocal last
        if done - last > 200_000_000 or done == total:
            last = done
            say("%.1f of %.1f GB" % (done / 1e9, total / 1e9))
    try:
        llm.download(key, progress)
    except fetch.FetchError as exc:
        say(str(exc))
        return 1
    say("%s is ready" % llm.get(key).title)
    return 0


def organize(args, say):
    cfg = config.load()
    if args.language_model:
        cfg["paralegal_model"] = args.language_model
    if args.engine == "local" and args.model:
        cfg["local_model"] = args.model
    if args.engine not in (None, "local"):
        say("--paralegal always reads on this computer; ignoring --engine " + args.engine)
    folder = os.path.abspath(args.paralegal)
    if os.path.isdir(folder) and os.listdir(folder) and not paralegal.is_case(folder):
        say("%s already exists and isn't a case folder" % folder)
        return 2
    items, problems = paralegal.gather(args.inputs, args.pictures_together)
    for text in problems:
        say(text)
    if not items:
        say("nothing to organize")
        return 2

    def event(what, n, total, item, *_part):
        if what in ("reading", "studying"):
            say("%s %d of %d: %s" % (what, n + 1, total, item.name))
        elif what == "studied" and item.doc.note:
            say("%s: %s" % (item.name, item.doc.note))
    case = paralegal.Case(os.path.basename(folder), folder, items, cfg, args.mark, event)
    try:
        llm.look(cfg)
        case.run(lambda: llm.open_llm(cfg))
    except (llm.LlmError, OSError) as exc:
        say(str(exc))
        return 1
    print(case.index)
    return 1 if problems or any(i.doc.error or i.doc.note for i in items) else 0


def env_key(name):
    """A saved key, else the provider's usual environment variable (ANTHROPIC_API_KEY...)."""
    return keystore.get(name) or os.environ.get(name.upper(), "")


def main(argv):
    args = parser().parse_args(argv)
    if args.list_models:
        return list_models()
    if args.get_model:
        return get_model(args.get_model, lambda text: print("localocr: " + text, file=sys.stderr))
    if args.get_language_model:
        return get_language_model(args.get_language_model, lambda text: print("localocr: " + text, file=sys.stderr))
    if args.paralegal:
        return organize(args, lambda text: print("localocr: " + text, file=sys.stderr, flush=True))
    cfg = settings(args)
    fmt = args.format or cfg["format"]

    def say(text):
        print("localocr: " + text, file=sys.stderr, flush=True)

    sources, problems = inputs.expand([i for i in args.inputs if i != "-"], not args.no_recursive)
    if "-" in args.inputs:
        sources.append(inputs.Source("stdin", "stdin", data=sys.stdin.buffer.read()))
    try:
        if args.clipboard:
            more, bad = inputs.from_clipboard()
            sources, problems = sources + more, problems + bad
        if args.screen:
            from . import screen

            sources.append(inputs.Source("Screen", "snip", image=screen.grab_all()))
    except (inputs.InputError, RuntimeError) as exc:
        problems.append(str(exc))
    for text in problems:
        say(text)
    failed = bool(problems)
    if not sources:
        if not problems:
            say("nothing to read (see --help)")
        return 1 if problems else 2

    to_folder = args.out and (os.path.isdir(args.out) or args.out.endswith(("/", os.sep)) or len(sources) > 1)
    if to_folder:
        if os.path.isfile(args.out):
            say("%s is a file; with several inputs --out must be a folder" % args.out)
            return 2
        os.makedirs(args.out, exist_ok=True)
    texts, taken = [], set()
    for source in sources:
        try:
            pages = pipeline.read_source(source, cfg, page_range=args.pages, get_key=env_key)
        except inputs.InputError as exc:
            say("%s: %s" % (source.name, exc))
            failed = True
            continue
        for page in pages:
            where = source.name + (" page %d" % page.number if len(pages) > 1 else "")
            if page.note:
                say("%s: %s" % (where, page.note))
            if page.error:
                say("%s: %s" % (where, page.error))
                failed = True
        content = output.render(source.name, pages, fmt)
        texts.append(join_pages(pages))
        if to_folder:
            name = output.saved_name(inputs.url_name(source.name) if source.kind == "url" else source.name, fmt)
            stem, n = name, 2
            while name in taken:  # two inputs with the same file name from different folders
                name, n = "%d-%s" % (n, stem), n + 1
            taken.add(name)
            say("wrote " + output.write(os.path.join(args.out, name), content))
        elif args.out:
            say("wrote " + output.write(args.out, content))
        else:
            if len(sources) > 1 and fmt != "json":
                print("%s==> %s <==" % ("" if len(texts) == 1 else "\n", source.name))
            sys.stdout.write(content)
            sys.stdout.flush()
    if args.copy and texts:
        output.set_clipboard("\n\n".join(texts))
    return 1 if failed else 0
