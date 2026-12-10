"""GFS upper-air wind, temperature and humidity at each summit's height, subset through the NOMADS grib filter.

NWS and NBM grid cells sit well below the summits, so their winds read low at the top."""
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from .. import http
from ..config import NBM_BOX
from .nbm import Grid, _get, _messages

FILTER = "https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl"
IDX = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/gfs.{d:%Y%m%d}/{d:%H}/atmos/gfs.t{d:%H}z.pgrb2.0p25.f{h:03d}.idx"
VARS = ("HGT", "TMP", "RH", "UGRD", "VGRD")
LEVELS_MB = (950, 900, 850, 800, 750, 700, 650, 600, 550)
STEP_H = 3
FIELDS = {"gh": "z_m", "t": "t_k", "r": "rh", "u": "u", "v": "v"}


def _round3(h):
    return int(math.ceil(h / STEP_H) * STEP_H)


def latest_run(now, max_hour):
    """Newest 6-hourly run whose file out to max_hour hours from now is published."""
    base = now.replace(minute=0, second=0, microsecond=0)
    for back in range(0, 37):
        run = base - timedelta(hours=back)
        if run.hour % 6 or now - run < timedelta(hours=3):
            continue
        try:
            http.get(IDX.format(d=run, h=_round3(max_hour + (now - run).total_seconds() / 3600)))
            return run
        except Exception:
            continue
    raise RuntimeError("no complete GFS run found in the last 36 hours")


def hours_to(run, when):
    return _round3((when - run).total_seconds() / 3600)


def _download(run, hour):
    params = {"dir": f"/gfs.{run:%Y%m%d}/{run:%H}/atmos", "file": f"gfs.t{run:%H}z.pgrb2.0p25.f{hour:03d}",
              "subregion": "", **NBM_BOX}
    params.update({f"var_{v}": "on" for v in VARS})
    params.update({f"lev_{mb}_mb": "on" for mb in LEVELS_MB})
    return http.get(FILTER, params=params, timeout=120).content


def at_height(levels, z_m):
    """Linear interpolation of one time step's pressure levels [{z_m, t_k, rh, u, v}] to height z_m, clamped to
    the highest and lowest level."""
    levels = sorted((l for l in levels if l.get("z_m") is not None), key=lambda l: l["z_m"])
    if not levels:
        return None
    if z_m <= levels[0]["z_m"]:
        a = b = levels[0]
    elif z_m >= levels[-1]["z_m"]:
        a = b = levels[-1]
    else:
        a, b = next((x, y) for x, y in zip(levels, levels[1:]) if x["z_m"] <= z_m <= y["z_m"])
    w = 0 if a is b else (z_m - a["z_m"]) / (b["z_m"] - a["z_m"])
    mix = {k: a[k] + (b[k] - a[k]) * w for k in ("t_k", "rh", "u", "v") if k in a and k in b}
    if len(mix) < 4:
        return None
    return {
        "wind_mph": math.hypot(mix["u"], mix["v"]) * 2.23694,
        "wind_from_deg": (math.degrees(math.atan2(-mix["u"], -mix["v"])) + 360) % 360,
        "temp_f": (mix["t_k"] - 273.15) * 9 / 5 + 32,
        "rh": mix["rh"],
    }


def freezing_ft(levels):
    """Highest height (ft) where the profile crosses 0°C, or None when it doesn't within the fetched levels."""
    levels = sorted((l for l in levels if l.get("z_m") is not None and l.get("t_k") is not None),
                    key=lambda l: l["z_m"], reverse=True)
    for hi, lo in zip(levels, levels[1:]):
        if hi["t_k"] <= 273.15 <= lo["t_k"] and lo["t_k"] != hi["t_k"]:
            z = hi["z_m"] + (lo["z_m"] - hi["z_m"]) * (273.15 - hi["t_k"]) / (lo["t_k"] - hi["t_k"])
            return z * 3.28084
    return None


def below_ft(levels):
    """Height (ft) of the lowest level when the whole profile is below 0°C, else None."""
    levels = [l for l in levels if l.get("z_m") is not None and l.get("t_k") is not None]
    if levels and all(l["t_k"] < 273.15 for l in levels):
        return min(l["z_m"] for l in levels) * 3.28084
    return None


def fetch(run, start_hour, end_hour, points, workers=4):
    """{point id: {UTC time: at_height(...)}} every STEP_H hours in [start_hour, end_hour]; points maps an id to
    (lat, lon, elevation in ft)."""
    hours = list(range(_round3(max(start_hour, 0)), end_hour + 1, STEP_H))
    with ThreadPoolExecutor(workers) as pool:
        blobs = list(pool.map(lambda h: (h, _download(run, h)), hours))
    grid, out = None, {pid: {} for pid in points}
    for hour, blob in blobs:
        profile = {pid: {} for pid in points}
        for h in _messages(blob):
            field = FIELDS.get(_get(h, "shortName"))
            if not field or _get(h, "typeOfLevel") != "isobaricInhPa":
                continue
            if grid is None:
                grid = Grid(h, {pid: p[:2] for pid, p in points.items()})
            mb = _get(h, "level")
            for pid, v in grid.sample(h).items():
                profile[pid].setdefault(mb, {})[field] = v
        when = run + timedelta(hours=hour)
        for pid, (_, _, elev_ft) in points.items():
            levels = list(profile[pid].values())
            v = at_height(levels, elev_ft / 3.28084)
            if v:
                out[pid][when] = v | {"freezing_ft": freezing_ft(levels), "below_ft": below_ft(levels)}
    return out
