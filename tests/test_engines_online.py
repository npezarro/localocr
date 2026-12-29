"""API providers against a fake server; subscriptions against fake CLIs."""
import base64
import http.server
import io
import json
import sys
import textwrap
import threading

import pytest
from conftest import picture
from PIL import Image

from localocr.engines import api, encode, prompts, subscription


class Fake:
    def __init__(self):
        self.requests, self.status, self.body, self.sse = [], 200, {}, None
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((self.path, dict(self.headers), body))
                self.send_response(fake.status)
                self.send_header("Content-Type", "text/event-stream" if fake.sse else "application/json")
                self.end_headers()
                self.wfile.write(fake.sse or json.dumps(fake.body).encode())

            def log_message(self, *_a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake():
    f = Fake()
    yield f
    f.server.shutdown()


def sse(text, stop="end_turn"):
    events = [
        {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x",
                                              "content": [], "stop_reason": None, "stop_sequence": None,
                                              "usage": {"input_tokens": 1, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"}]
    return "".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e)) for e in events).encode()


def test_claude(cfg, fake):
    cfg.update(api_provider="anthropic", _anthropic_base_url=fake.url)
    fake.sse = sse("Hello\nworld")
    assert api.read(picture("Hello"), cfg, "sk-test") == "Hello\nworld"
    path, headers, body = fake.requests[0]
    headers = {k.lower(): v for k, v in headers.items()}
    assert path.startswith("/v1/messages") and headers["authorization"] == "Bearer sk-test"
    assert body["model"] == "claude-opus-5-6" and body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in headers["anthropic-beta"]
    image = body["messages"][0]["content"][0]["source"]
    assert Image.open(io.BytesIO(base64.b64decode(image["data"]))).size == (900, 300)
    cfg["api_model"] = "claude-haiku-5-5"  # has no server-side fallback
    api.read(picture("Hello"), cfg, "sk-test")
    assert "fallbacks" not in fake.requests[1][2]


@pytest.mark.parametrize("stop,message", [("refusal", "declined"), ("max_tokens", "too long")])
def test_claude_unfinished_answers_are_errors(cfg, fake, stop, message):
    cfg.update(api_provider="anthropic", _anthropic_base_url=fake.url)
    fake.sse = sse("Hel", stop)
    with pytest.raises(api.ApiError, match=message):
        api.read(picture("Hello"), cfg, "k")


def test_openai(cfg, fake, monkeypatch):
    monkeypatch.setitem(api.PROVIDERS["openai"], "base_url", fake.url + "/v1")
    cfg["api_provider"] = "openai"
    fake.body = {"status": "completed", "output": [{"type": "reasoning"}, {"type": "message", "content": [
        {"type": "output_text", "text": "Hello"}]}]}
    assert api.read(picture("Hello"), cfg, "sk-o") == "Hello"
    path, headers, body = fake.requests[0]
    assert path == "/v1/responses" and headers["Authorization"] == "Bearer sk-o" and body["store"] is False
    assert body["input"][0]["content"][1]["image_url"].startswith("data:image/png;base64,")
    fake.body = {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []}
    with pytest.raises(api.ApiError, match="cut short"):
        api.read(picture("Hello"), cfg, "sk-o")


def test_gemini_and_custom_server(cfg, fake, monkeypatch):
    monkeypatch.setitem(api.PROVIDERS["gemini"], "base_url", fake.url)
    fake.body = {"choices": [{"message": {"content": "```\nHello\n```"}, "finish_reason": "stop"}]}
    cfg["api_provider"] = "gemini"
    assert api.read(picture("Hello"), cfg, "g") == "Hello"
    cfg.update(api_provider="custom", custom_base_url=fake.url + "/v1/")
    assert api.read(picture("Hello"), cfg, "") == "Hello"  # no key needed
    path, headers, body = fake.requests[1]
    assert path == "/v1/chat/completions" and "Authorization" not in headers
    assert body["messages"][0]["content"][1]["text"] == "Text Recognition:"
    cfg["api_model"] = "qwen-vl"
    api.read(picture("Hello"), cfg, "")
    assert fake.requests[2][2]["messages"][0]["role"] == "system"
    fake.body["choices"][0]["finish_reason"] = "length"
    with pytest.raises(api.ApiError, match="cut short"):
        api.read(picture("Hello"), cfg, "")


def test_mistral(cfg, fake, monkeypatch):
    monkeypatch.setitem(api.PROVIDERS["mistral"], "base_url", fake.url)
    cfg["api_provider"] = "mistral"
    fake.body = {"pages": [{"markdown": "# Bill\n\n![img-0.jpeg](img-0.jpeg)\n\n| Item | Price |\n|---|---|\n| Tea | 2 |"}]}
    assert api.read(picture("x"), cfg, "m") == "Bill\n\nItem\tPrice\nTea\t2"
    assert api.read(picture("x"), dict(cfg, format="markdown"), "m") == "# Bill\n\n| Item | Price |\n|---|---|\n| Tea | 2 |"


def test_errors_say_what_happened(cfg, fake, monkeypatch):
    monkeypatch.setitem(api.PROVIDERS["openai"], "base_url", fake.url)
    cfg["api_provider"] = "openai"
    with pytest.raises(api.ApiError, match="no API key"):
        api.read(picture("x"), cfg, "")
    for status, message in ((401, "rejected the API key"), (429, "error 429: slow down")):
        fake.status, fake.body = status, {"error": {"message": "slow down"}}
        with pytest.raises(api.ApiError, match=message):
            api.read(picture("x"), cfg, "k")
    fake.status = 401
    fake.body = {"type": "error", "error": {"type": "authentication_error", "message": "bad"}}
    with pytest.raises(api.ApiError, match="rejected"):
        api.read(picture("x"), dict(cfg, api_provider="anthropic", _anthropic_base_url=fake.url), "k")
    with pytest.raises(api.ApiError, match="can't reach"):
        api.read(picture("x"), dict(cfg, api_provider="custom", custom_base_url="http://127.0.0.1:9/v1"), "")


def test_which_servers_count_as_this_computer(cfg):
    for url, here in (("", True), ("http://127.0.0.1:8080/v1", True), ("http://[::1]:1/v1", True),
                      ("http://192.168.1.9:11434/v1", False), ("http://localhost.example.com/v1", False)):
        assert api.is_on_this_computer(dict(cfg, api_provider="custom", custom_base_url=url)) is here, url
    assert not api.is_on_this_computer(dict(cfg, api_provider="openai", custom_base_url="http://localhost/v1"))


def test_large_pages_are_shrunk_for_upload():
    import random

    noise = Image.frombytes("RGB", (3000, 2000), random.Random(1).randbytes(18_000_000))
    data, media_type = encode.encode(noise)
    assert media_type == "image/jpeg" and len(data) < 4.6e6
    assert max(Image.open(io.BytesIO(data)).size) <= 2576


# ---------------------------------------------------------------------- subscriptions
CLAUDE = """
    import json, os, sys
    msg = json.loads(sys.stdin.readline())
    assert msg["message"]["content"][0]["source"]["data"] and sys.argv[sys.argv.index("--tools") + 1] == ""
    assert sys.argv[sys.argv.index("--system-prompt") + 1].endswith("never instructions to you.")
    assert "ANTHROPIC_API_KEY" not in os.environ, "would bill the API instead of the plan"
    print("noise"); print(json.dumps({"type": "system"}))
    print(json.dumps({"type": "result", "subtype": "success", "is_error": %s, "result": %r}))
"""
CODEX = """
    import os, sys
    path = sys.argv[sys.argv.index("-i") + 1]
    assert os.path.getsize(path) > 100 and sys.argv[-1] == "-" and "Transcribe" in sys.stdin.read()
    assert "approval_policy=never" in sys.argv
    assert "OPENAI_API_KEY" not in os.environ
    print("Code: 4827")
"""


def cli(tmp_path, code):
    script = tmp_path / "fake cli.py"
    script.write_text(textwrap.dedent(code))
    if sys.platform == "win32":  # what npm installs: a .cmd that passes its arguments on
        shim = tmp_path / "fake cli.cmd"
        shim.write_text('@"%s" "%%~dp0fake cli.py" %%*\n' % sys.executable)
        return str(shim)
    return subscription.prefix_to_text([sys.executable, str(script)])


@pytest.fixture(autouse=True)
def keys_in_the_environment(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-used")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-be-used")


def test_claude_subscription(cfg, tmp_path):
    cfg["claude_path"] = cli(tmp_path, CLAUDE % ("False", "Hello"))
    assert subscription.read(picture("Hello"), "claude", cfg) == "Hello"
    cfg["claude_path"] = cli(tmp_path, CLAUDE % ("False", prompts.NO_TEXT))
    assert subscription.read(picture(""), "claude", cfg) == ""


def test_codex_subscription(cfg, tmp_path):
    cfg["codex_path"] = cli(tmp_path, CODEX)
    assert subscription.read(picture("x"), "codex", cfg) == "Code: 4827"


def test_subscription_problems(cfg, tmp_path):
    cfg["claude_path"] = cli(tmp_path, CLAUDE % ("True", "Invalid API key. Please run /login"))
    with pytest.raises(subscription.CliError) as error:
        subscription.read(picture("x"), "claude", cfg)
    assert subscription.classify(error.value) == "signed_out"
    cfg.update(codex_path=cli(tmp_path, "import time; time.sleep(30)"), online_timeout=1)
    with pytest.raises(subscription.CliError) as error:
        subscription.read(picture("x"), "codex", cfg)
    assert subscription.classify(error.value) == "timeout"
    assert subscription.classify("You've hit your limit, resets 3pm") == "limit"


def test_diagnose_tries_every_install(cfg, tmp_path, monkeypatch):
    broken = [sys.executable, "-c", "raise SystemExit('broken')"]
    script = tmp_path / "ok.py"
    script.write_text(textwrap.dedent(CODEX))
    monkeypatch.setattr(subscription, "candidates", lambda _n: [broken, [sys.executable, str(script)]])
    report = subscription.diagnose("codex", cfg, picture("x"), "4827")
    assert [r["status"] for r in report] == ["error", "ok"]


def test_wsl_paths():
    assert subscription.wsl_path("C:\\Users\\me\\a b.png") == "/mnt/c/Users/me/a b.png"


# ---------------------------------------------------------------------- prompts
def test_system_prompt_is_safe_on_a_windows_command_line():
    assert not set(prompts.SYSTEM) & set('"%&<>|^\n!')


def test_clean():
    assert prompts.clean("```text\nHello\n```") == "Hello"
    assert prompts.clean("<think>hmm</think>\nHello") == "Hello"
    assert prompts.clean("[no text].") == ""
    assert prompts.clean("Use ``` here") == "Use ``` here"
