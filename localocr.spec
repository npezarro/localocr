# PyInstaller spec: one-folder build (portable: unzip and run).
import os
import sys

sys.path.insert(0, SPECPATH)  # noqa: F821 (injected by PyInstaller)

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

from localocr import __version__

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

# rapidocr's package data is its settings plus the bundled models (Standard + the rotation check).
datas = collect_data_files("rapidocr") + collect_data_files("tkinterdnd2") + [
    ("samples", "samples"),
    ("assets/icon.png", "assets"),
]
binaries = collect_dynamic_libs("onnxruntime") + collect_dynamic_libs("pypdfium2_raw")
hidden = collect_submodules("rapidocr.inference_engine.onnxruntime") + ["pi_heif", "tkinterdnd2"]
if IS_WIN:
    hidden += ["pynput.keyboard._win32", "pynput.mouse._win32", "pystray._win32"] + collect_submodules("winrt")
    datas += collect_data_files("winrt")  # its modules are described by _table.pywinrt files
elif IS_MAC:
    hidden += ["pynput.keyboard._darwin", "pynput.mouse._darwin", "AppKit", "Quartz", "Vision",
               "ApplicationServices"]
else:
    hidden += ["pynput.keyboard._xorg", "pynput.mouse._xorg"]

a = Analysis(
    ["run_localocr.py"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["matplotlib", "pandas", "scipy", "IPython", "pytest", "reportlab", "torch", "paddle"],
)
pyz = PYZ(a.pure)


def exe(name, console):
    return EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, console=console,
               icon="assets/icon.ico" if IS_WIN else None)


# Windows programs either own a console or don't, so the command line is a second small .exe.
programs = [exe("LocalOCR", False)] + ([exe("localocr-cli", True)] if IS_WIN else [])
coll = COLLECT(*programs, a.binaries, a.datas, name="LocalOCR")
if IS_MAC:
    app = BUNDLE(
        coll,
        name="LocalOCR.app",
        bundle_identifier="ca.pezant.localocr",
        icon="build/icon.icns" if os.path.exists("build/icon.icns") else None,
        version=__version__,
        info_plist={
            "CFBundleShortVersionString": __version__,
            "NSHighResolutionCapable": True,
            "NSScreenCaptureUsageDescription": "LocalOCR reads the part of the screen you select.",
            "LSMinimumSystemVersion": "13.0",
            # Lets you drop files on the Dock icon and use Open With.
            "CFBundleDocumentTypes": [{
                "CFBundleTypeName": "Image or PDF", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
                "LSItemContentTypes": ["public.image", "com.adobe.pdf"]}],
        },
    )
