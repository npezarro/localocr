"""A small language model on this computer, for the Paralegal tab: llama.cpp's server, reachable only
from this computer and only with a password made up for each run, and stopped when the work is done.
Or a server the user already runs here (Ollama, LM Studio). No text can go to another machine; the only
other connection is the download the user asks for, checked against the hashes below."""
import ctypes
import http.client
import json
import logging
import os
import platform
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass

from . import fetch, paths
from .engines.api import is_loopback

log = logging.getLogger(__name__)
CONTEXT = 8192  # tokens for the question, the pages and the answer
LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
OWN = "own"  # the choice "my own server"
_NOT_HERE = "your own server has to run on this computer, for example http://localhost:11434/v1"

BUILD = "b13801"
_URL = "https://github.com/ggml-org/llama.cpp/releases/download/%s/llama-%s-bin-" % (BUILD, BUILD)
ENGINES = {  # (system, processor): (file, bytes, sha256). There is no build for Intel Macs.
    ("win32", "x64"): (
        "win-vulkan-x64.zip", 31226274, "302b14a070213d5d51ffa39feb1ca55e1036f3a86ca02278d364af42b5b481a1"),
    ("darwin", "arm64"): (
        "macos-arm64.tar.gz", 17971464, "b528a0c51f007101cc419bc9141da0a6e1149ad2e063e29138359c977c344183"),
    ("linux", "x64"): (
        "ubuntu-x64.tar.gz", 24875564, "55a4deab44cd11f9543c1f081e48155137dcc11d4a887116a86aa85b0e85b48f"),
    ("linux", "arm64"): (
        "ubuntu-arm64.tar.gz", 20310054, "de787e8dc48bbc6d9b8028c11e8655ee61226196d49beff1e78ab97c3df8e2d6"),
}


@dataclass(frozen=True)
class Model:
    key: str
    title: str
    about: str
    url: str
    bytes: int
    sha256: str

    @property
    def file(self):
        return os.path.join(folder(), os.path.basename(self.url))

    @property
    def installed(self):
        try:
            return os.path.getsize(self.file) == self.bytes
        except OSError:
            return False


_HF = "https://huggingface.co/%s/resolve/%s/%s"
CATALOGUE = [
    Model("qwen4", "Qwen3.5 4B", "Best", _HF % (
        "unsloth/Qwen3.5-4B-GGUF", "e87f176479d0855a907a41277aca2f8ee7a09523", "Qwen3.5-4B-Q4_K_M.gguf"),
        2740937888, "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4"),
    Model("granite", "Granite 4.2 3B", "Faster", _HF % (
        "ibm-granite/granite-4.2-3b-GGUF", "c40945d71cd90f249a56985e8155551a9188dc30", "granite-4.2-3b-Q4_K_M.gguf"),
        2244011552, "e0406663965846ae22a403456eb826ccce5f450840491f71952f18a7cb78e7d5"),
    Model("qwen2", "Qwen3.5 2B", "Quickest, least careful", _HF % (
        "unsloth/Qwen3.5-2B-GGUF", "f6d5376be1edb4d416d56da11e5397a961aca8ae", "Qwen3.5-2B-Q4_K_M.gguf"),
        1280835840, "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"),
]
MODELS = {m.key: m for m in CATALOGUE}


class LlmError(RuntimeError):
    """Worded for the user."""


class LlmGone(LlmError):
    """No point in asking anything else."""


# ---------------------------------------------------------------------- what is here, and getting it
def folder():
    return os.path.join(paths.models_dir(), "language")


def _engine():
    machine = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(platform.machine().lower(),
                                                                        platform.machine().lower())
    return ENGINES.get(("linux" if sys.platform.startswith("linux") else sys.platform, machine))


def supported():
    return _engine() is not None


def server_path():
    """llama-server, or None while it isn't here."""
    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    home = os.path.join(folder(), BUILD)
    return next((os.path.join(d, name) for d, _dirs, files in os.walk(home) if name in files), None)


def get(key):
    return MODELS.get(key) or CATALOGUE[0]


def ready(key):
    return supported() and get(key).installed and server_path() is not None


def to_download(key):
    """Bytes still to get before ``key`` can be used."""
    return (0 if get(key).installed else get(key).bytes) + (0 if server_path() or not supported() else _engine()[1])


def download(key, on_progress=None, cancel=None):
    """The engine and the model, whatever is missing. Raises fetch.FetchError or fetch.Stopped."""
    if not supported():
        raise fetch.FetchError("there is no engine for this kind of computer; use your own server instead")
    model, total, done = get(key), to_download(key), 0
    os.makedirs(folder(), exist_ok=True)
    free = shutil.disk_usage(folder()).free
    if free < total * 1.1:
        raise fetch.FetchError("this needs %.1f GB, and only %.1f GB is free" % (total * 1.1 / 1e9, free / 1e9))

    def count(n):
        nonlocal done
        done += n
        if on_progress:
            on_progress(done, total)

    if not server_path():
        _install_engine(*_engine(), count, cancel)
    if not model.installed:
        fetch.fetch(model.url, model.file, model.bytes, model.sha256, count, cancel)


def _install_engine(name, size, digest, count, cancel):
    archive, home = os.path.join(folder(), name), os.path.join(folder(), BUILD)
    fetch.fetch(_URL + name, archive, size, digest, count, cancel)
    shutil.rmtree(home + ".new", ignore_errors=True)
    try:
        if name.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                z.extractall(home + ".new")
        else:
            with tarfile.open(archive) as t:
                t.extractall(home + ".new", filter="data")
        shutil.rmtree(home, ignore_errors=True)
        os.rename(home + ".new", home)
    except (OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
        raise fetch.FetchError("the engine couldn't be unpacked: %s" % exc) from exc
    finally:
        os.remove(archive)


def remove(key):
    for path in (get(key).file, get(key).file + ".part"):
        if os.path.exists(path):
            os.remove(path)
    if not any(m.installed for m in CATALOGUE):
        shutil.rmtree(os.path.join(folder(), BUILD), ignore_errors=True)


def look(cfg):
    """Raises LlmError if the chosen language model can't work, before any time goes into reading."""
    if cfg["paralegal_model"] == OWN:
        _own_name(cfg)
    elif not ready(cfg["paralegal_model"]):
        raise LlmError("%s isn't downloaded" % get(cfg["paralegal_model"]).title)


def _own_name(cfg):
    """The model to ask for on the user's own server: the one typed in, or the only one there."""
    url, name = cfg["paralegal_server"].rstrip("/"), cfg["paralegal_server_model"]
    if not is_loopback(url):
        raise LlmError(_NOT_HERE)
    try:
        with LOOPBACK.open(url + "/models", timeout=10) as resp:
            there = [str(m["id"]) for m in json.load(resp)["data"]]
    except (urllib.error.HTTPError, ValueError, KeyError, TypeError):  # it's there, but keeps no list
        there = []
    except (OSError, http.client.HTTPException) as exc:
        raise LlmGone("no server answers at %s (%s). Is it running?" % (url, getattr(exc, "reason", exc))) from exc
    if not name and len(there) != 1:
        raise LlmError("type the name of the model to use" + (": " + ", ".join(there[:8]) if there else ""))
    return name or there[0]


def open_llm(cfg):
    """The language model chosen in the settings, ready to ``ask``. Raises LlmError."""
    if cfg["paralegal_model"] == OWN:
        return Llm(url=cfg["paralegal_server"], name=_own_name(cfg))
    model = get(cfg["paralegal_model"])
    if not ready(model.key):
        raise LlmError("%s isn't downloaded" % model.title)
    return Llm(server_path(), model.file, name=model.title)


class Llm:
    """``ask`` a question, get JSON in the shape asked for. Use as a context manager."""

    def __init__(self, server=None, model=None, url="", name="", timeout=900):
        self.server, self.model, self.name, self.timeout = server, model, name, timeout
        self.url, self.key, self.process, self.job = url.rstrip("/"), "", None, None
        if server is None and not is_loopback(url):
            raise LlmError(_NOT_HERE)

    def __enter__(self):
        if not self.url:
            # The graphics card if there is a usable one; a driver that crashes shouldn't end it.
            if not self._start([]) and not self._start(["--device", "none"]):
                raise LlmError("the language model didn't start; see llm.log in the data folder")
        return self

    def __exit__(self, *_exc):
        self.stop()

    def _start(self, extra):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.key = secrets.token_urlsafe(24)
        env = dict(os.environ, LLAMA_API_KEY=self.key)  # not on the command line, where others could read it
        folder = os.path.dirname(self.server)
        if sys.platform.startswith("linux"):
            env["LD_LIBRARY_PATH"] = folder
        command = [self.server, "-m", self.model, "--host", "127.0.0.1", "--port", str(port), "-c", str(CONTEXT),
                   "--parallel", "1", "--no-ui", "--offline", "--reasoning-budget", "0",
                   "--cache-ram", "0"] + extra  # it would keep every document it has seen in memory
        kwargs = {"stdin": subprocess.DEVNULL, "creationflags": 0x08000000 | 0x00004000}  # no window, low priority
        if sys.platform != "win32":
            # When LocalOCR ends, however it ends, the pipe closes and the server is killed.
            command = ["/bin/sh", "-c", 'exec 3<&0; (cat <&3 >/dev/null; kill -9 $$) 2>/dev/null & '
                                        'exec nice -n 5 "$0" "$@" 3<&- </dev/null'] + command
            kwargs = {"stdin": subprocess.PIPE}
        with open(os.path.join(paths.data_dir(), "llm.log"), "wb") as out:
            self.process = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT, env=env, cwd=folder, **kwargs)
        if sys.platform == "win32":
            self.job = _end_with_us(self.process)
        base = "http://127.0.0.1:%d" % port
        end = time.monotonic() + 180
        while time.monotonic() < end and self.process and self.process.poll() is None:
            try:
                with LOOPBACK.open(base + "/health", timeout=5) as resp:
                    if resp.status == 200:
                        self.url = base + "/v1"
                        return True
            except OSError:  # not listening yet, or still loading (503)
                time.sleep(0.3)
        log.warning("llama-server %s ended with %s", extra, self.process and self.process.poll())
        self.stop()
        return False

    def stop(self):
        """Also from another thread, to end a question half way."""
        process, self.process = self.process, None
        if process:
            process.kill()
            if process.stdin:
                process.stdin.close()
            process.wait(10)

    def _ended(self):
        try:  # the connection breaks a moment before the process counts as ended
            return self.process is None or self.process.wait(2) is not None
        except subprocess.TimeoutExpired:
            return False

    def ask(self, system, user, schema, max_tokens=900):
        body = {"model": self.name or "local", "temperature": 0, "max_tokens": max_tokens, "seed": 1,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True,
                                                                           "schema": schema}},
                "chat_template_kwargs": {"enable_thinking": False}}
        request = urllib.request.Request(self.url + "/chat/completions", json.dumps(body).encode(), {
            "Content-Type": "application/json", "Authorization": "Bearer " + (self.key or "none")})
        try:
            with LOOPBACK.open(request, timeout=self.timeout) as resp:
                answer = json.load(resp)["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as exc:
            raise LlmError("the language model answered with error %d: %s" % (
                exc.code, exc.read(300).decode("utf-8", "replace"))) from exc
        except (OSError, http.client.HTTPException) as exc:
            if self.server and self._ended():
                raise LlmGone("the language model ended unexpectedly, perhaps for lack of memory. What is done is "
                              "kept: close other programs and press Start again, or pick a smaller model") from exc
            if not self.server:
                raise LlmGone("your server at %s doesn't answer (%s)" % (self.url, getattr(exc, "reason", exc))) from exc
            raise LlmError("the language model took too long (%s)" % exc) from exc
        except (KeyError, ValueError) as exc:
            raise LlmError("the language model gave an answer that can't be read") from exc
        try:
            return json.loads(answer)
        except (TypeError, ValueError) as exc:  # cut off at max_tokens, or a server that ignores the schema
            raise LlmError("the language model gave an answer that can't be read") from exc


def _end_with_us(process):
    """Windows: a job object that kills the server when LocalOCR ends, however it ends."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = ctypes.c_void_p
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    job = k32.CreateJobObjectW(None, None)
    limits = bytearray(144)  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on 64-bit Windows
    struct.pack_into("<I", limits, 16, 0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    block = (ctypes.c_char * len(limits)).from_buffer(limits)
    if not (job and k32.SetInformationJobObject(job, 9, block, len(limits))
            and k32.AssignProcessToJobObject(job, int(process._handle))):
        log.warning("the language model isn't tied to LocalOCR (error %d)", ctypes.get_last_error())
    return job  # closed by Windows when this process is gone
