import model from "./model.json" with { type: "json" };

// Keep this in step with training/train.py: test/run.mjs compares the two.
const MEANS = ["pm2_5", "wind_speed_10m", "precipitation", "temperature_2m", "aerosol_optical_depth"];
const HOUR = 3600e3;

export function predictRow(row) {
  let sum = model.base;
  for (const tree of model.trees) {
    let node = tree[0];
    while (node.length > 1) node = tree[row[node[0]] <= node[1] ? node[2] : node[3]];
    sum += node[0];
  }
  return Math.exp(sum);
}

/** Hourly UTC series in, corrected PM2.5 out. Hours with missing inputs are skipped, never guessed. */
export function correct(h) {
  const out = [];
  for (let i = 0; i < h.time.length; i++) {
    const ms = Date.parse(h.time[i] + "Z");
    const f = {};
    for (const k of Object.keys(h)) if (k !== "time") f[k] = h[k][i];
    const dir = (h.wind_direction_10m[i] * Math.PI) / 180;
    f.u = f.wind_speed_10m * Math.sin(dir);
    f.v = f.wind_speed_10m * Math.cos(dir);
    for (const k of MEANS) {
      const w = h[k].slice(Math.max(0, i - 23), i + 1).filter((x) => x != null);
      f[k + "_24"] = w.length >= 12 ? w.reduce((a, b) => a + b, 0) / w.length : null;
    }
    const local = new Date(ms + 6 * HOUR); // Bangladesh is UTC+6 all year
    const doy = Math.floor((Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate()) - Date.UTC(local.getUTCFullYear(), 0, 0)) / (24 * HOUR));
    const hr = (2 * Math.PI * local.getUTCHours()) / 24, dy = (2 * Math.PI * doy) / 365.25;
    f.hs = Math.sin(hr); f.hc = Math.cos(hr); f.ds = Math.sin(dy); f.dc = Math.cos(dy);
    const row = model.features.map((k) => (f[k] == null ? null : Math.round(f[k] * 1e4) / 1e4));
    if (h.wind_direction_10m[i] == null || row.some((x) => x == null || !Number.isFinite(x))) continue;
    out.push({ ms, pm25: predictRow(row), uncorrected: h.pm2_5[i] });
  }
  return out;
}

// US EPA PM2.5 breakpoints, 2024 revision
const BANDS = [
  [0, 9, 0, 50, "Good"], [9.1, 35.4, 51, 100, "Moderate"], [35.5, 55.4, 101, 150, "Unhealthy for sensitive groups"],
  [55.5, 125.4, 151, 200, "Unhealthy"], [125.5, 225.4, 201, 300, "Very unhealthy"], [225.5, 325.4, 301, 500, "Hazardous"],
];
export function aqi(pm) {
  const c = Math.floor(Math.max(0, pm) * 10 + 1e-6) / 10;
  const [cl, ch, il, ih, name] = BANDS.find((b) => c <= b[1]) ?? BANDS[5];
  return { aqi: Math.min(500, Math.round(((ih - il) / (ch - cl)) * (c - cl) + il)), category: name };
}

const r1 = (x) => Math.round(x * 10) / 10;
const iso = (ms) => new Date(ms + 6 * HOUR).toISOString().slice(0, 19) + "+06:00";
const point = (pm, [lo, hi]) => ({ pm25: r1(pm), low: r1(pm * lo), high: r1(pm * hi), ...aqi(pm) });

export function build(h, now = Date.now()) {
  const all = correct(h);
  const start = Math.floor(now / HOUR) * HOUR;
  const hourly = all.filter((p) => p.ms >= start && p.ms < start + 72 * HOUR);
  if (hourly.length < 24 || hourly[0].ms !== start) throw new Error("not enough forecast hours");
  const days = new Map();
  for (const p of all) {
    const d = iso(p.ms).slice(0, 10);
    days.set(d, [...(days.get(d) ?? []), p]);
  }
  const today = iso(start).slice(0, 10);
  const mean = (a, k) => a.reduce((s, p) => s + p[k], 0) / a.length;
  return {
    place: { name: "Dhaka", latitude: 23.796, longitude: 90.425 },
    generatedAt: iso(now),
    kind: "estimate",
    now: { time: iso(start), ...point(hourly[0].pm25, model.hourly), uncorrectedPm25: r1(hourly[0].uncorrected) },
    daily: [...days].filter(([d, a]) => d >= today && a.length === 24).slice(0, 3)
      .map(([date, a]) => ({ date, ...point(mean(a, "pm25"), model.daily), uncorrectedPm25: r1(mean(a, "uncorrected")) })),
    hourly: hourly.map((p) => ({ time: iso(p.ms), ...point(p.pm25, model.hourly) })),
    units: "µg/m³",
    notes: "A model estimate, not a sensor reading. low and high are the range about 8 in 10 readings fell inside in testing. Hourly aqi applies the daily AQI scale to one hour.",
    credit: "Machine Learning Bangladesh correction of CAMS forecasts and weather from Open-Meteo.com (CC BY 4.0). Trained on US Embassy Dhaka readings from AirNow via OpenAQ.",
    details: "/v1/about",
  };
}

export const about = {
  what: "Corrects the global CAMS PM2.5 forecast for Dhaka, which reads far below the ground monitor there.",
  trainedOn: { source: "US Embassy Dhaka monitor, hourly PM2.5", from: model.trainedOn[0], to: model.trainedOn[1], hours: model.trainedOn[2] },
  testedOnUnseenPeriods: model.tests,
  limits: [
    "The archived embassy readings end in March 2025, so accuracy after that has not been checked against the ground.",
    "Trained at one spot in Baridhara. It does not describe other cities or single streets.",
    "Tested on archived short-range forecasts. Two and three days ahead will be less accurate than the test figures.",
    "In testing it still read about 12 to 14 µg/m³ low on average, mostly on the worst days.",
    "Not for medical or emergency decisions.",
  ],
};
