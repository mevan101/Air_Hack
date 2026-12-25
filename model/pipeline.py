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


def get(url: str, tries: int = 3) -> bytes:
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "air-hackathon-model"}), timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            # Open-Meteo's free tier limits requests per minute/hour: wait it out
            time.sleep(65 * (i + 1) if getattr(e, "code", None) == 429 else 2 * (i + 1))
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
    cache = DATA / f"truth2_{sid}.parquet"
    if cache.exists():
        return pd.read_parquet(cache)
    frames = []
    for k in s3_keys(f"records/csv.gz/locationid={sid}/"):
        raw = gzip.decompress(get(f"{S3}/{k}"))
        df = pd.read_csv(io.BytesIO(raw))
        frames.append(df[df["parameter"] == "pm25"])
    df = pd.concat(frames, ignore_index=True)
    df["time"] = pd.to_datetime(df["datetime"], utc=True).dt.floor("h")
    # An OpenAQ id can be moved to a new place, so keep where each reading was taken
    df["lat"], df["lon"] = df["lat"].round(3), df["lon"].round(3)
    out = df.groupby(["time", "lat", "lon"]).agg(pm25=("value", "mean")).reset_index()
    out["station"] = sid
    out.to_parquet(cache)
    return out


# ── 2. CAMS model values at each monitor ────────────────────────────────────
def fetch_cams(cell: str, lat: float, lon: float, start: date, end: date) -> pd.DataFrame:
    cache = DATA / f"cams2_{cell}.parquet"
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
    df["cell"] = cell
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


# ── 3b. Weather at each monitor: Open-Meteo historical forecasts ───────────
WX_API = "https://historical-forecast-api.open-meteo.com/v1/forecast"
WX_VARS = ["temperature_2m", "relative_humidity_2m", "wind_speed_10m", "wind_direction_10m", "boundary_layer_height", "precipitation"]


def fetch_weather(cell: str, lat: float, lon: float, start: date, end: date) -> pd.DataFrame:
    cache = DATA / f"wx2_{cell}.parquet"
    if cache.exists():
        old = pd.read_parquet(cache)
        if old["time"].min().date() <= start and old["time"].max().date() >= end - timedelta(days=1):
            return old
    frames, s = [], start
    while s <= end:
        e = min(end, s + timedelta(days=179))
        url = f"{WX_API}?latitude={lat:.4f}&longitude={lon:.4f}&hourly={','.join(WX_VARS)}&start_date={s}&end_date={e}&timezone=GMT&wind_speed_unit=ms"
        frames.append(pd.DataFrame(json.loads(get(url))["hourly"]))
        s = e + timedelta(days=1)
        time.sleep(.3)
    df = pd.concat(frames, ignore_index=True)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df["cell"] = cell
    df.to_parquet(cache)
    return df


# ── 3c. Pollution sources around each point: Overture Maps (OpenStreetMap +) ─
OVERTURE = "overturemaps-us-west-2/release/2026-12-16.0"
AREA = (89.9, 23.4, 90.9, 24.3)  # greater Dhaka
MAJOR = {"motorway", "trunk", "primary", "secondary"}


def overture_sources() -> pd.DataFrame:
    """One row per mapped source: kind, lon, lat, weight (road length in m, else 1)."""
    cache = DATA / "overture_sources.parquet"
    if cache.exists():
        return pd.read_parquet(cache)
    import os
    import pyarrow.compute as pc
    import pyarrow.dataset as ds
    import pyarrow.fs as pfs
    from shapely import from_wkb, length, centroid
    fs = pfs.S3FileSystem(anonymous=True, region="us-west-2", proxy_options=os.environ.get("HTTPS_PROXY") or None)
    f = ((pc.field("bbox", "xmin") > AREA[0]) & (pc.field("bbox", "xmax") < AREA[2])
         & (pc.field("bbox", "ymin") > AREA[1]) & (pc.field("bbox", "ymax") < AREA[3]))

    def load(theme, typ, cols):
        return ds.dataset(f"{OVERTURE}/theme={theme}/type={typ}/", filesystem=fs, format="parquet").to_table(columns=cols + ["bbox"], filter=f).to_pandas()

    def mid(b):
        return (b["xmin"] + b["xmax"]) / 2, (b["ymin"] + b["ymax"]) / 2

    rows = []
    lu = load("base", "land_use", ["class", "names"])
    lu["nm"] = lu["names"].map(lambda n: (n or {}).get("primary") or "")
    for _, r in lu.iterrows():
        x, y = mid(r["bbox"])
        if re.search(r"brick|kiln|ইট", r["nm"], re.I):
            rows.append(("kiln", x, y, 1.0))
        elif r["class"] == "landfill":
            rows.append(("landfill", x, y, 1.0))
        elif r["class"] == "industrial":
            rows.append(("industrial", x, y, 1.0))
    inf = load("base", "infrastructure", ["class"])
    for _, r in inf[inf["class"].isin(["generator", "waste_disposal"])].iterrows():
        x, y = mid(r["bbox"])
        rows.append(("generator" if r["class"] == "generator" else "waste", x, y, 1.0))
    rd = load("transportation", "segment", ["subtype", "class", "geometry"])
    rd = rd[rd["subtype"] == "road"]
    geoms = from_wkb(rd["geometry"].to_numpy())
    lens = length(geoms) * 111_320 * math.cos(math.radians(23.8))  # degrees → metres, fine at this latitude
    cents = centroid(geoms)
    for cls, g, L in zip(rd["class"], cents, lens):
        rows.append(("road_major" if cls in MAJOR else "road_minor", g.x, g.y, float(L)))
    out = pd.DataFrame(rows, columns=["kind", "lon", "lat", "w"])
    out.to_parquet(cache)
    return out


def source_features(lat: float, lon: float, src: pd.DataFrame) -> dict:
    kx = 111_320 * math.cos(math.radians(lat))
    d = np.hypot((src["lon"].to_numpy() - lon) * kx, (src["lat"].to_numpy() - lat) * 111_320)  # metres
    feats = {}
    for kind, radii in {"kiln": (5000, 10000), "landfill": (3000, 8000), "industrial": (1000, 3000), "generator": (1000,),
                        "waste": (1000,), "road_major": (500, 2000), "road_minor": (500,)}.items():
        m = (src["kind"] == kind).to_numpy()
        for r in radii:
            feats[f"src_{kind}_{r}"] = float(src["w"].to_numpy()[m & (d <= r)].sum()) / (1000 if kind.startswith("road") else 1)
        if kind in ("kiln", "landfill", "industrial"):
            feats[f"dist_{kind}_km"] = float(d[m].min() / 1000) if m.any() else 50.0
    return feats


# ── 3d. Satellite fires (VIIRS 375 m, NOAA on AWS) ──────────────────────────
def fire_features(df: pd.DataFrame, fires: pd.DataFrame) -> pd.DataFrame:
    """Per site-hour: fire counts and power near the sensor and upwind of it, using
    only detections already made by that hour (no peeking at later overpasses)."""
    fires = fires[fires["mask"] >= 8]  # nominal and high confidence
    ft = fires["time"].dt.floor("h").to_numpy()
    flat, flon, frp = fires["lat"].to_numpy(), fires["lon"].to_numpy(), fires["frp"].fillna(0).to_numpy()
    out = []
    for site, g in df.groupby("site"):
        lat, lon = g["lat"].iloc[0], g["lon"].iloc[0]
        kx = 111.32 * math.cos(math.radians(lat))
        dx, dy = (flon - lon) * kx, (flat - lat) * 111.32
        dist = np.hypot(dx, dy)
        bearing = (np.degrees(np.arctan2(dx, dy)) + 360) % 360  # from sensor to fire, degrees from north
        hours = pd.date_range(g["time"].min() - pd.Timedelta("4D"), g["time"].max(), freq="h")
        f = pd.DataFrame(index=hours)

        def hourly(mask, w):
            return pd.Series(w[mask], index=ft[mask]).groupby(level=0).sum().reindex(hours, fill_value=0)

        for r in (5, 15, 50, 150):
            m = dist <= r
            n, p = hourly(m, np.ones_like(frp)), hourly(m, frp)
            for win in (24, 72):
                f[f"fire_n_{r}km_{win}h"] = n.rolling(win, min_periods=1).sum()
            f[f"fire_frp_{r}km_24h"] = p.rolling(24, min_periods=1).sum()
        # Upwind: wind_direction is where the wind blows FROM, so a fire at that bearing sends smoke our way
        wind = g.set_index("time")["wind_direction_10m"].reindex(hours).ffill().bfill().to_numpy()
        hi = np.searchsorted(hours.to_numpy(), ft)
        ok = (hi >= 0) & (hi < len(hours)) & (dist <= 100)
        diff = np.abs(((bearing - wind[np.clip(hi, 0, len(hours) - 1)]) + 180) % 360 - 180)
        up = ok & (diff <= 45)
        f["fire_upwind_frp_24h"] = hourly(up, frp / np.maximum(dist, 5)).rolling(24, min_periods=1).sum()
        f["fire_upwind_n_24h"] = hourly(up, np.ones_like(frp)).rolling(24, min_periods=1).sum()
        near = hourly(dist <= 10, np.ones_like(frp)) > 0
        last = pd.Series(hours.where(near.to_numpy()), index=hours).ffill()
        f["fire_hours_since_10km"] = ((hours.to_series() - last).dt.total_seconds() / 3600).fillna(24 * 30).clip(upper=24 * 30).to_numpy()
        f["site"] = site
        out.append(f.rename_axis("time").reset_index())
    return df.merge(pd.concat(out, ignore_index=True), on=["site", "time"], how="left")


# ── 4. Features ─────────────────────────────────────────────────────────────
def build(truth: pd.DataFrame, cams: pd.DataFrame, land: dict[int, dict]) -> pd.DataFrame:
    cams = cams.sort_values(["cell", "time"]).copy()
    g = cams.groupby("cell")
    for v in ("pm2_5", "pm10", "dust"):
        for w in (3, 12, 24):
            cams[f"{v}_mean{w}"] = g[v].transform(lambda s, w=w: s.rolling(w, min_periods=1).mean())
    cams["pm2_5_lag24"] = g["pm2_5"].shift(24)
    if "boundary_layer_height" in cams:
        # Weather that traps or clears smoke: mixing height, wind, ventilation, recent rain, humidity
        rad = np.radians(cams["wind_direction_10m"].fillna(0))
        cams["wind_u"], cams["wind_v"] = -cams["wind_speed_10m"] * np.sin(rad), -cams["wind_speed_10m"] * np.cos(rad)
        cams["ventilation"] = cams["wind_speed_10m"] * cams["boundary_layer_height"]
        for v in ("boundary_layer_height", "ventilation", "relative_humidity_2m"):
            cams[f"{v}_mean12"] = g[v].transform(lambda x: x.rolling(12, min_periods=1).mean())
        cams["rain24"] = g["precipitation"].transform(lambda x: x.rolling(24, min_periods=1).sum())
    df = truth.merge(cams, on=["cell", "time"], how="inner")
    local = df["time"].dt.tz_convert("Asia/Dhaka")
    df["hour"] = local.dt.hour
    doy = local.dt.dayofyear
    df["doy_sin"], df["doy_cos"] = np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)
    static = pd.DataFrame.from_dict(land, orient="index")
    return df.merge(static, left_on="site", right_index=True, how="left")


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
    # Gamma objective (log link): suits a positive, right-skewed target and, unlike fitting
    # log(truth), predicts the mean rather than the median. Tested against log1p, sqrt, raw
    # and tuned variants: about 1% lower RMSE on both the spatial and the time test.
    model = lgb.LGBMRegressor(objective="gamma", n_estimators=600, learning_rate=0.03, num_leaves=31, min_child_samples=40,
                              subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, verbose=-1)
    model.fit(train[feats], train["pm25"].clip(lower=1))
    return model


def predict(model, df, feats):
    return model.predict(df[feats])


def linear_bias(train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    # The simplest honest correction: truth ≈ a·CAMS + b, fitted on the training period.
    a, b = np.polyfit(train["pm2_5"], train["pm25"], 1)
    return a * test["pm2_5"].to_numpy() + b


def cell_of(lat: float, lon: float) -> str:
    return f"{round(lat, 1):.1f}_{round(lon, 1):.1f}"


def main() -> None:
    stations = json.loads((ROOT / "stations.json").read_text())
    names = {s["id"]: s["name"] for s in stations}
    truth = []
    for s in stations:
        try:
            t = fetch_station(s["id"])
        except Exception as e:  # noqa: BLE001
            print(f"  skip {s['name']}: {e}", file=sys.stderr)
            continue
        truth.append(t[(t["pm25"] > 0) & (t["pm25"] < 1500)].assign(station=s["id"]))  # drop sensor faults
    truth = pd.concat(truth, ignore_index=True)
    truth["site"] = truth["station"].astype(str) + "@" + truth["lat"].map("{:.3f}".format) + "," + truth["lon"].map("{:.3f}".format)
    n = truth.groupby("site").size()
    truth = truth[truth["site"].isin(n[n >= 240].index)]  # at least ten days at one place
    truth["cell"] = [cell_of(a, b) for a, b in zip(truth["lat"], truth["lon"])]
    sites = truth.groupby("site").agg(station=("station", "first"), lat=("lat", "first"), lon=("lon", "first"), cell=("cell", "first"), hours=("pm25", "size"))
    print(f"  {len(sites)} sites, {len(truth)} hours, {truth['cell'].nunique()} model cells", file=sys.stderr)

    a, b = truth["time"].min().date() - timedelta(days=2), truth["time"].max().date()
    cams = []
    for cell, g in truth.groupby("cell"):
        la, lo = map(float, cell.split("_"))
        try:
            wx = fetch_weather(cell, la, lo, a, b)
        except Exception as e:  # noqa: BLE001  (daily quota): borrow the nearest cell's weather
            have = [(math.dist((la, lo), tuple(map(float, f.stem[4:].split("_")))), f) for f in DATA.glob("wx2_*.parquet")]
            if not have:
                raise
            d, f = min(have)
            print(f"  weather for {cell} unavailable ({e}); using {f.stem[4:]}, {d * 111:.0f} km away", file=sys.stderr)
            wx = pd.read_parquet(f).assign(cell=cell)
        cams.append(fetch_cams(cell, la, lo, a, b).merge(wx, on=["cell", "time"], how="left"))
    cams = pd.concat(cams, ignore_index=True)

    src = overture_sources()
    land = {site: {**land_features(r.lat, r.lon), **source_features(r.lat, r.lon, src)} for site, r in sites.iterrows()}

    df = build(truth, cams, land).dropna(subset=["pm2_5"])
    if "--fires" in sys.argv or "--dump" in sys.argv:
        # Off by default: CAMS already ingests satellite fire data (GFAS), so these add
        # ~1% in fire season and hurt the recent-weeks test. See compare_fires.py.
        import fires as viirs
        fire_px = viirs.fetch(truth["time"].min().date() - timedelta(days=5), truth["time"].max().date())
        print(f"  fires: {len(fire_px)} VIIRS pixels", file=sys.stderr)
        df = fire_features(df, fire_px)
    feats = [c for c in df.columns if c not in ("time", "pm25", "lat", "lon", "station", "site", "cell")]
    if "--dump" in sys.argv:
        df.to_parquet(DATA / "features.parquet")
        return
    y = df["pm25"].to_numpy()

    # A. Time split: train on the earlier 80% of hours, test on the most recent 20%.
    cut = df["time"].quantile(0.8)
    trm, tem = (df["time"] <= cut).to_numpy(), (df["time"] > cut).to_numpy()
    model = fit(df[trm], feats)
    pa = predict(model, df[tem], feats)
    time_split = {"test_period": f"{df.loc[tem, 'time'].min():%Y-%m-%d} to {df.loc[tem, 'time'].max():%Y-%m-%d}",
                  "cams_raw": scores(y[tem], df.loc[tem, "pm2_5"].to_numpy()),
                  "cams_linear_fix": scores(y[tem], linear_bias(df[trm], df[tem])),
                  "model": scores(y[tem], pa)}

    # B. Spatial blocks: hide whole ~2 km squares of the city, so neighbouring sensors can't leak.
    block = (df["lat"] / .02).round().astype(int).astype(str) + "_" + (df["lon"] / .02).round().astype(int).astype(str)
    ub = np.array(sorted(block.unique()))
    rng = np.random.default_rng(7)
    fold_of = dict(zip(ub, rng.permutation(len(ub)) % 5))
    fold = block.map(fold_of).to_numpy()
    pb, lb = np.full(len(df), np.nan), np.full(len(df), np.nan)
    for k in range(5):
        tr, te = fold != k, fold == k
        pb[te] = predict(fit(df[tr], feats), df[te], feats)
        lb[te] = linear_bias(df[tr], df[te])
    spatial = {"folds": 5, "blocks": int(len(ub)), "cams_raw": scores(y, df["pm2_5"].to_numpy()),
               "cams_linear_fix": scores(y, lb), "model": scores(y, pb), "by_site": {}}
    for site, r in sites.iterrows():
        m = (df["site"] == site).to_numpy()
        if m.sum() >= 240:
            spatial["by_site"][f"{names.get(r.station, r.station)} ({r.lat:.3f},{r.lon:.3f})"] = {
                "hours": int(m.sum()), "cams_raw": scores(y[m], df.loc[m, "pm2_5"].to_numpy()), "model": scores(y[m], pb[m])}

    final = fit(df, feats)
    final.booster_.save_model(str(OUT / "model.txt"))
    imp = sorted(zip(feats, final.booster_.feature_importance("gain")), key=lambda x: -x[1])
    tot = sum(x[1] for x in imp)
    metrics = {
        "generated": pd.Timestamp.now("UTC").isoformat(timespec="seconds"),
        "target": "hourly PM2.5 at the sensor, µg/m³ (low-cost AirGradient sensors via OpenAQ)",
        "sites": int(len(sites)), "hours": int(len(df)), "period": f"{df['time'].min():%Y-%m-%d} to {df['time'].max():%Y-%m-%d}",
        "time_split": time_split, "spatial_cv": spatial,
        "top_features": [[k, round(float(v) / tot, 3)] for k, v in imp[:15]],
    }
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False))
    print(json.dumps({k: metrics[k] for k in ("sites", "hours", "period", "time_split", "top_features")}, indent=1, ensure_ascii=False))
    print(json.dumps({k: spatial[k] for k in ("blocks", "cams_raw", "cams_linear_fix", "model")}, indent=1))


if __name__ == "__main__":
    import urllib.parse  # noqa: F401  (used in s3_keys)
    main()
