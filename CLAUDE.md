# LocalOCR

Desktop OCR app (Windows, macOS; Linux from source): snip, clipboard, files, folders, web
addresses, watched folder and a command line. Reads locally by default; optional Claude / ChatGPT
subscriptions, API keys or an OpenAI-compatible server. Sibling of `localFlow`; the two share
structure and conventions, not code.

## Layout
- `localocr/inputs.py` anything -> page images (lazy); `pipeline.py` page -> text (engine choice,
  fallback, parallel online pages); `output.py` clipboard / paste / files. `app.py`, `cli.py` and
  `watch.py` are front ends over those three.
- `localocr/engines/`: `local.py` (PP-OCRv6 through RapidOCR), `system.py` (Apple Vision / Windows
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

## Rules
- Local means local: nothing in the local path may open a connection. `tests/test_local.py` and the
  self-test block sockets to prove it. Keep `onnxruntime.disable_telemetry_events()`.
- Subscriptions must not bill an API key: `subscription.KEY_VARS` are removed from the CLI's
  environment.
- `prompts.SYSTEM` goes on a Windows command line through a `.cmd`: one line, no quotes, `%`, `&`, `<`, `>`.
- Tk only on the main thread. Everything else posts to `App.ui_q`.
- Pixel sizes in the UI go through `ui.px()`.
- Never overwrite a user's file: results are saved as `<name>.ocr.txt`.
- Version pins that look old are deliberate; see `requirements.txt`.
- No secrets, no personal documents as test data: samples are drawn by the script.

## Context
`context.md` and `progress.md` are local working notes (gitignored).
