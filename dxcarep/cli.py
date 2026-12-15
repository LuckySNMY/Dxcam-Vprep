# -*- coding: utf-8 -*-
"""Command line entry point for Dxcarep."""
from __future__ import annotations

import argparse
import json
import sys
import time

from . import __version__
from . import daemon

# NOTE: heavy modules (dxcam ~1.1s import, cv2 ~65ms, numpy) are imported
# lazily inside the commands that really need them.  The common case — talking
# to the resident daemon — must stay fast.

GEARS = ("std", "save", "tiny")


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def _client_str(info) -> str:
    x, y, w, h = info.client
    return "%dx%d at (%d,%d)" % (w, h, x, y)


def cmd_windows(args) -> int:
    from .window import list_windows
    infos = list_windows()
    if args.filter:
        needle = args.filter.lower()
        infos = [i for i in infos if needle in i.title.lower()]
    if args.json:
        _print_json([i.to_dict() for i in infos])
    else:
        for i in infos:
            print("%8d  %-22s  %s" % (i.hwnd, _client_str(i), i.title))
    return 0


def cmd_grab(args) -> int:
    from .capture import ScreenCapture
    from .preprocess import save_image
    cap = ScreenCapture(output_idx=args.output)
    t0 = time.perf_counter()
    frame = cap.grab(timeout=args.timeout)
    grab_ms = (time.perf_counter() - t0) * 1000
    cap.close()
    h, w = frame.shape[:2]
    meta = {"size": [int(w), int(h)], "dtype": str(frame.dtype), "ms": {"capture": round(grab_ms, 2)}}
    if args.out:
        t1 = time.perf_counter()
        nbytes = save_image(args.out, frame)
        meta["out"] = args.out
        meta["bytes"] = nbytes
        meta["ms"]["encode"] = round((time.perf_counter() - t1) * 1000, 2)
    if args.json:
        _print_json(meta)
    else:
        print("captured %dx%d RGB (%s)" % (w, h, frame.dtype))
        if args.out:
            print("saved %s (%d bytes, %.1f ms encode)" % (args.out, meta["bytes"], meta["ms"]["encode"]))
    return 0


def _print_shot(meta: dict) -> None:
    w = meta["window"]
    x, y, cw, ch = w["client"]
    m = meta["ms"]
    print("window %d  %s  [%s]" % (w["hwnd"], w["title"][:60], meta.get("via", "?")))
    print("  client   %dx%d at (%d,%d)" % (cw, ch, x, y))
    print("  gear     %s" % meta["gear"])
    print("  input    %dx%d  ->  output %dx%d" % (meta["input"][0], meta["input"][1],
                                                    meta["output"][0], meta["output"][1]))
    print("  grid     %dx%d  tokens %d" % (meta["grid"][0], meta["grid"][1], meta["tokens"]))
    print("  saved    %s (%d bytes)" % (meta["out"], meta["bytes"]))
    print("  ms       capture %.1f / slice %.2f / preprocess %.2f / encode %.1f  (total %.1f)"
          % (m["capture"], m["slice"], m["preprocess"], m["encode"], m.get("total", 0)))


def _daemon_alive() -> bool:
    st = daemon.read_state()
    if not st:
        return False
    return bool(daemon.health(int(st.get("port", daemon.DEFAULT_PORT)), 0.6))


def cmd_shot(args) -> int:
    via = getattr(args, "via", "auto")
    if via in ("auto", "daemon"):
        alive = _daemon_alive()
        if not alive and via == "auto":
            # 开机/重启后第一次调用：自动把常驻服务挂起来，然后走它
            try:
                daemon.start(port=daemon.DEFAULT_PORT, output_idx=args.output)
                alive = _daemon_alive()
            except Exception as exc:
                print("dxcarep: daemon autostart failed (%s), falling back to direct" % exc,
                      file=sys.stderr)
        if alive:
            try:
                meta = daemon.shot_via_daemon(args.window, args.gear, args.out, args.quality)
            except Exception as exc:
                if via == "daemon":
                    print("dxcarep: daemon shot failed: %s" % exc, file=sys.stderr)
                    return 5
                meta = None
            else:
                if meta.get("ok"):
                    if args.json:
                        _print_json(meta)
                    else:
                        _print_shot(meta)
                    return 0
                if via == "daemon":
                    print("dxcarep: %s" % meta.get("error"), file=sys.stderr)
                    return 5
        elif via == "daemon":
            print("dxcarep: daemon is not running (try: python -m dxcarep start)", file=sys.stderr)
            return 5

    # ---- direct (in-process) path ----
    from .capture import CaptureError, ScreenCapture
    from .preprocess import preprocess, save_image
    from .window import crop_window, find_window
    t0 = time.perf_counter()
    try:
        info = find_window(args.window)
    except LookupError as exc:
        print("dxcarep: %s" % exc, file=sys.stderr)
        return 2

    x, y, w, h = info.client
    try:
        cap = ScreenCapture(output_idx=args.output)
        frame = cap.grab(timeout=args.timeout)
        cap.close()
    except CaptureError as exc:
        print("dxcarep: capture failed: %s" % exc, file=sys.stderr)
        return 3
    t1 = time.perf_counter()

    try:
        crop = crop_window(frame, info.hwnd)
    except ValueError as exc:
        print("dxcarep: slice failed: %s" % exc, file=sys.stderr)
        return 4
    t2 = time.perf_counter()

    image, pinfo = preprocess(crop, gear=args.gear)
    t3 = time.perf_counter()
    nbytes = save_image(args.out, image, quality=args.quality)
    t4 = time.perf_counter()

    meta = {
        "ok": True,
        "via": "direct",
        "window": {"hwnd": info.hwnd, "title": info.title, "client": [x, y, w, h]},
        "gear": pinfo["gear"],
        "input": pinfo["input"],
        "output": pinfo["output"],
        "grid": pinfo["grid"],
        "tokens": pinfo["tokens"],
        "bytes": nbytes,
        "out": args.out,
        "ms": {
            "capture": round((t1 - t0) * 1000, 1),
            "slice": round((t2 - t1) * 1000, 2),
            "preprocess": round((t3 - t2) * 1000, 2),
            "encode": round((t4 - t3) * 1000, 1),
            "total": round((t4 - t0) * 1000, 1),
        },
    }
    if args.json:
        _print_json(meta)
    else:
        _print_shot(meta)
    return 0


# --------------------------------------------------------------------------
# resident service commands
# --------------------------------------------------------------------------

def cmd_serve(args) -> int:
    from .server import serve
    return serve(port=args.port, output_idx=args.output)


def cmd_start(args) -> int:
    try:
        state = daemon.start(port=args.port, output_idx=args.output)
    except Exception as exc:
        print("dxcarep: start failed: %s" % exc, file=sys.stderr)
        return 1
    h = daemon.health(int(state["port"]), 1.0) or {}
    print("dxcarep daemon up: pid %s  port %s  version %s  uptime %ss"
          % (state.get("pid"), state.get("port"), h.get("version"), h.get("uptime_s")))
    return 0


def cmd_stop(args) -> int:
    res = daemon.stop()
    if res.get("stopped_pid"):
        print("dxcarep daemon stopped (pid %s)" % res["stopped_pid"])
    else:
        print("dxcarep daemon was not running")
    return 0


def cmd_status(args) -> int:
    st = daemon.status()
    if args.json:
        _print_json(st)
    elif st.get("ok"):
        h = st["health"]
        print("dxcarep daemon running: pid %s  port %s  version %s  uptime %ss  shots %s"
              % (h.get("pid"), h.get("port"), h.get("version"), h.get("uptime_s"), h.get("shots")))
    else:
        print("dxcarep daemon is not running")
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dxcarep",
        description="Dxcarep (Dxcam Vprep) %s — capture, slice and preprocess screen pixels." % __version__,
    )
    p.add_argument("--version", action="version", version="dxcarep " + __version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pw = sub.add_parser("windows", help="list visible windows with client-area bounds")
    pw.add_argument("--filter", default=None, help="only titles containing this text")
    pw.add_argument("--json", action="store_true")
    pw.set_defaults(func=cmd_windows)

    pg = sub.add_parser("grab", help="capture the full screen into an RGB matrix")
    pg.add_argument("--out", default=None, help="write PNG/JPEG here (optional)")
    pg.add_argument("--output", type=int, default=0, help="monitor index (default 0)")
    pg.add_argument("--timeout", type=float, default=1.0)
    pg.add_argument("--json", action="store_true")
    pg.set_defaults(func=cmd_grab)

    ps = sub.add_parser("shot", help="capture -> slice a window -> preprocess -> save")
    ps.add_argument("--window", required=True, help="hwnd number or title substring")
    ps.add_argument("--gear", choices=list(GEARS), default="std",
                    help="std (model size) | save (<=1260 wide) | tiny (<=840 wide)")
    ps.add_argument("--out", required=True, help="output image path (.png/.jpg)")
    ps.add_argument("--quality", type=int, default=90, help="JPEG quality")
    ps.add_argument("--output", type=int, default=0, help="monitor index (default 0)")
    ps.add_argument("--timeout", type=float, default=1.0)
    ps.add_argument("--via", choices=("auto", "daemon", "direct"), default="auto",
                    help="auto: use the resident daemon if running, else capture in-process")
    ps.add_argument("--json", action="store_true")
    ps.set_defaults(func=cmd_shot)

    pv = sub.add_parser("serve", help="run the resident HTTP service in the foreground")
    pv.add_argument("--port", type=int, default=daemon.DEFAULT_PORT)
    pv.add_argument("--output", type=int, default=0, help="monitor index")
    pv.set_defaults(func=cmd_serve)

    pk = sub.add_parser("start", help="start the resident service in the background")
    pk.add_argument("--port", type=int, default=daemon.DEFAULT_PORT)
    pk.add_argument("--output", type=int, default=0, help="monitor index")
    pk.set_defaults(func=cmd_start)

    pz = sub.add_parser("stop", help="stop the resident service")
    pz.set_defaults(func=cmd_stop)

    pst = sub.add_parser("status", help="show whether the resident service is alive")
    pst.add_argument("--json", action="store_true")
    pst.set_defaults(func=cmd_status)

    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
