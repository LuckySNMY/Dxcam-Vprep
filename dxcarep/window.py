# -*- coding: utf-8 -*-
"""Win32 window lookup and slicing helpers.

Coordinate convention: **physical screen pixels**, origin at the top-left of the
primary monitor (same space as the dxcam frame for output 0).  The process is
made per-monitor DPI aware at import time so that window rectangles match the
pixel matrix.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from dataclasses import asdict, dataclass
from typing import Iterable, Optional

import numpy as np

_user32 = ctypes.windll.user32

try:  # Windows 8.1+
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:  # pragma: no cover
    pass


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    rect: tuple[int, int, int, int]      # window rect (left, top, right, bottom)
    client: tuple[int, int, int, int]    # client area on screen (x, y, width, height)
    minimized: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def get_title(hwnd: int) -> str:
    n = _user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def client_screen_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Client area of ``hwnd`` in screen coordinates: (x, y, width, height)."""
    rc = wt.RECT()
    if not _user32.GetClientRect(hwnd, ctypes.byref(rc)):
        raise ctypes.WinError()
    pt = wt.POINT(0, 0)
    if not _user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        raise ctypes.WinError()
    return int(pt.x), int(pt.y), int(rc.right - rc.left), int(rc.bottom - rc.top)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    rc = wt.RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        raise ctypes.WinError()
    return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)


def list_windows(visible_only: bool = True, include_minimized: bool = False,
                 with_title_only: bool = True) -> list[WindowInfo]:
    """Enumerate top-level windows (order = Z-order, topmost first)."""
    infos: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, lparam):
        try:
            if visible_only and not _user32.IsWindowVisible(hwnd):
                return True
            title = get_title(hwnd)
            if with_title_only and not title:
                return True
            r = window_rect(hwnd)
            minimized = bool(_user32.IsIconic(hwnd)) or r[0] <= -30000
            if minimized and not include_minimized:
                return True
            infos.append(WindowInfo(
                hwnd=int(hwnd), title=title, rect=r,
                client=client_screen_rect(hwnd), minimized=minimized,
            ))
        except Exception:
            pass
        return True

    _user32.EnumWindows(_cb, 0)
    return infos


def find_window(spec: str | int) -> WindowInfo:
    """Resolve ``spec``: a decimal hwnd, or a case-insensitive title substring.

    Title matching prefers visible, non-minimized windows in Z-order, so the
    front-most match wins.
    """
    text = str(spec).strip()
    if text.isdigit():
        hwnd = int(text)
        if not _user32.IsWindow(hwnd):
            raise LookupError("no such window: hwnd=%d" % hwnd)
        return WindowInfo(hwnd, get_title(hwnd), window_rect(hwnd),
                          client_screen_rect(hwnd), bool(_user32.IsIconic(hwnd)))
    needle = text.lower()
    for info in list_windows():
        if needle in info.title.lower():
            return info
    for info in list_windows(include_minimized=True):
        if needle in info.title.lower():
            return info
    raise LookupError("no visible window title contains %r" % text)


def crop_window(frame: np.ndarray, hwnd: int, copy: bool = True) -> np.ndarray:
    """Return the window's client-area sub-matrix from a full-screen frame.

    The full-screen frame is what the screen currently shows, so an occluded or
    minimized window yields the occluding pixels / raises rather than exposing
    hidden content.  Use a window-level capture if you need that.
    """
    x, y, w, h = client_screen_rect(hwnd)
    if w <= 0 or h <= 0:
        raise ValueError("window %d has an empty client area (%dx%d)" % (hwnd, w, h))
    fh, fw = frame.shape[:2]
    if x < 0 or y < 0 or x + w > fw or y + h > fh:
        raise ValueError(
            "client rect (%d,%d,%d,%d) is outside the %dx%d frame" % (x, y, w, h, fw, fh)
        )
    view = frame[y:y + h, x:x + w]
    return view.copy() if copy else view


# A convenient alias.
slice_window = crop_window
