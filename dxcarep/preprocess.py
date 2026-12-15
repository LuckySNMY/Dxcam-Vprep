# -*- coding: utf-8 -*-
"""Preprocess a pixel matrix into model-ready image input.

The sizing rules mirror the published DeepSeek-V4.1-Flash reference
(``inference/image_processor.py`` from deepseek-ai/DeepSeek-V4.1-Flash):

* RGB, patch 14, downsample 3 (one LLM image token covers 42x42 input pixels)
* images smaller than 295,936 pixels are upscaled
* padded to whole patches; shrunk only if the image token count exceeds 1024
* image tokens = grid_h * (grid_w + 1) + 2

Gears
-----
``std``   the size the model itself would settle on (idempotent, safest)
``save``  narrow the std width to 1260 (multiple of 42); e.g. 2560x1598 -> 591 tok
``tiny``  narrow the std width to 840  (multiple of 42); e.g. 2560x1598 -> 275 tok
"""
from __future__ import annotations

import math
import os
from typing import Optional

import cv2
import numpy as np

PATCH_SIZE = 14
DOWNSAMPLE_RATIO = 3
ALIGN = PATCH_SIZE * DOWNSAMPLE_RATIO          # 42
MIN_PIXELS = 295936                            # V4.1-Flash vision_min_pixels
MAX_IMAGE_TOKENS = 1024                        # V4.1-Flash vision_max_n_token

GEARS = ("std", "save", "tiny")
GEAR_MAX_WIDTH = {"save": 1260, "tiny": 840}


def count_tokens(grid_h: int, grid_w: int) -> int:
    """LLM image tokens for a (grid_h x grid_w) merged-token grid."""
    return grid_h * (grid_w + 1) + 2


def model_plan(width: int, height: int) -> dict:
    """What V4.1-Flash's image processor would do to a ``width x height`` image."""
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")
    w, h = int(width), int(height)

    # 1) tiny images are upscaled to the minimum pixel budget
    if 0 < w * h < MIN_PIXELS:
        ratio = (MIN_PIXELS / (w * h)) ** 0.5
        w, h = int(w * ratio), int(h * ratio)

    # 2) pad to whole patches (14)
    best_w = math.ceil(w / PATCH_SIZE) * PATCH_SIZE
    best_h = math.ceil(h / PATCH_SIZE) * PATCH_SIZE

    n_h, n_w = best_h // PATCH_SIZE, best_w // PATCH_SIZE
    g_h = math.ceil(n_h / DOWNSAMPLE_RATIO)
    g_w = math.ceil(n_w / DOWNSAMPLE_RATIO)
    tokens = count_tokens(g_h, g_w)

    # 3) shrink (aspect preserving, patch aligned) if over the token cap
    if tokens > MAX_IMAGE_TOKENS:
        r = h / w
        max_w_float = math.sqrt((MAX_IMAGE_TOKENS - 2) / r + 0.25) - 0.5
        max_h_float = max_w_float * r
        cell = PATCH_SIZE * DOWNSAMPLE_RATIO
        if max_w_float < 1.0:            # very tall
            best_h, best_w = (MAX_IMAGE_TOKENS - 2) // 2 * cell, cell
        elif max_h_float < 1.0:          # very wide
            best_h, best_w = cell, (MAX_IMAGE_TOKENS - 3) * cell
        else:
            beta = min(math.floor(max_w_float) * cell / w,
                       math.floor(max_h_float) * cell / h)
            best_h = math.floor(h * beta / PATCH_SIZE) * PATCH_SIZE
            best_w = math.floor(w * beta / PATCH_SIZE) * PATCH_SIZE
        n_h, n_w = best_h // PATCH_SIZE, best_w // PATCH_SIZE
        g_h = math.ceil(n_h / DOWNSAMPLE_RATIO)
        g_w = math.ceil(n_w / DOWNSAMPLE_RATIO)
        tokens = count_tokens(g_h, g_w)

    return {
        "input": [int(width), int(height)],
        "width": int(best_w),
        "height": int(best_h),
        "grid": [int(g_h), int(g_w)],       # rows x cols of LLM image tokens
        "tokens": int(tokens),
    }


def gear_size(width: int, height: int, gear: str = "std") -> tuple[int, int, dict]:
    """Target (width, height, plan) after applying a gear."""
    if gear not in GEARS:
        raise ValueError("unknown gear %r (choose from %s)" % (gear, ", ".join(GEARS)))
    plan = model_plan(width, height)
    if gear == "std" or plan["width"] <= GEAR_MAX_WIDTH.get(gear, 10 ** 9):
        return plan["width"], plan["height"], plan

    target_w = GEAR_MAX_WIDTH[gear]
    target_h = int(round(plan["height"] * target_w / plan["width"] / ALIGN)) * ALIGN
    target_h = max(ALIGN, target_h)
    return target_w, target_h, plan


def top_level_info(out_w: int, out_h: int) -> dict:
    """Grid / token count of an already-aligned output size."""
    g_h = math.ceil(out_h / PATCH_SIZE / DOWNSAMPLE_RATIO)
    g_w = math.ceil(out_w / PATCH_SIZE / DOWNSAMPLE_RATIO)
    return {"grid": [g_h, g_w], "tokens": count_tokens(g_h, g_w)}


def preprocess(image: np.ndarray, gear: str = "std") -> tuple[np.ndarray, dict]:
    """Resize an RGB (or BGR-agnostic) HxWx3 matrix for the given gear.

    Returns ``(out_image, info)``.  Color channels are not touched; it is the
    caller's job to keep RGB vs BGR consistent at encode time.
    """
    if image.ndim != 3 or image.shape[2] not in (3, 4):
        raise ValueError("expected an HxWx3 matrix, got %r" % (image.shape,))
    h, w = image.shape[:2]
    target_w, target_h, plan = gear_size(w, h, gear)
    if (target_w, target_h) == (w, h):
        out = image
    else:
        if target_w <= w and target_h <= h:
            interp = cv2.INTER_AREA
        else:
            interp = cv2.INTER_LINEAR
        out = cv2.resize(image, (target_w, target_h), interpolation=interp)

    info = {
        "gear": gear,
        "input": [int(w), int(h)],
        "output": [int(target_w), int(target_h)],
        **top_level_info(target_w, target_h),
        "model_plan": plan,
    }
    return out, info


def encode_image(image_rgb: np.ndarray, fmt: str = "png", quality: int = 90) -> bytes:
    """Encode an RGB matrix to PNG (lossless) or JPEG bytes (cv2 expects BGR)."""
    if image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
        raise ValueError("encode_image expects an HxWx3 RGB matrix")
    bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
    fmt = fmt.lower().lstrip(".")
    if fmt in ("jpg", "jpeg"):
        ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    elif fmt == "png":
        ok, buf = cv2.imencode(".png", bgr, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    else:
        raise ValueError("unsupported format: %r" % (fmt,))
    if not ok:
        raise RuntimeError("image encode failed (%s)" % fmt)
    return buf.tobytes()


def save_image(path: str | os.PathLike, image_rgb: np.ndarray, quality: int = 90) -> int:
    """Encode and write to disk. Format follows the file extension."""
    ext = os.path.splitext(str(path))[1].lower()
    fmt = "jpeg" if ext in (".jpg", ".jpeg") else "png"
    data = encode_image(image_rgb, fmt=fmt, quality=quality)
    with open(path, "wb") as fh:
        fh.write(data)
    return len(data)
