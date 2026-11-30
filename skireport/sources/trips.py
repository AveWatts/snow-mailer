"""Recent trip reports and logged ascents for summits: Turns All Year report titles and Mountain Project tick
dates. Only titles, dates and counts are kept; report text and climber names are not."""
import html
import logging
import re
import time
from datetime import date, datetime, timedelta

from .. import http

log = logging.getLogger(__name__)

TAY = "https://www.turns-all-year.com"
MP = "https://www.mountainproject.com"
PEAKBAGGER = "https://www.peakbagger.com"
REPORTS_SHOWN = 3
TICK_WINDOW_DAYS = 30
MP_DELAY_S = 60
MP_ROUTES_PER_BUILD = 4

_ITEM = re.compile(r'<div class="card tr-intro">')
_TITLE = re.compile(r'value_art_title"[^>]*><a href="([^"]+)">([^<]+)</a>')
_TRIP_DATE = re.compile(r'value_tr_date"[^>]*>.*?</i>(\d+/\d+/\d+)<', re.S)
_POSTED = re.compile(r'value_art_created"[^>]*>.*?</i>(\d+/\d+/\d+)', re.S)
_TICK_DATE = re.compile(r"([A-Z][a-z]{2} \d{1,2}, \d{4})")
NOT_A_REPORT = re.compile(r"(?<!\w)(propos(?:ed|al)|for sale)(?!\w)", re.I)


def _mdy(s):
    return datetime.strptime(s, "%m/%d/%y").date()


def parse_tay(page):
    """Reports on one Turns All Year list page, newest post first."""
    out = []
    for block in _ITEM.split(page)[1:]:
        title, posted = _TITLE.search(block), _POSTED.search(block)
        if not title or not posted:
            continue
        trip = _TRIP_DATE.search(block)
        posted = _mdy(posted.group(1))
        day = _mdy(trip.group(1)) if trip else posted
        # A report without a trip date shows the day the page was built.
        out.append({"title": html.unescape(title.group(2)).strip(), "url": TAY + title.group(1),
                    "date": min(day, posted)})
    return out


def tay_region(region_id):
    return parse_tay(http.get(f"{TAY}/trip-reports", params={"task": "search", "tr_region": region_id}).text)


def matches(title, terms):
    return any(re.search(rf"(?<!\w){re.escape(t)}(?!\w)", title, re.I) for t in terms)


def reports_for(reports, terms, since, limit=REPORTS_SHOWN):
    seen, out = set(), []
    for r in sorted(reports, key=lambda r: r["date"], reverse=True):
        if r["date"] < since:
            break
        if r["url"] not in seen and matches(r["title"], terms) and not NOT_A_REPORT.search(r["title"]):
            seen.add(r["url"])
            out.append(r)
    return out[:limit]


def tick_dates(route_id, today):
    """Tick dates on a Mountain Project route, newest first (future dates dropped)."""
    data = http.get_json(f"{MP}/api/v2/routes/{route_id}/ticks", params={"per_page": 100, "page": 1})
    days = []
    for t in data.get("data", []):
        m = _TICK_DATE.match(t.get("date") or "")
        d = datetime.strptime(m.group(1), "%b %d, %Y").date() if m else None
        if d and d <= today:
            days.append(d)
    return sorted(days, reverse=True)


def refresh_ticks(route_ids, previous, today, fetch=tick_dates, sleep=time.sleep):
    """{route_id: {"fetched": iso, "dates": [iso]}}: the previous build's data, with the stalest routes refetched.
    Mountain Project asks crawlers to wait a minute between requests, so each build refreshes only a few."""
    cache = {rid: previous[rid] for rid in route_ids if rid in previous}
    stale = sorted(route_ids, key=lambda rid: cache.get(rid, {}).get("fetched", ""))
    for i, rid in enumerate(stale[:MP_ROUTES_PER_BUILD]):
        if i:
            sleep(MP_DELAY_S)
        try:
            cache[rid] = {"fetched": today.isoformat(), "dates": [d.isoformat() for d in fetch(rid, today)]}
        except Exception as e:
            log.info("Mountain Project route %s skipped: %s", rid, e)
    return cache


def route_summary(route, ticks, today):
    days = [date.fromisoformat(d) for d in (ticks or {}).get("dates", [])]
    since = today - timedelta(days=TICK_WINDOW_DAYS)
    return {
        "name": route["name"], "url": f"{MP}/route/{route['id']}",
        "recent": sum(d > since for d in days) if ticks else None,
        "latest": days[0].isoformat() if days else None,
    }


def peakbagger_url(pid):
    return f"{PEAKBAGGER}/climber/PeakAscents.aspx?pid={pid}&u=ft&y=9998&sort=ascentdated" if pid else None


def tay_region_url(region_id):
    return f"{TAY}/trip-reports?task=search&tr_region={region_id}"
