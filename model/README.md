# PM2.5 model

Corrects the CAMS air-quality model (through Open-Meteo) using real PM2.5 measured by sensors across Dhaka. It runs on a normal CPU, with no GPU and no API keys:

```bash
pip install lightgbm pandas numpy scikit-learn rasterio pyarrow shapely netCDF4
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
| Spatial, R² | 0.178 | 0.511 | **0.724** |
| Time, error (RMSE) | 110 | 81 | **61** |
| Time, average bias | -80 | -34 | **+2** |

Per-site scores are in `metrics.json`. Typical sites go from 40–110 µg/m³ error with CAMS to 20–40 with the model.

## What this shows

- **CAMS badly underestimates Dhaka's air,** by about 80 µg/m³ on average this winter. The model removes that bias almost entirely.
- **It works on unseen neighbourhoods,** which is what's needed for a street-level map.
- **It still fails at the Matuail landfill** (raw 338, model 281). Readings there point to waste burning, which neither the forecast nor maps can see, and satellites can't either (see below).
- **The ground truth is low-cost sensors (AirGradient).** Over two years they read 1.5–2× CAMS, and the gap hardly changes with humidity (1.5–1.8× from dry to saturated air), so it isn't simply damp air inflating them. CAMS is the one reading low, most of all in winter. They still haven't been checked against a reference monitor (Department of Environment, US Embassy); that comparison is the most useful next step.
- **Two weather cells (north Savar and Kaliganj) borrowed** the weather of a cell 11 km away: Open-Meteo's free daily limit ran out on the build machine. A rerun on another day fills them in.

## What else was tried (December 2026)

Each idea was scored on both tests, with the same blocks and split as above.

| Change | Spatial RMSE | Time RMSE | Kept? |
|---|---|---|---|
| Previous model (LightGBM on log PM2.5) | 43.09 | 60.91 | |
| **Gamma objective (predicts the mean, not the median)** | **42.85** | **60.87** | **yes** |
| Square-root target | 43.18 | 59.18 | no: worse on unseen places |
| Raw target | 43.77 | 60.35 | no |
| Extra weather features (72-hour CAMS mean, overnight mixing height, PM2.5/PM10 ratio, wind persistence, daily temperature range) | 42.83 | 60.51 | no: within noise |
| Slower, deeper or more regularised trees; 3-seed averages | 42.89–42.94 | 60.6–61.4 | no |
| Greenery: Sentinel-2 NDVI within 250 m, 1 km and 3 km | 43.04 | — | no |
| Kiln counts and hourly upwind kilns (`kilns/`) | 43.1–43.5 | 60.1–60.9 | no |
| Correcting each place by nearby sensors' long-run error (3, 5, 8 km) | 42.8–43.1 | — | no |

**Conclusion:** with 40 sensors, extra features have stopped paying. What's left is mostly each sensor's own offset (about ±20%), and it isn't shared by nearby sensors, so it looks like placement and the instrument rather than the neighbourhood. The way forward is better ground truth: a reference-monitor comparison, and more sensors outside the city core (near the kiln belts, the landfills and the river ports).

## Satellite fires: tested, and left off

`fires.py` downloads every VIIRS fire detection (375 m, Suomi-NPP and NOAA-20, from NOAA's archive on AWS) over Bangladesh for Oct 2024 to Dec 2026: 120,000 fire pixels. Of the 41 fires NASA FIRMS recorded on 10 March 2025, it found 40. `python model/pipeline.py --fires` adds the fire features:

- fire count and strength within 5–150 km over the last 24 and 72 hours;
- the strength of fires upwind of the sensor;
- hours since the last fire within 10 km.

Only fires seen by each hour count, so nothing leaks in from the future. `compare_fires.py` scores them (RMSE, µg/m³):

| Features | Unseen places, all year | Unseen places, Feb–Apr | Latest weeks |
|---|---|---|---|
| No fire (default) | 43.1 | 37.6 | **60.9** |
| 4 key fire features | **42.9** | **37.1** | 62.1 |
| All 15 fire features | 42.9 | 37.4 | 64.3 |

They help by about 1% in the crop-burning season and hurt the latest-weeks test, so they're off by default. The reason is that CAMS already uses satellite fire data (GFAS), so regional smoke is already in the forecast. The fires it misses are too small for the satellites to see: only 5 detections in two years fell within 2 km of the Matuail landfill. About 80 of the 1,580 satellite-days have no data on AWS, mostly short Suomi-NPP outages.

## Live map on the site

- `grid.py` builds a fixed grid of 899 points about 1 km apart over greater Dhaka, with the same land-cover and source features as training. It runs once; `grid_static.parquet` is committed.
- `predict.py` fetches the latest CAMS forecast and weather (two Open-Meteo requests), runs `out/model.txt` on every point for now and every 3 hours up to 24 hours ahead, and writes `dhaka-pm25.json` (about 40 KB).
- The deploy workflow runs it every three hours and ships the JSON with the site. The "Street by street" section draws it. If the run fails, the site still deploys and the section says the map is unavailable.

## Next

1. Brick kilns: see `kilns/README.md`. The detector maps 794 kilns around Dhaka from December 2026 imagery. They don't yet improve PM2.5 accuracy, because most sensors are in the city core.
2. A reference check: compare the sensors with the US Embassy or Department of Environment monitors, which needs a WAQI or OpenAQ API key.
3. Sentinel-5P gas readings (NO₂, SO₂, CO).
