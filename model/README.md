# PM2.5 model

Corrects the CAMS air-quality model (through Open-Meteo) using real PM2.5 measured by sensors across Dhaka. It runs on a normal CPU, with no GPU and no API keys:

```bash
pip install lightgbm pandas numpy scikit-learn rasterio pyarrow shapely
python model/pipeline.py
```

## What goes in

- **Ground truth:** 40 sensor sites from the public OpenAQ archive on AWS, 100,124 hours, 2024-10-28 to 2026-12-18. They're listed in `stations.json`; all are low-cost sensors (Smart Air, Jahangirnagar University's DPHI network, AirGradient). A sensor that was moved counts as a new site.
- **CAMS:** hourly PM2.5, PM10, dust, NO₂, CO, SO₂, O₃ and aerosol optical depth, plus rolling means.
- **Weather:** humidity, temperature, wind, boundary-layer height (how high smoke can mix), ventilation and 24-hour rain, from Open-Meteo historical forecasts.
- **Land cover:** trees, crops, built-up land and water within 500 m and 2 km (ESA WorldCover, 10 m satellite map).
- **Pollution sources:** brick fields, landfills, industrial land, generators, and major and minor road length nearby, from Overture Maps (built on OpenStreetMap).

## How it's scored (`out/metrics.json`)

- **Spatial test:** the city is cut into about 2 km squares. Whole squares are hidden in turn, so the model is scored on places it has never seen, and nearby sensors can't give the answer away.
- **Time test:** trained on the earlier 80% of hours, tested on the latest weeks (2026-11-23 to 2026-12-18).

Both are compared against raw CAMS and against a straight-line correction of CAMS.

## Results

| Test | Raw CAMS | Straight-line fix | This model |
|---|---|---|---|
| Spatial, error (RMSE, µg/m³) | 74 | 57 | **43** |
| Spatial, R² | 0.178 | 0.511 | **0.72** |
| Time, error (RMSE) | 110 | 81 | **61** |
| Time, average bias | -80 | -34 | **+2** |

Per-site scores are in `metrics.json`. Typical sites go from 40–110 µg/m³ error with CAMS to 20–40 with the model.

## What this shows

- **CAMS badly underestimates Dhaka's air,** by about 80 µg/m³ on average this winter. The model removes that bias almost entirely.
- **It works on unseen neighbourhoods,** which is what's needed for a street-level map.
- **It still fails at the Matuail landfill** (raw 338, model 281). Readings there point to waste burning, which neither the forecast nor maps can see. Fire detection from satellites (NASA FIRMS) or a camera is the next step.
- **The ground truth is low-cost sensors.** They read high in humid air, so the model partly learns their quirks. Calibrating against a reference monitor (Department of Environment, US Embassy) would be better.
- **Four weather cells borrowed** the nearest cell's weather: Open-Meteo's free daily limit ran out on the build machine. The cells are about 10 km apart. A rerun on another day fills them in.

## Next

1. Fire detection (NASA FIRMS) for burning waste and kilns.
2. A daily GitHub Actions run that publishes corrected readings and a Dhaka map as JSON for the site.
3. GPU work: brick-kiln detection from Sentinel-2 imagery, and Sentinel-5P gas readings.
