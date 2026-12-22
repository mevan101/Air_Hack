# PM2.5 model, v1

Corrects the CAMS air-quality model (through Open-Meteo) using real PM2.5 measured by monitors in and around Dhaka. Land cover around each monitor (ESA WorldCover, 10 m) is extra input. It runs on a normal CPU, with no GPU and no API keys:

```bash
pip install lightgbm pandas numpy scikit-learn rasterio pyarrow
python model/pipeline.py
```

**Data sources**

- **Ground truth:** six sensors from the public OpenAQ archive on AWS. They're listed in `stations.json`, and all are AirGradient low-cost sensors. 28,228 station-hours, 2024 to Dec 2026.
- **Model input:** CAMS hourly PM2.5, PM10, dust, NO₂, CO, SO₂, O₃ and aerosol optical depth, plus rolling means.
- **Land cover:** shares of trees, crops, built-up land, water and so on within 500 m and 2 km of each sensor.

**How it's scored** (`out/metrics.json`)

- **Time split:** trained on the earlier 80% of hours, tested on the latest 20% (14 Oct to 18 Dec 2026).
- **Leave one station out:** each sensor is hidden in turn. This tests whether the model can correct places it has never seen.

Both are compared against raw CAMS and against a simple straight-line correction of CAMS.

## Results (RMSE in µg/m³, lower is better)

**Time split, latest two months:**

| Station | Raw CAMS | Straight-line fix | Model |
|---|---|---|---|
| RAJUK Uttara | 73 | 54 | **48** |
| Savar, Radio Colony | 91 | 62 | **50** |
| Jahangirnagar Univ., Savar | 70 | 59 | **50** |
| Kaliganj, Gazipur | 49 | 64 | **45** |
| Demra, Matuail Landfill | 354 | 300 | 283 (fails) |

**Leave one station out:**

| Station | Raw CAMS | Model |
|---|---|---|
| Uttara | 74 | 31 |
| Kaliganj | 50 | 28 |
| Jahangirnagar | 90 | 43 |

## What this shows

- **CAMS badly underestimates Dhaka's PM2.5,** by 30 to 70 µg/m³ on average at ordinary sites. The model removes most of that.
- **It fails at the Matuail landfill.** The sensor there has a median of 237 µg/m³, and 10% of hours are above 750, which points to burning waste. Neither CAMS nor land cover can see a local fire. Finding hotspots like this needs source maps (landfills, brick kilns, roads) and, later, satellite detection. That's the v2 job, and where a GPU becomes useful.
- **Mirpur has only about 800 hours of data,** too little to judge yet.
- **The ground truth is low-cost sensors.** They tend to read high in humid air, so the model partly learns their quirks. Reference monitors (Department of Environment, US Embassy) would be better ground truth.

## Next

1. Add weather (humidity, wind, boundary-layer height). The weather API hit its daily limit from the build machine today.
2. Add source maps: landfills, brick kilns, major roads, building density.
3. Run the model daily on GitHub Actions and publish corrected readings and a Dhaka map as JSON for the site.
4. v2, on a GPU: brick-kiln detection from Sentinel-2 imagery, and Sentinel-5P gas readings.
