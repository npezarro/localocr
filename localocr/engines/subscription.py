"""OCR on a subscription you already pay for, through the official command-line apps:

  claude -> Claude Code (`claude -p`), Claude Pro/Max login
  codex  -> Codex CLI (`codex exec`), ChatGPT login

Neither is bundled; LocalOCR finds them on PATH, in the usual install places, or (Windows)
inside WSL. Both run with their tools switched off, so text in an image can't make them do
anything but answer."""
import base64
import glob
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from . import encode, prompts

log = logging.getLogger(__name__)
IS_WIN = sys.platform == "win32"
NAMES = {"claude": "Claude Code", "codex": "Codex CLI"}
INSTALL_URLS = {"claude": "https://code.claude.com/docs/en/setup",
                "codex": "https://developers.openai.com/codex/cli"}
LOGIN_ARGS = {"claude": [], "codex": ["login"]}  # `claude` alone walks you through sign-in
# With one of these set the CLIs bill the key instead of using the subscription.
KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY")


class CliError(RuntimeError):
    pass


# ---------------------------------------------------------------------- finding the CLIs
def _usual_places(name):
    home = os.path.expanduser("~")
    if IS_WIN:
        appdata, local = os.environ.get("APPDATA", ""), os.environ.get("LOCALAPPDATA", "")
        return [os.path.join(home, ".local", "bin", name + ".exe"),
                os.path.join(appdata, "npm", name + ".cmd"),
                os.path.join(local, "Programs", name, name + ".exe"),
                os.path.join(home, ".claude", "local", name + ".exe")]
    places = [os.path.join(home, ".local", "bin", name), "/opt/homebrew/bin/" + name,
              "/usr/local/bin/" + name, os.path.join(home, ".claude", "local", name),
              os.path.join(home, ".npm-global", "bin", name), os.path.join(home, ".bun", "bin", name)]
    return places + sorted(glob.glob(os.path.join(home, ".nvm", "versions", "node", "*", "bin", name)),
                           reverse=True)


def _no_window():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WIN else {}


def wsl_distros():
    try:
        out = subprocess.run(["wsl.exe", "-l", "-q"], capture_output=True, timeout=10, **_no_window()).stdout
        names = out.decode("utf-16-le", "ignore").replace("\x00", "").split()
    except Exception:
        return []
    return [n for n in names if n and not n.lower().startswith("docker-desktop")]


def candidates(name):
    """Every install of ``name`` we can find, as command prefixes, best guess first."""
    found = []
    path = shutil.which(name)
    if path:
        found.append([path])
    for path in _usual_places(name):
        if os.path.isfile(path) and [path] not in found:
            found.append([path])
    if IS_WIN and shutil.which("wsl.exe"):
        for distro in wsl_distros():
            prefix = ["wsl.exe", "-d", distro, "-e", "bash", "-lc"]
            try:
                probe = subprocess.run(prefix + ["command -v " + name], capture_output=True, text=True,
                                       timeout=20, **_no_window())
                if probe.returncode == 0 and probe.stdout.strip():
                    found.append(prefix)  # arguments are appended as one shell string
            except Exception:
                continue
    return found


_found = {}


def find(name, override=""):
    if override:
        return split_command(override)
    if name not in _found:
        options = candidates(name)
        if not options:
            return None  # don't remember: it may be installed while we run
        _found[name] = options[0]
    return _found[name]


def split_command(text):
    if not IS_WIN:
        return shlex.split(text)
    if os.path.isfile(text.strip('" ')):
        return [text.strip('" ')]  # a path with spaces, typed without quotes
    return [t[1:-1] if len(t) > 1 and t[0] == t[-1] == '"' else t for t in shlex.split(text, posix=False)]


def prefix_to_text(prefix):
    return subprocess.list2cmdline(prefix) if IS_WIN else " ".join(shlex.quote(p) for p in prefix)


# ---------------------------------------------------------------------- running them
def _env(prefix):
    """Apps started from Finder/Explorer get a minimal PATH; npm-installed CLIs need node."""
    env = {k: v for k, v in os.environ.items() if k not in KEY_VARS}
    extra = [os.path.dirname(prefix[0])] if os.path.isabs(prefix[0]) else []
    if not IS_WIN:
        extra += ["/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/.local/bin")]
    env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    return env


def _is_wsl(prefix):
    return os.path.basename(prefix[0]).lower() in ("wsl.exe", "wsl")


def wsl_path(path):
    """C:\\Users\\me\\x.png -> /mnt/c/Users/me/x.png"""
    drive = re.match(r"^([A-Za-z]):[\\/](.*)$", path)
    return "/mnt/%s/%s" % (drive.group(1).lower(), drive.group(2).replace("\\", "/")) if drive else path


def _run(prefix, name, args, stdin_text, timeout, cwd):
    if _is_wsl(prefix):
        unset = "unset %s; " % " ".join(KEY_VARS)
        cmd = prefix + [unset + " ".join(shlex.quote(a) for a in [name] + args)]
    else:
        cmd = prefix + args
    group = _no_window() if IS_WIN else {"start_new_session": True}
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", cwd=cwd, env=_env(prefix), **group)
    except OSError as exc:
        raise CliError("can't start %s: %s" % (NAMES[name], exc)) from exc
    try:
        out, err = proc.communicate(stdin_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        raise CliError("%s did not answer within %d s" % (NAMES[name], timeout))
    return proc.returncode, out, err


def _kill_tree(proc):
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, **_no_window())
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        proc.kill()
    try:
        proc.communicate(timeout=5)
    except Exception:
        pass


def claude_args(model):
    args = ["-p", "--no-session-persistence", "--tools", "", "--setting-sources", "", "--strict-mcp-config",
            "--disable-slash-commands", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--system-prompt", prompts.SYSTEM]
    return args + (["--model", model] if model else [])


def codex_args(image_path, model):
    # -i takes several files, so another option has to follow it. "-" = prompt on stdin.
    args = ["exec", "-i", image_path, "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
            # No quotes around the values: on Windows these can pass through a .cmd file.
            "-s", "read-only", "-c", "approval_policy=never", "-c", "features.shell_tool=false",
            "-c", "model_reasoning_effort=low"]
    return args + (["-m", model] if model else []) + ["-"]


def _claude(prefix, data, media_type, cfg, timeout, cwd):
    message = {"type": "user", "message": {"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                     "data": base64.b64encode(data).decode("ascii")}},
        {"type": "text", "text": prompts.user_prompt(cfg)}]}}
    code, out, err = _run(prefix, "claude", claude_args(cfg.get("claude_model", "sonnet")),
                          json.dumps(message) + "\n", timeout, cwd)
    final = None
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            final = event
    if final is None:
        raise CliError("Claude Code failed (exit %s): %s" % (code, (err or out).strip()[-300:]))
    if final.get("is_error") or final.get("subtype") != "success":
        raise CliError("Claude Code: %s" % str(final.get("result") or final.get("subtype"))[:300])
    return final.get("result") or ""


def _codex(prefix, data, media_type, cfg, timeout, cwd):
    path = os.path.join(cwd, "page.png" if media_type == "image/png" else "page.jpg")
    with open(path, "wb") as f:
        f.write(data)
    code, out, err = _run(prefix, "codex", codex_args(wsl_path(path) if _is_wsl(prefix) else path,
                                                      cfg.get("codex_model")),
                          prompts.SYSTEM + "\n\n" + prompts.user_prompt(cfg) + "\n", timeout, cwd)
    if code != 0:
        raise CliError("Codex failed (exit %s): %s" % (code, (err or out).strip()[-300:]))
    return out


def read(image, name, cfg, prefix=None):
    prefix = prefix or find(name, cfg.get(name + "_path", ""))
    if not prefix:
        raise CliError("%s isn't installed on this computer" % NAMES[name])
    data, media_type = encode.encode(image)
    # An empty folder: no project instructions (CLAUDE.md / AGENTS.md) get picked up.
    with tempfile.TemporaryDirectory(prefix="localocr-", ignore_cleanup_errors=True) as cwd:
        run = _claude if name == "claude" else _codex
        return prompts.clean(run(prefix, data, media_type, cfg, float(cfg.get("online_timeout", 120)), cwd))


# ---------------------------------------------------------------------- setup check
def classify(error):
    """A failure -> the status the setup assistant explains."""
    text = str(error).lower()
    if "did not answer" in text:
        return "timeout"
    if any(k in text for k in ("not logged in", "/login", "log in", "login", "authenticat", "401",
                               "unauthorized", "credentials", "sign in")):
        return "signed_out"
    if any(k in text for k in ("usage limit", "rate limit", "limit reached", "hit your limit")):
        return "limit"
    return "error"


def diagnose(name, cfg, image, expect, on_progress=None):
    """Read a test picture with every install until one works. Returns a list of
    {"prefix", "label", "status": ok|signed_out|limit|timeout|error, "detail"}; empty = not installed."""
    report = []
    cfg = dict(cfg, online_timeout=60, format="text")
    for prefix in candidates(name):
        label = prefix_to_text(prefix)
        if on_progress:
            on_progress("Checking %s\u2026" % label)
        try:
            text = read(image, name, cfg, prefix)
            if expect.lower() not in text.lower():
                raise CliError("it answered, but misread the test picture: %r" % text[:80])
            report.append({"prefix": prefix, "label": label, "status": "ok", "detail": text[:80]})
            _found[name] = prefix
            break
        except Exception as exc:
            log.info("%s check failed: %s", label, exc)
            report.append({"prefix": prefix, "label": label, "status": classify(exc), "detail": str(exc)[:200]})
    return report


def login_command(name, prefix):
    """argv that opens a visible terminal running the CLI's own sign-in."""
    args = LOGIN_ARGS[name]
    if IS_WIN:
        inner = prefix + ([" ".join([name] + args)] if _is_wsl(prefix) else args)
        return ["cmd.exe", "/c", "start", "LocalOCR sign-in", "cmd.exe", "/k"] + inner
    shell = " ".join(shlex.quote(p) for p in prefix + args)
    if sys.platform == "darwin":
        script = shell.replace("\\", "\\\\").replace('"', '\\"')
        return ["osascript", "-e", 'tell application "Terminal" to do script "%s"' % script,
                "-e", 'tell application "Terminal" to activate']
    return ["x-terminal-emulator", "-e", shell]


def open_login(name, prefix):
    subprocess.Popen(login_command(name, prefix), env=_env(prefix))
