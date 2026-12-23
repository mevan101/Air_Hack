# /// script
# requires-python = ">=3.11"
# dependencies = ["ultralytics==8.4.*", "huggingface_hub>=0.34", "pyarrow", "pandas"]
# ///
"""Kiln detector training on a cloud GPU (Hugging Face Jobs). No laptop or Colab needed:

    hf auth login                       # once
    hf jobs uv run --flavor l4x1 --timeout 3h --secrets HF_TOKEN \\
        -e KILN_REPO=<your-username>/air-hack-kilns model/kilns/train_gpu.py

Downloads SentinelKilnDB (CC BY-NC 4.0, Mondal et al., NeurIPS 2025), trains on every
region (≈72k chips), scores on the held-out test chips (all regions and Bangladesh
alone), and uploads best.pt and metrics.json to the model repo in KILN_REPO.
Rough cost: an L4 at ~$0.80/h for 1–2 h.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pyarrow.parquet as pq
from huggingface_hub import HfApi, hf_hub_download

DATA = Path("/tmp/kilnyolo")
NAMES = ["CFCBK", "FCBK", "Zigzag"]
BD = (20.6, 26.7, 88.0, 92.7)
EPOCHS = int(os.environ.get("EPOCHS", 60))
IMGSZ = int(os.environ.get("IMGSZ", 384))  # kilns are ~6 px at 10 m: upsample so they survive the stride
MODEL = os.environ.get("MODEL", "yolo11s.pt")


def prepare() -> None:
    for split in ("train", "val", "test"):
        f = hf_hub_download("SustainabilityLabIITGN/SentinelKilnDB", f"{split}/{split}.parquet", repo_type="dataset")
        for sub in ("images", "labels"):
            (DATA / sub / split).mkdir(parents=True, exist_ok=True)
        (DATA / "images" / f"{split}_bd").mkdir(parents=True, exist_ok=True)
        (DATA / "labels" / f"{split}_bd").mkdir(parents=True, exist_ok=True)
        for batch in pq.ParquetFile(f).iter_batches(batch_size=2000, columns=["image_name", "image", "yolo_aa_label"]):
            for name, img, lab in zip(*(batch.column(c).to_pylist() for c in ("image_name", "image", "yolo_aa_label"))):
                stem = name[:-4]
                lat, lon = (float(x) for x in stem.split("_"))
                text = "\n".join(lab) + ("\n" if lab else "")
                (DATA / "images" / split / f"{stem}.png").write_bytes(img)
                (DATA / "labels" / split / f"{stem}.txt").write_text(text)
                if split == "test" and BD[0] <= lat <= BD[1] and BD[2] <= lon <= BD[3]:
                    (DATA / "images" / "test_bd" / f"{stem}.png").write_bytes(img)
                    (DATA / "labels" / "test_bd" / f"{stem}.txt").write_text(text)
    names = "".join(f"  {i}: {c}\n" for i, c in enumerate(NAMES))
    (DATA / "data.yaml").write_text(f"path: {DATA}\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n{names}")
    (DATA / "bd.yaml").write_text(f"path: {DATA}\ntrain: images/train\nval: images/val\ntest: images/test_bd\nnames:\n{names}")


def scores(r) -> dict:
    per = {NAMES[int(c)]: round(float(m), 3) for c, m in zip(r.box.ap_class_index, r.box.ap50)}
    return {"mAP50": round(float(r.box.map50), 3), "mAP50_95": round(float(r.box.map), 3),
            "precision": round(float(r.box.mp), 3), "recall": round(float(r.box.mr), 3), "mAP50_by_class": per}


def main() -> None:
    from ultralytics import YOLO
    prepare()
    m = YOLO(MODEL)
    m.train(data=str(DATA / "data.yaml"), imgsz=IMGSZ, epochs=EPOCHS, batch=64, device=0, workers=8, cos_lr=True,
            patience=15, close_mosaic=10, fliplr=0.5, flipud=0.5, degrees=90, scale=0.3, hsv_h=0.01, hsv_s=0.3, hsv_v=0.3,
            project="/tmp/runs", name="kilns", exist_ok=True)
    best = YOLO("/tmp/runs/kilns/weights/best.pt")
    metrics = {"model": MODEL, "imgsz": IMGSZ, "epochs": EPOCHS,
               "test_all_regions": scores(best.val(data=str(DATA / "data.yaml"), split="test", imgsz=IMGSZ)),
               "test_bangladesh": scores(best.val(data=str(DATA / "bd.yaml"), split="test", imgsz=IMGSZ))}
    print(json.dumps(metrics, indent=1))
    Path("/tmp/runs/kilns/metrics.json").write_text(json.dumps(metrics, indent=1))
    repo = os.environ["KILN_REPO"]
    api = HfApi()
    api.create_repo(repo, repo_type="model", exist_ok=True, private=True)
    for f in ("weights/best.pt", "metrics.json", "results.csv"):
        api.upload_file(path_or_fileobj=f"/tmp/runs/kilns/{f}", path_in_repo=Path(f).name, repo_id=repo)
    print("uploaded to", repo)


if __name__ == "__main__":
    main()
