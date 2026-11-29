# Prepare agent

Prepare is the middle officer briefing. It does not dispatch units, send messages, or approve anything. An officer still has to accept every prepositioning suggestion and every calendar event.

Gemini writes the summary, zone notes, readiness actions, gaps, and up to four calendar events. The routes, distances, and travel times it is allowed to cite are calculated before the model runs. If a number is missing, the prompt tells the model to leave it as "Not available" rather than fill it in.

## What a Prepare run does

1. Loads the same hotspot weather and recent-rain history the rest of the briefing uses (Open-Meteo, with the HTP waterlogging catalog as the place list).
2. Reads registered units and officer-entered blocked roads from SQLite. Both tables start empty. Nothing is seeded.
3. Asks OpenStreetMap, around each top-risk hotspot, for shelters, community centres, schools, and emergency assembly points.
4. Asks the public OSRM demo router for a driving line from each of those hotspots (up to four) to the nearest suitable place. Alternatives that pass within 30 m of an officer-entered closure, or within 80 m of another active waterlogging point, are dropped when a clear alternative exists. If every alternative still touches one, the shortest real line is kept and the hazard is marked unavoidable.
5. Matches available units to hotspots. The match score still uses straight-line distance. The ETA is replaced with the OSRM duration for the first six matches when the router answers. Otherwise the ETA is labelled `straight-line estimate` (30 km/h).
6. Sends that package to Gemini. The driving geometry is not sent, so the model cannot invent a path from coordinates it was not given. The map still receives the geometry.
7. Saves calendar events as `planned`, with no assigned unit. A bug that crashed this step whenever Gemini returned an event (`event.valid_until` on a model that only has `start` and `end`) is fixed. The filter now uses `event.end`, the same way the combined Predict+Prepare run does.

## Data sources

| Input | Source | What you should see if it is missing |
| --- | --- | --- |
| Hotspot weather | Open-Meteo forecast, already fetched for the briefing | The zone record says the weather status. Prepare does not invent rainfall. |
| Places to evacuate to | OpenStreetMap Overpass. Nearby query first (shelter, community centre, school, assembly point). If that returns nothing, the cached city list (shelter, community centre, hospital) is used and the route text says so. | `no_destination`. No place name is filled in. |
| Place capacity | Optional OSM `capacity` tag, copied only when a mapper set it | `destination_capacity` is null and the note says the tag is missing. |
| Driving line, distance, duration | OSRM demo, `settings.OSRM_ROUTE_URL` (default `https://router.project-osrm.org/route/v1/driving`) | `status: unavailable`. `geometry` is null. The message says no route was invented. |
| Blocked roads | Officer-entered rows in SQLite. They have no resolved/active flag. | A route that cannot avoid one is a warning, not a silent success. |
| Other waterlogging points | Hotspots already on the map with risk level 3 or higher, or flagged historically flood-prone. The origin itself is not treated as an obstacle. | Named under hazards avoided or unavoidable. |
| Units and ETAs | Registered units only. Road time when OSRM answers, otherwise a straight-line estimate. | No suggestion at all when no unit is registered. |
| Model forecasts | The same rainfall, heavy-rain, heat, and cyclone snapshot Predict uses | The model card says unavailable. Prepare is told not to replace the number. |

Every route record carries `source`, `fetched_at`, and a freshness of `live`, `cached`, or `stale`. Shelter lists carry the Overpass source, status, and `last_updated`. A cached OSRM line is not described as a new fetch. A stale line is only used when a refresh of a previously successful call fails.

## Routing limits

The router is the public OSRM demo. It needs no key and it has no service agreement. This deployment does not run its own road graph.

- Requests time out after 6 seconds. At most three run at once.
- Successful lines are cached for 10 minutes. A failed call is remembered for 45 seconds so a dead router is not hit on every poll.
- The demo server's driving profile is an ordinary car, not an emergency vehicle, and it does not accept `exclude=` for closures. Avoidance is done here by asking for alternatives and rejecting a line that comes too close. A closure with no alternative is flagged, not removed from the map.
- The demo graph can be days or weeks behind Hyderabad road works. The line is a suggestion.
- At most four hotspots are routed per Prepare run, and at most three destinations are tried for each. At most six unit ETAs ask the router; further matches stay a straight-line estimate and say so.
- Overpass `out center tags 80` can truncate a dense cluster of schools. A missing place is not replaced with a guessed one.
- A school or community centre in OpenStreetMap is not a GHMC-designated relief camp. The route text says an officer must verify it.
- Nothing in this path assigns a unit or opens a corridor. The calendar status stays `planned`.

## Mock-data audit

Checked while wiring the routes. These are the inputs Prepare actually reads.

| Checked | Finding | Change |
| --- | --- | --- |
| Units | SQLite `units` is created empty. Officers register them. | Left as is. |
| Incidents | Not an input to Prepare. The table is also empty until an officer logs one. | Left as is. |
| Blocked roads | Officer-entered only. | Left as is. |
| Shelters | Live Overpass query. The old code did not invent facilities when Overpass failed. | Evacuation now also asks for schools and assembly points. Still no invented places. |
| Straight-line "corridor" | When OSRM failed, `find_evacuation_route` drew a two-point line and called it a route. | Removed. Failure is `unavailable` with no geometry. |
| Unit ETA | Straight-line kilometres at 30 km/h, not labelled as such. | Road time when OSRM answers. Otherwise the words `straight-line estimate`. |
| Calendar crash | `event.valid_until` does not exist on `OperationsCalendarEvent`. | Uses `event.end`. |
| "Simulate alert" button | Injects a fake CAP banner in the browser only, and only when the page URL has `?demo=1`. It is not sent to Prepare. | Already gated. Left as is. |
| `frontend/src/data/hyderabadLocations.js` | Hardcoded place names for the map search box. Not passed to Prepare. | Left as is. It is a gazetteer, not a live feed. |
| Landing demo video | Marketing page only. | Left as is. |
| Radar canvas noise | A visual on the radar view, not a Prepare input. | Left as is. |
| `data/sample_firms.json` | Wildfire sample used when NASA FIRMS has no key. Prepare does not read FIRMS. | Left as is. |
| Flood score weights in `risk_engine.py` | IMD rainfall thresholds plus weights the code itself calls demonstration values. They score real Open-Meteo numbers. They are not stand-in observations. | Left as is. Not locally calibrated. |
| Citizen demo login | A local citizen account for field reports. Prepare does not read those reports today. | Left as is. See the possibilities list. |

## Further real-time possibilities

Each item is something Prepare could add later. "Verified" means the source was confirmed to exist while this note was written (a public page, a developer document, or a feed this app already calls). It does not mean the feed was wired in.

### Open-Meteo hourly nowcast — verified, free, no key

The app already calls `https://api.open-meteo.com/v1/forecast`. That API also returns hourly and current precipitation, not only the daily totals stored on each hotspot. Prepare would attach the next few hours at each routed hotspot and could refuse an evacuation window when the hourly rain stays under the watch line. Effort is small: one extra field on the zone context, plus the existing timeout and cache. The numbers would still be a model, not a GHMC rain gauge, which the briefing already says.

### HTP / GHMC waterlogging list — verified, free, no key

`https://echallan.tspolice.gov.in/htp/water_logging.html` is already polled. It is a catalog of known waterlogging points, not a live depth sensor. Prepare already treats those points as hotspots and as hazards to avoid on a route. A later step, if the page ever marks a point as currently flooded, would be to avoid only the active ones. Effort is small once a real active/inactive field exists. No separate GHMC traffic-advisory JSON feed was found in this pass; do not assume one.

### OSM shelter capacity — verified as a tag, fill rate not measured

OpenStreetMap has an optional `capacity` tag. This change copies it when present and labels it missing otherwise. Prepare would show that number on the corridor card and could warn when a camp's tagged capacity is below the people count on nearby incidents. Effort is small for the display. How often Hyderabad shelters actually have the tag filled was not counted here.

### TGDPS Hyderabad AWS rainfall — verified as a website, API unverified

Telangana Development Planning Society (the body often still called TSDPS) publishes live AWS rainfall status and forecast maps at `https://tgdps.telangana.gov.in/` and `https://tgdps.telangana.gov.in/livejsp/Hyderabad.jsp`. No documented JSON API was found. Prepare would compare the nearest AWS total with Open-Meteo and say when they disagree. Effort is medium, and an HTML scrape will break when the page changes. Treat a machine-readable feed as unverified until one is published.

### IMD district nowcast and warnings — reference verified, Hyderabad id unverified

`https://api.imd.gov.in/public/api_reference.html` documents city forecast, district nowcast, and district warning URLs. The page does not show an API key on those URLs. This change did not complete a live call, and it did not confirm which district id is Hyderabad, so those ids stay unverified. The app already polls NDMA SACHET and the IMD CAP RSS (`https://cap-sources.s3.amazonaws.com/in-imd-en/rss.xml`). Prepare would quote a nowcast or warning beside the evacuation window, including the issue time, and would ignore the feed when the call fails. Effort is small after the district id is confirmed. The CAP path is the one that is already real.

### Osman Sagar and Himayat Sagar levels — observatory page verified, official API unverified

`https://hyderabad.urbanobservatory.in/live/reservoirs/` publishes HMWSSB's daily level, storage, inflow, and withdrawal for Osman Sagar and Himayat Sagar (and the city's other reservoirs). The page says the table has known faults and that the observatory collects it each morning. It is not an official machine API. `https://irrigation.telangana.gov.in/icad/reservoirLevels` returned an empty document to this environment, so that URL is unverified as a usable feed. Prepare would raise a note on Musi-side hotspots when either twin reservoir is close to full tank level, and would show the observation date. If the date is missing, it would show the source as missing. Effort is medium: a daily scrape with the faults the observatory already documents, not a pretend gauge.

### Citizen field reports — verified, already in the app

Officers can already see citizen photo reports. Prepare does not read them. It could count pending reports near a hotspot and add them as an unverified note on that corridor ("3 pending citizen reports within 1 km; not a confirmed closure"). Effort is small. They must stay labelled unverified, and they must not move a unit.

### TomTom traffic flow — verified, needs a key

TomTom documents Flow Segment Data (current speed versus free-flow speed on the road closest to a point) and how to create a key, including a freemium account: `https://docs.tomtom.com/platform/documentation/my-tomtom/how-to-get-a-tomtom-api-key`. The call takes `key=`. Prepare would sample current speed against free-flow speed along the OSRM line and extend the driving time, or mark the corridor delayed, when the segment is well below free flow. Effort is medium: a key in the environment, a quota, and a clear label when the key is absent. No speed would be invented without the key.

### HERE traffic — verified, needs a key

HERE publishes a Traffic API (flow, incidents, jam factor) at `https://docs.here.com/traffic-api/docs/here-traffic-api-v7-developer-guide`. The documentation is behind HERE authentication. A free tier was not confirmed here. Prepare would use it the same way as TomTom: annotate the corridor, and show the source as missing when no key is configured. Effort is medium, and only one of the two traffic providers is worth adding.
