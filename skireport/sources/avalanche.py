from datetime import datetime, timedelta

from .. import http
from ..geo import in_geometry

URL = "https://api.avalanche.org/v2/public/products/map-layer"
PRODUCT = "https://api.avalanche.org/v2/public/product"
CENTER_NAMES = {"COAA": "COAC"}
LEVELS = {1: "Low", 2: "Moderate", 3: "Considerable", 4: "High", 5: "Extreme"}


def forecast_zones():
    return http.get_json(URL)["features"]


def for_point(lat, lon, zones):
    for f in zones:
        if f.get("geometry") and in_geometry(lon, lat, f["geometry"]):
            p = f["properties"]
            level = p.get("danger_level")
            return {
                "center": p.get("center_id"),
                "center_name": CENTER_NAMES.get(p.get("center_id"), p.get("center_id")),
                "zone": p.get("name"),
                "zone_id": f.get("id"),
                "rating": LEVELS.get(level, "No rating"),
                "level": level,
                "link": p.get("link"),
                "off_season": bool(p.get("off_season")),
                "issued": p.get("start_date"),
                "valid_until": p.get("end_date"),
            }
    return None


def product(center, zone_id):
    return http.get_json(PRODUCT, params={"type": "forecast", "center_id": center, "zone_id": zone_id})


def detail(prod, tz):
    """Above-treeline danger by local date and the avalanche problems, from a zone's forecast product. A product
    is valid until its expiry, so "current" is the day that expiry falls in."""
    expires = prod.get("expires_time")
    if not expires:
        return {"upper": {}, "problems": []}
    current = (datetime.fromisoformat(expires).astimezone(tz) - timedelta(hours=1)).date()
    offset = {"current": 0, "tomorrow": 1}
    upper = {}
    for d in prod.get("danger") or []:
        level = d.get("upper")
        if d.get("valid_day") in offset and isinstance(level, int) and level > 0:
            upper[current + timedelta(days=offset[d["valid_day"]])] = level
    problems = [{"name": p.get("name"), "location": p.get("location") or []}
                for p in sorted(prod.get("forecast_avalanche_problems") or [], key=lambda p: p.get("rank") or 9)]
    return {"upper": upper, "problems": problems}
