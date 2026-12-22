# Dhaka air API

Corrects the CAMS PM2.5 forecast for Dhaka using archived US Embassy monitor readings. A Cloudflare Worker with no dependencies.

- `GET /v1/dhaka`: now, three daily averages and 72 hours, with ranges. Open to any website (CORS `*`).
- `GET /v1/about`: training data, test results and limits.

Test with `node test/run.mjs`. Run `training/train.py <this folder>` to rebuild the model; it needs `obs.json` (from `download_observations.py`), `cams.json` and `met.json` in the current directory.

Open-Meteo's free service is for non-commercial use.
