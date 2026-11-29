# Anomaly Command Center

A live world map for research. It tracks aircraft (including military), ships, earthquakes, space weather, rocket launches, fireballs, volcanoes, storms and wildfires. It also has reference layers for nuclear sites and military bases. Every layer can be switched on or off.

When an event happens near a nuclear or strategic site (within 50 km by default), the event feed flags it.

## Setup (Mac mini = server, laptop = viewer)

1. **Get the code onto the Mac mini.** Download this folder, or `git clone` the repo.
2. **Set your keys and location.** Copy `.env.example` to `.env` and fill it in:
   - `HOME_LAT` / `HOME_LON`: your location, the center of the "over my head" radius.
   - `ADSBX_RAPIDAPI_KEY`: premium, unfiltered flight data (~$10/mo). Get it from [ADS-B Exchange on RapidAPI](https://rapidapi.com/adsbx/api/adsbexchange-com1).
   - `AISSTREAM_API_KEY`: live ships, free. Get it from [aisstream.io](https://aisstream.io).
   - `NASA_FIRMS_MAP_KEY`: wildfires, free. Get it from [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/api/map_key/).
3. **Run once to test.** Open Terminal in this folder and run `./start.sh`. Then open http://localhost:8000.
4. **Make it always-on.** Run `./install-mac-mini.sh`. It starts at login and restarts if it crashes.
   Also turn on System Settings → Energy → *Prevent automatic sleeping*.
5. **On your laptop**, open `http://<mac-mini-name>.local:8000`. The install script prints the exact address.

Anything left blank falls back to free sources or shows as "down" in the Feed health panel.

## Layers

| Group | Layer | Source | Refresh |
|---|---|---|---|
| Sky & Space | Aircraft near home | ADS-B Exchange (premium) or adsb.lol | 10–15 s |
| Sky & Space | Military aircraft, worldwide | ADS-B Exchange or adsb.lol `/mil` | 30 s |
| Sky & Space | Rocket launches | Launch Library 2 | 30 min |
| Sky & Space | Fireballs | NASA/JPL CNEOS | 1 h |
| Sea | Ships, with military and law-enforcement vessels highlighted | AISStream | live |
| Earth | Earthquakes | USGS | 1 min |
| Earth | Volcanoes, storms, events | NASA EONET | 15 min |
| Earth | Wildfires | NASA FIRMS | 30 min |
| Sensitive sites | Nuclear weapons and strategic sites | Curated list of public sites (`data/strategic_sites.geojson`) | static |
| Sensitive sites | Nuclear power plants | OpenStreetMap | weekly |
| Sensitive sites | Military bases | OpenStreetMap | weekly |

The space weather readings (Kp index, solar X-ray class) run in the top bar.

## Alerts in the feed

- **Earthquakes:** M4.5 or stronger is *watch*; M6 or stronger is *alert*.
- **Aircraft:** squawk 7500 (hijack), 7600 (radio failure) or 7700 (emergency) is *alert*.
- **Geomagnetic storms:** Kp 5 or higher is *watch*; Kp 7 or higher is *alert*.
- **Solar flares:** M-class is *watch*; X-class is *alert*.
- **Launches:** a launch within 3 hours is *watch*, since launches are a common source of sightings.
- **Near a site:** any event within `SITE_ALERT_KM` of a nuclear or strategic site is marked "⚠ near …".

Every event is saved to `data/events.db` (SQLite) for later research.

## Limits

This shows what's **publicly broadcast or documented**. Many military aircraft and ships switch their transponders off, and classified sites aren't in public datasets.

## Roadmap

- **Phase 2:** UAP report intake (NUFORC, Enigma, Reddit) and a sighting check. For each report, it lists the aircraft, satellites (including Starlink), launches and fireballs nearby at that time, and gives a verdict. Also FAA no-fly zones, GPS-jamming hotspots, lightning, and push notifications to your phone.
- **Phase 3:** History and analytics, an AI daily briefing, and multi-monitor layouts.
