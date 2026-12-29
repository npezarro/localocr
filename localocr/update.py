"""Update LocalOCR from its GitHub releases, from inside the app.

1. Ask GitHub for the latest release. Nothing about you or your pages is sent.
2. Pick the file that matches how this copy was installed: the Windows installer, the Windows zip,
   or the Mac zip for this kind of Mac.
3. Download it and check it against the SHA-256 GitHub publishes for it.
4. Hand over to the installer, or to a small script that waits for LocalOCR to quit, swaps the
   program files and starts it again. If the swap fails, it puts the old ones back.
The data folder, and anything else you keep next to the app, is left alone."""
import hashlib
import json
import logging
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

from . import __version__, paths

log = logging.getLogger(__name__)
REPO = "https://github.com/npezarro/localocr"
API = "https://api.github.com/repos/npezarro/localocr/releases/latest"
PAGE = REPO + "/releases/latest"
IS_WIN, IS_MAC = sys.platform == "win32", sys.platform == "darwin"
AGENT = {"User-Agent": "LocalOCR"}


class UpdateError(RuntimeError):
    """Worded for the user."""


def current_version():
    return os.environ.get("LOCALOCR_PRETEND_VERSION") or __version__  # for the update tests


def parse(version):
    """'v0.10.2' -> (0, 10, 2); None for a tag that isn't an app version."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", version.strip())
    return tuple(int(n or 0) for n in match.groups()) if match else None


def install_kind():
    """'installer', 'portable', 'mac', or 'source' (nothing to replace: point at the page)."""
    if not paths.is_frozen():
        return "source"
    if IS_MAC:
        return "mac"
    if IS_WIN:
        return "installer" if os.path.exists(os.path.join(paths.install_root(), "unins000.exe")) else "portable"
    return "source"


def asset_name(kind):
    return {"installer": "LocalOCR-Setup-x64.exe", "portable": "LocalOCR-windows-x64.zip",
            "mac": "LocalOCR-macos-%s.zip" % ("arm64" if platform.machine() == "arm64" else "intel")}.get(kind)


def check(timeout=20):
    """-> {available, current, latest, notes, page, kind, asset}. Raises UpdateError."""
    url = os.environ.get("LOCALOCR_UPDATE_API") or API  # for the update tests
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=timeout) as resp:
            release = json.load(resp)
    except urllib.error.HTTPError as exc:
        raise UpdateError("GitHub is limiting requests from this network; try again in an hour"
                          if exc.code in (403, 429) else "GitHub answered with error %d" % exc.code)
    except (OSError, ValueError) as exc:
        raise UpdateError("couldn't reach GitHub (%s)" % getattr(exc, "reason", exc))
    latest = parse(str(release.get("tag_name", "")))
    if latest is None:
        raise UpdateError("couldn't tell which version is the latest")
    kind = install_kind()
    assets = {a["name"]: a for a in release.get("assets", [])}
    return {"available": latest > (parse(current_version()) or (0, 0, 0)), "current": current_version(),
            "latest": ".".join(map(str, latest)), "notes": (release.get("body") or "").strip(),
            "page": release.get("html_url") or PAGE, "kind": kind, "asset": assets.get(asset_name(kind))}


def blocked(info):
    """Why this copy can't replace itself, or '' when it can."""
    if info["kind"] == "source":
        return "This copy runs from source."
    if not info["asset"]:
        return "The release has no file for this computer."
    if info["kind"] == "mac" and paths.is_translocated():
        return "macOS is running LocalOCR from a temporary place. Move it to Applications and open it from there."
    if info["kind"] != "installer" and not os.access(paths.install_root(), os.W_OK):
        return "LocalOCR can't change the folder it's in (%s)." % paths.install_root()
    return ""


def download(asset, folder, progress=lambda done, total: None):
    """Fetch a release file and check it. Raises UpdateError, leaving nothing behind."""
    path, total = os.path.join(folder, asset["name"]), int(asset.get("size") or 0)
    digest = str(asset.get("digest") or "")
    if not digest.startswith("sha256:"):
        raise UpdateError("GitHub gave no checksum for the download")
    sha, done = hashlib.sha256(), 0
    try:
        request = urllib.request.Request(asset["browser_download_url"], headers=AGENT)
        with urllib.request.urlopen(request, timeout=60) as resp, open(path, "wb") as out:
            while True:
                block = resp.read(1 << 18)
                if not block:
                    break
                out.write(block)
                sha.update(block)
                done += len(block)
                progress(done, total)
    except OSError as exc:
        raise UpdateError("the download stopped (%s)" % getattr(exc, "reason", exc))
    if digest[7:] != sha.hexdigest():
        os.remove(path)
        raise UpdateError("the download is incomplete or changed; nothing was installed")
    return path


def _ps(path):
    return "'" + path.replace("'", "''") + "'"


def portable_script(new, app, pid, exe, work):
    """Windows zip: wait for LocalOCR to quit, swap _internal (so no old module is left behind),
    copy the files beside it over, start again. A folder with a file in use can't be renamed, so
    nothing is half replaced; if copying fails, the old folder goes back."""
    old_internal, internal = os.path.join(app, "_internal.old"), os.path.join(app, "_internal")
    return "\r\n".join([
        "$ErrorActionPreference = 'Stop'",
        "try { Wait-Process -Id %d -Timeout 120 } catch {}" % pid,
        "$moved = $false",
        "for ($i = 0; $i -lt 20 -and -not $moved; $i++) {",
        "  try {",
        "    if (Test-Path -LiteralPath %s) { Remove-Item -LiteralPath %s -Recurse -Force }" % ((_ps(old_internal),) * 2),
        "    Rename-Item -LiteralPath %s -NewName '_internal.old'; $moved = $true" % _ps(internal),
        "  } catch { Start-Sleep -Milliseconds 700 }",
        "}",
        "if ($moved) {",
        "  robocopy %s %s /E /XD %s /R:5 /W:1 /NFL /NDL /NJH /NJS | Out-Null"
        % (_ps(new), _ps(app), _ps(os.path.join(new, "data"))),
        "  if ($LASTEXITCODE -lt 8) { try { Remove-Item -LiteralPath %s -Recurse -Force } catch {} }" % _ps(old_internal),
        "  else {",
        "    try { Remove-Item -LiteralPath %s -Recurse -Force } catch {}" % _ps(internal),
        "    Rename-Item -LiteralPath %s -NewName '_internal'" % _ps(old_internal),
        "  }",
        "}",
        "Start-Process -FilePath %s" % _ps(exe),
        "Set-Location $env:TEMP",
        "try { Remove-Item -LiteralPath %s -Recurse -Force } catch {}" % _ps(work),
    ]) + "\r\n"


def mac_script(new, app, pid, work):
    new, app, old, work = (shlex.quote(p) for p in (new, app, app + ".old", work))
    return "\n".join([
        "#!/bin/sh",
        "n=0; while kill -0 %d 2>/dev/null && [ $n -lt 120 ]; do sleep 1; n=$((n+1)); done" % pid,
        "rm -rf %s" % old,
        "if mv %s %s; then" % (app, old),
        "  if ditto %s %s; then rm -rf %s; else rm -rf %s; mv %s %s; fi" % (new, app, old, app, old, app),
        "fi",
        "open %s" % app,
        "rm -rf %s" % work,
    ]) + "\n"


def _spawn(cmd):
    """Start something that outlives LocalOCR, without what PyInstaller put in our environment (the
    new copy would look for its files in the old one)."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("_PYI") and k not in ("LOCALOCR_PRETEND_VERSION", "LOCALOCR_UPDATE_API")}
    kwargs = {"env": env, "close_fds": True, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL, "cwd": tempfile.gettempdir()}
    if IS_WIN:
        kwargs["creationflags"] = 0x00000200 | 0x08000000  # its own group, no window
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


def apply(info, progress=lambda done, total: None):
    """Download the update and hand over. LocalOCR should quit as soon as this returns."""
    problem = blocked(info)
    if problem:
        raise UpdateError(problem)
    work, app = tempfile.mkdtemp(prefix="localocr-update-"), paths.install_root()
    try:
        path = download(info["asset"], work, progress)
        new = os.path.join(work, "new")
        if info["kind"] == "installer":
            _spawn([path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"])
        elif info["kind"] == "portable":
            with zipfile.ZipFile(path) as z:
                z.extractall(new)
            script = os.path.join(work, "update.ps1")
            with open(script, "w", encoding="utf-8-sig") as f:
                f.write(portable_script(os.path.join(new, "LocalOCR"), app, os.getpid(),
                                        os.path.join(app, "LocalOCR.exe"), work))
            _spawn(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script])
        else:
            subprocess.run(["ditto", "-x", "-k", path, new], check=True)  # keeps links and the signature
            target = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
            script = os.path.join(work, "update.sh")
            with open(script, "w", encoding="utf-8") as f:
                f.write(mac_script(os.path.join(new, "LocalOCR", "LocalOCR.app"), target, os.getpid(), work))
            _spawn(["/bin/sh", script])
    except UpdateError:
        shutil.rmtree(work, ignore_errors=True)
        raise
    except (OSError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        shutil.rmtree(work, ignore_errors=True)
        raise UpdateError("couldn't start the update (%s)" % exc)


def run(out):
    """--update-now OUT.json: check and update without asking (the packaged-app tests use this)."""
    result = {"ok": False}
    try:
        info = check()
        result.update({k: info[k] for k in ("current", "latest", "kind", "available")})
        if info["available"]:
            apply(info)
        result["ok"] = True
    except UpdateError as exc:
        result["error"] = str(exc)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f)
    return 0 if result["ok"] else 1
