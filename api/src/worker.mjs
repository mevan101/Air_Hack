import { build, about } from "./forecast.mjs";

const Q = "latitude=23.796&longitude=90.425&timezone=UTC&past_days=2&forecast_days=5";
const AIR = `https://air-quality-api.open-meteo.com/v1/air-quality?${Q}&hourly=pm2_5,pm10,carbon_monoxide,nitrogen_dioxide,sulphur_dioxide,ozone,aerosol_optical_depth,dust`;
const MET = `https://api.open-meteo.com/v1/forecast?${Q}&hourly=temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,precipitation,surface_pressure`;
const HEAD = { "content-type": "application/json; charset=utf-8", "access-control-allow-origin": "*", "x-content-type-options": "nosniff" };
const json = (body, status = 200, cache = "no-store") => new Response(JSON.stringify(body), { status, headers: { ...HEAD, "cache-control": cache } });

async function get(url) {
  const r = await fetch(url, { signal: AbortSignal.timeout(8000) });
  if (!r.ok) throw new Error(`upstream ${r.status}`);
  return (await r.json()).hourly;
}

export function join(air, met) {
  const at = new Map(met.time.map((t, i) => [t, i]));
  const out = { ...air };
  for (const k of Object.keys(met)) if (k !== "time") out[k] = air.time.map((t) => met[k][at.get(t)] ?? null);
  return out;
}

async function forecast(url, ctx) {
  const cache = caches.default;
  const fresh = new Request(`${url.origin}/__cache/fresh`), last = new Request(`${url.origin}/__cache/last`);
  const hit = await cache.match(fresh);
  if (hit) return json(await hit.json(), 200, "public, max-age=300");
  try {
    const [air, met] = await Promise.all([get(AIR), get(MET)]);
    const body = build(join(air, met));
    // Expire on the hour so "now" never names an hour that has passed
    const left = Math.max(60, 3600 - (Math.floor(Date.now() / 1000) % 3600));
    ctx.waitUntil(Promise.all([
      cache.put(fresh, json(body, 200, `public, max-age=${Math.min(1800, left)}`)),
      cache.put(last, json(body, 200, "public, max-age=21600")),
    ]));
    return json(body, 200, "public, max-age=300");
  } catch (e) {
    console.error("forecast failed", String(e));
    const old = await cache.match(last);
    if (old) return json({ ...(await old.json()), stale: true });
    return json({ error: "The forecast is unavailable right now. Try again in a few minutes." }, 503);
  }
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: { ...HEAD, "access-control-allow-methods": "GET", "access-control-max-age": "86400" } });
    if (request.method !== "GET" && request.method !== "HEAD") return json({ error: "Only GET is supported." }, 405);
    if (url.pathname === "/v1/dhaka") return forecast(url, ctx);
    if (url.pathname === "/v1/about") return json(about, 200, "public, max-age=3600");
    if (url.pathname === "/") return json({ name: "Dhaka air forecast", endpoints: ["/v1/dhaka", "/v1/about"] }, 200, "public, max-age=3600");
    return json({ error: "Not found." }, 404);
  },
};
