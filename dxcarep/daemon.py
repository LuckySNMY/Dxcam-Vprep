# -*- coding: utf-8 -*-
"""Start/stop/query the Dxcarep resident service (see ``server.py``)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = PROJECT_ROOT / ".runtime"
STATE_PATH = RUNTIME_DIR / "daemon.json"
LOG_PATH = RUNTIME_DIR / "daemon.log"

DEFAULT_PORT = 8792
DEFAULT_HOST = "127.0.0.1"

# Never route localhost through a proxy.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get_json(url: str, timeout: float = 3.0):
    with _opener.open(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def health(port: int = DEFAULT_PORT, timeout: float = 1.0):
    """Return the health payload, or None if no daemon answers."""
    try:
        return _get_json("http://%s:%d/health" % (DEFAULT_HOST, port), timeout=timeout)
    except Exception:
        return None


def read_state() -> dict | None:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def start(port: int = DEFAULT_PORT, output_idx: int = 0, wait: float = 30.0) -> dict:
    """Spawn the daemon detached (if not already alive) and wait for /health."""
    st = read_state()
    if st and health(st.get("port", port)):
        return st
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    log = open(LOG_PATH, "ab")
    kwargs = dict(cwd=str(PROJECT_ROOT), stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    p = subprocess.Popen(
        [sys.executable, "-m", "dxcarep", "serve", "--port", str(port), "--output", str(output_idx)],
        creationflags=flags, **kwargs,
    )
    t0 = time.time()
    while time.time() - t0 < wait:
        if p.poll() is not None:
            raise RuntimeError("daemon exited with code %s (see %s)" % (p.returncode, LOG_PATH))
        if health(port, 0.5):
            state = {"pid": p.pid, "port": port, "started": time.time()}
            STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
            return state
        time.sleep(0.2)
    raise TimeoutError("daemon did not answer /health within %.0fs (see %s)" % (wait, LOG_PATH))


def stop() -> dict:
    st = read_state()
    if not st:
        return {"ok": True, "message": "not running"}
    pid = int(st.get("pid", 0))
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    port = int(st.get("port", DEFAULT_PORT))
    t0 = time.time()
    while time.time() - t0 < 5.0:
        if not health(port, 0.3):
            break
        time.sleep(0.15)
    try:
        STATE_PATH.unlink()
    except OSError:
        pass
    return {"ok": True, "stopped_pid": pid}


def status(port: int | None = None) -> dict:
    st = read_state() or {}
    p = port or st.get("port", DEFAULT_PORT)
    h = health(p, 1.0)
    return {"ok": bool(h), "state": st, "health": h}


def shot_via_daemon(window: str, gear: str = "std", out: str | None = None,
                    quality: int = 90, port: int | None = None) -> dict:
    """Call the daemon's /shot endpoint."""
    st = read_state() or {}
    p = port or st.get("port", DEFAULT_PORT)
    params = {"window": str(window), "gear": gear, "quality": quality}
    if out:
        params["out"] = out
    url = "http://%s:%d/shot?%s" % (DEFAULT_HOST, p, urllib.parse.urlencode(params))
    return _get_json(url, timeout=30.0)
