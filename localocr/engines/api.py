"""OCR with your own API key: Claude, OpenAI, Gemini, Mistral OCR, or any server that speaks
the OpenAI chat format (Ollama, LM Studio, vLLM...), which can be on this computer too."""
import json
import socket
import re
import urllib.error
import urllib.parse
import urllib.request

from .. import __version__
from . import encode, prompts

PROVIDERS = {
    "anthropic": {"label": "Claude API", "model": "claude-opus-5-6", "key_name": "anthropic_api_key",
                  "key_url": "https://platform.claude.com/settings/keys",
                  "models": ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"]},
    "openai": {"label": "OpenAI API", "model": "gpt-6.1-terra", "key_name": "openai_api_key",
               "base_url": "https://api.openai.com/v1", "key_url": "https://platform.openai.com/api-keys",
               "models": ["gpt-6.1-terra", "gpt-6.2-sol", "gpt-6-luna"]},
    "gemini": {"label": "Google Gemini API", "model": "gemini-3.8-flash", "key_name": "gemini_api_key",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "key_url": "https://aistudio.google.com/apikey", "models": ["gemini-3.8-flash"]},
    "mistral": {"label": "Mistral OCR API", "model": "mistral-ocr-latest", "key_name": "mistral_api_key",
                "base_url": "https://api.mistral.ai/v1", "key_url": "https://console.mistral.ai/api-keys",
                "models": ["mistral-ocr-latest"]},
    "custom": {"label": "Custom server (Ollama, LM Studio, vLLM...)", "model": "glm-ocr",
               "key_name": "custom_api_key", "base_url": "http://localhost:11434/v1", "key_url": "",
               "models": ["glm-ocr"]},
}


class ApiError(RuntimeError):
    pass


def base_url(cfg):
    provider = cfg["api_provider"]
    custom = cfg.get("custom_base_url", "").strip() if provider == "custom" else ""
    return (custom or PROVIDERS[provider].get("base_url", "")).rstrip("/")


def model_name(cfg):
    return cfg.get("api_model") or PROVIDERS[cfg["api_provider"]]["model"]


def is_on_this_computer(cfg):
    """True when the "API" is a server on this machine, so nothing leaves it."""
    return cfg["api_provider"] == "custom" and is_loopback(base_url(cfg))


def is_loopback(url):
    host = urllib.parse.urlparse(url).hostname or ""
    return host in ("localhost", "::1") or bool(re.fullmatch(r"127(\.\d{1,3}){3}", host))


def read(image, cfg, key):
    provider = cfg["api_provider"]
    if not key and provider != "custom":
        raise ApiError("no API key saved for %s" % PROVIDERS[provider]["label"])
    data, media_type = encode.encode(image)
    timeout = float(cfg.get("online_timeout", 120))
    if provider == "anthropic":
        return prompts.clean(_anthropic(data, media_type, cfg, key, timeout))
    if provider == "mistral":
        return _mistral(data, media_type, cfg, key, timeout)
    if provider == "openai":
        return prompts.clean(_responses(data, media_type, cfg, key, timeout))
    return prompts.clean(_chat(data, media_type, cfg, key, timeout))


# ---------------------------------------------------------------------- Claude
def _anthropic(data, media_type, cfg, key, timeout):
    import anthropic

    model = model_name(cfg)
    extra = {}
    if "haiku-4" not in model and "-4-5" not in model:
        extra["output_config"] = {"effort": "low"}  # copying text needs little thought
    if model.startswith(("claude-opus-5", "claude-fable-5-", "claude-sonnet-5-")):
        # A page the safety filter wrongly declines is retried on another Claude model.
        extra.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    client = anthropic.Anthropic(api_key=key, timeout=timeout, **_client_options(cfg))
    try:
        with client.beta.messages.stream(
                model=model, max_tokens=32000, system=prompts.SYSTEM,
                messages=[{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                 "data": encode.b64(data)}},
                    {"type": "text", "text": prompts.user_prompt(cfg)}]}], **extra) as stream:
            message = stream.get_final_message()
    except anthropic.AuthenticationError as exc:
        raise ApiError("Claude rejected the API key") from exc
    except anthropic.NotFoundError as exc:
        raise ApiError("Claude has no model called %r" % model) from exc
    except anthropic.RateLimitError as exc:
        raise ApiError("Claude's rate limit is reached; try again in a minute") from exc
    except anthropic.APITimeoutError as exc:
        raise ApiError("Claude did not answer within %d s" % timeout) from exc
    except anthropic.APIStatusError as exc:
        raise ApiError("Claude error %d: %s" % (exc.status_code, str(exc.message)[:200])) from exc
    except anthropic.APIConnectionError as exc:
        raise ApiError("can't reach the Claude API") from exc
    if message.stop_reason == "refusal":
        raise ApiError("Claude declined to read this image")
    if message.stop_reason == "max_tokens":
        raise ApiError("the page is too long for one answer")
    return "".join(block.text for block in message.content if block.type == "text")


def _client_options(cfg):
    return {"base_url": cfg["_anthropic_base_url"]} if cfg.get("_anthropic_base_url") else {}  # tests


# ---------------------------------------------------------------------- everything else: plain HTTP
def _post(url, payload, key, timeout):
    headers = {"Content-Type": "application/json", "User-Agent": "LocalOCR/" + __version__}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, json.dumps(payload).encode("utf-8"), headers, method="POST")
    host = urllib.parse.urlparse(url).netloc
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(detail)
            body = body[0] if isinstance(body, list) else body
            error = body.get("error", body)
            detail = error.get("message", detail) if isinstance(error, dict) else str(error)
        except (ValueError, AttributeError, IndexError):
            pass
        if exc.code in (401, 403):
            raise ApiError("%s rejected the API key: %s" % (host, str(detail)[:160])) from exc
        raise ApiError("%s answered with error %d: %s" % (host, exc.code, str(detail)[:200])) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise ApiError("%s did not answer within %d s (Time limit in Settings)" % (host, timeout)) from exc
    except urllib.error.URLError as exc:
        raise ApiError("can't reach %s: %s" % (host, exc.reason)) from exc
    except ValueError as exc:
        raise ApiError("%s sent an answer LocalOCR can't read" % host) from exc


def _responses(data, media_type, cfg, key, timeout):
    """OpenAI Responses API."""
    body = _post(base_url(cfg) + "/responses", {
        "model": model_name(cfg), "instructions": prompts.SYSTEM, "store": False,
        "input": [{"role": "user", "content": [
            {"type": "input_text", "text": prompts.user_prompt(cfg)},
            {"type": "input_image", "image_url": encode.data_url(data, media_type), "detail": "high"}]}],
    }, key, timeout)
    if body.get("status") == "incomplete":
        raise ApiError("the answer was cut short (%s)" % (body.get("incomplete_details") or {}).get("reason", "?"))
    parts = [c for item in body.get("output", []) if item.get("type") == "message"
             for c in item.get("content", [])]
    if any(c.get("type") == "refusal" for c in parts):
        raise ApiError("OpenAI declined to read this image")
    if not parts:
        raise ApiError("OpenAI sent an empty answer")
    return "".join(c.get("text", "") for c in parts)


def _chat(data, media_type, cfg, key, timeout):
    """OpenAI-style chat completions (Gemini and custom servers)."""
    model = model_name(cfg)
    if "glm-ocr" in model.lower():  # a pure OCR model: it knows these prompts, not instructions
        messages = [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": encode.data_url(data, media_type)}},
            {"type": "text", "text": "Text Recognition:"}]}]
    else:
        messages = [{"role": "system", "content": prompts.SYSTEM},
                    {"role": "user", "content": [
                        {"type": "text", "text": prompts.user_prompt(cfg)},
                        {"type": "image_url", "image_url": {"url": encode.data_url(data, media_type)}}]}]
    body = _post(base_url(cfg) + "/chat/completions", {"model": model, "messages": messages}, key, timeout)
    try:
        choice = body["choices"][0]
        text = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ApiError("unexpected answer: %s" % str(body)[:200]) from exc
    if choice.get("finish_reason") == "length":
        raise ApiError("the answer was cut short (the page is too long for this model's limit)")
    if text is None:
        raise ApiError("the model sent an empty answer")
    return text


def _mistral(data, media_type, cfg, key, timeout):
    body = _post(base_url(cfg) + "/ocr", {
        "model": model_name(cfg),
        "document": {"type": "image_url", "image_url": encode.data_url(data, media_type)}}, key, timeout)
    try:
        md = "\n\n".join(p["markdown"] for p in body["pages"])
    except (KeyError, TypeError) as exc:
        raise ApiError("unexpected answer: %s" % str(body)[:200]) from exc
    return prompts.drop_pictures(md) if cfg.get("format") == "markdown" else prompts.markdown_to_text(md)
