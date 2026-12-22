"""Air Hackathon v1 PM2.5 model.

Learns to correct the CAMS model (via Open-Meteo) against real PM2.5 measured by
monitors in and around Dhaka (OpenAQ public archive, no key needed), using land
cover around each monitor (ESA WorldCover 10 m) as extra context.

Runs on a plain CPU. No GPU needed at this size.

    python model/pipeline.py            # fetch (cached), build features, train, score

Outputs model/out/metrics.json and model/out/model.txt.
"""
from __future__ import annotations

import gzip
import io
import json
import math
import re
import sys
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = ROOT / "out"
DATA.mkdir(exist_ok=True)
OUT.mkdir(exist_ok=True)

S3 = "https://openaq-data-archive.s3.amazonaws.com"
AQ_API = "https://air-quality-api.open-meteo.com/v1/air-quality"
WORLDCOVER = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{tile}_Map.tif"
CAMS_VARS = ["pm2_5", "pm10", "dust", "nitrogen_dioxide", "carbon_monoxide", "sulphur_dioxide", "ozone", "aerosol_optical_depth"]
WC_CLASSES = {10: "tree", 20: "shrub", 30: "grass", 40: "crop", 50: "built", 60: "bare", 80: "water"}


def get(url: str, tries: int = 4) -> bytes:
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "air-hackathon-model"}), timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))
    raise RuntimeError("unreachable")


# ── 1. Ground truth: OpenAQ archive ─────────────────────────────────────────
def s3_keys(prefix: str) -> list[str]:
    keys, token = [], None
    while True:
        url = f"{S3}/?list-type=2&prefix={prefix}&max-keys=1000" + (f"&continuation-token={urllib.parse.quote(token)}" if token else "")
        xml = get(url).decode()
        keys += re.findall(r"<Key>([^<]+)</Key>", xml)
        m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", xml)
        if not m:
            return keys
        token = m.group(1)


def fetch_station(sid: int) -> pd.DataFrame:
    cache = DATA / f"truth_{sid}.parquet"
    if cache.exists():
        return pd.read_parquet(cache)
    frames = []
    for k in s3_keys(f"records/csv.gz/locationid={sid}/"):
        raw = gzip.decompress(get(f"{S3}/{k}"))
        df = pd.read_csv(io.BytesIO(raw))
        frames.append(df[df["parameter"] == "pm25"])
    df = pd.concat(frames, ignore_index=True)
    df["time"] = pd.to_datetime(df["datetime"], utc=True).dt.floor("h")
    out = (df.groupby("time").agg(pm25=("value", "mean"), lat=("lat", "first"), lon=("lon", "first")).reset_index())
    out["station"] = sid
    out.to_parquet(cache)
    return out


# ── 2. CAMS model values at each monitor ────────────────────────────────────
def fetch_cams(sid: int, lat: float, lon: float, start: date, end: date) -> pd.DataFrame:
    cache = DATA / f"cams_{sid}.parquet"
    if cache.exists():
        old = pd.read_parquet(cache)
        if old["time"].min().date() <= start and old["time"].max().date() >= end - timedelta(days=1):
            return old
    frames, s = [], start
    while s <= end:
        e = min(end, s + timedelta(days=89))
        url = (f"{AQ_API}?latitude={lat:.4f}&longitude={lon:.4f}&hourly={','.join(CAMS_VARS)}"
               f"&start_date={s}&end_date={e}&timezone=GMT")
        h = json.loads(get(url))["hourly"]
        frames.append(pd.DataFrame(h))
        s = e + timedelta(days=1)
        time.sleep(.3)
    df = pd.concat(frames, ignore_index=True)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df["station"] = sid
    df.to_parquet(cache)
    return df


# ── 3. Land cover around each monitor: ESA WorldCover 10 m ──────────────────
def wc_tile(lat: float, lon: float) -> str:
    la, lo = math.floor(lat / 3) * 3, math.floor(lon / 3) * 3
    return f"{'N' if la >= 0 else 'S'}{abs(la):02d}{'E' if lo >= 0 else 'W'}{abs(lo):03d}"


def land_features(lat: float, lon: float) -> dict:
    import rasterio
    from rasterio.windows import from_bounds
    feats = {}
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif"):
        with rasterio.open("/vsicurl/" + WORLDCOVER.format(tile=wc_tile(lat, lon))) as src:
            for r_m in (500, 2000):
                dlat = r_m / 111_320
                dlon = r_m / (111_320 * math.cos(math.radians(lat)))
                a = src.read(1, window=from_bounds(lon - dlon, lat - dlat, lon + dlon, lat + dlat, src.transform))
                yy, xx = np.mgrid[-1:1:complex(a.shape[0]), -1:1:complex(a.shape[1])]
                a = a[(xx ** 2 + yy ** 2) <= 1]  # circle, not square
                for code, name in WC_CLASSES.items():
                    feats[f"lc_{name}_{r_m}"] = float((a == code).mean())
    return feats


# ── 4. Features ─────────────────────────────────────────────────────────────
def build(truth: pd.DataFrame, cams: pd.DataFrame, land: dict[int, dict]) -> pd.DataFrame:
    cams = cams.sort_values(["station", "time"]).copy()
    g = cams.groupby("station")
    for v in ("pm2_5", "pm10", "dust"):
        for w in (3, 12, 24):
            cams[f"{v}_mean{w}"] = g[v].transform(lambda s, w=w: s.rolling(w, min_periods=1).mean())
    cams["pm2_5_lag24"] = g["pm2_5"].shift(24)
    df = truth.merge(cams, on=["station", "time"], how="inner")
    local = df["time"].dt.tz_convert("Asia/Dhaka")
    df["hour"] = local.dt.hour
    doy = local.dt.dayofyear
    df["doy_sin"], df["doy_cos"] = np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)
    for sid, f in land.items():
        for k, v in f.items():
            df.loc[df["station"] == sid, k] = v
    return df


# ── 5. Train and score ──────────────────────────────────────────────────────
def scores(y: np.ndarray, p: np.ndarray) -> dict:
    m = ~np.isnan(p) & ~np.isnan(y)
    y, p = y[m], p[m]
    err = p - y
    ss = ((y - y.mean()) ** 2).sum()
    return {"n": int(m.sum()), "rmse": round(float(np.sqrt((err ** 2).mean())), 2), "mae": round(float(np.abs(err).mean()), 2),
            "bias": round(float(err.mean()), 2), "r2": round(float(1 - (err ** 2).sum() / ss), 3) if ss else None}


def fit(train: pd.DataFrame, feats: list[str]):
    import lightgbm as lgb
    # Predict log(truth) for stability across the 5-500 µg/m³ range.
    model = lgb.LGBMRegressor(n_estimators=600, learning_rate=0.03, num_leaves=31, min_child_samples=40,
                              subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, verbose=-1)
    model.fit(train[feats], np.log1p(train["pm25"]))
    return model


def predict(model, df, feats):
    return np.expm1(model.predict(df[feats]))


def linear_bias(train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    # The simplest honest correction: truth ≈ a·CAMS + b, fitted on the training period.
    a, b = np.polyfit(train["pm2_5"], train["pm25"], 1)
    return a * test["pm2_5"].to_numpy() + b


def main() -> None:
    stations = json.loads((ROOT / "stations.json").read_text())
    truth = []
    for s in stations:
        t = fetch_station(s["id"])
        t = t[(t["pm25"] > 0) & (t["pm25"] < 1000)]  # drop sensor faults
        print(f"  truth {s['name']}: {len(t)} hours, {t['time'].min():%Y-%m-%d} → {t['time'].max():%Y-%m-%d}", file=sys.stderr)
        truth.append(t)
    truth = pd.concat(truth, ignore_index=True)

    cams, land = [], {}
    for s in stations:
        t = truth[truth["station"] == s["id"]]
        lat, lon = float(t["lat"].iloc[0]), float(t["lon"].iloc[0])
        cams.append(fetch_cams(s["id"], lat, lon, t["time"].min().date() - timedelta(days=2), t["time"].max().date()))
        land[s["id"]] = land_features(lat, lon)
        s["lat"], s["lon"] = lat, lon
    cams = pd.concat(cams, ignore_index=True)

    df = build(truth, cams, land).dropna(subset=["pm2_5"])
    feats = [c for c in df.columns if c not in ("time", "pm25", "lat", "lon", "station")]

    # A. Time split: train on the earlier 80% of hours, test on the most recent 20%.
    cut = df["time"].quantile(0.8)
    tr, te = df[df["time"] <= cut], df[df["time"] > cut]
    model = fit(tr, feats)
    time_split = {
        "test_period": f"{te['time'].min():%Y-%m-%d} to {te['time'].max():%Y-%m-%d}",
        "cams_raw": scores(te["pm25"].to_numpy(), te["pm2_5"].to_numpy()),
        "cams_linear_fix": scores(te["pm25"].to_numpy(), linear_bias(tr, te)),
        "model": scores(te["pm25"].to_numpy(), predict(model, te, feats)),
        "by_station": {},
    }
    lin = linear_bias(tr, te)
    pred = predict(model, te, feats)
    for s in stations:
        m = (te["station"] == s["id"]).to_numpy()
        if m.sum() >= 100:
            y = te["pm25"].to_numpy()[m]
            time_split["by_station"][s["name"]] = {"cams_raw": scores(y, te["pm2_5"].to_numpy()[m]),
                                                   "cams_linear_fix": scores(y, lin[m]), "model": scores(y, pred[m])}

    # B. Leave one station out: can it correct air where it has never seen a monitor?
    loso = {}
    for s in stations:
        tr2, te2 = df[df["station"] != s["id"]], df[df["station"] == s["id"]]
        if len(te2) < 200:
            continue
        m2 = fit(tr2, feats)
        loso[s["name"]] = {"cams_raw": scores(te2["pm25"].to_numpy(), te2["pm2_5"].to_numpy()),
                           "cams_linear_fix": scores(te2["pm25"].to_numpy(), linear_bias(tr2, te2)),
                           "model": scores(te2["pm25"].to_numpy(), predict(m2, te2, feats))}

    final = fit(df, feats)
    final.booster_.save_model(str(OUT / "model.txt"))
    imp = sorted(zip(feats, final.booster_.feature_importance("gain")), key=lambda x: -x[1])
    metrics = {
        "generated": pd.Timestamp.utcnow().isoformat(timespec="seconds"),
        "target": "hourly PM2.5 at the monitor, µg/m³",
        "stations": stations, "hours": int(len(df)),
        "time_split": time_split, "leave_one_station_out": loso,
        "top_features": [[k, round(float(v) / sum(x[1] for x in imp), 3)] for k, v in imp[:12]],
        "land_cover": land,
    }
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False))
    print(json.dumps({k: metrics[k] for k in ("hours", "time_split", "leave_one_station_out", "top_features")}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    import urllib.parse  # noqa: F401  (used in s3_keys)
    main()
