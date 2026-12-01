"""Access road and gate status: the Deschutes National Forest's road table, read live, and the published
seasonal gate dates for roads with no live status."""
import html
import logging
import re
from datetime import date

from .. import http

log = logging.getLogger(__name__)

DESCHUTES = "https://www.fs.usda.gov/r06/deschutes/conditions"
LIVE = {
    "three-creek-upper": [("FR 16 to Three Creek Lake", "Forest Service Road 16")],
    "three-creek-lower": [("FR 16 to Three Creek Lake", "Forest Service Road 16")],
    "tam-mcarthur": [("FR 16 to Three Creek Lake", "Forest Service Road 16")],
    "paulina-lake": [("Paulina Lake Rd past Ten Mile", "Paulina Lake Road")],
    "paulina-peak-summit": [("Paulina Lake Rd past Ten Mile", "Paulina Lake Road")],
    "elk-lake": [("Cascade Lakes Hwy past Mt Bachelor", "Cascade Lakes Highway")],
}
# (name, closes (month, day), opens (month, day), source)
SEASONAL = {
    "tilly-jane": [("FR 3512 to Cloud Cap", (11, 30), (7, 1),
                    "https://www.fs.usda.gov/r06/mthood/conditions/national-forest-roads")],
    "marble-mountain": [("FR 83 past Marble Mountain Sno-Park", (12, 1), (4, 1),
                         "https://www.fs.usda.gov/r06/giffordpinchot/recreation/forest-road-83")],
    "helens-summit": [("FR 83 past Marble Mountain Sno-Park", (12, 1), (4, 1),
                       "https://www.fs.usda.gov/r06/giffordpinchot/recreation/forest-road-83")],
}


def parse_table(page):
    """{road name: status} from the first table whose header starts with ROAD."""
    for table in re.findall(r"(?s)<table.*?</table>", page):
        rows = [[re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"(?s)<t[dh][^>]*>(.*?)</t[dh]>", tr)]
                for tr in re.findall(r"(?s)<tr.*?</tr>", table)]
        if rows and rows[0][:2] == ["ROAD", "STATUS"]:
            return {r[0]: r[1] for r in rows[1:] if len(r) >= 2}
    return {}


def in_season(today, closes, opens):
    t, c, o = (today.month, today.day), closes, opens
    return c <= t or t < o if c > o else c <= t < o


def status(area_ids, today=None):
    """{area_id: [{"name", "status", "closed", "url"}]} for the areas with a tracked road."""
    today = today or date.today()
    table = {}
    if any(a in LIVE for a in area_ids):
        try:
            table = parse_table(http.get(DESCHUTES).text)
        except Exception as e:
            log.info("Deschutes road status skipped: %s", e)
    out = {}
    for a in area_ids:
        rows = []
        for name, key in LIVE.get(a, []):
            s = next((v for road, v in table.items() if road.startswith(key)), None)
            if s:
                rows.append({"name": name, "status": s, "closed": s.lower().startswith("closed"), "url": DESCHUTES})
        for name, closes, opens, url in SEASONAL.get(a, []):
            shut = in_season(today, closes, opens)
            rows.append({"name": name, "closed": shut, "url": url,
                         "status": f"Gated {date(2000, *closes):%b %-d} – {date(2000, *opens):%b %-d}" if shut
                         else f"Open until {date(2000, *closes):%b %-d}"})
        if rows:
            out[a] = rows
    return out
