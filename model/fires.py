"""Satellite fire detections over Bangladesh, from NOAA's VIIRS active-fire product
(375 m, Suomi-NPP and NOAA-20) on AWS. No key needed.

Each file on S3 covers ~85 s of one satellite's orbit, worldwide. We only want the
few a day that cross Bangladesh, so for each day we:
  1. list that day's files and keep the two overpass windows (≈13:30 and 01:30 local),
  2. read just the first 64 KB of each, which holds the file's footprint polygon,
  3. download in full only the files whose footprint overlaps Bangladesh,
  4. keep the fire pixels inside the box.

    python model/fires.py 2024-10-20 2026-12-18
"""
from __future__ import annotations

import concurrent.futures as cf
import io
import re
import sys
import threading
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent / "data" / "fires"
DATA.mkdir(parents=True, exist_ok=True)
SATS = {"snpp": "noaa-nesdis-snpp-pds", "n20": "noaa-nesdis-n20-pds"}
PREFIX = "VIIRS_EFIRE_VIIRSI_EDR"
BOX = (88.0, 20.5, 92.7, 26.7)  # Bangladesh, plus a margin into India for upwind fires
WINDOWS = ((5 * 60 + 45, 8 * 60 + 45), (18 * 60 + 15, 21 * 60))  # minutes UTC, from FIRMS 2025 overpasses
_NC_LOCK = threading.Lock()
KEEP = ["FP_Latitude", "FP_Longitude", "FP_FireRadiativePower", "FP_Confidence", "FP_Day", "FP_PersistentAnomalyCategory", "FP_FireMask"]


def _get(url: str, rng: str | None = None) -> bytes:
    hdr = {"User-Agent": "air-hackathon-model"} | ({"Range": f"bytes={rng}"} if rng else {})
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=60) as r:
                return r.read()
        except Exception:  # noqa: BLE001
            if i == 3:
                raise
            time.sleep(2 * (i + 1))
    return b""


def _day_keys(bucket: str, d: date) -> list[str]:
    keys, tok = [], None
    base = f"https://{bucket}.s3.amazonaws.com/?list-type=2&prefix={PREFIX}/{d:%Y/%m/%d}/"
    while True:
        x = _get(base + (f"&continuation-token={urllib.parse.quote(tok)}" if tok else "")).decode()
        keys += re.findall(r"<Key>([^<]+)</Key>", x)
        m = re.search(r"<NextContinuationToken>([^<]+)<", x)
        if not m:
            return keys
        tok = m.group(1)


def _in_window(key: str) -> bool:
    m = re.search(r"_s\d{8}(\d{2})(\d{2})", key)
    t = int(m.group(1)) * 60 + int(m.group(2))
    return any(a <= t <= b for a, b in WINDOWS)


def _overlaps(bucket: str, key: str) -> bool:
    head = _get(f"https://{bucket}.s3.amazonaws.com/{key}", "0-65535")
    m = re.search(rb"POLYGON\(\(([^)]+)\)\)", head)
    if not m:
        return True  # can't tell from the header: check the whole file
    pts = np.array([[float(v) for v in p.split()] for p in m.group(1).decode().split(",")])
    lon, lat = pts[:, 0], pts[:, 1]
    if lon.max() - lon.min() > 180:  # crosses the dateline: nowhere near Bangladesh
        return False
    return not (lon.max() < BOX[0] or lon.min() > BOX[2] or lat.max() < BOX[1] or lat.min() > BOX[3])


def _fires(bucket: str, key: str) -> pd.DataFrame:
    import netCDF4
    raw = _get(f"https://{bucket}.s3.amazonaws.com/{key}")
    with _NC_LOCK, netCDF4.Dataset("mem.nc", memory=raw) as nc:  # the HDF5 library isn't thread-safe
        df = pd.DataFrame({k: np.asarray(nc.variables[k][:]) for k in KEEP})
    df = df[(df.FP_Longitude >= BOX[0]) & (df.FP_Longitude <= BOX[2]) & (df.FP_Latitude >= BOX[1]) & (df.FP_Latitude <= BOX[3])]
    m = re.search(r"_s(\d{12})", key)
    df.insert(0, "time", pd.Timestamp(m.group(1), tz="UTC"))
    return df


def day(sat: str, d: date) -> pd.DataFrame:
    out = DATA / f"{sat}_{d:%Y%m%d}.parquet"
    if out.exists():
        return pd.read_parquet(out)
    bucket = SATS[sat]
    keys = [k for k in _day_keys(bucket, d) if _in_window(k)]
    with cf.ThreadPoolExecutor(16) as ex:
        ok = list(ex.map(lambda k: _overlaps(bucket, k), keys))
        hits = [k for k, o in zip(keys, ok) if o]
        frames = list(ex.map(lambda k: _fires(bucket, k), hits))
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["time"] + KEEP)
    df = df.rename(columns={"FP_Latitude": "lat", "FP_Longitude": "lon", "FP_FireRadiativePower": "frp", "FP_Confidence": "conf",
                            "FP_Day": "is_day", "FP_PersistentAnomalyCategory": "persistent", "FP_FireMask": "mask"})
    df = df.drop(columns="conf")  # unfilled (-99) in this product; the fire-mask class carries confidence
    df["sat"] = sat
    df.attrs["granules"] = len(hits)
    df.to_parquet(out)
    print(f"  {sat} {d}: {len(keys)} in window, {len(hits)} over Bangladesh, {len(df)} fire pixels", file=sys.stderr)
    return df


def fetch(start: date, end: date, workers: int = 8) -> pd.DataFrame:
    """All fire pixels in BOX between start and end (inclusive), cached per satellite-day."""
    jobs = [(s, start + timedelta(n)) for n in range((end - start).days + 1) for s in SATS]
    frames = []
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(day, s, d): (s, d) for s, d in jobs}
        for f in cf.as_completed(futs):
            try:
                frames.append(f.result())
            except Exception as e:  # noqa: BLE001  (a missing day is a gap, not a failure)
                print(f"  skip {futs[f]}: {e}", file=sys.stderr)
    df = pd.concat([f for f in frames if len(f)], ignore_index=True)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    return df.sort_values("time").reset_index(drop=True)


if __name__ == "__main__":
    import urllib.parse  # noqa: F401
    a, b = (date.fromisoformat(x) for x in sys.argv[1:3])
    df = fetch(a, b)
    print(len(df), "fire pixels", df["time"].min(), df["time"].max())
