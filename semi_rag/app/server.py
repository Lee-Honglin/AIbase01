#!/usr/bin/env python3
"""半导体年报问答 Web 服务（标准库 http.server，无需额外 Web 框架）。

启动：
    python -I app/server.py --port 8765
然后浏览器打开 http://127.0.0.1:8765
"""
import argparse
import json
import mimetypes
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from engine import qa  # noqa: E402
from engine.retriever import Retriever  # noqa: E402

STATIC_DIR = APP_DIR / "static"
RETRIEVER = None
INFO = None
MANIFEST = None


def init_runtime():
    global RETRIEVER, INFO, MANIFEST
    if RETRIEVER is not None:
        return
    RETRIEVER = Retriever(str(config.INDEX_DIR), str(config.DATA_DIR / "models"))
    INFO = json.loads((config.INDEX_DIR / "index_info.json").read_text(encoding="utf-8"))
    MANIFEST = json.loads((config.PDF_DIR / "reports_manifest.json").read_text(encoding="utf-8"))
    INFO["companies"] = [
        {
            "code": c["code"],
            "name": c["short"],
            "segment": c["segment"],
            "report_title": MANIFEST.get(c["code"], {}).get("title", ""),
        }
        for c in config.COMPANIES
    ]


class Handler(BaseHTTPRequestHandler):
    server_version = "SemiRAG/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[server] " + fmt % args + "\n")

    def _send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path, content_type=None):
        if not path.exists() or not path.is_file():
            self._send_json({"error": "not found"}, 404)
            return
        data = path.read_bytes()
        ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            target = (STATIC_DIR / rel).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())):
                self._send_json({"error": "forbidden"}, 403)
                return
            self._send_file(target)
            return
        if path == "/api/info":
            init_runtime()
            self._send_json({"info": INFO})
            return
        if path.startswith("/pdf/"):
            init_runtime()
            code = Path(path[len("/pdf/"):]).stem
            meta = MANIFEST.get(code)
            if not meta:
                self._send_json({"error": "unknown company"}, 404)
                return
            pdf = config.PDF_DIR / meta["file"]
            self._send_file(pdf, "application/pdf")
            return
        self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/ask":
            self._send_json({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            self._send_json({"error": "请求体不是合法 JSON"}, 400)
            return
        question = (body.get("question") or "").strip()
        if not question:
            self._send_json({"error": "请输入问题"}, 400)
            return
        if len(question) > 500:
            self._send_json({"error": "问题过长（最多 500 字）"}, 400)
            return
        company = body.get("company") or None
        if company in ("", "auto", "all"):
            company = None
        mode = body.get("mode") or "hybrid"
        top_k = body.get("top_k")
        try:
            top_k = int(top_k) if top_k else None
        except (TypeError, ValueError):
            top_k = None
        use_llm = body.get("use_llm", True)
        init_runtime()
        try:
            result = qa.ask(
                RETRIEVER, question, company=company, top_k=top_k,
                mode=mode, use_llm=use_llm,
            )
            self._send_json(result)
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            self._send_json({"error": f"服务端错误：{type(exc).__name__}: {exc}"}, 500)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    init_runtime()
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"半导体年报问答已启动：http://{args.host}:{args.port}")
    print(f"已加载 {INFO['num_chunks']} 个检索块 / {INFO['num_windows']} 个向量窗口")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
