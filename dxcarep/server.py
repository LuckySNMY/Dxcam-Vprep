# -*- coding: utf-8 -*-
"""Dxcarep resident HTTP service.

Keeps one :class:`ScreenCapture` (and the imported dxcam / cv2 stack) alive in
a background process, so repeated shots do not pay the ~1.1s ``import dxcam``
and camera-creation cost again.

Endpoints (localhost only):

    GET /health
    GET /windows?filter=...
    GET /shot?window=<hwnd|title-substr>&gear=std|save|tiny[&out=path][&quality=90]

All endpoints return JSON (``/shot`` saves the PNG/JPEG at ``out``).
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__
from .capture import CaptureError, ScreenCapture
from .preprocess import GEARS, preprocess, save_image
from .window import crop_window, find_window, list_windows

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8792
DEFAULT_OUT_DIR = PROJECT_ROOT / "out"
DEFAULT_SHOT_KEEP = 50      # auto-named daemon_shot_* files kept at most
DEFAULT_SHOT_MAX_AGE_S = 3600.0


def _prune_default_shots(keep: int = DEFAULT_SHOT_KEEP,
                         max_age: float = DEFAULT_SHOT_MAX_AGE_S) -> int:
    """Prune only the daemon's own auto-named files; never touch user-specified --out files."""
    try:
        files = sorted(DEFAULT_OUT_DIR.glob("daemon_shot_*.png"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return 0
    now = time.time()
    removed = 0
    for i, p in enumerate(files):
        try:
            if i >= keep or (now - p.stat().st_mtime) > max_age:
                p.unlink()
                removed += 1
        except OSError:
            pass
    return removed


class CaptureService:
    def __init__(self, output_idx: int = 0):
        self.output_idx = output_idx
        self._lock = threading.Lock()
        self.started = time.time()
        self.shots = 0
        self._cap = ScreenCapture(output_idx=output_idx)
        # Warm up: first frame can be slower; a failure here is not fatal.
        try:
            self._cap.grab(timeout=2.0)
        except Exception:
            pass

    def health(self) -> dict:
        return {
            "ok": True,
            "service": "dxcarep",
            "version": __version__,
            "pid": os.getpid(),
            "port": None,              # filled in by handler if wanted
            "uptime_s": round(time.time() - self.started, 1),
            "shots": self.shots,
            "output_idx": self.output_idx,
        }

    def windows(self, filter_text: str | None = None) -> list[dict]:
        infos = list_windows()
        if filter_text:
            needle = filter_text.lower()
            infos = [i for i in infos if needle in i.title.lower()]
        return [i.to_dict() for i in infos]

    def shot(self, window: str, gear: str = "std", out: str | None = None,
             quality: int = 90) -> dict:
        if gear not in GEARS:
            raise ValueError("unknown gear %r" % (gear,))
        t0 = time.perf_counter()
        info = find_window(window)
        with self._lock:
            frame = self._cap.grab(timeout=2.0)
        t1 = time.perf_counter()
        crop = crop_window(frame, info.hwnd)
        t2 = time.perf_counter()
        image, pinfo = preprocess(crop, gear=gear)
        t3 = time.perf_counter()
        auto_out = not out
        if auto_out:
            DEFAULT_OUT_DIR.mkdir(parents=True, exist_ok=True)
            out = str(DEFAULT_OUT_DIR / ("daemon_shot_%d.png" % int(time.time() * 1000)))
        nbytes = save_image(out, image, quality=quality)
        t4 = time.perf_counter()
        if auto_out:
            _prune_default_shots()
        self.shots += 1
        x, y, w, h = info.client
        return {
            "ok": True,
            "via": "daemon",
            "window": {"hwnd": info.hwnd, "title": info.title, "client": [x, y, w, h]},
            "gear": pinfo["gear"],
            "input": pinfo["input"],
            "output": pinfo["output"],
            "grid": pinfo["grid"],
            "tokens": pinfo["tokens"],
            "bytes": nbytes,
            "out": out,
            "ms": {
                "capture": round((t1 - t0) * 1000, 1),
                "slice": round((t2 - t1) * 1000, 2),
                "preprocess": round((t3 - t2) * 1000, 2),
                "encode": round((t4 - t3) * 1000, 1),
                "total": round((t4 - t0) * 1000, 1),
            },
        }


class DxcarepHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, handler, service: CaptureService):
        self.service = service
        super().__init__(addr, handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "Dxcarep/" + __version__

    def log_message(self, fmt, *args):  # keep the daemon log quiet
        return

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        q = lambda k, d=None: qs[k][0] if qs.get(k) else d
        svc: CaptureService = self.server.service  # type: ignore[attr-defined]

        if u.path == "/health":
            h = svc.health()
            h["port"] = self.server.server_address[1]
            return self._json(h)

        if u.path == "/windows":
            try:
                return self._json({"ok": True, "windows": svc.windows(q("filter"))})
            except Exception as exc:
                return self._json({"ok": False, "error": str(exc)}, 500)

        if u.path == "/shot":
            window = q("window")
            if not window:
                return self._json({"ok": False, "error": "missing 'window' parameter"}, 400)
            gear = q("gear", "std")
            out = q("out")
            try:
                quality = int(q("quality", "90"))
            except ValueError:
                quality = 90
            try:
                return self._json(svc.shot(window, gear=gear, out=out, quality=quality))
            except LookupError as exc:
                return self._json({"ok": False, "error": str(exc)}, 404)
            except ValueError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
            except CaptureError as exc:
                return self._json({"ok": False, "error": str(exc)}, 503)
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)

        return self._json({"ok": False, "error": "not found: %s" % u.path}, 404)


def make_server(port: int = DEFAULT_PORT, output_idx: int = 0) -> DxcarepHTTPServer:
    service = CaptureService(output_idx=output_idx)
    httpd = DxcarepHTTPServer(("127.0.0.1", port), Handler, service)
    httpd.service = service  # type: ignore[attr-defined]
    return httpd


def serve(port: int = DEFAULT_PORT, output_idx: int = 0) -> int:
    httpd = make_server(port, output_idx)
    print("dxcarep daemon listening on http://127.0.0.1:%d (pid %d)" % (port, os.getpid()), flush=True)
    _prune_default_shots()      # clean up auto-named shots left from the previous run
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0
