# Cascades Ski Report

A weekly email, sent Thursday mornings while there's snow, with the status and conditions of every downhill
area, nordic area and backcountry zone in the Oregon Cascades (Crater Lake to the Columbia River), plus Mt Adams,
Mt St. Helens, Mt Rainier (Paradise / Muir Snowfield) and the Methow Valley's nordic trails (Methow Trails, at
the Mazama trailhead), plus the summits of Hood, Jefferson, Three Fingered
Jack, Washington, the three Sisters, Broken Top, Tumalo, Bachelor, Adams, St. Helens and Rainier as backcountry
objectives, plus Cinder Cone (off Bachelor's north side) and Ball Butte. Mt Bachelor the ski area and Mt
Bachelor summit are separate places.

For each area it gives the current status and condition, and a projection for the weekend. Each value comes with
a confidence percentage. The email is a fixed template filled in from data the same way every week; nothing in
it is generated text.

On Mondays the same workflow checks the forecast through Sunday and sends a short storm alert only if a big
snowfall or rain-on-snow event is coming.

Open work is tracked in [TODO.md](TODO.md).

## Data

| Source | Used for |
|---|---|
| Resort lift / snow reports | Downhill status, base depth, new snow |
| Nordic grooming reports | Groomed status for nordic centers |
| NRCS SNOTEL (AWDB API) | Measured depth, new snow, rain and freeze-thaw since the last snow |
| NOAA NOHRSC snow analysis | Modeled depth at each area's exact point |
| NOAA National Blend of Models (NOMADS) | Snowfall, precipitation percentiles, snow level, temperature, wind through Sunday |
| NWS gridpoint forecast | Cross-check on NBM snowfall and snow level (forecaster-edited); disagreement lowers confidence. Precipitation chance, thunder, sky cover and gusts for summit windows |
| NOAA GFS (NOMADS) | Wind, temperature and humidity at summit height for summit windows; each area's daily freezing level |
| NOAA HRRR (NOMADS) | Hourly weather driving the SNOWPACK map layer |
| SLF SNOWPACK, run here | The SNOWPACK map layer (dashboard only) |
| Synoptic Data | The weather station map layer (dashboard only; needs `SYNOPTIC_TOKEN`) |
| avalanche.org | NWAC / COAC danger ratings (quoted, never computed) |
| ODOT TripCheck, WSDOT, NPS | Road closures and chain requirements |
| OpenStreetMap (OSRM routing, Nominatim geocoding) | Drive time from `BASE_LOCATION`, normal road conditions |

## Summit windows

Each major summit (a `climb` list in `skireport/areas.yaml`: each route's name and the aspects it climbs; Hood has the South Side and the Sunshine Route) gets its
summit weather for each day from today through Monday (`skireport/summit.py`), over the same daytime hours for
every peak, 6 AM to 6 PM Pacific. A day is a **good window** when every value is within the limits in
`skireport/config.py`. Nothing rules a day out; other days just show their data. Today uses its remaining daytime hours and drops off at 6 PM.

| Value | Good window | Source |
|---|---|---|
| Summit wind, sustained / gust | 20 / 30 mph or less | GFS upper-air wind at the summit's height; gusts add the NWS forecast's gust spread |
| Precipitation | 20% chance and 0.05 in or less | NWS gridpoint forecast |
| Thunder | 5% or less | NWS |
| Wind chill at the summit | -20°F or warmer | GFS temperature and wind |
| Cloud | summit not in cloud (humidity 95%+ and sky cover 80%+ for half the hours) | GFS, NWS |
| Overnight refreeze | summit at 32°F or colder in the 8 hours before 6 AM | GFS |
| New snow | under 12 in in the 48 hours before 6 AM | SNOTEL, NBM |
| Avalanche danger above treeline | Moderate or lower; no rating doesn't count | avalanche.org zone forecast |

NWS forecast cells sit up to a few thousand feet below the summits, so summit wind comes from the GFS model's
pressure levels (NOMADS), interpolated to the summit's height. Avalanche forecasts cover only today and tomorrow;
a later day uses the last issued rating as its baseline ("Moderate Fri, Sat not issued"). Avalanche problems on
the route's aspects above treeline are listed. Route conditions (crevasses, rockfall) are out of scope.

In the email, each summit's row in its zone table has a strip of its days below it. When any summit has a good
window on Saturday or Sunday, the subject line names the first two. On the dashboard, a summit's Weather row is
its day cards followed by the nearest station's current reading, and its Avalanche row lists the problems on the
route's aspects. The Now and +48h cards leave out temperature on
summit pages: the NWS figure there is the grid cell's, moved up thousands of feet at a fixed rate, so the day cards'
GFS temperature at summit height is the one shown. Each run's summit data is saved in `history/` for later checking.

## How scoring works

Everything is rule-based (`skireport/scoring.py`, `skireport/analysis.py`):

- **Condition (1-5)**, each with a short label saying why:
  - 5 Fresh powder: 6 in or more of new snow in 3 days, no crust since.
  - 4 Packed powder (Settled powder in the backcountry): new snow in 7 days, no crust. Freshly groomed: groomed
    in the last 48 hours.
  - 3, the floor for good coverage: Rain crust, Melt-freeze crust (Spring corn March to June), Wind affected,
    or Packed / Firm, no new snow. Crust only rules out 4 and 5.
  - 2 Rain-glazed ice: at least 0.5 in of rain since the last snow, then a hard freeze.
  - 2 Uncovered hazards (Icy, uncovered hazards with crust): between skiable and good coverage (15 / 36 / 30
    in).
  - 1 Too thin / No snow: below the skiable depth (6 in nordic, 18 in downhill, 12 in backcountry).
  - 2 Thin, instead of 1, when the resort report (downhill) or the grooming report (nordic) says the area is
    open: their word beats the modeled depth.
  - Rain and freeze-thaw come from the nearest SNOTEL station, with its temperatures shifted to the area's
    elevation (3.5°F per 1,000 ft).
- **Status:**
  - Downhill uses the resort's own report. A closed resort's base depth is ignored when it's below the resort's own
    24-hour snowfall (a base left at 0 after a storm), and the depth falls back to NOHRSC or SNOTEL.
  - Builds run outside lift hours, when resorts mark lifts closed or "scheduled to operate". When no lift is open,
    a lift counts as running if it's scheduled (Timberline, Meadows) or changed status in the last 24 hours
    (Bachelor, Meadows); lifts closed for the season haven't changed since fall. Willamette and Skibowl keep
    the day's status overnight. Skibowl's tubing conveyor isn't a ski lift.
  - Groomed nordic uses the grooming report.
  - Sno-parks and backcountry are inferred from snow depth and road status.
- **Weekend:** the current snowpack, projected forward with the NBM forecast.
- **Confidence:** a product of factors:
  - source type and data age
  - agreement between resort, SNOTEL and NOHRSC depths
  - distance and elevation gap to the nearest SNOTEL station
  - how far the depth is from the area's minimum
  - for the weekend: the NBM 10th-90th percentile precipitation spread, whether the snow level is within
    1,000 ft of the area, and NBM vs. NWS agreement on snowfall and snow level

Every run is archived in `history/`. `python -m skireport calibrate` compares each Thursday's weekend projection
with the following Monday's observation, and prints how often each stated confidence level was right. Adjust the
weights in `skireport/config.py` from that table.

## When it runs

- `ski-report.yml` runs Thursdays (report) and Mondays (storm check) at 14:00 UTC, **October through June only**.
- The first step is a snow gate. It continues only if some area or nearby SNOTEL station has more than 12 in of
  snow. Permanent snow (Muir Snowfield and the summits) doesn't count. No snow means no email.
- `dashboard.yml` rebuilds the dashboard twice a day, at 03:00 and 15:00 UTC (after each NBM run is published),
  October through June, behind the same snow gate.
- `keepalive.yml` runs on the 1st of each month. It pushes an empty commit only if the repo has been quiet for
  30 days, because GitHub disables scheduled workflows in public repos after 60 days without activity. It
  fetches nothing and sends nothing.

## Setup

1. Push this repo to GitHub (public is fine; nothing personal is in the code).
2. On the Gmail account that will send the report, turn on 2-Step Verification and create an App Password
   (Google Account > Security > App passwords).
3. In the repo, go to Settings > Secrets and variables > Actions > New repository secret, and add:

   | Secret | Value |
   |---|---|
   | `SMTP_USER` | the Gmail address that sends |
   | `SMTP_APP_PASSWORD` | the app password |
   | `REPORT_TO` | where the report goes (comma-separated for more than one) |
   | `BASE_LOCATION` | optional: where you drive from, as `lat,lon` or a street address. Adds a drive time to every area. |
   | `SYNOPTIC_TOKEN` | optional: a Synoptic Data API token. Adds the weather station layer to the dashboard. |

4. Test it: Actions > ski-report > Run workflow, with "build without sending" checked. The rendered email is
   attached to the run as an artifact. Run it again unchecked to send a real one.

The recipient address only lives in the `REPORT_TO` secret. GitHub masks secrets in the public run logs.

## Dashboard

A static map-and-list page in `site/`, published with GitHub Pages. It shows every area Now and 48 hours out,
with the NOHRSC snow depth layer, avalanche forecast zones and the webcams. In the +48h view the snow depth
layer is a projection built at each rebuild (`skireport/depthmap.py`): NOAA's daily SNODAS depth grid plus the
next 48 hours of NBM snowfall and rain, by the same rule as the area projections, drawn in the NOHRSC layer's
classes and colors as `site/data/depth-48h.png`. Each area's detail has a season
snow depth chart, drawn the same way everywhere: a blue line for the area's own modeled depth (SNODAS, daily
since October 1), a gray line for the nearest SNOTEL station when it's within 1,500 ft of the area's
elevation, and a dashed line from the Now card's depth to the +48h card's depth.

When that station is also within 25 km, opening the area's page reads the station's last 3 days of hourly depth
and water content straight from the NRCS AWDB API (no key; it allows browser requests). The Now card then shows
the live depth (median of the last 3 good hours) with the station and time, the 48-hour gain if it's larger than the
build's, and the build time its rating came from; the chart's gray line extends through the latest hour. Hourly
readings needing snow lighter than about 4% water are sensor spikes and are dropped. The modeled series lives only on the
published site (`data/area-depth.json`): each build reads the last one back from the site, adds today, and
fills up to 14 missing days from the SNODAS archive. `python -m skireport dashboard` writes
`site/data/latest.json` (the same scoring as the email, plus the rolling 48-hour projection). The page reads that
file; there is no server.

To turn it on: Settings > Pages > Build and deployment > Source: **GitHub Actions**, then Actions > dashboard >
Run workflow. The site is public, so the workflow never gets `BASE_LOCATION` and the data file has no drive times.
Instead, each visitor can set their own start point on the page. It's kept in their browser, and their browser
asks OpenStreetMap (Nominatim and OSRM) for the drive times. The email keeps using `BASE_LOCATION`.

Areas you don't drive straight to name where you park: `access_from` points at another area (the summits use
their winter sno-park), and `access` gives a trailhead's name and coordinates (Mt Jefferson uses Pamelia Lake).

The layers menu's Snow depth section has two more layers next to NOHRSC, each from one source and never blended with the others:

- **SNOWPACK model** (in the Snow depth section of the layers menu): SLF's SNOWPACK snow model, run on the same 30-arc-second grid (about 1 km) as
  the NOHRSC layer, at every cell whose ground is above 1,500 ft: about 234,000 cells (`skireport/snowpack.py`).
  Ground elevation comes from USGS 3DEP, fetched once into `skireport/data/dem-30s.npz`. Each cell runs on NOAA
  HRRR's hourly weather (3 km), with temperature moved from HRRR's terrain to the cell's own elevation at
  6.5°C per km: the last 36 hours, then the newest 48-hour HRRR run for the +48h view. Each cell's modeled
  snowpack is kept in `snowpack-state.json.gz` (in the Actions cache, too big for the site) and carried forward at
  the next build; a cell without one starts from that day's NOAA SNODAS depth and density, so its layering only
  reflects weather since then. Clicking the map shows the cell's depth, new snow, water content and surface type
  (`data/snowpack-cells.bin.gz`, loaded on the first click). A build runs SNOWPACK about 470,000 times (Now and
  +48h per cell), roughly 2 hours on GitHub's 4-core runner. The workflow compiles SNOWPACK and MeteoIO from SLF's
  repositories at pinned commits and caches them.
- **Only one snow depth layer shows at a time:** the Snow depth section uses radio buttons; clicking the selected one again hides it.

Each build scores the NOHRSC and SNOWPACK layers against SNOTEL (`skireport/verify.py`). It saves both layers'
depth at every SNOTEL station's grid cell in the box, for Now and +48h, under the date each value is for
(`data/depth-scores.json`, carried between builds like the trip report cache). A later build scores each saved
value once the station reports for that date. The depth legend shows the shown layer's average miss and bias over the
last 14 days for the view on screen. SNODAS is nudged toward SNOTEL every day, so the NOHRSC Now score flatters it;
the +48h scores and SNOWPACK's are a fair comparison.
- **Synoptic stations** (in the Snow depth section): the latest snow depth, temperature and wind from every active station in the
  box that reports snow depth (SNOTEL, NWAC, highway and other networks), from Synoptic Data. Observations only, so
  the +48h view shows the same readings. Built only when `SYNOPTIC_TOKEN` is set.

Every weather value on a place's page names its source.

`site/data/webcams.json` is the webcam list with coordinates. Edit it by hand to add or move a camera. A place's
webcams are listed nearest first.

Each place's page also shows, where available:

- **Grooming** (first on the page, wherever there are grooming links): when it was last groomed and the grooming report links. Only
  Nordic Pulse areas publish a readable last-groomed date. Other nordic sources (Teacup, Meadows Nordic, Hoodoo
  Nordic, WA Sno-Park pages) are links, set per area in `grooming_links` in `skireport/areas.yaml`. Snowmobile club
  reports are left out: they're updated irregularly.
- **Weather:** the NWS hourly forecast link, the nearest NWAC mountain station within 12 km (Timberline, Meadows, Skibowl, Paradise, Camp Muir;
  `skireport/sources/nwac.py`, read from each station page, skipped if the page changes), the day's highest
  freezing level (the highest point, 6 AM to 6 PM, where the GFS temperature profile crosses 0°C, or "below" its
  lowest level, about 1,500-2,000 ft; the same on summit day cards), and, March through June, corn timing:
  after a refreeze to 30°F or colder, when the snow at the area's elevation warms past freezing and freezes again.
- **Avalanche:** the forecast plus a link to the center's field observations (their data needs an account).
- **Access:** live road status from the Deschutes National Forest road table (FR 16 to Three Creek, Paulina
  Lake Rd, Cascade Lakes Hwy), published seasonal gate dates (FR 3512 to Cloud Cap, FR 83 past Marble Mountain;
  `skireport/sources/gates.py`), the road checkpoints and the Sno-Park permit. No agency publishes Sno-Park
  plowing status.


Summits (and the Muir Snowfield) have a Trip reports section, set by each area's `trips` block in
`skireport/areas.yaml` (`skireport/sources/trips.py`):

- **Turns All Year:** the 3 newest report titles whose title names the peak or one of its routes (`terms`), from
  the newest 30 reports in each of the area's regions (`tay_regions`). Only the title, date and link are kept.
  Only this season's reports (since October 1) count. Posts titled as a proposal or a for-sale ad are skipped;
  anything else that names the peak is shown.
- **Mountain Project:** for each listed route, how many ticks were logged in the last 30 days and the latest date.
  No names or notes are kept. Mountain Project asks crawlers to wait a minute between requests, so each build
  refreshes the 4 stalest routes and keeps the rest from the last build (`data/trips.json` on the site).
- **Peakbagger:** a link to the peak's ascent list. Peakbagger blocks automated requests, so nothing is read
  from it.

## Local use

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m skireport thursday --dry-run --out out/email.html
.venv/bin/python -m unittest discover -s tests -t .
.venv/bin/python -m skireport dashboard && python3 -m http.server 8765 --directory site
```

## Adding or changing areas

Areas live in `skireport/areas.yaml`, grouped by zone, with:
- coordinates and elevation in feet
- kind: `nordic`, `downhill` or `backcountry`
- webcam links for the zone

Resort and grooming adapters are keyed by area id in `skireport/sources/resorts.py` and
`skireport/sources/nordic.py`.
