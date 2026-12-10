"""Summit weather windows: each climb day's summit weather and avalanche data, and whether every value is within
the good-window thresholds in config. Nothing here rules a day out; a missing avalanche rating never counts."""
from datetime import datetime, time, timedelta

from . import scoring
from .config import (SUMMIT_AVALANCHE_MAX, SUMMIT_CHILL_F, SUMMIT_CLOUD_RH, SUMMIT_CLOUD_SKY_PCT, SUMMIT_DAY_HOURS, SUMMIT_GUST_MPH,
                     SUMMIT_LEAD_FACTOR, SUMMIT_LOADING_IN, SUMMIT_PRECIP_IN, SUMMIT_PRECIP_PCT, SUMMIT_THUNDER_PCT,
                     SUMMIT_WIND_MPH)
from .sources import nws
from .sources.avalanche import LEVELS
from .sources.nwac import compass

ASPECT_WORDS = {"N": "north", "NE": "northeast", "E": "east", "SE": "southeast",
                "S": "south", "SW": "southwest", "W": "west", "NW": "northwest"}
KMH_TO_MPH = 0.621371
REFREEZE_HOURS = 8
NEAR_THRESHOLD_MPH = 3


def avalanche_text(info, day):
    if not info:
        return "No avy rating"
    text = f"{info['rating']} {info['for_day']:%a}"
    return text if info["issued"] else f"{text}, {day:%a} not issued"


def wind_chill(temp_f, wind_mph):
    if wind_mph < 3 or temp_f > 50:
        return temp_f
    v = wind_mph ** 0.16
    return 35.74 + 0.6215 * temp_f - 35.75 * v + 0.4275 * temp_f * v


def daytime(day, tz):
    midnight = datetime.combine(day, time(0), tz)
    return midnight + timedelta(hours=SUMMIT_DAY_HOURS[0]), midnight + timedelta(hours=SUMMIT_DAY_HOURS[1])


def freezing(values):
    """(highest freezing level, None) over GFS steps, or (None, lowest level's height) when every step is below
    freezing all the way down; heights in ft, to the nearest 100."""
    crossings = [v["freezing_ft"] for v in values if v.get("freezing_ft") is not None]
    below = [v["below_ft"] for v in values if v.get("below_ft") is not None]
    if crossings:
        return round(max(crossings), -2), None
    return None, round(max(below), -2) if below and len(below) == len(values) else None


def avalanche_day(avy, day):
    """(level, date the rating was issued for) above treeline on `day`: that day's rating, else the last issued
    day's rating as the baseline, else None."""
    upper = (avy or {}).get("upper") or {}
    if day in upper:
        return upper[day], day
    earlier = [d for d in upper if d < day]
    return (upper[max(earlier)], max(earlier)) if earlier else (None, None)


def route_problems(avy, aspects):
    out = []
    for p in (avy or {}).get("problems", []):
        hit = [a for a in aspects if f"{ASPECT_WORDS[a]} upper" in p["location"]]
        if hit:
            out.append(f"{p['name']} on {'/'.join(hit)} aspects")
    return out


def avalanche_info(avy, day, routes):
    """The above-treeline rating for `day` and, per route, the problems listed on its aspects."""
    level, issued_for = avalanche_day(avy, day)
    if not level:
        return None
    return {"level": level, "rating": LEVELS[level], "for_day": issued_for, "issued": issued_for == day,
            "on_route": [{"route": r["route"], "problems": route_problems(avy, r.get("aspects", []))} for r in routes]}


def day_window(day, routes, now, tz, gfs_series, nws_props, avy, loading_in, today):
    """The summit's weather over the rest of `day`'s daytime hours, or None once they are over or when they are
    beyond the forecast."""
    start, end = daytime(day, tz)
    if end <= now or not gfs_series or max(gfs_series) < end - timedelta(hours=3):
        return None
    spans = [(max(start, now), end)]
    steps = [(t, v) for t, v in sorted(gfs_series.items()) if any(a <= t <= b for a, b in spans)]
    if not steps:
        return None
    props = nws_props or {}
    hourly = lambda key: {h: v for a, b in spans for h, v in nws.hourly(props, key, a, b).items()}
    nws_wind, nws_gust, sky = hourly("windSpeed"), hourly("windGust"), hourly("skyCover")
    pops, thunder = hourly("probabilityOfPrecipitation"), hourly("probabilityOfThunder")

    def gust(t, v):
        if t not in nws_wind or t not in nws_gust:
            return None
        return v["wind_mph"] + max(0.0, nws_gust[t] - nws_wind[t]) * KMH_TO_MPH

    windiest = max(steps, key=lambda s: s[1]["wind_mph"])
    wind = round(windiest[1]["wind_mph"])
    gusts = [g for g in (gust(t, v) for t, v in steps) if g is not None]
    gust_mph = round(max(max(gusts), windiest[1]["wind_mph"])) if gusts else None
    chill = round(min(wind_chill(v["temp_f"], v["wind_mph"]) for _, v in steps))
    pop = round(max(pops.values())) if pops else None
    qpf = round(sum(nws.precip_in(props, a, b) for a, b in spans), 2) if nws_props else None
    thunder_pct = round(max(thunder.values())) if thunder else None
    clouded = [v["rh"] >= SUMMIT_CLOUD_RH and sky.get(t, 100) >= SUMMIT_CLOUD_SKY_PCT for t, v in steps]
    in_cloud = sum(clouded) * 2 >= len(clouded)
    night = [v["temp_f"] for t, v in gfs_series.items()
             if start - timedelta(hours=REFREEZE_HOURS) <= t <= start]
    refroze = None if not night else min(night) <= 32
    avy_info = avalanche_info(avy, day, routes)

    outside = [label for miss, label in (
        (avy_info and avy_info["level"] > SUMMIT_AVALANCHE_MAX, f"{avy_info and avy_info['rating']} avalanche danger"),
        ((thunder_pct or 0) > SUMMIT_THUNDER_PCT, f"Thunder {thunder_pct}%"),
        (wind > SUMMIT_WIND_MPH, f"Wind {wind} mph"),
        ((gust_mph or 0) > SUMMIT_GUST_MPH, f"Gusts {gust_mph} mph"),
        ((pop or 0) > SUMMIT_PRECIP_PCT, f"Precip {pop}%"),
        ((qpf or 0) > SUMMIT_PRECIP_IN, f"Precip {qpf} in"),
        (chill < SUMMIT_CHILL_F, f"Wind chill {chill}°F"),
        (in_cloud, "Summit in cloud"),
        (refroze is False, "No refreeze"),
        ((loading_in or 0) >= SUMMIT_LOADING_IN, f"Fresh snow {loading_in:.0f} in" if loading_in else ""),
    ) if miss]
    near = any(v is not None and abs(v - lim) <= NEAR_THRESHOLD_MPH
               for v, lim in ((wind, SUMMIT_WIND_MPH), (gust_mph, SUMMIT_GUST_MPH)))
    conf = 0.9 * SUMMIT_LEAD_FACTOR ** max(0, (day - today).days) * (1 if nws_props else 0.8) * (0.85 if near else 1)
    temps = [v["temp_f"] for _, v in steps]
    level, below = freezing([v for _, v in steps])
    return {
        "date": day, "good": not outside, "outside": outside, "label": f"{day:%a}",
        "avalanche_text": avalanche_text(avy_info, day),
        "on_route": avy_info["on_route"] if avy_info else [],
        "confidence": scoring.pct(conf),
        "wind_mph": wind, "gust_mph": gust_mph, "wind_from": compass(windiest[1]["wind_from_deg"]),
        "temp_lo_f": round(min(temps)), "temp_hi_f": round(max(temps)), "chill_f": chill,
        "freezing_level_ft": level, "freezing_below_ft": below,
        "precip_pct": pop, "precip_in": qpf, "thunder_pct": thunder_pct, "in_cloud": in_cloud, "refroze": refroze,
        "loading_in": loading_in, "avalanche": avy_info,
        "start": spans[0][0], "end": spans[-1][1],
    }


def windows(routes, days, now, tz, gfs_series, nws_props, avy, loading, today):
    return [day_window(d, routes, now, tz, gfs_series, nws_props, avy, loading.get(d), today) for d in days]
