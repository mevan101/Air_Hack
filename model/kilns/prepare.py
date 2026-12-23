"""Turns SentinelKilnDB (CC BY-NC 4.0, Mondal et al., NeurIPS 2025) into a YOLO dataset.

    python model/kilns/prepare.py [--all]     # default: Bangladesh and its borders only

Reads model/data/kilndb/{train,val,test}.parquet (from Hugging Face,
SustainabilityLabIITGN/SentinelKilnDB) and writes model/data/kilnyolo/.
Images without kilns are kept: they teach the model what isn't a kiln.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
SRC, DST = ROOT / "data" / "kilndb", ROOT / "data" / "kilnyolo"
BOX = (20.6, 26.7, 88.0, 92.7)  # lat, lat, lon, lon
NAMES = ["CFCBK", "FCBK", "Zigzag"]


def main(everywhere: bool) -> None:
    for split in ("train", "val", "test"):
        (DST / "images" / split).mkdir(parents=True, exist_ok=True)
        (DST / "labels" / split).mkdir(parents=True, exist_ok=True)
        pf = pq.ParquetFile(SRC / f"{split}.parquet")
        n = k = 0
        for batch in pf.iter_batches(batch_size=2000, columns=["image_name", "image", "yolo_aa_label"]):
            for name, img, lab in zip(*(batch.column(c).to_pylist() for c in ("image_name", "image", "yolo_aa_label"))):
                lat, lon = (float(x) for x in name[:-4].split("_"))
                if not everywhere and not (BOX[0] <= lat <= BOX[1] and BOX[2] <= lon <= BOX[3]):
                    continue
                stem = name[:-4]
                (DST / "images" / split / f"{stem}.png").write_bytes(img)
                (DST / "labels" / split / f"{stem}.txt").write_text("\n".join(lab) + ("\n" if lab else ""))
                n += 1
                k += len(lab)
        print(f"  {split}: {n} images, {k} kilns", file=sys.stderr)
    (DST / "data.yaml").write_text(f"path: {DST}\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n"
                                   + "".join(f"  {i}: {c}\n" for i, c in enumerate(NAMES)))


if __name__ == "__main__":
    main("--all" in sys.argv)
