"""Live street-level PM2.5 for Dhaka: runs the trained model on the fixed grid for
the current hour and the next 24, and writes a small JSON file for the site.

    python model/predict.py out/dhaka-pm25.json

Needs model/out/model.txt (from pipeline.py) and model/grid_static.parquet (from
grid.py). Fetches the CAMS forecast and weather from Open-Meteo: two requests.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import pipeline as P

FORECAST = "https://api.open-meteo.com/v1/forecast"
AHEAD = 24  # hours
STEP_H = 3  # hours between published frames


def fetch(url: str, cells: list[str], hourly: list[str], extra: str = "") -> pd.DataFrame:
    lat = ",".join(c.split("_")[0] for c in cells)
    lon = ",".join(c.split("_")[1] for c in cells)
    got = json.loads(P.get(f"{url}?latitude={lat}&longitude={lon}&hourly={','.join(hourly)}&past_days=2&forecast_days=2&timezone=GMT{extra}"))
    got = got if isinstance(got, list) else [got]
    frames = []
    for c, g in zip(cells, got):
        d = pd.DataFrame(g["hourly"])
        d["time"] = pd.to_datetime(d["time"], utc=True)
        d["cell"] = c
        frames.append(d)
    return pd.concat(frames, ignore_index=True)


def main(out: Path) -> None:
    import lightgbm as lgb
    booster = lgb.Booster(model_file=str(P.OUT / "model.txt"))
    feats = booster.feature_name()
    grid = pd.read_parquet(P.ROOT / "grid_static.parquet")
    grid["cell"] = [P.cell_of(a, b) for a, b in zip(grid["lat"], grid["lon"])]
    cells = sorted(grid["cell"].unique())

    cams = fetch(P.AQ_API, cells, P.CAMS_VARS)
    try:
        wx = fetch(FORECAST, cells, P.WX_VARS, "&wind_speed_unit=ms")
        cams = cams.merge(wx, on=["cell", "time"], how="left")
    except Exception as e:  # noqa: BLE001  The model copes with missing weather (it falls back on CAMS alone), but say so
        print(f"  weather unavailable: {e}", file=sys.stderr)
        for v in P.WX_VARS:
            cams[v] = np.nan

    now = pd.Timestamp.now("UTC").floor("h")
    have = cams.dropna(subset=["pm2_5"])["time"]
    now = min(now, have.max())
    hours = [now + pd.Timedelta(hours=h) for h in range(0, AHEAD + 1, STEP_H) if now + pd.Timedelta(hours=h) <= have.max()]

    rows = grid[["site", "lat", "lon", "cell"]].merge(pd.DataFrame({"time": hours}), how="cross")
    land = grid.set_index("site").drop(columns=["lat", "lon", "cell"]).to_dict(orient="index")
    df = P.build(rows, cams, land)
    df = df.sort_values(["time", "lat", "lon"])
    for f in feats:
        if f not in df:
            df[f] = np.nan
    raw = booster.predict(df[feats])
    # Gamma models already return µg/m³; older models predicted log1p(µg/m³)
    gamma = "objective=gamma" in booster.model_to_string(num_iteration=0)[:4000]
    df["pred"] = np.clip(raw if gamma else np.expm1(raw), 0, 999)

    lats = sorted(grid["lat"].unique())
    lons = sorted(grid["lon"].unique())
    frames = []
    for t, g in df.groupby("time"):
        m = g.set_index(["lat", "lon"])
        frames.append({
            "time": t.isoformat().replace("+00:00", "Z"),
            "pm25": [int(round(m.loc[(a, b), "pred"])) for a in lats for b in lons],  # rows south→north, west→east
            "cams": {c: round(float(v), 1) for c, v in g.groupby("cell")["pm2_5"].first().items()},
        })
    metrics = json.loads((P.OUT / "metrics.json").read_text())
    sp = metrics["spatial_cv"]
    data = {
        "generated": pd.Timestamp.now("UTC").isoformat(timespec="minutes").replace("+00:00", "Z"),
        "grid": {"lat0": lats[0], "lon0": lons[0], "step": round(lats[1] - lats[0], 4), "rows": len(lats), "cols": len(lons)},
        "water": [round(v, 2) for v in grid.sort_values(["lat", "lon"])["lc_water_500"]],
        "frames": frames,
        "scores": {"sites": metrics["sites"], "hours": metrics["hours"], "cams_rmse": sp["cams_raw"]["rmse"],
                   "model_rmse": sp["model"]["rmse"], "cams_bias": sp["cams_raw"]["bias"], "model_r2": sp["model"]["r2"]},
        "weather": bool(cams["boundary_layer_height"].notna().any()),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":")))
    print(f"  {out}: {len(frames)} frames, {out.stat().st_size // 1024} KB, now median {np.median(frames[0]['pm25']):.0f} µg/m³", file=sys.stderr)


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "out/dhaka-pm25.json"))
