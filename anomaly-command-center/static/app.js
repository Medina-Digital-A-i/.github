// Anomaly Command Center - dashboard
const LAYERS = [
  { group: "Sky & Space", key: "aircraft", label: "Aircraft (home radius)", color: "#6fa8ff", every: 15 },
  { group: "Sky & Space", key: "military_aircraft", label: "Military aircraft (global)", color: "#ff4d5e", every: 30 },
  { group: "Sky & Space", key: "launches", label: "Rocket launches (upcoming)", color: "#c77dff", every: 600 },
  { group: "Sky & Space", key: "fireballs", label: "Fireballs / bolides", color: "#ffd166", every: 1800 },
  { group: "Sea", key: "ships", label: "Ships (AIS)", color: "#2ec4b6", every: 20 },
  { group: "Earth", key: "quakes", label: "Earthquakes (24h)", color: "#ff7b39", every: 60 },
  { group: "Earth", key: "natural", label: "Volcanoes, storms, events", color: "#f15bb5", every: 900 },
  { group: "Earth", key: "fires", label: "Wildfires (satellite)", color: "#ff9f1c", every: 1800 },
  { group: "Sensitive sites", key: "strategic_sites", label: "Nuclear weapons & strategic", color: "#ff006e", every: 0 },
  { group: "Sensitive sites", key: "nuclear_plants", label: "Nuclear power plants", color: "#b5e48c", every: 0 },
  { group: "Sensitive sites", key: "military_bases", label: "Military bases (worldwide)", color: "#adb5bd", every: 0 },
];

const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
const enabled = new Set(store.get("acc.layers", []));
const timers = {};
const counts = {};
let config = { home: { lat: 40.71, lon: -74.0, name: "Home" }, aircraft_radius_nm: 250 };

const map = new maplibregl.Map({
  container: "map",
  style: {
    version: 8,
    sources: {
      base: {
        type: "raster", tileSize: 256,
        tiles: ["a", "b", "c", "d"].map(s => `https://${s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png`),
        attribution: "© OpenStreetMap contributors © CARTO",
      },
    },
    layers: [{ id: "base", type: "raster", source: "base" }],
  },
  center: [-40, 30], zoom: 1.8, attributionControl: { compact: true },
});
map.addControl(new maplibregl.NavigationControl(), "top-right");
map.addControl(new maplibregl.ScaleControl(), "bottom-left");

// ---------------------------------------------------------------- styles per layer
function paintFor(def) {
  const base = { "circle-color": def.color, "circle-stroke-color": "#000", "circle-stroke-width": 0.5, "circle-opacity": 0.9 };
  switch (def.key) {
    case "quakes":
      return { ...base, "circle-radius": ["interpolate", ["linear"], ["coalesce", ["get", "mag"], 0], 0, 2, 4, 5, 6, 12, 8, 22],
        "circle-color": ["interpolate", ["linear"], ["coalesce", ["get", "mag"], 0], 2, "#ffd166", 4.5, "#ff7b39", 6, "#ff4d5e"],
        "circle-opacity": 0.75 };
    case "aircraft":
      return { ...base, "circle-radius": 3,
        "circle-color": ["case", ["get", "military"], "#ff4d5e",
          ["in", ["get", "squawk"], ["literal", ["7500", "7600", "7700"]]], "#ffff00", def.color] };
    case "military_aircraft":
      return { ...base, "circle-radius": ["case", ["to-boolean", ["get", "near_site"]], 6, 4],
        "circle-stroke-color": ["case", ["to-boolean", ["get", "near_site"]], "#ffff00", "#000"],
        "circle-stroke-width": ["case", ["to-boolean", ["get", "near_site"]], 2, 0.5] };
    case "ships":
      return { ...base, "circle-radius": 3,
        "circle-color": ["case", ["get", "military"], "#ff4d5e", ["get", "law"], "#4cc9f0", def.color] };
    case "fires":
      return { ...base, "circle-radius": ["interpolate", ["linear"], ["get", "frp"], 0, 1.5, 100, 3, 1000, 7], "circle-opacity": 0.7,
        "circle-stroke-width": 0 };
    case "fireballs":
      return { ...base, "circle-radius": 6, "circle-stroke-color": "#fff", "circle-stroke-width": 1 };
    case "strategic_sites":
      return { ...base, "circle-radius": 6, "circle-stroke-color": "#fff", "circle-stroke-width": 1.5 };
    case "military_bases":
      return { ...base, "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, 1.5, 6, 4], "circle-opacity": 0.7 };
    case "nuclear_plants":
      return { ...base, "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, 3, 6, 6] };
    default:
      return { ...base, "circle-radius": 5 };
  }
}

const LABELS = {
  aircraft: p => `${p.military ? "MILITARY " : ""}${p.callsign || p.hex}`,
  military_aircraft: p => `MILITARY ${p.callsign || p.hex}`,
  ships: p => `${p.military ? "MILITARY VESSEL " : ""}${p.name || p.mmsi}`,
  quakes: p => p.title,
  fires: () => "Satellite fire detection",
  fireballs: p => `Fireball ${p.date}`,
  launches: p => p.name,
  natural: p => p.title,
  strategic_sites: p => p.name,
  nuclear_plants: p => p.name,
  military_bases: p => p.name,
};
const SKIP = new Set(["title", "url", "detail", "code", "ids", "sources", "types", "tz", "net_status", "sig", "nst", "dmin", "rms", "gap", "magType", "type", "status", "tsunami", "felt", "cdi", "mmi", "alert", "updated"]);

function popupHtml(key, p) {
  const title = (LABELS[key] || (x => x.name))(p) || key;
  const rows = Object.entries(p)
    .filter(([k, v]) => v !== null && v !== "" && v !== undefined && !SKIP.has(k) && typeof v !== "object")
    .slice(0, 14)
    .map(([k, v]) => {
      if (k === "time" && typeof v === "number") v = new Date(v).toLocaleString();
      if (k === "seen") v = new Date(v * 1000).toLocaleTimeString();
      return `<tr><td>${esc(k)}</td><td>${esc(String(v))}</td></tr>`;
    }).join("");
  const link = p.url || p.link;
  return `<b>${esc(title)}</b><table>${rows}</table>${link ? `<a href="${esc(link)}" target="_blank" rel="noopener">source ↗</a>` : ""}`;
}
function esc(s) { return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

// ---------------------------------------------------------------- layer control
function buildLayerPanel() {
  const root = document.getElementById("layer-groups");
  let group = null;
  for (const def of LAYERS) {
    if (def.group !== group) {
      group = def.group;
      root.insertAdjacentHTML("beforeend", `<h3>${group}</h3>`);
    }
    const id = `chk-${def.key}`;
    root.insertAdjacentHTML("beforeend",
      `<label class="layer"><input type="checkbox" id="${id}" ${enabled.has(def.key) ? "checked" : ""}>
       <span class="sw" style="background:${def.color}"></span>${def.label}<span class="count" id="cnt-${def.key}"></span></label>`);
    document.getElementById(id).addEventListener("change", e => toggleLayer(def, e.target.checked));
  }
  root.insertAdjacentHTML("beforeend", `<h3>Overlays</h3>
    <label class="layer"><input type="checkbox" id="chk-home" ${store.get("acc.home", true) ? "checked" : ""}>
    <span class="sw" style="background:#39d0ff"></span>Home radius</label>`);
  document.getElementById("chk-home").addEventListener("change", e => {
    store.set("acc.home", e.target.checked);
    map.setLayoutProperty("home-ring", "visibility", e.target.checked ? "visible" : "none");
    map.setLayoutProperty("home-pt", "visibility", e.target.checked ? "visible" : "none");
  });
}

function ensureMapLayer(def) {
  if (map.getSource(def.key)) return;
  map.addSource(def.key, { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  map.addLayer({ id: def.key, type: "circle", source: def.key, paint: paintFor(def) });
  map.on("click", def.key, e => {
    const f = e.features[0];
    new maplibregl.Popup({ closeButton: true }).setLngLat(f.geometry.coordinates).setHTML(popupHtml(def.key, f.properties)).addTo(map);
  });
  map.on("mouseenter", def.key, () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", def.key, () => (map.getCanvas().style.cursor = ""));
}

async function refreshLayer(def) {
  try {
    const r = await fetch(`/api/layer/${def.key}`);
    if (!r.ok) throw new Error((await r.json()).error || r.status);
    const data = await r.json();
    for (const f of data.features) for (const [k, v] of Object.entries(f.properties)) if (v === null) delete f.properties[k];
    map.getSource(def.key)?.setData(data);
    counts[def.key] = data.features.length;
    document.getElementById(`cnt-${def.key}`).textContent = data.features.length.toLocaleString();
  } catch (e) {
    document.getElementById(`cnt-${def.key}`).textContent = "…";
  }
}

function toggleLayer(def, on) {
  if (on) enabled.add(def.key); else enabled.delete(def.key);
  store.set("acc.layers", [...enabled]);
  clearInterval(timers[def.key]);
  if (on) {
    ensureMapLayer(def);
    map.setLayoutProperty(def.key, "visibility", "visible");
    refreshLayer(def);
    if (def.every) timers[def.key] = setInterval(() => refreshLayer(def), def.every * 1000);
  } else if (map.getLayer(def.key)) {
    map.setLayoutProperty(def.key, "visibility", "none");
    document.getElementById(`cnt-${def.key}`).textContent = "";
  }
}

// ---------------------------------------------------------------- home radius
function circlePolygon(lat, lon, km, n = 96) {
  const pts = [];
  for (let i = 0; i <= n; i++) {
    const b = (i / n) * 2 * Math.PI, d = km / 6371, la = lat * Math.PI / 180, lo = lon * Math.PI / 180;
    const la2 = Math.asin(Math.sin(la) * Math.cos(d) + Math.cos(la) * Math.sin(d) * Math.cos(b));
    const lo2 = lo + Math.atan2(Math.sin(b) * Math.sin(d) * Math.cos(la), Math.cos(d) - Math.sin(la) * Math.sin(la2));
    pts.push([lo2 * 180 / Math.PI, la2 * 180 / Math.PI]);
  }
  return { type: "Feature", geometry: { type: "Polygon", coordinates: [pts] }, properties: {} };
}

function addHome() {
  const { lat, lon } = config.home;
  const vis = store.get("acc.home", true) ? "visible" : "none";
  map.addSource("home", { type: "geojson", data: { type: "FeatureCollection", features: [
    circlePolygon(lat, lon, config.aircraft_radius_nm * 1.852),
    { type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] }, properties: {} }] } });
  map.addLayer({ id: "home-ring", type: "line", source: "home", filter: ["==", "$type", "Polygon"],
    paint: { "line-color": "#39d0ff", "line-width": 1, "line-dasharray": [3, 3], "line-opacity": 0.6 }, layout: { visibility: vis } });
  map.addLayer({ id: "home-pt", type: "circle", source: "home", filter: ["==", "$type", "Point"],
    paint: { "circle-radius": 5, "circle-color": "#39d0ff", "circle-stroke-color": "#fff", "circle-stroke-width": 1.5 }, layout: { visibility: vis } });
}

// ---------------------------------------------------------------- ticker, health, feed
async function refreshTicker() {
  try {
    const sw = await (await fetch("/api/layer/spaceweather")).json();
    const kpColor = sw.kp >= 7 ? "var(--alert)" : sw.kp >= 5 ? "var(--watch)" : "var(--ok)";
    const flareColor = sw.xray_class === "X" ? "var(--alert)" : sw.xray_class === "M" ? "var(--watch)" : "var(--ok)";
    document.getElementById("ticker").innerHTML =
      `<span>Geomagnetic Kp <b style="color:${kpColor}">${(sw.kp ?? 0).toFixed(1)}</b></span>` +
      `<span>Solar X-ray <b style="color:${flareColor}">${sw.xray_class}-class</b></span>` +
      `<span>Military aircraft <b>${counts.military_aircraft ?? "—"}</b></span>` +
      `<span>Quakes 24h <b>${counts.quakes ?? "—"}</b></span>` +
      `<span>Home: <b>${esc(config.home.name)}</b></span>`;
  } catch { /* space weather still loading */ }
}

async function refreshHealth() {
  try {
    const s = await (await fetch("/api/status")).json();
    document.getElementById("health").innerHTML = Object.entries(s).sort().map(([k, v]) =>
      `<div class="health" title="${esc(v.error || "")}"><span>${k}</span><span class="${v.ok ? "ok" : "bad"}">${v.ok ? (v.count ?? "ok") : "down"}</span></div>`).join("");
  } catch {}
}

let feedFilter = "all", lastSeen = store.get("acc.lastSeen", 0), events = [];
function beep() {
  try {
    const ctx = new AudioContext(), o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = 880; o.connect(g); g.connect(ctx.destination); g.gain.value = 0.08;
    o.start(); o.stop(ctx.currentTime + 0.18);
  } catch {}
}
async function refreshFeed() {
  try {
    events = await (await fetch("/api/events?limit=300")).json();
    const fresh = events.filter(e => e.ts > lastSeen && e.severity === "alert");
    if (fresh.length && lastSeen && document.getElementById("sound").checked) beep();
    if (events.length) { lastSeen = events[0].ts; store.set("acc.lastSeen", lastSeen); }
    renderFeed();
  } catch {}
}
function renderFeed() {
  const list = events.filter(e => feedFilter === "all" || (feedFilter === "near" ? e.near_site : e.severity === feedFilter));
  document.getElementById("events").innerHTML = list.slice(0, 200).map((e, i) =>
    `<li class="${e.severity}" data-i="${events.indexOf(e)}"><div>${esc(e.title)}</div>
     ${e.near_site ? `<div class="near">⚠ near ${esc(e.near_site)}</div>` : ""}
     <div class="meta"><span>${e.source}</span><span>${new Date(e.ts * 1000).toLocaleString()}</span></div></li>`).join("")
    || `<li>No events yet. Alerts appear here as feeds come in.</li>`;
}
document.getElementById("events").addEventListener("click", e => {
  const li = e.target.closest("li[data-i]"); if (!li) return;
  const ev = events[+li.dataset.i];
  if (ev.lat != null) map.flyTo({ center: [ev.lon, ev.lat], zoom: 7 });
});
document.querySelectorAll(".filters button").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".filters button").forEach(x => x.classList.remove("on"));
  b.classList.add("on"); feedFilter = b.dataset.sev; renderFeed();
}));
const soundBox = document.getElementById("sound");
soundBox.checked = store.get("acc.sound", false);
soundBox.addEventListener("change", () => store.set("acc.sound", soundBox.checked));

setInterval(() => {
  const d = new Date();
  document.getElementById("clock").textContent = `${d.toLocaleTimeString()} local · ${d.toISOString().slice(11, 19)} UTC`;
}, 1000);

// ---------------------------------------------------------------- boot
map.on("load", async () => {
  try { config = await (await fetch("/api/config")).json(); } catch {}
  addHome();
  buildLayerPanel();
  for (const def of LAYERS) if (enabled.has(def.key)) toggleLayer(def, true);
  refreshTicker(); refreshHealth(); refreshFeed();
  setInterval(refreshTicker, 30000); setInterval(refreshHealth, 15000); setInterval(refreshFeed, 15000);
});
