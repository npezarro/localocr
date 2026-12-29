# LocalOCR

Get the text out of anything you can see: screenshots, photos, scans, PDFs. It reads **on your own
computer** by default, offline and free, and can use your **Claude or ChatGPT subscription**, an
**API key** or **your own server** when a page needs more.

Windows and macOS. A sibling of [LocalFlow](https://github.com/npezarro/localflow), with the same
idea for pictures instead of speech.

Its **[Paralegal](#paralegal)** takes a whole pile of images and PDFs and turns it into an organized case
folder: sorted, named, summarized, highlighted and put in order of time, without sending anything
anywhere.

Press **Alt+Shift+S** anywhere (Option+Shift+S on a Mac), drag a box, and the text is on your
clipboard.

## What it reads

| Input | How |
|---|---|
| Part of the screen | **Alt+Shift+S** in any app, or the *Snip screen* button |
| Image or files on the clipboard | **Alt+Shift+C**, or *Paste image* |
| Files | drag and drop, *Open files*, or drop them on the app's icon |
| Whole folders | drag and drop, or *Open folder* (subfolders included) |
| Web address of an image or PDF | *Web address* |
| A watched folder | Settings: every new file that arrives is read and saved as text |
| Command line | files, folders, addresses, clipboard, screen or standard input ([below](#command-line)) |

Formats: PNG, JPEG, WebP, HEIC (iPhone photos), TIFF (multi-page), BMP, GIF, AVIF, JPEG 2000, PDF.
Pages of a PDF that already contain text are copied exactly, without OCR; scanned pages are read as
pictures.

Columns are read one after the other, table cells stay on their row separated by tabs (paste them
into a spreadsheet), and pages that are sideways, upside down or slightly tilted are straightened.

*Join wrapped lines* turns wrapped text back into paragraphs. Lists, numbered clauses, headings, tables
and addresses keep their lines. You can switch it on or off after reading; everything in the list
follows.

## Who does the reading

Pick it at the top right of the window. The line below it always says whether images leave your
computer. Anything online is switched on only after it has read a test picture correctly.

| Engine | Cost | Images go to | Good for |
|---|---|---|---|
| **This computer** (default) | free | nowhere | clean print and screenshots, 50 languages |
| **Claude subscription** | your Pro/Max plan, through Claude Code | Anthropic | handwriting, photos, complex pages |
| **ChatGPT subscription** | your ChatGPT plan, through the Codex CLI | OpenAI | same |
| **API key**: Claude, OpenAI, Gemini, Mistral OCR | what you use | that provider | same, without a subscription |
| **Your own server**: Ollama, LM Studio, vLLM | free | your server | larger private models |

If an online engine fails (no connection, usage limit), the page is read on this computer instead
and the result says so. You can turn that off. Before more than 25 pages go online it asks first.

### Models on this computer

Pick one next to *Read with*. Standard comes with the app; *More models...* downloads others with one
click and removes them again.

| Model | Download | Good for |
|---|---|---|
| **Standard** | included | Most pages. 50 languages |
| **Accurate** | 139 MB | Small, faint or messy print. Much slower |
| **English** | 8 MB | Printed English. No stray accents |
| **Fast** | 6 MB | Clean pages, in half the time |
| **Korean** | 13 MB | Korean and English |
| **Russian, Ukrainian** | 8 MB | Russian, Ukrainian, Belarusian and English |
| **Cyrillic** | 8 MB | Bulgarian, Serbian, Mongolian, Kazakh and others |
| **Greek** | 8 MB | Greek and English |
| **Thai** | 8 MB | Thai and English |
| **Hindi** | 8 MB | Hindi, Marathi, Nepali and others in Devanagari |
| **Tamil** | 8 MB | Tamil and English |
| **Telugu** | 8 MB | Telugu and English |
| **Built into Windows or macOS** | nothing to download | the system's own reader |

Which one is best depends on your pages, so try them: read a page, open *More models...* and press
*Compare*. Every model you have reads the same page, and the words that differ are marked. *Read again
with* does the same for a whole document.

Models come from [this project's releases](https://github.com/npezarro/localocr/releases/tag/models-1)
and are checked on arrival. Reading never downloads anything, so once you have the models you want you
can disconnect. For a computer that is never online, copy the files from that page into the *Models
folder*.

For Ollama: `ollama pull glm-ocr`, then choose *Your own server*. Nothing else to fill in.
Tested on a computer without a graphics card, it read plain text correctly but left out one column of
the sample receipt (the built-in model got it right), and a page took up to two minutes. Raise *Time
limit* in Settings if pages fall back to this computer, and check tables against the original.

## Paralegal

For a pile of documents you can't hand to an online service. Drop images, PDFs or folders on the
*Paralegal* tab and press *Start*. You get a new folder with:

- **Index.html**: an overview, a summary of each document with page references, the passages that
  matter, a chronology of every dated sentence, and links to everything. It prints well.
- **Documents**: copies of the originals, sorted by type and named by date and subject, for example
  `Invoice or receipt/2024-06-10 Plumbing repair invoice.jpg`. Duplicates are set aside.
- **Highlighted**: each document as a PDF with the important passages marked, and in blue any names or
  terms you asked for.
- **Text**: a transcript of each document. **Index.csv**: the list for a spreadsheet.

The originals are only read, never moved or changed. If more documents arrive later, add them and press
*Start* again: only the new ones are studied. Screenshots of one long document can be treated as its pages.

It needs a language model that runs on your computer. Pick one in the tab and press *Download*, once:

| Model | Download | |
|---|---|---|
| **Qwen3.5 4B** | 2.7 GB | Best: most careful about who did what to whom |
| **Granite 4.2 3B** | 2.2 GB | Somewhat faster, misses more |
| **Qwen3.5 2B** | 1.3 GB | Smallest and quickest, for slow computers. Gets things wrong more often |

Without a graphics card, count on up to a minute for a one-page document. It uses up to 6 GB of memory
while it works, so close other big programs on a computer with 8 GB. After *Stop*, *Start* goes on where
it left off.

Your own server works too (Ollama, LM Studio), as long as it runs on the same computer. On an Intel Mac
that is the only way.

**Check what it writes.** This is a small model, not a lawyer, and it can miss things or get them wrong.
What can be made certain is: marked passages, quotes and the chronology are the documents' own words as
read, never written by the model, and a date, number or name in a summary that isn't in the document is
flagged. Misread print stays misread, so for anything that counts, look at the original.

## Install

Download from [Releases](https://github.com/npezarro/localocr/releases/latest):

- **Windows**: `LocalOCR-Setup-x64.exe`, or `LocalOCR-windows-x64.zip` to run without installing.
  The app isn't code-signed, so Windows shows "Windows protected your PC" the first time: click
  *More info*, then *Run anyway*.
- **macOS 13 or later**: `LocalOCR-macos-arm64.dmg` (Apple silicon) or `LocalOCR-macos-intel.dmg`.
  The app isn't notarized, so macOS refuses the first time: open *System Settings > Privacy &
  Security*, scroll down and click *Open Anyway*. The first snip asks for *Screen Recording*
  permission; allow it, then quit and reopen LocalOCR.

The zips are portable: settings, history and models stay in the `data` folder next to the app.

**Updates:** *Check for updates* is in Settings (on Windows also in the menu of the tray icon). It shows
what's new, and if you agree it downloads the right file, checks it and restarts the new version.
Settings, history and models are kept. Version 0.1.0 can't do this yet, so update that one by hand: run
the new installer, or unzip the new version and move your `data` folder into it. On a Mac, macOS may
ask for Screen Recording permission again after an update.

## Command line

`localocr-cli.exe` on Windows (in the app's folder),
`/Applications/LocalOCR.app/Contents/MacOS/LocalOCR` on macOS, `python run_localocr.py` from source.

```
localocr-cli scan.pdf                                   text to the terminal
localocr-cli photos/ --out texts/                       one text file per picture
localocr-cli form.jpg --engine claude --format markdown tables and headings kept
localocr-cli book.pdf --pages 10-20 --join-lines        only some pages, line wrapping undone
localocr-cli page.png --format json                     lines with positions and confidence
localocr-cli --clipboard --copy                         clipboard picture in, text out
localocr-cli --list-models                              the models for this computer
localocr-cli --get-model english                        download one (then: --model english)
localocr-cli --get-language-model                       download what the Paralegal needs
localocr-cli pile/ --paralegal "Smith case" --mark "Smith, deposit"
```

`--engine` takes `local`, `claude`, `codex`, `anthropic`, `openai`, `gemini`, `mistral` or `custom`.
API keys come from the app's settings or the usual variables (`ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`, `GEMINI_API_KEY`, `MISTRAL_API_KEY`). The exit code is 0 when everything was read,
1 when something failed. The command line doesn't ask before sending many pages.

## Privacy

- With *This computer*, images are never sent anywhere. The self-test that every build has to pass
  reads its samples with the network cut off. The app connects only to download a model or a web
  address when you ask for it, or to an online engine you chose.
- The Paralegal always works on this computer, even if an online engine is chosen for reading. Its
  language model runs as a separate program that accepts connections only from this computer, with a
  password made up for each run, and it ends with the app.
- There is no account and no telemetry. It looks for updates only when you press *Check for updates*,
  unless you switch on the daily check in Settings.
- History keeps the recognised **text** (last 500 results) in a plain file on your computer, never
  the images. Clear it in the History tab.
- API keys are kept in Windows Credential Manager or the macOS Keychain.
- Online engines get the page image and are bound by that provider's terms. The default Claude API
  model, Claude Opus 5.6, requires 30-day data retention at Anthropic; if Anthropic's safety filter
  declines a page, the request is retried on another Claude model.

## Limits

- Handwriting is hit and miss with the local models. Use an online engine for it.
- Formulas and complicated tables: use an online engine with the Markdown format.
- Password-protected PDFs have to be unlocked first.
- It produces text, Markdown or JSON, not searchable PDFs.
- Linux works from source (X11), without a tray icon.

## From source

```
python -m pip install -r requirements.txt        # Python 3.12
python run_localocr.py
python -m pip install pytest reportlab && python -m pytest -q
```

MIT licensed. Bundled components: [THIRD_PARTY.md](THIRD_PARTY.md).
