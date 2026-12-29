# Third-party components

LocalOCR's own code is MIT licensed (see `LICENSE`). The downloadable builds bundle these
components, each under its own license:

| Component | Used for | License |
|---|---|---|
| PP-OCRv6 models (PaddlePaddle), converted by RapidAI | text recognition | Apache-2.0 |
| RapidOCR | running the models | Apache-2.0 |
| ONNX Runtime | running the models | MIT |
| OpenCV, with FFmpeg libraries | image processing | Apache-2.0, LGPL-2.1 (FFmpeg) |
| NumPy, Shapely, pyclipper | geometry | BSD, BSD (GEOS: LGPL-2.1), MIT |
| Pillow | image files | MIT-CMU |
| pi-heif, with libheif and libde265 | HEIC photos | BSD-3-Clause, LGPL-3.0 (libheif, libde265) |
| pypdfium2, PDFium | PDF files | Apache-2.0 / BSD-3-Clause |
| python-mss | screenshots (Windows) | MIT |
| tkinterdnd2, tkdnd | drag and drop | MIT, BSD |
| pynput | paste shortcut | LGPL-3.0 |
| pyperclip | clipboard (Windows) | BSD |
| keyring, cryptography | storing API keys in the OS keychain | MIT, Apache-2.0 / BSD |
| anthropic | Claude API | Apache-2.0 |
| certifi | list of trusted certificates | MPL-2.0 |
| pystray | tray icon (Windows) | LGPL-3.0 |
| PyWinRT | Windows OCR | MIT |
| PyObjC | macOS system APIs, Apple Vision | MIT |
| Python, Tcl/Tk | runtime and UI | PSF, Tcl license |
| PyInstaller bootloader | packaging | GPL-2.0 with bootloader exception |

The LGPL components are included unmodified as separate files inside the app folder and can be
replaced by the user.

Downloaded on request (not bundled): other PP-OCRv5 and PP-OCRv6 models by PaddlePaddle, converted to
ONNX by RapidAI (Apache-2.0). They are attached unchanged, with the license, to this project's
`models-1` release.

For the Paralegal, also downloaded on request and unchanged: llama.cpp (MIT) from its GitHub releases, and
from Hugging Face the language model you pick: Granite 4.2 by IBM (Apache-2.0) or Qwen3.5 by Alibaba
(Apache-2.0, converted by Unsloth).

The files in `samples/` are made up and drawn by `scripts/make_assets.py`.
