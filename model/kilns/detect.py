"""Find brick kilns in the Dhaka composite with the trained detector.

    python model/kilns/detect.py path/to/weights.pt

Writes model/data/kilns/detected.parquet (lat, lon, class, confidence) and, for
comparison, model/data/kilns/reference.parquet: SentinelKilnDB's hand-checked
2023–24 kilns inside the same area.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import imagery as I  # noqa: E402

SIZE, STRIDE = 128, 98  # same chip size and 30 px overlap as the training data
NAMES = ["CFCBK", "FCBK", "Zigzag"]


def to_lonlat(tf, crs, xs, ys):
    from rasterio.warp import transform
    ex, ny = tf * (np.asarray(xs), np.asarray(ys))
    lon, lat = transform(crs, "EPSG:4326", list(ex), list(ny))
    return np.array(lat), np.array(lon)


def dedupe(df: pd.DataFrame, metres: float = 60) -> pd.DataFrame:
    """Overlapping chips see the same kiln twice: keep the most confident within `metres`."""
    df = df.sort_values("conf", ascending=False).reset_index(drop=True)
    keep, taken = [], np.zeros(len(df), bool)
    x, y = df["x"].to_numpy(), df["y"].to_numpy()
    for i in range(len(df)):
        if taken[i]:
            continue
        keep.append(i)
        taken |= np.hypot(x - x[i], y - y[i]) * 10 <= metres
    return df.iloc[keep].reset_index(drop=True)


def detect(weights: str, conf: float = 0.25) -> pd.DataFrame:
    from ultralytics import YOLO
    img, tf, crs = I.composite()
    _, h, w = img.shape
    model = YOLO(weights)
    rows, batch, origin = [], [], []

    def run():
        for (x0, y0), res in zip(origin, model.predict(batch, imgsz=160, conf=conf, verbose=False, device="cpu")):
            b = res.boxes
            for (cx, cy, bw, bh), c, k in zip(b.xywh.numpy(), b.conf.numpy(), b.cls.numpy().astype(int)):
                rows.append({"x": x0 + cx, "y": y0 + cy, "w_m": bw * 10, "h_m": bh * 10, "conf": float(c), "cls": NAMES[k]})
        batch.clear(), origin.clear()

    for y0 in range(0, h - SIZE + 1, STRIDE):
        for x0 in range(0, w - SIZE + 1, STRIDE):
            chip = img[:, y0:y0 + SIZE, x0:x0 + SIZE]
            if np.isnan(chip).mean() > 0.05:
                continue
            batch.append(np.ascontiguousarray(I.normalise(chip)[..., ::-1])), origin.append((x0, y0))  # Ultralytics reads arrays as BGR
            if len(batch) == 64:
                run()
    if batch:
        run()
    df = dedupe(pd.DataFrame(rows))
    df["lat"], df["lon"] = to_lonlat(tf, crs, df["x"], df["y"])
    return df


def reference() -> pd.DataFrame:
    """SentinelKilnDB's own kilns in the area, placed with the measured chip-name offset."""
    import pyarrow.parquet as pq
    from rasterio.warp import transform
    img, tf, crs = I.composite()
    inv = ~tf
    rows = []
    for split in ("train", "val", "test"):
        t = pq.read_table(I.ROOT / "data" / "kilndb" / f"{split}.parquet", columns=["image_name", "yolo_aa_label"]).to_pandas()
        ll = t["image_name"].str.extract(r"^(-?\d+\.\d+)_(-?\d+\.\d+)").astype(float)
        m = ll[0].between(I.BBOX[1], I.BBOX[3]) & ll[1].between(I.BBOX[0], I.BBOX[2]) & (t["yolo_aa_label"].map(len) > 0)
        for la, lo, labs in zip(ll[0][m], ll[1][m], t["yolo_aa_label"][m]):
            ex, ny = transform("EPSG:4326", crs, [lo], [la])
            px, py = inv * (ex[0], ny[0])
            x0, y0 = px + I.NAME_OFFSET_PX[0], py + I.NAME_OFFSET_PX[1]
            for lab in labs:
                k, cx, cy, *_ = lab.split()
                rows.append({"x": x0 + float(cx) * SIZE, "y": y0 + float(cy) * SIZE, "cls": NAMES[int(k)], "split": split, "conf": 1.0})
    df = dedupe(pd.DataFrame(rows))  # neighbouring chips repeat kilns
    df = df[(df.x >= 0) & (df.y >= 0) & (df.x < img.shape[2]) & (df.y < img.shape[1])]
    df["lat"], df["lon"] = to_lonlat(tf, crs, df["x"], df["y"])
    return df.reset_index(drop=True)


def compare(det: pd.DataFrame, ref: pd.DataFrame, metres: float = 100) -> dict:
    d = np.hypot(det["x"].to_numpy()[:, None] - ref["x"].to_numpy()[None], det["y"].to_numpy()[:, None] - ref["y"].to_numpy()[None]) * 10
    found = (d.min(0) <= metres)
    matched = (d.min(1) <= metres)
    by_split = {sp: round(float(found[(ref["split"] == sp).to_numpy()].mean()), 3) for sp in ("train", "val", "test")}
    return {"reference_kilns": int(len(ref)), "detected": int(len(det)), "reference_found": int(found.sum()),
            "recall_by_split": by_split,
            "recall_vs_2023_24": round(float(found.mean()), 3), "detections_matching_reference": round(float(matched.mean()), 3)}


if __name__ == "__main__":
    out = I.OUT
    ref = reference()
    ref.to_parquet(out / "reference.parquet")
    print(f"  reference: {len(ref)} hand-checked kilns (2023–24) in the area", file=sys.stderr)
    if len(sys.argv) > 1:
        det = detect(sys.argv[1])
        det.to_parquet(out / "detected.parquet")
        print(f"  detected: {len(det)} kilns", file=sys.stderr)
        print(compare(det, ref))
