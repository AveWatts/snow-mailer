"""Scores the dashboard's snow depth layers, NOHRSC (SNODAS) and SNOWPACK, against SNOTEL's measured depth.

Each build saves both layers' depth at every SNOTEL station's grid cell, for now and +48h, under the date of the
SNOTEL reading nearest in time: SNOTEL's daily depth is the midnight reading, so a value for 4 PM is compared with
the next midnight's. A later build scores each saved value once the station has reported for that date. SNODAS is
nudged toward SNOTEL every day, so its "now" score is flattering; its +48h and SNOWPACK's scores are not."""
from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np

PACIFIC = ZoneInfo("America/Los_Angeles")

KEEP_DAYS = 45
WINDOW_DAYS = 14
MODELS = ("nohrsc", "snowpack")
VIEWS = ("now", "ahead")


def reading_date(when):
    """The date of the midnight SNOTEL reading nearest to `when`."""
    return (when.astimezone(PACIFIC) + timedelta(hours=12)).date()


def at_stations(stations, lats, lons, grids, made):
    """Saved values for each station: grids maps (model, view) to (time the values are for, depth grid in inches,
    rows north to south over lats by lons). Cells without a value are skipped."""
    out = []
    for s in stations:
        if not (lats[-1] <= s.lat <= lats[0] and lons[0] <= s.lon <= lons[-1]):
            continue
        r, c = int(np.argmin(abs(lats - s.lat))), int(np.argmin(abs(lons - s.lon)))
        for (model, view), (valid, grid) in grids.items():
            v = grid[r, c]
            if not np.isnan(v):
                out.append({"station": s.triplet, "model": model, "view": view, "valid": reading_date(valid).isoformat(),
                            "predicted": round(float(v), 1), "made": made.isoformat()})
    return out


def _key(p):
    return "|".join((p["station"], p["model"], p["view"], p["valid"]))


def update(previous, new, measured, today):
    """The scores file after this build: unscored values wait in "pending" (a later build's value for the same
    station, layer, view and date replaces an earlier one), values whose date the station has reported move to
    "scored", and anything older than KEEP_DAYS is dropped. measured is {triplet: {ISO date: inches}}."""
    oldest = (today - timedelta(days=KEEP_DAYS)).isoformat()
    pending = {k: p for k, p in (previous.get("pending") or {}).items() if p["valid"] >= oldest}
    pending.update({_key(p): p for p in new})
    scored = [s for s in previous.get("scored") or [] if s["valid"] >= oldest]
    done = {_key(s) for s in scored}
    for key, p in list(pending.items()):
        m = measured.get(p["station"], {}).get(p["valid"])
        if m is None or p["valid"] > today.isoformat():
            continue
        if key not in done:
            scored.append({**p, "measured": m})
        del pending[key]
    return {"pending": pending, "scored": scored, "summary": summary(scored, today)}


def summary(scored, today):
    """{model: {view: {"mae_in", "bias_in", "n"}}} over the last WINDOW_DAYS days, bias as predicted minus measured."""
    since = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    out = {}
    for model in MODELS:
        for view in VIEWS:
            errors = [s["predicted"] - s["measured"] for s in scored
                      if s["model"] == model and s["view"] == view and s["valid"] > since]
            out.setdefault(model, {})[view] = {
                "mae_in": round(float(np.mean(np.abs(errors))), 1) if errors else None,
                "bias_in": round(float(np.mean(errors)), 1) if errors else None,
                "n": len(errors),
            }
    return {"window_days": WINDOW_DAYS, "models": out}

