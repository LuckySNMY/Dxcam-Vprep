# -*- coding: utf-8 -*-
"""Size/token expectations for the V4.1-Flash preprocessing reference.

Run with:  python tests\\test_plan.py
(No pytest needed.)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dxcarep.preprocess import gear_size, model_plan, preprocess, top_level_info


def test_std_known_numbers():
    assert model_plan(2560, 1598)["width"] == 1610
    assert model_plan(2560, 1598)["height"] == 1008
    assert model_plan(2560, 1598)["tokens"] == 962

    assert model_plan(1821, 1149)["tokens"] == 1002
    assert model_plan(147, 37)["tokens"] == 191          # tiny image is upscaled
    assert model_plan(147, 37)["width"] == 1092
    assert model_plan(588, 367)["tokens"] == 200
    assert model_plan(800, 600)["tokens"] == 317


def test_plan_is_idempotent():
    for w, h in ((2560, 1598), (1821, 1149), (1260, 798), (588, 367), (800, 600)):
        p = model_plan(w, h)
        q = model_plan(p["width"], p["height"])
        assert (p["width"], p["height"], p["tokens"]) == (q["width"], q["height"], q["tokens"])


def test_gear_sizes():
    w, h, _ = gear_size(2560, 1598, "std")
    assert (w, h) == (1610, 1008)
    assert top_level_info(w, h) == {"grid": [24, 39], "tokens": 962}

    w, h, _ = gear_size(2560, 1598, "save")
    assert (w, h) == (1260, 798)
    assert top_level_info(w, h) == {"grid": [19, 30], "tokens": 591}

    w, h, _ = gear_size(2560, 1598, "tiny")
    assert (w, h) == (840, 546)
    assert top_level_info(w, h) == {"grid": [13, 20], "tokens": 275}


def test_preprocess_shapes():
    import numpy as np
    img = np.zeros((1598, 2560, 3), dtype=np.uint8)
    out, info = preprocess(img, "save")
    assert out.shape == (798, 1260, 3)
    assert info["tokens"] == 591

    out, info = preprocess(img, "std")
    assert out.shape == (1008, 1610, 3)
    assert info["tokens"] == 962


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("all passed")
