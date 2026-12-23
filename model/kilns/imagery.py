"""Cloud-free Sentinel-2 composite of the Dhaka region for kiln detection.

Median of several clear December scenes (Element 84's Sentinel-2 L2A COGs on AWS,
no key), red/green/blue at 10 m in the tile's own UTM grid. Then a per-band linear
mapping, fitted against SentinelKilnDB's own images at the same places, so colours
match what the detector was trained on.

    python model/kilns/imagery.py
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "kilns"
OUT.mkdir(parents=True, exist_ok=True)
COG = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs/46/Q/BM/2026/12/{s}/{b}.tif"
SCENES = ["S2C_46QBM_20261201_0_L2A", "S2A_46QBM_20261203_0_L2A", "S2B_46QBM_20261206_0_L2A",
          "S2C_46QBM_20261211_0_L2A", "S2B_46QBM_20261216_0_L2A"]
BBOX = (90.05, 23.45, 90.85, 24.15)  # lon/lat: greater Dhaka and its kiln belts
BANDS = ("B04", "B03", "B02")


def composite() -> tuple[np.ndarray, object, str]:
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds
    cache = OUT / "s2_median.npz"
    if cache.exists():
        z = np.load(cache, allow_pickle=True)
        from affine import Affine
        return z["img"], Affine(*z["transform"].tolist()[:6]), str(z["crs"])
    # Keep raw 16-bit values and take the median one band, one strip at a time: a full
    # float stack of five scenes is ~4 GB.
    raw = {b: [] for b in BANDS}
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif", GDAL_HTTP_MULTIRANGE="YES"):
        for s in SCENES:
            for b in BANDS:
                with rasterio.open("/vsicurl/" + COG.format(s=s, b=b)) as src:
                    win = from_bounds(*transform_bounds("EPSG:4326", src.crs, *BBOX), src.transform).round_offsets().round_lengths()
                    raw[b].append(src.read(1, window=win))
                    tf, crs = src.window_transform(win), src.crs
            print(f"  read {s}", file=sys.stderr)
    h, w = raw[BANDS[0]][0].shape
    img = np.empty((3, h, w), np.float32)
    for c, b in enumerate(BANDS):
        st = np.stack(raw[b])  # (scenes, H, W) uint16
        for y0 in range(0, h, 512):
            blk = st[:, y0:y0 + 512].astype(np.float32)
            blk[blk == 0] = np.nan
            img[c, y0:y0 + 512] = np.nanmedian(blk, axis=0) * 0.0001 - 0.1  # surface reflectance
        raw[b] = None
    np.savez_compressed(cache, img=img, transform=np.array(tuple(tf)[:6], dtype=np.float64), crs=str(crs))
    return img, tf, str(crs)


def normalise(chip: np.ndarray) -> np.ndarray:
    """(3, H, W) reflectance → (H, W, 3) uint8, the way SentinelKilnDB's PNGs were made:
    each chip stretched on its own, per band, from its darkest to its brightest pixel (0–254).
    Checked against 77 of their chips aligned to this composite: this reproduces them to an
    RMS error of 31/255, against 27 for the best possible per-chip linear fit (the gap is
    real change since 2023–24). A single global colour mapping did far worse."""
    lo = np.nanmin(chip, axis=(1, 2), keepdims=True)
    hi = np.nanmax(chip, axis=(1, 2), keepdims=True)
    out = (chip - lo) / np.maximum(hi - lo, 1e-6) * 254
    return np.nan_to_num(out).clip(0, 254).astype(np.uint8).transpose(1, 2, 0)


# Their chip names are not plain centres. Matched against this composite, a chip's top-left
# pixel sits ~202 px west and 64 px north of its named lat/lon. Needed to place their labels.
NAME_OFFSET_PX = (-202, -64)


if __name__ == "__main__":
    img, tf, crs = composite()
    print(f"  composite {img.shape}, {crs}", file=sys.stderr)
