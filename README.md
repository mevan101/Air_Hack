# Air Hackathon 2027

Website for [airhackathon.com](https://airhackathon.com): an open-innovation challenge on air quality in Dhaka, run by [Cedar Initiative](https://cedar-initiative.org).

## How it works

- One static page, `index.html`, with no build step. Run it locally with `python3 -m http.server` and open http://localhost:8000.
- Pushing to `main` deploys to GitHub Pages through `.github/workflows/deploy.yml`. Only `index.html`, `og.png`, `favicon.svg`, `assets/`, `CNAME` and `.nojekyll` are published.
- Live data comes from the [Open-Meteo](https://open-meteo.com) air-quality and weather APIs (Copernicus CAMS model), refreshed every 10 minutes. No API key is needed.
- The visuals are one WebGL2 particle field. The particles reshape into each section's figure as you scroll: the live AQI, the breath counter, the 48-hour chart, the problem figures, the 2027 plan. Without WebGL2 the page shows plain HTML versions instead.
- The street map (`data/dhaka-pm25.json`) is rebuilt every three hours by the deploy workflow from the model in `model/`. The "What teams start with" and "Back the first Air Hackathon" sections show that model, the kiln map and the call for partners.
- Motion can be paused from the readings bar, and the page starts paused for people who have reduced motion turned on.

## Editing

- Copy lives in plain HTML in `index.html`.
- `PRODUCT.md` lists what is and isn't decided about the event. Dates, venue, format, prizes and partners are not set yet; the page says so instead of guessing. Update both files when that changes.
- `DESIGN.md` describes the colours, type and components.
