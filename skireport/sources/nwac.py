"""Latest readings from NWAC mountain weather stations. The station pages carry their last day of hourly data
inside the page's script payload, so this reads that and fails soft if the layout changes."""
import json
import logging
import math
import re
import time

from .. import http

log = logging.getLogger(__name__)

PAGE = "https://nwac.us/weather/stations/{}"
_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', re.S)
COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
WANTED = ("air_temp", "wind_speed", "wind_gust", "wind_direction", "snow_depth", "snow_depth_24h")
STATIONS = {
    "timberline-base": (45.32997, -121.71133), "mt-hood-meadows": (45.33263, -121.66603),
    "skibowl-ski-area": (45.28857, -121.78275), "paradise": (46.7859, -121.7355), "camp-muir": (46.8352, -121.7322),
}
NEAR_KM = 12


def nearest(lat, lon):
    def km(p):
        dx = (p[1] - lon) * 111.3 * math.cos(math.radians(lat))
        return math.hypot(dx, (p[0] - lat) * 111.3)
    slug = min(STATIONS, key=lambda s: km(STATIONS[s]))
    return slug if km(STATIONS[slug]) <= NEAR_KM else None


def _plausible(v, lo, hi):
    return v if v is not None and lo <= v <= hi else None


def compass(deg):
    return None if deg is None else COMPASS[round(deg / 45) % 8]


def parse(page):
    """{"time": epoch ms, "values": {variable: (value, elevation ft)}} for the newest hour, or None."""
    blob = "".join(json.loads(f'"{c}"') for c in _PUSH.findall(page))
    i = blob.find('"tables":')
    if i < 0:
        return None
    start = i + len('"tables":')
    tables, _ = json.JSONDecoder().raw_decode(blob, start + len(blob[start:]) - len(blob[start:].lstrip()))
    table = tables.get("default") or {}
    cols = {c["key"]: c for c in table.get("columns", []) if c.get("variable") in WANTED}
    rows = sorted(table.get("rows", []), key=lambda r: r.get("timestamp", 0))
    if not rows or not cols:
        return None
    values = {}
    for row in reversed(rows):
        for key, col in cols.items():
            v = row.get("values", {}).get(key)
            if v is not None and col["variable"] not in values:
                values[col["variable"]] = (v, col.get("elevation"))
    return {"time": rows[-1]["timestamp"], "values": values}


def latest(slugs, pause_s=2):
    """{slug: summary} for each station page that could be read."""
    out = {}
    for i, slug in enumerate(slugs):
        if i:
            time.sleep(pause_s)
        try:
            got = parse(http.get(PAGE.format(slug)).text)
        except Exception as e:
            log.info("NWAC station %s skipped: %s", slug, e)
            continue
        if not got:
            continue
        v = got["values"]
        get = lambda k: v[k][0] if k in v else None
        out[slug] = {
            "url": PAGE.format(slug), "time": got["time"],
            "elev_ft": (v.get("air_temp") or v.get("snow_depth") or (None, None))[1],
            "temp_f": get("air_temp"), "wind_mph": get("wind_speed"), "gust_mph": get("wind_gust"),
            "wind_dir": compass(get("wind_direction")),
            "snow_24h_in": _plausible(get("snow_depth_24h"), 0, 60), "depth_in": _plausible(get("snow_depth"), 0, 600),
        }
    return out
