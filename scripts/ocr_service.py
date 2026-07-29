#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""常驻 OCR 服务：每进程加载一份 PPStructureV3，对外提供 /v1/predict。

用法：
  CUDA_VISIBLE_DEVICES=0 python scripts/ocr_service.py --host 127.0.0.1 --port 9100
  CUDA_VISIBLE_DEVICES=1 python scripts/ocr_service.py --host 127.0.0.1 --port 9101

客户端设置 OCR_HTTP_URL=http://127.0.0.1:9100 即可复用，不再本进程加载模型。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_ENGINE = None
_LOCK = threading.Lock()
_READY = False
_INFLIGHT = 0
_INFLIGHT_MU = threading.Lock()


def _get_engine():
    global _ENGINE, _READY
    if _ENGINE is None:
        from skills.parse_standard.paddle_engine import make_local_engine, _to_jsonable  # noqa: F401
        print("[ocr-service] loading PPStructureV3 ...", flush=True)
        _ENGINE = make_local_engine()
        _READY = True
        print("[ocr-service] model ready", flush=True)
    return _ENGINE


def _predict(image_path: str) -> dict:
    global _INFLIGHT
    from skills.parse_standard.paddle_engine import _to_jsonable

    if not image_path or not os.path.isfile(image_path):
        raise FileNotFoundError(f"image not found: {image_path}")
    engine = _get_engine()
    with _INFLIGHT_MU:
        _INFLIGHT += 1
    try:
        # 同卡串行推理，避免多请求把显存打爆
        with _LOCK:
            res = engine.predict(image_path)
    finally:
        with _INFLIGHT_MU:
            _INFLIGHT -= 1
    if not res:
        raise RuntimeError("empty predict result")
    r0 = res[0]
    return _to_jsonable(r0)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[ocr-service] " + (fmt % args) + "\n")

    def _send(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/health"):
            with _INFLIGHT_MU:
                inflight = int(_INFLIGHT)
            self._send(200, {
                "ok": True,
                "ready": _READY,
                "pid": os.getpid(),
                "busy": _LOCK.locked(),
                "inflight": inflight,
            })
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if self.path.rstrip("/") != "/v1/predict":
            self._send(404, {"ok": False, "error": "not found"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            image_path = data.get("image_path") or ""
            result = _predict(image_path)
            self._send(200, {"ok": True, "result": result})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})


def main():
    ap = argparse.ArgumentParser(description="Resident Paddle OCR service")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9100)
    ap.add_argument("--preload", action="store_true", default=True,
                    help="启动时预加载模型（默认开）")
    ap.add_argument("--no-preload", dest="preload", action="store_false")
    args = ap.parse_args()

    if args.preload:
        _get_engine()

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[ocr-service] listening on http://{args.host}:{args.port}  "
          f"CUDA_VISIBLE_DEVICES={os.environ.get('CUDA_VISIBLE_DEVICES', '')}",
          flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[ocr-service] stop", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
