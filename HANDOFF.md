# Handoff: Air Hackathon 2027 site

For any agent or person picking up this repo (written for Devin; Claude Code continues on the same repo).

## Where things stand

- Working branch: `claude/happy-ramanujan-984p04`. Not merged to `main` yet; GitHub Pages deploys from `main`.
- The whole site is one static file, `index.html`, with no build step. Serve it locally with `python3 -m http.server`.
- Product facts live in `PRODUCT.md`. Read it before changing copy: 2027 is the first edition, and dates, venue, prizes and partners are **not set**. Never invent them, or past winners, numbers, testimonials or partner logos.
- The only call to action is following Cedar Initiative (https://cedar-initiative.org).

## How the page works (in `index.html`, inline script)

- `Motion` runs the global pause (WCAG 2.2.2) and starts paused under reduced motion.
- `Air` fetches the live Open-Meteo air-quality and weather data every 10 minutes and notifies subscribers via `Air.on(fn)`. `Air.state` holds `pm`, `aqi`, `band`, `hourly`, `wind`.
- `FX` is the particle engine: one WebGL2 point cloud of 65,536 particles (32,768 on small or low-core devices).
  - Each visual is a *formation*: target positions stored in an RGBA32F texture, one 256-wide block of rows per formation. Formations are built by drawing into a 2D canvas and sampling the filled pixels (`raster()`). The pixel colour encodes the particle colour: red = smog, green = ink, blue = mint, yellow = live AQI band, magenta = airship hull, white = airship lights.
  - `scenes` maps page positions to formations. Scrolling morphs the same particles between two formations in the vertex shader (no per-particle CPU work).
  - Each formation is anchored to a DOM element's live rect (`.fx-aqi`, `#lungs`, `#day-svg`, the tab panels, `.fx-2027`, `.bn`), so the particles track the layout while scrolling.
  - The pointer vacuums particles away and a click sends a blast. A particle airship flies through the hero smog.
  - With no WebGL2 the page adds no `fx` class and the DOM fallbacks show instead.
- `Sound` is the opt-in wind noise. There's also a command palette (Ctrl/Cmd+K), tabs, the 48-hour scrub and the intro.

## Open work (good next tasks)

1. **Real-device performance.** Only checked under software WebGL. Measure FPS on a mid-range Android phone; if it's under 50 fps, lower `ROWS` or point size on small screens.
2. **Live data check.** Every test used mocked Open-Meteo responses. Load the page normally and confirm the readings, the 48-hour columns and the AQI number come from the real API.
3. **`DESIGN.md` is out of date.** It describes the earlier smog-sky build, not the particle system. Update the Overview, Elevation & Depth and Components sections to match `index.html`.
4. **Share image.** `og.png` still shows the earlier skyline build. Regenerate it at 1200×630 from the particle hero.
5. **Ideas, only if they keep the page honest and fast:** denser or bolder hero, a particle transition on the command palette's "Blow the particles apart", a touch-drag vacuum on phones.

## Ground rules for changes

- Keep it one static `index.html` that runs on GitHub Pages; the CSP in the `<head>` allows only Google Fonts, Open-Meteo and Nominatim.
- Keep accessibility intact: axe-clean, a working Pause control, a reduced-motion path, keyboard-operable tabs and palette, contrast ≥ 4.5:1 for text.
- Work on your own branch off `claude/happy-ramanujan-984p04` and open a pull request into it, with screenshots at 1440×900 and 390×844, so changes can be reviewed before anything reaches `main`.
