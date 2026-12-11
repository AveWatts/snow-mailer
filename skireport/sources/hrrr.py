"""HRRR hourly surface weather at a set of points, subset through the NOMADS grib filter: the recent hourly runs'
first forecast hour as the observed-weather stand-in, and the newest 48-hour run ahead. NOMADS keeps today's and
yesterday's runs only."""
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import eccodes
import numpy as np
from scipy.spatial import cKDTree

from .. import http
from ..config import NBM_BOX
from .nbm import _get, _messages

log = logging.getLogger(__name__)
FILTER = "https://nomads.ncep.noaa.gov/cgi-bin/filter_hrrr_2d.pl"
IDX = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/hrrr/prod/hrrr.{d:%Y%m%d}/conus/hrrr.t{d:%H}z.wrfsfcf{h:02d}.grib2.idx"
VARS = ("TMP", "RH", "UGRD", "VGRD", "DSWRF", "DLWRF", "APCP", "HGT")
LEVELS = ("2_m_above_ground", "10_m_above_ground", "surface")
FIELDS = {("2t", "heightAboveGround"): "ta_k", ("2r", "heightAboveGround"): "rh", ("10u", "heightAboveGround"): "u",
          ("10v", "heightAboveGround"): "v", ("sdswrf", "surface"): "iswr", ("sdlwrf", "surface"): "ilwr",
          ("tp", "surface"): "psum", ("orog", "surface"): "hgt_m"}
WEATHER = ("ta_k", "rh", "u", "v", "iswr", "ilwr", "psum")
LONG_RUN_HOURS = 48
HISTORY_HOURS = 36


class Series:
    """Hourly HRRR values: times (UTC, ascending) and {field: array [time, HRRR cell]}, each HRRR cell's terrain
    height in m, `cells`, the HRRR grid indices used, and `col`, the position in `cells` under each requested point.
    Points in one HRRR cell share its weather."""

    def __init__(self, times, fields, hgt_m, cells, col):
        self.times, self.fields, self.hgt_m, self.cells, self.col = times, fields, hgt_m, cells, col

    def after(self, when):
        keep = [i for i, t in enumerate(self.times) if t > when]
        return Series([self.times[i] for i in keep], {k: v[keep] for k, v in self.fields.items()}, self.hgt_m,
                      self.cells, self.col)

    def join(self, other):
        times = self.times + [t for t in other.times if not self.times or t > self.times[-1]]
        extra = len(times) - len(self.times)
        if not extra:
            return self
        fields = {k: np.concatenate([self.fields[k], other.fields[k][len(other.times) - extra:]]) for k in self.fields}
        return Series(times, fields, self.hgt_m, self.cells, self.col)


def _published(run, hour):
    try:
        http.get(IDX.format(d=run, h=hour))
        return True
    except Exception:
        return False


def _download(run, hour):
    params = {"dir": f"/hrrr.{run:%Y%m%d}/conus", "file": f"hrrr.t{run:%H}z.wrfsfcf{hour:02d}.grib2", "subregion": "",
              **NBM_BOX}
    params.update({f"var_{v}": "on" for v in VARS})
    params.update({f"lev_{l}": "on" for l in LEVELS})
    return http.get(FILTER, params=params, timeout=120).content


def _nearest(h, points):
    """(HRRR grid indices used, the position in that list of each point's nearest HRRR cell)."""
    lat = eccodes.codes_get_array(h, "latitudes")
    lon = eccodes.codes_get_array(h, "longitudes")
    lon = np.where(lon > 180, lon - 360, lon)
    pts = np.asarray(points, float)
    k = np.cos(np.radians(pts[:, 0].mean()))
    _, idx = cKDTree(np.c_[lat, lon * k]).query(np.c_[pts[:, 0], pts[:, 1] * k])
    return np.unique(idx, return_inverse=True)


def _fetch(jobs, points, like=None, workers=4):
    """Series for (run, forecast hour) jobs at points [(lat, lon)], on `like`'s HRRR cells when given, so the two
    series line up. Precipitation is each hour's accumulation."""
    def get(job):
        try:
            return job[0] + timedelta(hours=job[1]), _download(*job)
        except Exception as e:
            log.info("HRRR %s f%02d skipped: %s", job[0], job[1], e)
            return None

    # NOMADS occasionally lacks an hour; SNOWPACK fills gaps of a few hours, so a missing one is skipped.
    with ThreadPoolExecutor(workers) as pool:
        blobs = [b for b in pool.map(get, jobs) if b]
    if len(blobs) < len(jobs) * 0.8:
        raise RuntimeError(f"HRRR: only {len(blobs)} of {len(jobs)} hours available")
    cells, col = (like.cells, like.col) if like else (None, None)
    rows, hgt = {}, like.hgt_m if like else None
    for when, blob in sorted(blobs, key=lambda b: b[0]):
        row = {}
        for h in _messages(blob):
            field = FIELDS.get((_get(h, "shortName"), _get(h, "typeOfLevel")))
            if not field or (field == "psum" and _get(h, "endStep", 0) - _get(h, "startStep", 0) != 1):
                continue
            if cells is None:
                cells, col = _nearest(h, points)
            row[field] = eccodes.codes_get_values(h)[cells].astype(np.float32)
        if "hgt_m" in row and hgt is None:
            hgt = row["hgt_m"]
        if all(k in row for k in WEATHER):
            rows[when] = row
    times = sorted(rows)
    fields = {k: np.array([rows[t][k] for t in times]) for k in WEATHER}
    return Series(times, fields, hgt, cells, col)


def history(now, points):
    """Up to HISTORY_HOURS hours to the newest published hour: each hourly run's 1-hour forecast. NOMADS keeps only
    today's and yesterday's (UTC) runs, so shortly after midnight UTC the window starts at yesterday's 00Z."""
    base = now.replace(minute=0, second=0, microsecond=0)
    newest = next((base - timedelta(hours=b) for b in range(0, 4) if _published(base - timedelta(hours=b), 1)), None)
    if newest is None:
        raise RuntimeError("no HRRR run published in the last 3 hours")
    oldest_kept = newest.replace(hour=0) - timedelta(days=1)
    runs = [newest - timedelta(hours=b) for b in range(HISTORY_HOURS)]
    return _fetch([(r, 1) for r in runs if r >= oldest_kept], points)


def forecast(now, history_series, points, hours=LONG_RUN_HOURS):
    """(run, Series) of the hours after history_series ends to `hours` past now, on its HRRR cells, from the newest
    6-hourly run that reaches 48 hours."""
    base = now.replace(minute=0, second=0, microsecond=0)
    run = next((r for r in (base - timedelta(hours=b) for b in range(0, 19))
                if r.hour % 6 == 0 and _published(r, LONG_RUN_HOURS)), None)
    if run is None:
        raise RuntimeError("no 48-hour HRRR run published in the last 18 hours")
    end, after = now + timedelta(hours=hours), history_series.times[-1]
    jobs = [(run, h) for h in range(1, LONG_RUN_HOURS + 1) if after < run + timedelta(hours=h) <= end]
    return run, _fetch(jobs, points, history_series)
