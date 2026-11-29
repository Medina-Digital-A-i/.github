"""Anomaly Command Center - backend.

Pulls live public feeds (aircraft, ships, earthquakes, space weather, launches,
fireballs, natural events, wildfires) plus reference layers (nuclear sites,
military bases), caches them, and serves them to the browser dashboard.

Run:  ./start.sh   (or: uvicorn server:app --host 0.0.0.0 --port 8000)
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import math
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
log = logging.getLogger("acc")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


# --------------------------------------------------------------------------- config
def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env(ROOT / ".env")
HOME_LAT = float(os.getenv("HOME_LAT", "40.7128"))
HOME_LON = float(os.getenv("HOME_LON", "-74.0060"))
HOME_NAME = os.getenv("HOME_NAME", "Home")
AIRCRAFT_RADIUS_NM = min(int(os.getenv("AIRCRAFT_RADIUS_NM", "250")), 250)
SHIP_BOX_DEG = float(os.getenv("SHIP_BOX_DEG", "6"))
SITE_ALERT_KM = float(os.getenv("SITE_ALERT_KM", "50"))
ADSBX_KEY = os.getenv("ADSBX_RAPIDAPI_KEY", "")
AISSTREAM_KEY = os.getenv("AISSTREAM_API_KEY", "")
FIRMS_KEY = os.getenv("NASA_FIRMS_MAP_KEY", "")
UA = {"User-Agent": "anomaly-command-center/1.0"}

# --------------------------------------------------------------------------- state
cache: dict[str, dict[str, Any]] = {}
ships: dict[str, dict[str, Any]] = {}
status: dict[str, dict[str, Any]] = {}

db = sqlite3.connect(DATA / "events.db", check_same_thread=False)
db.execute(
    """CREATE TABLE IF NOT EXISTS events (
        id TEXT PRIMARY KEY, ts REAL, source TEXT, severity TEXT,
        title TEXT, lat REAL, lon REAL, near_site TEXT, raw TEXT)"""
)
db.commit()


def fc(features: list[dict]) -> dict:
    return {"type": "FeatureCollection", "features": features}


def point(lon: float, lat: float, props: dict) -> dict:
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest_site(lat: float, lon: float) -> str | None:
    """Return a label if (lat, lon) is within SITE_ALERT_KM of a nuclear or strategic site."""
    best = None
    for key in ("nuclear_plants", "strategic_sites"):
        for f in cache.get(key, {}).get("data", {}).get("features", []):
            slon, slat = f["geometry"]["coordinates"]
            d = haversine_km(lat, lon, slat, slon)
            if d <= SITE_ALERT_KM and (best is None or d < best[0]):
                best = (d, f["properties"].get("name", "site"))
    return f"{best[1]} ({best[0]:.0f} km)" if best else None


def record_event(eid: str, source: str, severity: str, title: str, lat=None, lon=None, raw=None) -> None:
    near = nearest_site(lat, lon) if lat is not None and lon is not None else None
    if near and severity == "info":
        severity = "watch"
    db.execute(
        "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?)",
        (f"{source}:{eid}", time.time(), source, severity, title, lat, lon, near, json.dumps(raw or {})[:4000]),
    )
    db.commit()


# --------------------------------------------------------------------------- fetchers
async def get_json(client: httpx.AsyncClient, url: str, **kw) -> Any:
    r = await client.get(url, timeout=kw.pop("timeout", 30), **kw)
    r.raise_for_status()
    return r.json()


async def fetch_quakes(c):
    d = await get_json(c, "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson")
    for f in d["features"]:
        p, (lon, lat, depth) = f["properties"], f["geometry"]["coordinates"]
        p["depth_km"] = depth
        mag = p.get("mag") or 0
        if mag >= 4.5:
            sev = "alert" if mag >= 6 else "watch"
            record_event(f["id"], "earthquake", sev, f"M{mag:.1f} {p.get('place', '')}", lat, lon, {"mag": mag})
    return d


def _aircraft_fc(ac_list: list[dict], military_feed: bool) -> dict:
    feats = []
    for a in ac_list:
        lat, lon = a.get("lat"), a.get("lon")
        if lat is None or lon is None:
            continue
        mil = military_feed or bool((a.get("dbFlags") or 0) & 1)
        sq = str(a.get("squawk") or "")
        props = {
            "hex": a.get("hex"), "callsign": (a.get("flight") or "").strip(), "reg": a.get("r"),
            "type": a.get("t"), "alt": a.get("alt_baro"), "speed": a.get("gs"), "track": a.get("track"),
            "squawk": sq, "military": mil,
        }
        feats.append(point(lon, lat, props))
        if sq in ("7500", "7600", "7700"):
            meaning = {"7500": "HIJACK", "7600": "RADIO FAILURE", "7700": "EMERGENCY"}[sq]
            record_event(f"{a.get('hex')}:{sq}:{int(time.time() // 1800)}", "aircraft", "alert",
                         f"Squawk {sq} ({meaning}) {props['callsign'] or props['hex']}", lat, lon, props)
    return fc(feats)


async def fetch_aircraft(c):
    if ADSBX_KEY:
        host = "adsbexchange-com1.p.rapidapi.com"
        d = await get_json(c, f"https://{host}/v2/lat/{HOME_LAT}/lon/{HOME_LON}/dist/{AIRCRAFT_RADIUS_NM}/",
                           headers={"X-RapidAPI-Key": ADSBX_KEY, "X-RapidAPI-Host": host})
    else:
        d = await get_json(c, f"https://api.adsb.lol/v2/point/{HOME_LAT}/{HOME_LON}/{AIRCRAFT_RADIUS_NM}", headers=UA)
    return _aircraft_fc(d.get("ac") or [], military_feed=False)


async def fetch_military(c):
    if ADSBX_KEY:
        host = "adsbexchange-com1.p.rapidapi.com"
        d = await get_json(c, f"https://{host}/v2/mil/", headers={"X-RapidAPI-Key": ADSBX_KEY, "X-RapidAPI-Host": host})
    else:
        d = await get_json(c, "https://api.adsb.lol/v2/mil", headers=UA)
    out = _aircraft_fc(d.get("ac") or [], military_feed=True)
    for f in out["features"]:
        lon, lat = f["geometry"]["coordinates"]
        near = nearest_site(lat, lon)
        f["properties"]["near_site"] = near
    return out


async def fetch_spaceweather(c):
    kp_raw = await get_json(c, "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json")
    if kp_raw and isinstance(kp_raw[0], list):  # legacy array-of-arrays format
        hdr = kp_raw[0]
        kp_rows = [dict(zip(hdr, r)) for r in kp_raw[1:]]
    else:
        kp_rows = kp_raw
    last = kp_rows[-1] if kp_rows else {}
    kp = float(last.get("Kp") or last.get("kp_index") or last.get("Kp_index") or 0)
    xr = await get_json(c, "https://services.swpc.noaa.gov/json/goes/primary/xrays-6-hour.json")
    long_band = [x for x in xr if x.get("energy") == "0.1-0.8nm"]
    flux = float(long_band[-1]["flux"]) if long_band else 0.0
    cls = "X" if flux >= 1e-4 else "M" if flux >= 1e-5 else "C" if flux >= 1e-6 else "B" if flux >= 1e-7 else "A"
    alerts = await get_json(c, "https://services.swpc.noaa.gov/products/alerts.json")
    if kp >= 5:
        record_event(f"kp:{last.get('time_tag')}", "spaceweather", "alert" if kp >= 7 else "watch",
                     f"Geomagnetic storm Kp {kp:.1f}")
    if cls in ("M", "X"):
        record_event(f"flare:{long_band[-1].get('time_tag')}", "spaceweather", "alert" if cls == "X" else "watch",
                     f"{cls}-class solar X-ray flux ({flux:.1e} W/m²)")
    return {"kp": kp, "kp_time": last.get("time_tag"), "xray_flux": flux, "xray_class": cls,
            "alerts": [{"issued": a.get("issue_datetime"), "message": (a.get("message") or "")[:600]} for a in alerts[:8]]}


async def fetch_eonet(c):
    d = await get_json(c, "https://eonet.gsfc.nasa.gov/api/v3/events?status=open&days=30")
    feats = []
    for e in d.get("events", []):
        geo = (e.get("geometry") or [])[-1:]  # latest position
        for g in geo:
            if g.get("type") != "Point":
                continue
            lon, lat = g["coordinates"][:2]
            cat = (e.get("categories") or [{}])[0].get("title", "Event")
            feats.append(point(lon, lat, {"title": e.get("title"), "category": cat, "date": g.get("date"),
                                          "link": (e.get("sources") or [{}])[0].get("url")}))
            if cat in ("Volcanoes", "Severe Storms"):
                record_event(e["id"], "natural", "watch", f"{cat}: {e.get('title')}", lat, lon)
    return fc(feats)


async def fetch_launches_detailed(c):
    d = await get_json(c, "https://ll.thespacedevs.com/2.2.0/launch/upcoming/?limit=25", headers=UA)
    feats = []
    now = time.time()
    for l in d.get("results", []):
        pad = l.get("pad") or {}
        if not pad.get("latitude"):
            continue
        status_abbrev = (l.get("status") or {}).get("abbrev")
        props = {"name": l.get("name"), "net": l.get("net"), "status": status_abbrev,
                 "provider": (l.get("launch_service_provider") or {}).get("name"), "pad": pad.get("name"),
                 "location": (pad.get("location") or {}).get("name")}
        feats.append(point(float(pad["longitude"]), float(pad["latitude"]), props))
        try:
            from datetime import datetime
            t = datetime.fromisoformat(l["net"].replace("Z", "+00:00")).timestamp()
            if 0 <= t - now <= 3 * 3600:
                record_event(f"{l.get('id')}:soon", "launch", "watch",
                             f"Launch within 3h: {l.get('name')} ({props['location']}) - expect sky sightings",
                             float(pad["latitude"]), float(pad["longitude"]))
        except Exception:
            pass
    return fc(feats)


async def fetch_fireballs(c):
    d = await get_json(c, "https://ssd-api.jpl.nasa.gov/fireball.api?limit=60&req-loc=true")
    fields = d.get("fields", [])
    feats = []
    for row in d.get("data", []):
        r = dict(zip(fields, row))
        try:
            lat = float(r["lat"]) * (1 if r.get("lat-dir") == "N" else -1)
            lon = float(r["lon"]) * (1 if r.get("lon-dir") == "E" else -1)
        except (TypeError, ValueError):
            continue
        props = {"date": r.get("date"), "energy_kt": r.get("impact-e"), "alt_km": r.get("alt"), "vel_kms": r.get("vel")}
        feats.append(point(lon, lat, props))
        record_event(r.get("date"), "fireball", "info", f"Fireball {r.get('date')} ({r.get('impact-e')} kt)", lat, lon, props)
    return fc(feats)


async def fetch_fires(c):
    if not FIRMS_KEY:
        raise RuntimeError("NASA_FIRMS_MAP_KEY not set (free key at firms.modaps.eosdis.nasa.gov/api/map_key)")
    r = await c.get(f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{FIRMS_KEY}/VIIRS_SNPP_NRT/world/1", timeout=90)
    r.raise_for_status()
    rows = list(csv.DictReader(io.StringIO(r.text)))
    rows.sort(key=lambda x: float(x.get("frp") or 0), reverse=True)
    feats = [point(float(x["longitude"]), float(x["latitude"]),
                   {"frp": float(x.get("frp") or 0), "date": x.get("acq_date"), "time": x.get("acq_time"),
                    "confidence": x.get("confidence")}) for x in rows[:4000]]
    for f in feats[:4000]:
        lon, lat = f["geometry"]["coordinates"]
        near = nearest_site(lat, lon)
        if near:
            f["properties"]["near_site"] = near
            record_event(f"{lat:.2f},{lon:.2f}:{f['properties']['date']}", "fire", "watch",
                         f"Satellite fire detection near {near}", lat, lon)
    return fc(feats)


OVERPASS = "https://overpass-api.de/api/interpreter"


async def overpass(c, query: str) -> list[dict]:
    r = await c.post(OVERPASS, data={"data": query}, timeout=240, headers=UA)
    r.raise_for_status()
    return r.json().get("elements", [])


def _el_point(el: dict) -> tuple[float, float] | None:
    if "lat" in el:
        return el["lon"], el["lat"]
    if "center" in el:
        return el["center"]["lon"], el["center"]["lat"]
    return None


async def fetch_nuclear_plants(c):
    els = await overpass(c, '[out:json][timeout:200];nwr["plant:source"="nuclear"];out center tags;')
    feats = []
    for el in els:
        pt = _el_point(el)
        if not pt:
            continue
        t = el.get("tags", {})
        feats.append(point(*pt, {"name": t.get("name:en") or t.get("name") or "Nuclear plant",
                                 "operator": t.get("operator"), "output": t.get("plant:output:electricity"),
                                 "kind": "Nuclear power plant"}))
    return fc(feats)


async def fetch_military_bases(c):
    els = await overpass(
        c, '[out:json][timeout:220];nwr["military"~"^(base|airfield|naval_base)$"];out center tags;')
    feats = []
    for el in els:
        pt = _el_point(el)
        if not pt:
            continue
        t = el.get("tags", {})
        feats.append(point(*pt, {"name": t.get("name:en") or t.get("name") or "Military site",
                                 "kind": t.get("military"), "operator": t.get("operator")}))
    return fc(feats)


def load_strategic_sites():
    return json.loads((ROOT / "data" / "strategic_sites.geojson").read_text())


# --------------------------------------------------------------------------- AIS ships
async def ais_loop():
    if not AISSTREAM_KEY:
        status["ships"] = {"ok": False, "error": "AISSTREAM_API_KEY not set (free at aisstream.io)", "ts": time.time()}
        return
    import websockets

    box = [[HOME_LAT - SHIP_BOX_DEG, HOME_LON - SHIP_BOX_DEG], [HOME_LAT + SHIP_BOX_DEG, HOME_LON + SHIP_BOX_DEG]]
    sub = {"APIKey": AISSTREAM_KEY, "BoundingBoxes": [box], "FilterMessageTypes": ["PositionReport", "ShipStaticData"]}
    while True:
        try:
            async with websockets.connect("wss://stream.aisstream.io/v0/stream", ping_interval=20) as ws:
                await ws.send(json.dumps(sub))
                status["ships"] = {"ok": True, "ts": time.time()}
                async for msg in ws:
                    m = json.loads(msg)
                    meta = m.get("MetaData", {})
                    mmsi = str(meta.get("MMSI"))
                    s = ships.setdefault(mmsi, {"mmsi": mmsi})
                    s["name"] = (meta.get("ShipName") or s.get("name") or "").strip()
                    s["lat"], s["lon"], s["seen"] = meta.get("latitude"), meta.get("longitude"), time.time()
                    body = m.get("Message", {})
                    if "PositionReport" in body:
                        p = body["PositionReport"]
                        s.update(sog=p.get("Sog"), cog=p.get("Cog"), heading=p.get("TrueHeading"))
                    if "ShipStaticData" in body:
                        sd = body["ShipStaticData"]
                        s.update(ship_type=sd.get("Type"), destination=(sd.get("Destination") or "").strip(),
                                 callsign=sd.get("CallSign"))
                    status["ships"]["ts"] = time.time()
        except Exception as e:  # reconnect forever
            status["ships"] = {"ok": False, "error": str(e)[:200], "ts": time.time()}
            await asyncio.sleep(15)


def ships_fc() -> dict:
    cutoff = time.time() - 1800
    for k in [k for k, v in ships.items() if v.get("seen", 0) < cutoff]:
        ships.pop(k, None)
    feats = []
    for s in ships.values():
        if s.get("lat") is None:
            continue
        t = s.get("ship_type") or 0
        s["military"] = t == 35  # AIS type 35 = military ops
        s["law"] = t == 55
        feats.append(point(s["lon"], s["lat"], dict(s)))
    return fc(feats)


# --------------------------------------------------------------------------- scheduler
SOURCES = {
    # key: (fetcher, refresh seconds)
    "quakes": (fetch_quakes, 60),
    "aircraft": (fetch_aircraft, 10 if ADSBX_KEY else 15),
    "military_aircraft": (fetch_military, 30),
    "spaceweather": (fetch_spaceweather, 120),
    "natural": (fetch_eonet, 900),
    "launches": (fetch_launches_detailed, 1800),  # free tier: 15 req/hour
    "fireballs": (fetch_fireballs, 3600),
    "fires": (fetch_fires, 1800),
    "nuclear_plants": (fetch_nuclear_plants, 7 * 86400),
    "military_bases": (fetch_military_bases, 7 * 86400),
}
DISK_CACHED = {"nuclear_plants", "military_bases"}


async def run_source(key: str, fn, every: int):
    disk = DATA / f"cache_{key}.json"
    if key in DISK_CACHED and disk.exists() and time.time() - disk.stat().st_mtime < every:
        cache[key] = {"data": json.loads(disk.read_text()), "ts": disk.stat().st_mtime}
        status[key] = {"ok": True, "ts": disk.stat().st_mtime, "count": len(cache[key]["data"].get("features", []))}
        await asyncio.sleep(every - (time.time() - disk.stat().st_mtime))
    async with httpx.AsyncClient(follow_redirects=True, headers=UA) as client:
        while True:
            try:
                data = await fn(client)
                cache[key] = {"data": data, "ts": time.time()}
                count = len(data.get("features", [])) if isinstance(data, dict) and "features" in data else None
                status[key] = {"ok": True, "ts": time.time(), "count": count}
                if key in DISK_CACHED:
                    disk.write_text(json.dumps(data))
            except Exception as e:
                status[key] = {"ok": False, "ts": time.time(), "error": f"{type(e).__name__}: {e}"[:300]}
                log.warning("%s failed: %s", key, e)
                if key not in cache and key in DISK_CACHED and disk.exists():
                    cache[key] = {"data": json.loads(disk.read_text()), "ts": disk.stat().st_mtime}
                if "not set" in str(e):
                    return
            await asyncio.sleep(every)


app = FastAPI(title="Anomaly Command Center")


@app.on_event("startup")
async def startup():
    cache["strategic_sites"] = {"data": load_strategic_sites(), "ts": time.time()}
    status["strategic_sites"] = {"ok": True, "ts": time.time(), "count": len(cache["strategic_sites"]["data"]["features"])}
    for key, (fn, every) in SOURCES.items():
        asyncio.create_task(run_source(key, fn, every))
    asyncio.create_task(ais_loop())


@app.get("/api/config")
def config():
    return {"home": {"lat": HOME_LAT, "lon": HOME_LON, "name": HOME_NAME}, "aircraft_radius_nm": AIRCRAFT_RADIUS_NM,
            "ship_box_deg": SHIP_BOX_DEG, "premium": {"adsbx": bool(ADSBX_KEY), "ais": bool(AISSTREAM_KEY),
                                                    "firms": bool(FIRMS_KEY)}}


@app.get("/api/status")
def get_status():
    out = dict(status)
    out["ships"] = {**status.get("ships", {}), "count": len(ships)}
    return out


@app.get("/api/layer/{key}")
def layer(key: str):
    if key == "ships":
        return ships_fc()
    if key not in cache:
        return JSONResponse({"error": status.get(key, {}).get("error", "loading")}, status_code=503)
    return cache[key]["data"]


@app.get("/api/events")
def events(limit: int = 200):
    rows = db.execute(
        "SELECT id, ts, source, severity, title, lat, lon, near_site FROM events ORDER BY ts DESC LIMIT ?",
        (min(limit, 1000),)).fetchall()
    cols = ["id", "ts", "source", "severity", "title", "lat", "lon", "near_site"]
    return [dict(zip(cols, r)) for r in rows]


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")
