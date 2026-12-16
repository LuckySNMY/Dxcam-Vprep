# -*- coding: utf-8 -*-
"""Thin Python client for the resident dxcarep daemon.

For long-running callers: a shot call is one local HTTP round-trip (~30 ms),
no Python/dxcam startup.  The daemon must already be running.

    from dxcarep.client import shot, health, windows

    meta = shot(window="133332", gear="std", out=r"out\a.png")
    # meta is the same dict the CLI prints as JSON

For a raw, un-resized matrix in the same process, do not use this client —
use :class:`dxcarep.capture.ScreenCapture` and ``cap.grab()`` directly.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = PROJECT_ROOT / ".runtime" / "daemon.json"
DEFAULT_PORT = 8792
DEFAULT_HOST = "127.0.0.1"

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class DxcarepError(RuntimeError):
    """Daemon not reachable, or the daemon returned ok=false."""


def _port() -> int:
    try:
        return int(json.loads(STATE_PATH.read_text(encoding="utf-8")).get("port", DEFAULT_PORT))
    except Exception:
        return DEFAULT_PORT


def _get(path: str, params: dict | None = None, timeout: float = 30.0) -> dict:
    url = "http://%s:%d%s" % (DEFAULT_HOST, _port(), path)
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    try:
        with _opener.open(url, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # The daemon returns a JSON body even for 4xx/5xx.
        try:
            data = json.loads(exc.read().decode("utf-8"))
        except Exception:
            data = {"ok": False, "error": "HTTP %s" % exc.code}
    except Exception as exc:
        raise DxcarepError("dxcarep daemon is not reachable (%s); start it with "
                           "'python -m dxcarep start'" % exc) from None
    if not data.get("ok"):
        raise DxcarepError(data.get("error", "dxcarep request failed"))
    return data


def health(timeout: float = 1.0) -> dict:
    """GET /health — raises DxcarepError if the daemon is down."""
    return _get("/health", timeout=timeout)


def windows(filter: str | None = None) -> list[dict]:
    params = {"filter": filter} if filter else None
    return _get("/windows", params).get("windows", [])


def shot(window: str | int, gear: str = "std", out: str | None = None,
         quality: int = 90, timeout: float = 30.0) -> dict:
    """Take one screenshot via the daemon; returns its metadata dict (incl. ms/out/tokens)."""
    params = {"window": str(window), "gear": gear, "quality": int(quality)}
    if out is not None:
        params["out"] = str(out)
    return _get("/shot", params, timeout=timeout)
