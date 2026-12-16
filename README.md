# Dxcarep (Dxcam Vprep)

> Fast screen pixels for vision models.

Dxcarep is a small, self-contained Windows pipeline that turns what is on your screen into a model-ready image:

```
capture (DXGI) → slice (Win32 window) → preprocess (model-aware sizing) → PNG / JPEG
```

The idea is simple: give the model the pixels it needs, at the size it will actually use them — without wasting image tokens and without paying a screenshot round-trip every time.

## Features

- **Fast capture** — an in-memory RGB `numpy` matrix straight from DXGI Desktop Duplication (via [dxcam](https://github.com/ra1nty/DXcam)). About 4–6 ms for a 2560×1600 frame on the reference machine (warm), without writing a file.
- **Window slicing** — cut a window's client area out of the full-screen matrix with Win32 rectangles (physical-pixel coordinates, per-monitor DPI aware). The slice is a numpy view by default.
- **Model-aware preprocessing** — the sizing rules follow the published [DeepSeek-V4.1-Flash](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash) image processor so the token count is predictable before an image is sent:
  - patch size 14, 3×3 patch merge per LLM image token;
  - small images are upscaled to at least 295,936 pixels, padded to whole patches, and shrunk only if over 1024 image tokens;
  - `image_tokens = grid_h × (grid_w + 1) + 2`.
- **Gears** — `std` (the size the model itself would settle on), `save` (≤ 1260 px wide), `tiny` (≤ 840 px wide).
- **Local daemon** — a small HTTP service on `127.0.0.1:8792` that keeps the camera and imports warm. A shot takes ~30 ms inside the service instead of paying a ~1.1 s `import dxcam` + camera-creation cost every time. It can be started automatically on the first `shot`.
- **Thin Python client** — `dxcarep.client.shot()` / `health()` / `windows()` call the resident daemon over HTTP from an already-running Python program: no process startup, no dxcam import, ~43 ms per `std` shot measured from an existing process (~30 ms of that is the daemon itself).
- **Auto cleanup** — daemon-generated `out\daemon_shot_*.png` files are pruned to the newest 50 and at most 1 hour old. Paths passed with `--out` / `shot(out=...)` are never touched.

## Requirements

- Windows 10/11 x64 (DXGI Desktop Duplication)
- Python 3.10+ (tested on 3.15)
- An active, unlocked desktop session (DXGI does not capture a locked screen)
- Dependencies (declared in `pyproject.toml`): `dxcam`, `numpy`, `opencv-python-headless`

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

The `save` and `tiny` outputs are multiples of 42 (14 px patch × 3× downsample), so aligner padding is avoided.

## Python API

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
# {'input': [2560, 1598], 'width': 1610, 'height': 1008,
#  'grid': [24, 39], 'tokens': 962}
```

## Daemon (optional)

```powershell
python -m dxcarep start      # start in the background; waits for /health
python -m dxcarep status
python -m dxcarep stop
python -m dxcarep serve --port 8792   # foreground (debug)
```

- State file: `.runtime\daemon.json`; log: `.runtime\daemon.log`
- `shot` defaults to `--via auto`: uses the daemon when it is alive, otherwise captures in-process.
- If the daemon is not running, `shot --via auto` will try to start it first and then use it.

Endpoints (localhost only):

```
GET /health
GET /windows?filter=...
GET /shot?window=<hwnd|title>&gear=std|save|tiny[&out=<path>][&quality=90]
```

### Calling the daemon from Python

When your program stays alive (a loop, an automation agent, a server), import the thin client instead of paying a new process per shot:

```python
from dxcarep.client import shot, health, windows

h = health()                                  # ~4 ms when the daemon is up
meta = shot(window="Notepad", gear="save", out=r"out\ready.png")
print(meta["out"], meta["ms"]["total"])      # ~43 ms client call for std: ~30 ms daemon + HTTP/JSON
```

`shot()` returns the same dict as `shot --json`, and raises `DxcarepError` when the daemon is unreachable (start it with `python -m dxcarep start`). With `out=None` the daemon writes to `out\daemon_shot_<ms>.png`; those auto-named files are pruned automatically (keep ≤50, age ≤1 hour), so a repeated loop does not fill the disk. Files you name yourself via `--out` or `out=` are left alone.

For an un-resized matrix, use the in-process API above (`ScreenCapture().grab()`); it works alongside the daemon and avoids the PNG round-trip entirely.

## How the V4.1-Flash sizing works

From the public `deepseek-ai/DeepSeek-V4.1-Flash` inference reference (`inference/image_processor.py`, `config.json`):

- vision tower: 32 layers, hidden 1024, patch 14×14, downsample ratio 3, max 1024 image tokens, min 295,936 pixels;
- preprocessing: RGB → upscale if below min pixels → pad to 14-multiple (gray 127) → shrink proportionally if the token budget is exceeded → `(x/255 − 0.5) / 0.5`;
- image tokens are placed as `[IMAGE_START] + ([IMAGE]×w + [IMAGE_NEW_LINE])×h + [IMAGE_END]`, which gives `h × (w + 1) + 2` LLM tokens.

See `dxcarep/preprocess.py` for the implementation and `tests/test_plan.py` for expected numbers.

## Limitations

- The full-screen capture is the **composed desktop**: a covered window yields the covering pixels, and a minimized window cannot be captured. Use a window-level capture API if you need occluded content.
- Coordinates are **physical pixels**. The package sets per-monitor DPI awareness on import; on multi-monitor setups pass the right dxcam `output_idx` and note that window coordinates are per virtual screen.
- The first frame after creating a capture can be slower (cold start); the daemon warms it at startup.
- Only the V4.1-Flash sizing profile is implemented (constants are in `preprocess.py`). Other models have different resolvers.
- Your screen may contain sensitive information — the tool only reads and processes pixels locally; nothing is uploaded by this package.

## License

MIT — see [LICENSE](LICENSE). The sizing constants are derived from the public DeepSeek-V4.1-Flash inference reference; see [NOTICE](NOTICE).
