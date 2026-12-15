# -*- coding: utf-8 -*-
"""Screen capture backend: DXGI Desktop Duplication through ``dxcam``.

``grab()`` returns an in-memory RGB uint8 matrix (H, W, 3).  Nothing is
written to disk here; encoding/saving is the caller's choice.
"""
from __future__ import annotations

import time
from typing import Optional

import numpy as np

try:  # optional dependency: install dxcam separately
    import dxcam  # type: ignore
except Exception as exc:  # pragma: no cover - import guard
    dxcam = None
    _IMPORT_ERROR: Optional[BaseException] = exc
else:
    _IMPORT_ERROR = None


class CaptureError(RuntimeError):
    """Raised when the capture backend is unavailable or times out."""


class ScreenCapture:
    """A reusable full-screen capture source.

    Parameters
    ----------
    output_idx : int
        Monitor index (dxcam output index).
    output_color : str
        Passed through to dxcam.  We default to ``"RGB"`` so that matrices are
        ``(H, W, 3)`` RGB everywhere in this package (important before cv2).
    """

    def __init__(self, output_idx: int = 0, output_color: str = "RGB"):
        if dxcam is None:
            raise CaptureError(
                "dxcam is not available in this Python interpreter: %r" % (_IMPORT_ERROR,)
            )
        self.output_idx = output_idx
        self.output_color = output_color
        self._camera = dxcam.create(output_idx=output_idx, output_color=output_color)
        if self._camera is None:
            raise CaptureError("dxcam.create(output_idx=%r) returned None" % (output_idx,))

    def grab(self, timeout: float = 1.0, region=None):
        """Wait for a *new* frame and return it as (H, W, 3) uint8 RGB.

        dxcam's ``grab`` returns ``None`` when the desktop has not produced a
        new frame since the previous call, so we retry until ``timeout``.
        ``region`` is an optional (left, top, right, bottom) tuple.
        """
        cam = self._camera
        if cam is None:
            raise CaptureError("capture source is closed")
        t0 = time.perf_counter()
        while time.perf_counter() - t0 <= timeout:
            frame = cam.grab(region=region) if region is not None else cam.grab()
            if frame is not None:
                return frame
            time.sleep(0.005)
        raise CaptureError("dxcam returned no new frame within %.2fs" % timeout)

    def close(self) -> None:
        cam, self._camera = self._camera, None
        if cam is not None:
            try:
                cam.stop()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
