"""The dashboard's data file: the Thursday model plus a rolling projection, as plain JSON.

Drive times are left out on purpose: the site is public and they would reveal BASE_LOCATION."""
import gzip
import json
import logging
import os
import re
import shutil
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import numpy as np

from . import depthmap, http, report, scoring, snowpack, verify
from .config import GOOD_DEPTH_IN, NBM_BOX, SKIABLE_DEPTH_IN
from .sources import dem, gates, hrrr, nwac, snodas, snotel, synoptic, trips

log = logging.getLogger(__name__)
HORIZON_HOURS = 48
DEPTH_IMAGE = "depth-48h.png"
SERIES_FILE = "area-depth.json"
LEGACY_SERIES_FILE = "summit-depth.json"
TRIPS_FILE = "trips.json"
SNOWPACK_FILE = "snowpack.json"
SNOWPACK_STATE = Path(os.environ.get("SNOWPACK_STATE", "snowpack-state.json.gz"))
SNOWPACK_CELLS = "snowpack-cells.bin.gz"
SNOWPACK_IMAGES = {"now": "snowpack-now.png", "ahead": "snowpack-48h.png"}
SYNOPTIC_FILE = "synoptic.json"
SCORES_FILE = "depth-scores.json"
BACKFILL_DAYS = 14


def _rated(r):
    return {"value": r.value, "confidence": r.confidence,
            **({"note": scoring.ROAD_CLOSED} if scoring.ROAD_CLOSED in r.basis else {})}


def _iso(d):
    return d.isoformat() if d else None


def _now(r):
    return {
        "status": _rated(r["status"]), "score": r["score"], "condition": _rated(r["condition"]),
        "depth_in": r["depth_in"], "depth_source": r["depth_source"], "fresh_in": r["new_2d_in"],
        "new_7d_in": r["new_7d_in"], "new_snow_source": r["new_snow_source"],
        "new_week_source": r["new_week_source"], "snow_level": r["snow_level_now"], "temp": r["temp_now"],
    }


def _ahead(r):
    a = r["ahead"]
    if not a:
        return None
    return {
        "status": _rated(a["status"]), "score": a["score"], "condition": _rated(a["condition"]),
        "depth_in": a["depth_in"], "depth_change_in": a["depth_change_in"], "fresh_in": a["fresh_in"],
        "rain_in": a["rain_in"], "nws_snow_in": a["nws_snow_in"], "snow_level": a["snow_level"], "temp": a["temp"],
    }


SUMMIT_KEYS = ("good", "outside", "on_route", "confidence", "label", "wind_mph", "gust_mph", "wind_from",
               "temp_lo_f", "temp_hi_f", "chill_f", "freezing_level_ft", "freezing_below_ft", "precip_pct", "precip_in", "thunder_pct", "in_cloud", "refroze",
               "loading_in", "avalanche_text")


def _summit_windows(r):
    if not r["summit_windows"]:
        return None
    return [w and {k: w[k] for k in SUMMIT_KEYS} | {"date": w["date"].isoformat()} for w in r["summit_windows"]]


def _best(areas, view):
    out = {}
    for kind in report.KINDS:
        cands = []
        for a in areas:
            v = a[view]
            if a["kind"] != kind or not v or v["depth_in"] is None:
                continue
            tier = scoring.tier(scoring.Rated(v["status"]["value"], v["status"]["confidence"]))
            if tier < 2:
                cands.append((tier, -report.ski_score(v["depth_in"], v["fresh_in"] or 0), a["id"]))
        out[kind] = [aid for *_, aid in sorted(cands)[:3]]
    return out


YOUTUBE_ID = re.compile(r"(?:youtube\.com/(?:watch\?v=|embed/)|youtu\.be/)([\w-]{11})")


def _with_preview(cam):
    """The cam plus a live-thumbnail URL when its stream is on YouTube (CamStreamer players wrap a YouTube
    stream, so their page is read once per build to find it)."""
    m = YOUTUBE_ID.search(cam["url"])
    if not m and "camstreamer.com/embed/" in cam["url"]:
        try:
            m = YOUTUBE_ID.search(http.get(cam["url"]).text)
        except Exception as e:
            log.info("no CamStreamer preview for %s: %s", cam["url"], e)
    return {**cam, "preview": f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault_live.jpg"} if m else cam


def season_start(today):
    return date(today.year if today.month >= 8 else today.year - 1, 10, 1)


def _round(coords):
    return [_round(c) for c in coords] if isinstance(coords[0], list) else [round(c, 4) for c in coords]


def _avalanche_zones(features):
    return [{
        "type": "Feature",
        "geometry": {"type": f["geometry"]["type"], "coordinates": _round(f["geometry"]["coordinates"])},
        "properties": {k: f["properties"].get(k) for k in ("name", "center_id", "danger_level", "color", "link")},
    } for f in features if f.get("geometry") and f["properties"].get("center_id") in report.FORECAST_CENTERS]


def _previous(out, *names):
    """A data file from the last build: a local copy, else the published site's."""
    site = os.environ.get("SITE_URL")
    for name in names:
        if (out / name).exists():
            return json.loads((out / name).read_text())
        if site:
            try:
                return http.get_json(f"{site.rstrip('/')}/data/{name}")
            except Exception as e:
                log.info("no published %s: %s", name, e)
    return {}


def trip_reports(areas, previous, today):
    """({area_id: trip report links and counts}, the Mountain Project cache to keep for the next build)."""
    configs = {a.id: a.trips for a in areas if a.trips}
    reports, fetched = [], set()
    for region in sorted({r for c in configs.values() for r in c["tay_regions"]}):
        try:
            reports += trips.tay_region(region)
            fetched.add(region)
        except Exception as e:
            log.info("Turns All Year region %s skipped: %s", region, e)
    routes = sorted({str(r["id"]) for c in configs.values() for r in c.get("mountain_project", [])})
    ticks = trips.refresh_ticks(routes, previous.get("mountain_project", {}), today)
    by_area = {aid: {
        "reports": [{**r, "date": r["date"].isoformat()}
                    for r in trips.reports_for(reports, c["terms"], season_start(today))]
        if fetched & set(c["tay_regions"]) else None,
        "reports_url": trips.tay_region_url(c["tay_regions"][0]),
        "mountain_project": [trips.route_summary(r, ticks.get(str(r["id"])), today)
                             for r in c.get("mountain_project", [])],
        "peakbagger": trips.peakbagger_url(c.get("peakbagger")),
    } for aid, c in configs.items()}
    return by_area, {"mountain_project": ticks}


def depth_series(previous, points, begin, last_day, grid):
    """{area_id: {date: inches or None}} of SNODAS depth since `begin`: the previous series, today's grid, and
    up to BACKFILL_DAYS days from the archive that some area is still missing, newest first."""
    series = {aid: {d: v for d, v in previous.get(aid, {}).items() if d >= begin.isoformat()} for aid in points}

    def add(day, g):
        for aid, v in snodas.sample(*g, points).items():
            series[aid][day.isoformat()] = v

    if grid:
        add(last_day, grid)
    days = [begin + timedelta(days=i) for i in range((last_day - begin).days + 1)]
    missing = [d for d in reversed(days) if any(d.isoformat() not in s for s in series.values())]
    for day in missing[:BACKFILL_DAYS]:
        try:
            add(day, snodas.day_grid(day, NBM_BOX))
        except Exception as e:
            log.info("SNODAS %s skipped: %s", day, e)
    return series


def _load_state():
    try:
        return json.loads(gzip.decompress(SNOWPACK_STATE.read_bytes())) if SNOWPACK_STATE.exists() else {}
    except Exception as e:
        log.warning("SNOWPACK state unreadable, starting over: %s", e)
        return {}


def _views(results, cells, shape):
    """{"now" | "ahead": (depth, new snow in 24 h, SWE in inches with NaN where not modeled, surface index into
    snowpack.SURFACES with 255 where not)} on the grid."""
    views = {}
    for k, view in enumerate(("now", "ahead")):
        values = [np.full(shape, np.nan) for _ in range(3)]
        kind = np.full(shape, 255, np.uint8)
        for cell in cells:
            out_ = (results.get(cell.id) or (None, None))[k]
            if out_:
                for grid, v in zip(values, out_[:3]):
                    if v is not None:
                        grid[cell.rc] = v
                kind[cell.rc] = out_[3]
        views[view] = (*values, kind)
    return views


def _cell_values(views):
    """One gzipped blob for the map: for now then +48h, depth, new snow and SWE as int16 tenths of an inch (-1 where
    not modeled), then the two surface types as uint8."""
    tenths = lambda a: np.where(np.isnan(a), -1, np.minimum(32767, np.round(a * 10))).astype("<i2")
    shorts = [tenths(a) for view in ("now", "ahead") for a in views[view][:3]]
    return gzip.compress(b"".join(a.tobytes() for a in shorts + [views["now"][3], views["ahead"][3]]))


def snowpack_layer(model, grid_day, grid):
    """({cell id: profile} to keep, the layer's data, {file name: bytes}, {view: (time, depth grid in inches)}) for
    the SNOWPACK grid, or Nones where SNOWPACK isn't installed. Cells without a usable profile from the last build
    start from SNODAS depth and SWE."""
    if not (shutil.which(snowpack.BIN) or Path(snowpack.BIN).is_file()):
        log.info("SNOWPACK not installed; skipping its layer")
        return None, None, None, None
    if not grid:
        raise RuntimeError("no SNODAS grid to place SNOWPACK cells on")
    now = model["generated"]
    depth_mm, lats, lons = grid
    elev = dem.elevation_m(lats, lons)
    rows, cols = np.nonzero(elev * 3.28084 >= snowpack.MIN_ELEV_FT)
    points = list(zip(lats[rows], lons[cols]))
    history = hrrr.history(now, points)
    run, ahead = hrrr.forecast(now, history, points)
    cells = [snowpack.Cell(f"{r}_{c}", float(lats[r]), float(lons[c]), float(elev[r, c]), j, (int(r), int(c)))
             for j, (r, c) in enumerate(zip(rows, cols))]
    previous = _load_state()
    fresh = [c for c in cells if snowpack.needs_start(previous.get(c.id), history.times[0])]
    start_depths = {}
    if fresh:
        swe_mm = snodas.day_grid(grid_day, NBM_BOX, snodas.SWE)[0]
        clean = lambda v: 0.0 if np.isnan(v) else float(v)
        start_depths = {c.id: (clean(depth_mm[c.rc]) / 1000, clean(swe_mm[c.rc])) for c in fresh}
    states, results, failed = snowpack.run_grid(cells, previous, history, ahead, now + timedelta(hours=HORIZON_HOURS),
                                                start_depths)
    if not results:
        raise RuntimeError(f"SNOWPACK ran in none of {len(cells)} cells")
    if len(failed) > len(cells) / 10:
        model["errors"].append(f"SNOWPACK model ({len(failed)} of {len(cells)} cells)")
    shape = (len(lats), len(lons))
    ahead_time = min(now + timedelta(hours=HORIZON_HOURS), (ahead.times or history.times)[-1])
    views = _views(results, cells, shape)
    files, bounds = {SNOWPACK_CELLS: _cell_values(views)}, None
    for view in views:
        files[SNOWPACK_IMAGES[view]], bounds = depthmap.render(views[view][0], lats, lons)
    grids = {"now": (history.times[-1], views["now"][0]), "ahead": (ahead_time, views["ahead"][0])}
    sinces = [s["since"] for s in states.values()]
    return {**previous, **states}, {
        "generated": _iso(now), "hrrr_through": _iso(history.times[-1]), "hrrr_run": _iso(run),
        "ahead_time": _iso(ahead_time),
        "since": min(sinces) if sinces else None, "res": float(lats[0] - lats[1]),
        "north": float(lats[0]), "west": float(lons[0]), "rows": shape[0], "cols": shape[1],
        "min_elev_ft": snowpack.MIN_ELEV_FT, "cells": len(results), "bounds": bounds, "images": SNOWPACK_IMAGES,
        "values": SNOWPACK_CELLS, "surfaces": snowpack.SURFACES,
    }, files, grids


def depth_scores(model, out, today, grid_day, grid, snowpack_grids):
    """The scores file: this build's NOHRSC and SNOWPACK depths at every SNOTEL station in the box, for now and +48h,
    added to the last build's, with each scored once SNOTEL has reported for its date."""
    if not grid:
        raise RuntimeError("no SNODAS grid")
    depth_mm, lats, lons = grid
    # SNODAS's daily grid is for 06Z.
    grids = {("nohrsc", "now"): (datetime.combine(grid_day, time(6), timezone.utc), depth_mm / 25.4)}
    if model["nbm_sums"] and model["ahead_until"]:
        grids[("nohrsc", "ahead")] = (model["ahead_until"], depthmap.project(depth_mm, lats, lons, model["nbm_sums"]))
    for view, (when, depth) in (snowpack_grids or {}).items():
        grids[("snowpack", view)] = (when, depth)
    stations = [s for s in snotel.stations()
                if NBM_BOX["bottomlat"] <= s.lat <= NBM_BOX["toplat"] and NBM_BOX["leftlon"] <= s.lon <= NBM_BOX["rightlon"]]
    new = verify.at_stations(stations, lats, lons, grids, today)
    previous = _previous(out, SCORES_FILE)
    # Only the dates still waiting to be scored, in small batches: SNOTEL's service times out on big requests.
    waiting = [p["valid"] for p in (*(previous.get("pending") or {}).values(), *new)]
    begin = max(date.fromisoformat(min(waiting)), today - timedelta(days=verify.KEEP_DAYS)) if waiting else today
    season = snotel.season_depth({s.triplet for s in stations}, begin, today, batch=25)
    measured = {t: dict(rows) for t, rows in season.items()}
    return verify.update(previous, new, measured, today)


def synoptic_layer(model):
    """The station layer's data, or None without a SYNOPTIC_TOKEN."""
    if not os.environ.get("SYNOPTIC_TOKEN"):
        log.info("SYNOPTIC_TOKEN not set; skipping the station layer")
        return None
    return {"generated": _iso(model["generated"]), "stations": synoptic.latest()}


def build(out=Path("site/data")):
    model = report.build_thursday(horizon_hours=HORIZON_HOURS)
    today = model["generated_local"].date()
    begin = season_start(today)
    triplets = {r["station_triplet"] for r in model["rows"].values() if r["station_triplet"]}
    try:
        series = snotel.season_depth(triplets, begin, today) if triplets else {}
    except Exception as e:
        log.warning("SNOTEL season depth failed: %s", e)
        model["errors"].append("SNOTEL season depth")
        series = {}
    grid_day, grid = None, None
    try:
        grid_day, *grid = snodas.depth(today, NBM_BOX)
    except Exception as e:
        log.warning("SNODAS failed: %s", e)
        model["errors"].append("SNODAS snow depth")
    depth_map, image = None, None
    if grid and model["nbm_sums"]:
        try:
            image, bounds = depthmap.build(*grid, model["nbm_sums"])
            depth_map = {"image": DEPTH_IMAGE, "bounds": bounds, "snodas_date": grid_day.isoformat()}
        except Exception as e:
            log.warning("projected depth map failed: %s", e)
            model["errors"].append("+48h snow depth map")
    points = {aid: (r["area"].lat, r["area"].lon) for aid, r in model["rows"].items()}
    area_depth = depth_series(_previous(out, SERIES_FILE, LEGACY_SERIES_FILE), points, begin, grid_day or today, grid)
    trip_links, trip_cache = trip_reports([r["area"] for r in model["rows"].values()],
                                          _previous(out, TRIPS_FILE), today)
    station_of = {aid: nwac.nearest(r["area"].lat, r["area"].lon) for aid, r in model["rows"].items()}
    readings = nwac.latest(sorted({s for s in station_of.values() if s}))
    access_roads = gates.status(list(model["rows"]), today)
    layers = {}
    try:
        layers["state"], layers["snowpack"], layers["files"], layers["grids"] = snowpack_layer(model, grid_day, grid)
    except Exception as e:
        log.warning("SNOWPACK layer failed: %s", e)
        model["errors"].append("SNOWPACK model")
    try:
        layers["scores"] = depth_scores(model, out, today, grid_day, grid, layers.get("grids"))
    except Exception as e:
        log.warning("depth scores failed: %s", e)
        model["errors"].append("SNOTEL depth scores")
    try:
        layers["synoptic"] = synoptic_layer(model)
    except Exception as e:
        log.warning("Synoptic stations failed: %s", e)
        model["errors"].append("Synoptic stations")
    areas = []
    for z in model["zones"]:
        for r in z["rows"]:
            a = r["area"]
            areas.append({
                "id": a.id, "name": a.name, "kind": a.kind, "zone": z["zone"].id,
                "lat": a.lat, "lon": a.lon, "elev_ft": a.elev_ft,
                "access": vars(r["access"]) if r["access"] else None,
                "resort_url": (r["resort"] or {}).get("url"),
                "grooming_url": (r["grooming"] or {}).get("url"),
                "groomed_at": _iso((r["grooming"] or {}).get("groomed_at")),
                "grooming_links": a.grooming_links,
                "avalanche": r["avalanche"], "permanent_snowfield": a.permanent_snowfield,
                "station": {"triplet": r["station_triplet"], "name": r["station"], "km": r["station_km"],
                            "elev_ft": r["station_elev_ft"]} if r["station_triplet"] else None,
                "now": _now(r), "ahead": _ahead(r), "trips": trip_links.get(a.id), "thaw": r["thaw"],
                "mountain_station": readings.get(station_of[a.id]),
                "access_roads": access_roads.get(a.id, []),
                "climb": a.climb, "summit_windows": _summit_windows(r),
            })
    zones = [{
        "id": z["zone"].id, "name": z["zone"].name, "state": z["zone"].state,
        "road_link": z["zone"].road_link, "permit": z["permit"],
        "avalanche": z["avalanche"], "unforecast": z["unforecast"],
        "roads": z["roads"], "webcams": [_with_preview(c) for c in z["zone"].webcams],
    } for z in model["zones"]]
    return image, trip_cache, layers, {
        "generated": _iso(model["generated_local"]), "nbm_run": _iso(model["nbm_run"]),
        "horizon_hours": HORIZON_HOURS, "ahead_until": _iso(model["ahead_until"]),
        "skiable_depth": SKIABLE_DEPTH_IN, "good_depth": GOOD_DEPTH_IN,
        "zones": zones, "areas": areas, "season_start": begin.isoformat(),
        "station_depth": {t: series.get(t, []) for t in triplets},
        "avalanche_zones": _avalanche_zones(model["avalanche_zones"]),
        "depth_map_ahead": depth_map,
        "area_depth": area_depth,
        "best": {"now": _best(areas, "now"), "ahead": _best(areas, "ahead")},
        "layers": [k for k in ("snowpack", "synoptic") if layers.get(k)],
        "depth_scores": (layers.get("scores") or {}).get("summary"),
        "errors": [e for e in model["errors"] if e not in ("base location", "drive times")],
    }


def write(path):
    """The data file at `path`, plus the projected depth image, the depth series and the trip cache next to it."""
    out = Path(path).parent
    out.mkdir(parents=True, exist_ok=True)
    image, trip_cache, layers, data = build(out)
    if layers.get("scores"):
        (out / SCORES_FILE).write_text(json.dumps(layers["scores"], separators=(",", ":")))
    for name, key in ((SNOWPACK_FILE, "snowpack"), (SYNOPTIC_FILE, "synoptic")):
        if layers.get(key):
            (out / name).write_text(json.dumps(layers[key], separators=(",", ":")))
        elif key == "synoptic":
            (out / name).unlink(missing_ok=True)
    if layers.get("state"):
        SNOWPACK_STATE.write_bytes(gzip.compress(json.dumps(layers["state"]).encode()))
    for name, blob in (layers.get("files") or {}).items():
        (out / name).write_bytes(blob)
    (out / TRIPS_FILE).write_text(json.dumps(trip_cache, separators=(",", ":")))
    (out / DEPTH_IMAGE).unlink(missing_ok=True)
    if image:
        (out / DEPTH_IMAGE).write_bytes(image)
    (out / SERIES_FILE).write_text(json.dumps(data["area_depth"], separators=(",", ":")))
    (out / LEGACY_SERIES_FILE).unlink(missing_ok=True)
    Path(path).write_text(json.dumps(data, default=str, separators=(",", ":")))
