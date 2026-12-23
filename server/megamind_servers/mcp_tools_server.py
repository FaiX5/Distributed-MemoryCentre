#!/usr/bin/env python3
"""megamind-tools MCP server.

Exposes every model service on Mega mind (10.10.10.11) as MCP tools so the
LLM/agent talks to models only through this gateway:
  chat       -> 8080  OpenAI-compatible chat completions (MiniCPM5 / Qwen)
  embed      -> 8082  embeddings (nomic)
  transcribe -> 8083  Whisper ASR (raw audio body)
  synth      -> 8084  Piper TTS (JSON text -> wav)
  ocr        -> 8085  Tesseract OCR (base64 image)

Run:  python -m megamind_servers.mcp_tools_server  (or python mcp_tools_server.py)
Transport: streamable HTTP on 0.0.0.0:8090
"""

import base64
import json
import os
import urllib.request
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

MEGAMIND = os.environ.get("MEGAMIND_URL", "http://10.10.10.11")
CHAT_URL = MEGAMIND + ":8080/v1/chat/completions"
EMBED_URL = MEGAMIND + ":8082/embeddings"
TRANSCRIBE_URL = MEGAMIND + ":8083/transcribe"
SYNTH_URL = MEGAMIND + ":8084/synth"
OCR_URL = MEGAMIND + ":8085/ocr"

DEFAULT_CHAT_MODEL = os.environ.get("CHAT_MODEL", "MiniCPM5-1B-Q4_K_M")
DEFAULT_OCR_LANG = os.environ.get("OCR_LANG", "eng")

mcp = FastMCP(
    "megamind-tools",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=False,
        allowed_hosts=["10.10.10.11:*", "localhost:*", "127.0.0.1:*"],
        allowed_origins=["http://10.10.10.11:*", "http://localhost:*", "http://127.0.0.1:*"],
    ),
)


def _post(url, payload, timeout=120):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


@mcp.tool()
def chat(messages: list, model: str = "", max_tokens: int = 512, temperature: float = 0.2) -> str:
    """Run a chat completion against Mega mind's LLM.

    messages: list of {"role": "user"/"assistant"/"system", "content": str}
    model: optional model id; defaults to CHAT_MODEL.
    Returns the assistant text content.
    """
    payload = {
        "model": model or DEFAULT_CHAT_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    raw = _post(CHAT_URL, payload).decode()
    try:
        choice = json.loads(raw)["choices"][0]
    except Exception:
        return f"ERROR: {raw[:800]}"
    return choice.get("message", {}).get("content", "")


@mcp.tool()
def embed(texts: list) -> str:
    """Embed one or more strings with Mega mind's embedding model.

    texts: list of strings. Returns a JSON list of vectors (first vector if one).
    """
    if isinstance(texts, str):
        texts = [texts]
    raw = _post(EMBED_URL, {"input": texts}).decode()
    try:
        data = json.loads(raw)
    except Exception:
        return f"ERROR: {raw[:800]}"
    if isinstance(data, dict) and "data" in data:
        vecs = [d.get("embedding") for d in data["data"]]
    else:
        vecs = data
    return json.dumps(vecs)


@mcp.tool()
def transcribe(audio_base64: str, language: str = "") -> str:
    """Transcribe audio (Whisper) on Mega mind.

    audio_base64: base64-encoded audio (wav/flac/mp3). Pass "" to use nothing.
    language: optional ISO code hint (e.g. "en").
    Returns the transcript text.
    """
    if not audio_base64:
        return "ERROR: empty audio"
    # /transcribe expects the raw audio body; decode base64 and post it raw.
    audio = base64.b64decode(audio_base64)
    req = urllib.request.Request(
        TRANSCRIBE_URL,
        data=audio,
        headers={"Content-Type": "application/octet-stream"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        payload = json.loads(r.read().decode() or "{}")
    text = payload.get("text", "")
    if language:
        # Some builds accept a language hint via query; fall back to silent.
        pass
    return text


@mcp.tool()
def synth(text: str, voice: str = "") -> str:
    """Text-to-speech via Piper on Mega mind.

    text: text to speak. Returns base64-wav of the audio.
    """
    if not text:
        return "ERROR: empty text"
    payload = {"text": text}
    if voice:
        payload["voice"] = voice
    raw = _post(SYNTH_URL, payload, timeout=120)
    return base64.b64encode(raw).decode()


@mcp.tool()
def ocr(image_base64: str, language: str = "", suffix: str = "") -> str:
    """OCR an image with Tesseract on Mega mind.

    image_base64: base64-encoded image (png/jpg/...).
    language: optional tesseract language code (default eng).
    suffix: optional image extension hint (default png).
    Returns the extracted text.
    """
    if not image_base64:
        return "ERROR: empty image"
    payload = {"image_base64": image_base64}
    if language:
        payload["language"] = language
    if suffix:
        payload["suffix"] = suffix
    raw = _post(OCR_URL, payload, timeout=120).decode()
    try:
        return json.loads(raw).get("text", "")
    except Exception:
        return f"ERROR: {raw[:800]}"


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(mcp.streamable_http_app(), host="0.0.0.0", port=8090)