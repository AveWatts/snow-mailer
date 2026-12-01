"""Turn raw station and forecast data into the SnowState inputs the scoring rules use."""
from datetime import datetime, time, timedelta, timezone

from .scoring import SnowState
from .sources import nws
from .sources.nws import LAPSE_F_PER_FT

RAIN_MIN_IN = 0.2
ICE_RAIN_IN = 0.5
WARM_F = 34
FREEZE_F = 30
SNOW_DAY_MIN_IN = 1
STRONG_WIND_MPH = 30


def observed_history(obs, elev_gap_ft=0):
    """From one SNOTEL station's daily series: new snow and crust events since the last snowfall, with
    temperatures shifted to an area elev_gap_ft above the station."""
    depth = obs.series.get("SNWD", {})
    if not depth:
        return None
    days = sorted(depth)
    end = days[-1]
    tmax, tmin = obs.series.get("TMAX", {}), obs.series.get("TMIN", {})
    prec = dict(obs.precip_increments(10))

    new = {}
    last_snow = None
    for d in days[1:]:
        gain = depth[d] - depth.get(d - timedelta(days=1), depth[d])
        if gain >= SNOW_DAY_MIN_IN:
            new[d] = gain
            last_snow = d

    shift = -elev_gap_ft * LAPSE_F_PER_FT
    rain = thaw = refrozen = False
    rain_in, first_rain = 0.0, None
    for d in days:
        if last_snow and d <= last_snow:
            continue
        hi = tmax[d] + shift if tmax.get(d) is not None else None
        lo = tmin[d] + shift if tmin.get(d) is not None else None
        warm = hi is not None and hi >= WARM_F
        if warm and prec.get(d, 0) >= RAIN_MIN_IN:
            rain = True
            rain_in += prec[d]
            first_rain = first_rain or d
        if warm and lo is not None and lo <= FREEZE_F:
            thaw = True
        if first_rain and d > first_rain and lo is not None and lo <= FREEZE_F:
            refrozen = True

    return {
        "new_2d_in": sum(v for d, v in new.items() if d > end - timedelta(days=2)),
        "new_3d_in": sum(v for d, v in new.items() if d > end - timedelta(days=3)),
        "new_7d_in": sum(v for d, v in new.items() if d > end - timedelta(days=7)),
        "rain_since_snow": rain,
        "thaw_since_snow": thaw,
        "ice": rain_in >= ICE_RAIN_IN and refrozen,
        "last_date": end,
    }


def forecast_summary(steps, elev_ft, start_hour, end_hour):
    """Sum NBM 6-hour steps in (start_hour, end_hour]: snowfall, rain at the area's elevation,
    freeze-thaw and wind."""
    sel = [steps[h] for h in sorted(steps) if start_hour < h <= end_hour]
    snow = sum(s.get("asnow_in", 0) for s in sel)
    rain = sum(s.get("apcp_in", 0) for s in sel
               if s.get("snowlvl_ft") is not None and s["snowlvl_ft"] > elev_ft)
    temps = [s["t2m_c"] for s in sel if s.get("t2m_c") is not None]
    winds = [s["wind_mph"] for s in sel if s.get("wind_mph") is not None]
    levels = [s["snowlvl_ft"] for s in sel if s.get("snowlvl_ft") is not None and s.get("apcp_in", 0) >= 0.04]
    return {
        "snow_in": round(snow, 1),
        "rain_in": round(rain, 2),
        "thaw": bool(temps) and max(temps) > 1 and min(temps) < -1,
        "strong_wind": bool(winds) and max(winds) >= STRONG_WIND_MPH,
        "snow_level_min_ft": round(min(levels)) if levels else None,
        "snow_level_max_ft": round(max(levels)) if levels else None,
        "steps": sel,
    }


def snow_level_range(steps, start_hour, end_hour):
    """Lowest and highest NBM snow level in (start_hour, end_hour], whether or not precipitation falls."""
    levels = [steps[h]["snowlvl_ft"] for h in sorted(steps)
              if start_hour < h <= end_hour and steps[h].get("snowlvl_ft") is not None]
    return (round(min(levels)), round(max(levels))) if levels else (None, None)


def weekend_state(current: SnowState, pre, weekend):
    """Project the snowpack through Sunday: settle new snow by half, take 3 in of depth per inch of rain."""
    if current.depth_in is None:
        return None, None
    snow = pre["snow_in"] + weekend["snow_in"]
    rain = pre["rain_in"] + weekend["rain_in"]
    depth = max(0.0, current.depth_in + 0.5 * snow - 3 * rain)
    fresh = weekend["snow_in"] + pre["snow_in"]
    rain_after_snow = weekend["rain_in"] >= RAIN_MIN_IN or (pre["rain_in"] >= RAIN_MIN_IN and weekend["snow_in"] < 2)
    crusted = current.rain_since_snow or current.thaw_since_snow
    state = SnowState(
        depth_in=round(depth, 1),
        new_3d_in=fresh,
        new_7d_in=fresh + current.new_3d_in,
        rain_since_snow=rain_after_snow or (crusted and fresh < 2 and current.rain_since_snow),
        thaw_since_snow=weekend["thaw"] or (crusted and fresh < 2 and current.thaw_since_snow),
        ice=weekend["rain_in"] >= ICE_RAIN_IN or (fresh < 2 and (current.ice or rain >= ICE_RAIN_IN)),
        strong_wind=weekend["strong_wind"],
        groomed_hours=None,
    )
    return state, round(depth, 1)


def thaw_days(props, elev_ft, now, tz, days=3):
    """Per local day from today: the highest freezing level (ft) and, when the snow refroze overnight and
    warms above freezing, the hours it softens and firms up again at elev_ft."""
    first = now.astimezone(tz).date()
    start = datetime.combine(first, time(0), tz) - timedelta(hours=6)
    end = datetime.combine(first + timedelta(days=days), time(6), tz)
    at_area = nws.hourly_temps(props, start.astimezone(timezone.utc), end.astimezone(timezone.utc), elev_ft)
    at_grid = nws.hourly_temps(props, start.astimezone(timezone.utc), end.astimezone(timezone.utc))
    grid_ft = nws.grid_elev_ft(props)
    out = []
    for i in range(days):
        day = first + timedelta(days=i)
        at = lambda h: datetime.combine(day, time(0), tz) + timedelta(hours=h)
        hours = lambda a, b, temps: [(t.astimezone(tz), f) for t, f in sorted(temps.items()) if at(a) <= t < at(b)]
        daytime = hours(6, 18, at_grid)
        if not daytime:
            continue
        level = None if grid_ft is None else max(0, round((grid_ft + (max(f for _, f in daytime) - 32) / LAPSE_F_PER_FT)
                                                          / 100) * 100)
        night, warm = hours(-6, 9, at_area), hours(7, 30, at_area)
        softens = next((t for t, f in warm if f >= 32 and t < at(18)), None)
        firms = next((t for t, f in warm if softens and t > softens and f < 32), None)
        peak = max((f for t, f in warm if t < at(18)), default=None)
        corn = bool(night) and softens is not None and min(f for _, f in night) <= FREEZE_F and peak >= WARM_F
        out.append({"date": day.isoformat(), "freezing_level_ft": level,
                    "softens": softens.strftime("%H:%M") if corn else None,
                    "firms": firms.strftime("%H:%M") if corn and firms else None})
    return out
