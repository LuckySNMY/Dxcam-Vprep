# Dxcarep (Dxcam Vprep)

> **Screen pixels for vision models — about 30 ms from the screen to a model-ready PNG.**

Dxcarep is a small, self-contained Windows pipeline:

```
capture (DXGI Desktop Duplication) → slice (Win32 window) → preprocess (model-aware sizing) → PNG / JPEG
```

## Speed first

Measured 2026-12-16 on the reference laptop (Windows 11, RTX 5060 Laptop, warm daemon), on a 1919×1232 client window — `std` output is 1624×1050 = 1002 image tokens:

| step | time |
|---|---:|
| dxcam frame grab (whole 2560×1600 desktop) | ~3 ms |
| slice out the window client area | 1.6–2.8 ms |
| preprocess (resize) | ~1.9–2.4 ms |
| PNG encode + save | ~23 ms |
| **total: `shot` → PNG (`std`)** | **29.5–30.9 ms** |

| gear | output | image tokens | internal time (warm) |
|---|---|---:|---:|
| `std` | 1624×1050 | 1002 | **~30 ms** |
| `save` | 1260×798 | 591 | **~22 ms** |
| `tiny` | 840×546 | 275 | **~15 ms** |

Other ways to call it:

- **Raw matrix, in-process:** `ScreenCapture().grab()` returns the full 2560×1600×3 `uint8` numpy matrix in about **4–6 ms** (warm), no file, no resize.
- **From an already-running Python program:** `dxcarep.client.shot()` → **~43 ms** for `std` (~30 ms daemon work + HTTP/JSON). No interpreter startup, no `dxcam` import.
- **CLI `python -m dxcarep shot`:** 135–166 ms wall, because every call starts a new Python process. Fine for one-offs; for loops use the daemon/client or grab in-process.

The speed comes from a **resident daemon** that keeps the DXGI capture (and the imports — `import dxcam` alone is ~1.1 s cold) warm, and from working on numpy matrices in memory until the final optional PNG encode.

## What happens — the principle

```
desktop frame (DWM composed, on screen)
   │  dxcam / DXGI Desktop Duplication      → numpy ndarray (H×W×3, uint8)
   ▼
full-screen matrix  (e.g. 2560×1600×3)
   │  Win32 GetClientRect + ClientToScreen → frame[y:y+h, x:x+w]
   ▼
window matrix       (the window's client area, at native pixels)
   │  resize to the model's image sizing plan (std / save / tiny)
   ▼
model-ready image   (e.g. 1624×1050, 1002 image tokens)
   │  PNG/JPEG encode
   ▼
file (optional)     → send to a model, or keep as a numpy matrix
```

- What dxcam returns is **what is on the screen after rendering and DWM composition** — the presented desktop pixels (not raw GPU buffers), handed over as a numpy array.
- Window cropping is a plain numpy slice: **no temporary file is written** on the way from capture to matrix.
- Preprocessing follows the published DeepSeek-V4.1-Flash image processor rules so the token count is known before sending: patch 14, 3×3 patch merge per LLM image token, small images upscaled to ≥295,936 px, capped at 1024 image tokens, and `image_tokens = h × (w + 1) + 2`.

## Processes

There are three kinds of actors; you need at most two of them:

1. **Your program** — uses the raw matrix (`ScreenCapture().grab()`), or asks the daemon via `dxcarep.client`.
2. **The daemon (optional, recommended for repeated shots)** — a resident process started by `python -m dxcarep start` / `shot`. It owns the dxcam capture, serves HTTP on `127.0.0.1:8792`, and does the capture → slice → preprocess → save work.
   - state: `.runtime\daemon.json` (pid, port), log: `.runtime\daemon.log`
   - endpoints: `GET /health`, `GET /windows?filter=...`, `GET /shot?window=...&gear=std|save|tiny[&out=...][&quality=90]`
3. **The CLI (`python -m dxcarep ...`)** — a transient front end. `shot --via auto` uses the daemon when it is alive; if not running it starts it first (then uses it), otherwise `--via direct` captures in-process.

```
your program ──HTTP (127.0.0.1:8792)──▶ daemon ──dxcam/DXGI──▶ screen pixels
your program ──import ScreenCapture────▶ dxcam/DXGI (same process)
your shell  ──python -m dxcarep shot──▶ daemon (or in-process with --via direct)
```

## Install

- Windows 10/11 x64 (DXGI Desktop Duplication)
- Python 3.10+ (tested on 3.15)
- An active, unlocked desktop session (DXGI does not capture a locked screen)
- Dependencies: `dxcam`, `numpy`, `opencv-python-headless`

```powershell
cd dxcarep
pip install -e .
```

## Quick start

```powershell
# List visible windows (hwnd, client-area rect, title)
python -m dxcarep windows
python -m dxcarep windows --filter Chrome

# Grab the full screen as an RGB matrix (optionally save a PNG)
python -m dxcarep grab --out out\full.png

# One shot: capture → slice → preprocess → save
python -m dxcarep shot --window 12345 --gear std  --out out\shot_std.png
python -m dxcarep shot --window "Notepad" --gear save --out out\shot_save.png --json
```

`--window` accepts a decimal hwnd or a case-insensitive title substring (the front-most match wins).

Example output:

```
window 12345  Document - Editor
  client   2560x1598 at (0,0)
  gear     std
  input    2560x1598  ->  output 1610x1008
  grid     24x39  tokens 962
  saved    out\shot_std.png (186763 bytes)
  ms       capture 3.8 / slice 5.68 / preprocess 3.03 / encode 35.6
```

## Gears

For a 2560×1598 client area:

| gear | output size | grid | image tokens | notes |
|---|---|---|---|---|
| `std` (default) | 1610×1008 | 24×39 | 962 | what the model itself would resize to — idempotent, safest |
| `save` | 1260×798 | 19×30 | 591 | width ≤1260, snapped to 42-pixel cells (no padding waste) |
| `tiny` | 840×546 | 13×20 | 275 | width ≤840; for layout/overview, not for reading fine text |

`save` and `tiny` outputs are multiples of 42 (14 px patch × 3× downsample), so aligner padding is avoided.

## Python API — raw matrix, in-process

```python
from dxcarep.capture import ScreenCapture
from dxcarep.window import find_window, crop_window
from dxcarep.preprocess import preprocess, save_image

info = find_window("Notepad")
with ScreenCapture() as cap:
    frame = cap.grab()                       # (H, W, 3) uint8 RGB, in memory
crop = crop_window(frame, info.hwnd)         # numpy slice of the client area
ready, meta = preprocess(crop, "save")       # 1260×798, 591 image tokens
save_image("out/ready.png", ready)           # PNG (lossless) or JPEG by extension

print(meta["output"], meta["tokens"])
```

`model_plan(width, height)` returns the predicted layout without touching any pixels:

```python
from dxcarep.preprocess import model_plan
model_plan(2560, 1598)
# {'input': [2560, 1598], 'width': 1610, 'height': 1008, 'grid': [24, 39], 'tokens': 962}
```

This in-process path works alongside the daemon (both can use dxcam at the same time).

## Daemon and the thin Python client

```powershell
python -m dxcarep start      # start in the background; waits for /health
python -m dxcarep status
python -m dxcarep stop
python -m dxcarep serve --port 8792   # foreground (debug)
```

When your program stays alive (a loop, an automation agent, a server), import the thin client instead of paying a new process per shot:

```python
from dxcarep.client import shot, health, windows

h = health()                                    # ~4 ms when the daemon is up
meta = shot(window="Notepad", gear="save", out=r"out\ready.png")
print(meta["out"], meta["ms"]["total"])         # ~43 ms for std: ~30 ms daemon + HTTP/JSON
```

`shot()` returns the same dict as `shot --json`, and raises `DxcarepError` when the daemon is unreachable (start it with `python -m dxcarep start`).

### Output files and cleanup

- Pass `--out` / `out=...` to choose the path — Dxcarep never deletes files you name.
- With `out=None` the daemon writes `out\daemon_shot_<ms>.png`.
- Those auto-named files are pruned automatically: **keep at most 50 and at most 1 hour old** (on every automatic shot, and once at daemon start).
- For a raw matrix, use the in-process API above — it avoids the PNG round-trip entirely.

## How the V4.1-Flash sizing works

From the public `deepseek-ai/DeepSeek-V4.1-Flash` inference reference (`inference/image_processor.py`, `config.json`):

- vision tower: 32 layers, hidden 1024, patch 14×14, downsample ratio 3, max 1024 image tokens, min 295,936 pixels;
- preprocessing: RGB → upscale if below min pixels → pad to 14-multiple (gray 127) → shrink proportionally if the token budget is exceeded → `(x/255 − 0.5) / 0.5`;
- image tokens are placed as `[IMAGE_START] + ([IMAGE]×w + [IMAGE_NEW_LINE])×h + [IMAGE_END]`, which gives `h × (w + 1) + 2` LLM tokens.

See `dxcarep/preprocess.py` for the implementation and `tests/test_plan.py` for expected numbers.

## Limitations

- The full-screen capture is the **composed desktop**: a covered window yields the covering pixels, and a minimized window cannot be captured. Use a window-level capture API if you need occluded content.
- Coordinates are **physical pixels**. The package sets per-monitor DPI awareness on import; on multi-monitor setups pass the right dxcam `output_idx`.
- The first frame after creating a capture can be slower (cold start); the daemon warms it at startup.
- Only the V4.1-Flash sizing profile is implemented (constants are in `preprocess.py`). Other models have different resolvers.
- Your screen may contain sensitive information — the tool only reads and processes pixels locally; nothing is uploaded by this package.

## License

MIT — see [LICENSE](LICENSE). The sizing constants are derived from the public DeepSeek-V4.1-Flash inference reference; see [NOTICE](NOTICE).
