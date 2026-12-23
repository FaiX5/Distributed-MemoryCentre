# OCR flow: always via Megamind MCP

Policy: all image OCR, for every agent/client using the Memory Center (not just
one), goes through the Memory Center MCP server on Megamind. Do not run local
Tesseract and do not load local OCR/embedding models or `memory-center/.embedlibs`
on the client. Do not use `vision_analyze` or any cloud vision model for OCR.

## Flow

1. The client (OptimusPrime or any agent device) obtains an image
   (PNG/JPEG/other Tesseract-supported format).
2. Base64-encode the image bytes.
3. Call MCP `http://<core>:8090/mcp`, tool `ocr`, with:
   - `image_base64` — the base64 image string
   - `language` — optional Tesseract language code (default `eng`)
4. The consolidated gateway routes `ocr` to the bundled model MCP server.
5. That server calls the Megamind OCR endpoint `http://10.10.10.11:8085/ocr`.
6. Megamind runs Tesseract and returns the extracted text.
7. The MCP tool result is returned to the client.

The OCR execution and its dependencies stay on Megamind. The client only sends
the image bytes and receives text.

## Why

- One place owns the OCR runtime/language data.
- The client does not need Tesseract, LiteRT, EmbeddingGemma, or `.embedlibs`.
- Same behavior across agents/devices; easier to update/patch on Megamind.
- The `ocr` tool is part of the Memory Center MCP surface (17 tools).

## Example (Python)

```python
import base64, json, urllib.request
from pathlib import Path

IMG = Path("screenshot.png")
B64 = base64.b64encode(IMG.read_bytes()).decode()
BASE = "http://10.10.10.11:8090/mcp"
TOKEN = Path("/etc/memory-center/token").read_text().strip()

def rpc(payload, sid=None):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": "Bearer " + TOKEN,
    }
    if sid:
        headers["Mcp-Session-Id"] = sid
    req = urllib.request.Request(
        BASE, data=json.dumps(payload).encode(), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        raw = r.read().decode()
    for line in raw.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:].strip())
    return json.loads(raw)

init = rpc({
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "ocr-client", "version": "0.1"},
    },
})
# Read the Mcp-Session-Id response header in a real client; this snippet
# assumes the transport exposes it. Then call:
# rpc({"jsonrpc":"2.0","id":2,"method":"tools/call",
#      "params":{"name":"ocr","arguments":{"image_base64":B64,"language":"eng"}}}, sid)
```

For a real client, capture the `Mcp-Session-Id` response header from
`initialize` and pass it on `tools/call`.

## Rules

- Use the `ocr` MCP tool for every image OCR request, from every agent/client.
- Do not use `vision_analyze` or any cloud vision model for OCR.
- Do not use a local `tesseract` binary or local model files.
- If OCR fails, check Megamind `:8085`/the OCR service and the MCP token; do not
  fall back to local OCR.
- For large images, resize/compress before base64 if the client or server limit
  requires it; the tool accepts base64 PNG/JPEG.
- After OCR, use `memory_search`/`semantic_search` on Megamind for text retrieval.

## Related

- `embed` — embeddings on Megamind (no local embedding model).
- `transcribe` — audio transcription on Megamind.
- `docs/mcp-tools.md` — tool reference.