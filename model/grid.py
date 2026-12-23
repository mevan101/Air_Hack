"""Builds the fixed street grid the live map uses: one point every 0.01° (~1.1 km)
over greater Dhaka, with the same land-cover and pollution-source features the
model was trained on. Run once (needs the Overture cache from pipeline.py);
the result, model/grid_static.parquet, is committed so the scheduled job needs
no map downloads.

    python model/grid.py
"""
from __future__ import annotations

import math
import sys

import numpy as np
import pandas as pd

import pipeline as P

LAT = (23.66, 23.94)
LON = (90.24, 90.54)
STEP = 0.01


def main() -> None:
    import rasterio
    from rasterio.windows import from_bounds

    lats = np.round(np.arange(LAT[0], LAT[1] + 1e-9, STEP), 3)
    lons = np.round(np.arange(LON[0], LON[1] + 1e-9, STEP), 3)
    pad = 0.03  # > 2 km, the largest land-cover radius
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif"):
        with rasterio.open("/vsicurl/" + P.WORLDCOVER.format(tile=P.wc_tile(LAT[0], LON[0]))) as src:
            win = from_bounds(LON[0] - pad, LAT[0] - pad, LON[1] + pad, LAT[1] + pad, src.transform)
            wc = src.read(1, window=win)
            tf = src.window_transform(win)
    print(f"  WorldCover block {wc.shape}", file=sys.stderr)
    src = P.overture_sources()

    rows = []
    for la in lats:
        for lo in lons:
            f = {"lat": float(la), "lon": float(lo)}
            col, row = ~tf * (lo, la)
            for r_m in (500, 2000):
                ry = r_m / 111_320 / abs(tf.e)
                rx = r_m / (111_320 * math.cos(math.radians(la))) / tf.a
                a = wc[int(row - ry):int(row + ry) + 1, int(col - rx):int(col + rx) + 1]
                yy, xx = np.mgrid[-1:1:complex(a.shape[0]), -1:1:complex(a.shape[1])]
                a = a[(xx ** 2 + yy ** 2) <= 1]
                for code, name in P.WC_CLASSES.items():
                    f[f"lc_{name}_{r_m}"] = float((a == code).mean())
            f.update(P.source_features(la, lo, src))
            rows.append(f)
    df = pd.DataFrame(rows)
    df.insert(0, "site", [f"g{i}" for i in range(len(df))])
    df.to_parquet(P.ROOT / "grid_static.parquet", index=False)
    print(f"  {len(df)} grid points ({len(lats)}×{len(lons)})", file=sys.stderr)


if __name__ == "__main__":
    main()
