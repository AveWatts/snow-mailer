"""Latest observations from weather stations that report snow depth, from the Synoptic Data API (SNOTEL, NWAC,
RAWS, DOT and other networks in one feed). Needs SYNOPTIC_TOKEN; observations only, no forecast."""
import os
from datetime import datetime

import requests

from ..config import NBM_BOX, TIMEOUT, USER_AGENT

LATEST = "https://api.synopticdata.com/v2/stations/latest"
VARS = ("snow_depth", "air_temp", "wind_speed", "wind_gust", "wind_direction")
WITHIN_MIN = 360


def _value(obs, var):
    """(value, ISO time) of the station's first sensor for `var`, or (None, None)."""
    v = obs.get(f"{var}_value_1") or {}
    return v.get("value"), v.get("date_time")


def latest(token=None):
    """[station dict] for every active station in the box that reported snow depth in the last WITHIN_MIN minutes."""
    token = token or os.environ.get("SYNOPTIC_TOKEN")
    if not token:
        raise RuntimeError("SYNOPTIC_TOKEN is not set")
    # The token rides in the URL, which request errors and urllib3's retry warnings quote, so this one request
    # skips the retrying session and reports only the error type.
    try:
        r = requests.get(LATEST, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, params={
            "token": token, "bbox": f"{NBM_BOX['leftlon']},{NBM_BOX['bottomlat']},{NBM_BOX['rightlon']},{NBM_BOX['toplat']}",
            "vars": ",".join(VARS), "within": WITHIN_MIN, "units": "english,speed|mph", "status": "active", "complete": 1,
        })
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        raise RuntimeError(f"Synoptic request failed ({type(e).__name__})") from None
    summary = data.get("SUMMARY", {})
    if str(summary.get("RESPONSE_CODE")) not in ("1", "2"):
        raise RuntimeError(f"Synoptic: {summary.get('RESPONSE_MESSAGE')}")
    out = []
    for s in data.get("STATION", []):
        obs = s.get("OBSERVATIONS", {})
        depth, depth_at = _value(obs, "snow_depth")
        if depth is None or s.get("RESTRICTED"):
            continue
        num = lambda var: None if _value(obs, var)[0] is None else round(float(_value(obs, var)[0]), 1)
        out.append({
            "id": s["STID"], "name": s.get("NAME", "").title(), "network": s.get("SHORTNAME"),
            "lat": float(s["LATITUDE"]), "lon": float(s["LONGITUDE"]),
            "elev_ft": round(float(s["ELEVATION"])) if s.get("ELEVATION") else None,
            "snow_depth_in": round(float(depth), 1), "time": datetime.fromisoformat(depth_at).isoformat(),
            "air_temp_f": num("air_temp"), "wind_mph": num("wind_speed"), "gust_mph": num("wind_gust"),
            "wind_dir_deg": num("wind_direction"),
        })
    return out
