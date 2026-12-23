# Brick-kiln detector

Finds brick kilns in free Sentinel-2 satellite imagery (10 m), to map the largest industrial source of Dhaka's winter PM2.5.

## Pipeline

| Step | Script | What it does |
|---|---|---|
| Labels | `prepare.py` | Turns [SentinelKilnDB](https://huggingface.co/datasets/SustainabilityLabIITGN/SentinelKilnDB) into a YOLO dataset. SentinelKilnDB has 62,671 hand-checked kilns across South Asia (NeurIPS 2025). By default the script keeps chips in and around Bangladesh: 11,639 training images and 10,522 kilns. |
| Train (CPU) | Ultralytics YOLO11n, 160 px, 12 epochs | About 45 minutes on 4 CPU cores. |
| Train (GPU) | `train_gpu.py` | The same on a cloud GPU, with all ~72k chips, a bigger model and sharper input. See below. |
| Imagery | `imagery.py` | Median of five cloud-free December 2026 Sentinel-2 scenes over greater Dhaka (Element 84 COGs on AWS, no key). |
| Detect | `detect.py weights.pt` | Cuts the composite into the same 128-px chips, runs the detector, merges duplicates, and checks the result against the hand-checked kilns. |

## Results (`../out/kilns_metrics.json`)

**On held-out test chips in and around Bangladesh:**

| Kiln type | mAP50 | Recall |
|---|---|---|
| Zigzag (96% of kilns near Dhaka) | 0.70 | 0.80 |
| Fixed-chimney (FCBK) | 0.36 | 0.40 |
| Circular (CFCBK, only 12 test examples) | 0.00 | 0.00 |

**On December 2026 imagery of greater Dhaka:**

- 794 kilns detected.
- 65% of the 766 hand-checked 2023–24 kilns in the area were found; 75% of those from held-out test chips.
- 55% of detections match a known kiln. In a sample of the rest, about half looked like real kilns missing from the 2023–24 list. The others were false alarms, mostly bright factory roofs.

**Effect on the PM2.5 model:** none worth keeping. Adding kiln counts, or hourly upwind-kiln exposure, changed the error by under 1.5%. Most sensors sit in the city core, while kiln smoke spreads across the whole basin. The model's season and CAMS inputs already carry that signal. More sensors near the kiln belts would let the model learn it.

## Two data quirks worth knowing

1. **Chip names aren't centres.** Matched against our composite, a chip's top-left pixel sits about 202 px west and 64 px north of its named point. `imagery.NAME_OFFSET_PX` records this; it's needed to place the dataset's labels on a map.
2. **Each chip is contrast-stretched on its own.** Every band is scaled from the chip's darkest to its brightest pixel, 0–254. `imagery.normalise` copies this; a single global colour scale fails. Ultralytics also reads arrays as BGR, so chips are flipped before prediction.

## GPU training (no Colab)

```bash
pip install -U huggingface_hub
hf auth login
hf jobs uv run --flavor l4x1 --timeout 3h --secrets HF_TOKEN \
    -e KILN_REPO=<your-username>/air-hack-kilns model/kilns/train_gpu.py
```

This runs on Hugging Face's GPUs (L4, about $0.80/hour), trains on all regions, scores on the held-out test set, and uploads `best.pt` and `metrics.json` to a private model repo. It needs a Hugging Face account with billing enabled.

## Licence

SentinelKilnDB is CC BY-NC 4.0, so anything derived from it is non-commercial only. That includes trained weights and `../out/kilns_dhaka_2026-12.geojson`. These are not covered by the repository's Apache-2.0 licence; please credit Mondal et al., NeurIPS 2025. The code is Apache-2.0.
