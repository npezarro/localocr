# LocalOCR

Desktop OCR app (Windows, macOS; Linux from source): snip, clipboard, files, folders, web
addresses, watched folder and a command line. Reads locally by default; optional Claude / ChatGPT
subscriptions, API keys or an OpenAI-compatible server. Sibling of `localFlow`; the two share
structure and conventions, not code.

## Layout
- `localocr/inputs.py` anything -> page images (lazy); `pipeline.py` page -> text (engine choice,
  fallback, parallel online pages); `output.py` clipboard / paste / files. `app.py`, `cli.py` and
  `watch.py` are front ends over those three.
- `localocr/models.py`: catalogue of local models, download and removal; `models_ui.py` is its window
  (compare on your own page). Files live on the `models-1` release: `scripts/publish_models.py`.
- `localocr/joining.py`: which line breaks are only wrapping. One set of rules for OCR boxes, PDF text
  and online engines; `tests/test_joining.py` lists the layouts it must get right.
- `localocr/update.py`: in-app updates from GitHub releases; CI updates the packaged apps for real
  against `scripts/fake_release.py`.
- Paralegal: `paralegal.py` (pile -> case folder), `casefile.py` (sentences, dates, what the model is
  asked and how its answers are checked), `highlight.py` (text position -> place on the page, marked PDF),
  `report.py` (Index.html/csv), `llm.py` (llama.cpp server and models), `paralegal_ui.py` (the tab).
  `fetch.py` is the shared download. Compare the language models on a made-up case with
  `gh workflow run "language models"`; the case comes from `scripts/sample_case.py`.
- `localocr/engines/`: `local.py` (PP-OCR models through RapidOCR), `system.py` (Apple Vision / Windows
  OCR), `subscription.py` (claude / codex CLIs), `api.py`, `bands.py` (cuts very tall images),
  `prompts.py`.
- `layout.py` turns boxes into reading order, columns, tables and paragraphs.
- `selftest.py`: `--selftest` (offline proof) and `--smoke-ui` (drives a real snip). CI runs both on
  every packaged build and uploads screenshots as `results-<platform>`.

## Commands
- Tests: `python -m pytest -q` (`tests/test_local.py` runs the real model). On a small machine set
  `OMP_NUM_THREADS=1` before running groups in parallel: ONNX Runtime threads spin.
- Window on a headless box: start `Xvnc :99 -SecurityTypes None -localhost`, then
  `DISPLAY=:99 python run_localocr.py --smoke-ui out.json`.
- Assets: `python scripts/make_assets.py`.
- Release: set `__version__`, commit, tag `v<version>`, push the tag. The tag must match or CI fails.
  Windows/macOS builds don't run on ordinary pushes; use `gh workflow run build -f platform=windows`.
  Once published, run `gh workflow run "update check" -f from=v<previous version>`: a real update from GitHub.

## Rules
- Local means local: nothing in the local path may open a connection. `tests/test_local.py` and the
  self-test block sockets to prove it. Keep `onnxruntime.disable_telemetry_events()`.
- The language model answers with sentence numbers, never with quotations, so marks and quotes can't be
  invented. Keep it that way, and keep `casefile.not_in` over everything it words itself.
- The Paralegal never uses an online engine and never touches the originals. In a case folder it replaces
  only files it made that haven't changed since.
- To move to a newer llama.cpp or model, change build, sizes and hashes together in `llm.py`.
- Only the Models window, the Paralegal tab, `--get-model` and `--get-language-model` download models. Never replace a file on the `models-1`
  release: released apps check its hash.
- Subscriptions must not bill an API key: `subscription.KEY_VARS` are removed from the CLI's
  environment.
- `prompts.SYSTEM` goes on a Windows command line through a `.cmd`: one line, no quotes, `%`, `&`, `<`, `>`.
- Tk only on the main thread. Everything else posts to `App.ui_q`.
- Pixel sizes in the UI go through `ui.px()`.
- No connection the user didn't ask for: the daily update check is off until they switch it on.
- Never overwrite a user's file: results are saved as `<name>.ocr.txt`.
- Version pins that look old are deliberate; see `requirements.txt`.
- No secrets, no personal documents as test data: samples are drawn by the script.

## Context
`context.md` and `progress.md` are local working notes (gitignored).
