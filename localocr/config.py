"""Settings (data/config.json). Unknown keys are ignored, missing ones get the default."""
import json
import os

from . import paths

DEFAULTS = {
    # Global hotkeys. Blank = off.
    "snip_hotkey": "alt+shift+s",  # drag a box on the screen, get its text
    "clip_hotkey": "alt+shift+c",  # read the image (or image files) on the clipboard
    # What reads the image: "local" (this computer), "claude" (Claude Code login),
    # "codex" (ChatGPT login) or "api" (your own key / server)
    "engine": "local",
    "local_model": "standard",  # see engines/local.py MODELS
    "claude_model": "sonnet",
    "codex_model": "",  # blank = your Codex default
    "claude_path": "",
    "codex_path": "",
    "api_provider": "anthropic",
    "api_model": "",  # blank = provider default
    "custom_base_url": "",
    "online_timeout": 120,
    "fallback_local": True,  # an online engine that fails hands the page to the local one
    "confirm_pages": 25,  # ask before sending more pages than this to an online engine (0 = never)
    "verified": [],  # online engines whose setup check passed on this computer
    "setup_seen": False,
    "update_check": False,  # True = ask GitHub for the latest version number once a day
    "last_update_check": 0,
    "updating_to": "",  # set while an update is being installed
    # Output
    "format": "text",  # "text" or "markdown" (tables and headings; online engines only)
    "join_lines": False,  # True = undo line wrapping inside paragraphs
    "auto_copy": True,
    "auto_paste": False,  # after a snip, also paste into the app you were in
    "auto_save": "off",  # files only: "off", "beside" (next to the original) or "folder"
    "save_folder": "",
    # PDFs
    "pdf_text": "auto",  # "auto" = use a page's own text when it has some; "ocr" = always read the picture
    "pdf_dpi": 200,
    # Watched folder: new images/PDFs dropped there are read and saved as text
    "watch_enabled": False,
    "watch_folder": "",
    # Paralegal: the language model (see llm.py CATALOGUE), or "own" = a server on this computer
    "paralegal_model": "granite",
    "paralegal_server": "http://localhost:11434/v1",
    "paralegal_server_model": "",
    "paralegal_folder": "",  # where case folders go; blank = Documents
    "history_limit": 500,
}


def config_path():
    return os.path.join(paths.data_dir(), "config.json")


def load():
    cfg = dict(DEFAULTS)
    try:
        with open(config_path(), encoding="utf-8") as f:
            stored = json.load(f)
        if isinstance(stored, dict):
            cfg.update({k: v for k, v in stored.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass  # missing or corrupt: run on defaults, don't overwrite the user's file
    return cfg


def save(cfg):
    tmp = config_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, config_path())
