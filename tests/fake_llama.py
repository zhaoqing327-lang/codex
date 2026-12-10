"""假 llama-server（仅标准库）：用于测试本地 VLM 的按需启停，也可在没有模型时演示界面。

    python tests/fake_llama.py -m model.gguf --mmproj mmproj.gguf --host 127.0.0.1 --port 8189 \
        -ngl 99 -c 4096 [--load-delay 1.0] [--record requests.jsonl]

* ``GET /health``：加载期间返回 503 ``{"error": {"message": "Loading model"}}``，之后 200；
* ``POST /v1/chat/completions``：返回一段确定性的英文描述（带 ``<think>`` 前缀以测试清洗），
  并把请求要点（是否带图、图片尺寸、系统提示词、用户文本）追加写入 ``--record`` 文件。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import struct
import sys
import threading
import time


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """解析 JPEG SOF 段得到 (宽, 高)。"""
    if not data.startswith(b"\xff\xd8"):
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        (length,) = struct.unpack(">H", data[i + 2:i + 4])
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            return width, height
        i += 2 + length
    return None


def summarize(body: dict) -> dict:
    messages = body.get("messages") or []
    system = next((m.get("content") for m in messages if m.get("role") == "system"), "")
    user = next((m for m in messages if m.get("role") == "user"), {})
    content = user.get("content")
    text, image = "", None
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        for part in content:
            if part.get("type") == "text":
                text = part.get("text", "")
            elif part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                if url.startswith("data:image/jpeg;base64,"):
                    image = base64.b64decode(url.split(",", 1)[1])
    return {
        "system": system,
        "text": text,
        "has_image": image is not None,
        "image_size": jpeg_size(image) if image else None,
        "image_mime_jpeg": bool(image and image.startswith(b"\xff\xd8")),
        "time": time.time(),
    }


def reply_for(summary: dict) -> str:
    digest = hashlib.sha1(summary["text"].encode("utf-8")).hexdigest()[:6]
    if summary["has_image"]:
        return ("<think>looking at the picture</think>\n"
                f"\"A softly lit portrait in a quiet studio, rendered with care, variant {digest}.\"")
    return f"<think>planning</think>Prompt: A vivid illustrated scene, variant {digest}."


def make_handler(state: dict):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/health"):
                if time.monotonic() < state["ready_at"]:
                    self._send(503, {"error": {"code": 503, "message": "Loading model"}})
                else:
                    self._send(200, {"status": "ok"})
                return
            self._send(404, {"error": {"message": "not found"}})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            if self.path != "/v1/chat/completions":
                self._send(404, {"error": {"message": "not found"}})
                return
            if time.monotonic() < state["ready_at"]:
                self._send(503, {"error": {"message": "Loading model"}})
                return
            body = json.loads(raw.decode("utf-8"))
            summary = summarize(body)
            if state["record"]:
                with state["lock"], open(state["record"], "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(summary) + "\n")
            content = reply_for(summary)
            self._send(200, {"choices": [{"index": 0, "message": {"role": "assistant",
                                                                  "content": content}}]})

        def log_message(self, *args) -> None:
            pass

    return Handler


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-m", "--model")
    parser.add_argument("--mmproj")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8189)
    parser.add_argument("-ngl", "--gpu-layers")
    parser.add_argument("-c", "--ctx-size")
    parser.add_argument("--load-delay", type=float, default=0.3)
    parser.add_argument("--record")
    args, _ = parser.parse_known_args(argv)
    state = {"ready_at": time.monotonic() + args.load_delay, "record": args.record,
             "lock": threading.Lock()}
    print(f"fake llama-server model={args.model} mmproj={args.mmproj} ngl={args.gpu_layers} "
          f"ctx={args.ctx_size}", flush=True)
    server = http.server.ThreadingHTTPServer((args.host, args.port), make_handler(state))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main(sys.argv[1:])
