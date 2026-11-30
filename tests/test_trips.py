import unittest
from datetime import date

from skireport.sources import trips


def item(title, href, trip, posted):
    return (f'<div class="card tr-intro"><div id="c_tr_date"><div id="c_value_tr_date" class="x">'
            f'<div><i class="far"></i>{trip}</div></div></div>'
            f'<div id="c_value_art_title" class="y"><a href="{href}">{title}</a></div>'
            f'<div id="c_value_art_created" class="z"><div><small><i class="fa"></i>{posted} 6:25pm</small></div></div>')


class Tay(unittest.TestCase):
    def test_parse_uses_post_date_when_trip_date_is_later(self):
        page = item("Hood Newton Clark", "/trip-reports/hood-newton-clark", "05/11/26", "5/12/26") + item(
            "OR Diamond Peak", "/trip-reports/or-diamond-peak", "11/30/26", "4/21/25")
        got = trips.parse_tay(page)
        self.assertEqual([(r["title"], r["date"]) for r in got],
                         [("Hood Newton Clark", date(2026, 5, 11)), ("OR Diamond Peak", date(2025, 4, 21))])
        self.assertEqual(got[0]["url"], "https://www.turns-all-year.com/trip-reports/hood-newton-clark")

    def test_match_whole_words(self):
        self.assertTrue(trips.matches("Mt. Hood: 3k' domesticated snow", ["Hood"]))
        self.assertFalse(trips.matches("Hoodoo opening day", ["Hood"]))
        self.assertTrue(trips.matches("Cascade volcanoes + South Sister + Bachelor", ["South Sister"]))
        self.assertFalse(trips.matches("Sisters wilderness tour", ["South Sister"]))

    def test_newest_matches_first(self):
        reports = [{"title": "Old Hood", "url": "a", "date": date(2020, 1, 1)},
                   {"title": "Hood again", "url": "b", "date": date(2026, 5, 1)},
                   {"title": "Adams", "url": "c", "date": date(2026, 6, 1)},
                   {"title": "Hood again", "url": "b", "date": date(2026, 5, 1)}]
        self.assertEqual([r["url"] for r in trips.reports_for(reports, ["Hood"], date(2019, 10, 1))], ["b", "a"])

    def test_only_this_season(self):
        reports = [{"title": "Hood", "url": "old", "date": date(2026, 9, 30)},
                   {"title": "Hood", "url": "new", "date": date(2026, 10, 1)}]
        self.assertEqual([r["url"] for r in trips.reports_for(reports, ["Hood"], date(2026, 10, 1))], ["new"])

    def test_skips_posts_that_are_not_trip_reports(self):
        titles = ["New Mt. Adams Yurts Proposed", "Adams skis for sale", "Anyone been up Adams lately?",
                  "Mount Adams NFNWR"]
        reports = [{"title": t, "url": t, "date": date(2026, 1, i + 1)} for i, t in enumerate(titles)]
        self.assertEqual([r["title"] for r in trips.reports_for(reports, ["Adams"], date(2025, 10, 1), limit=9)],
                         ["Mount Adams NFNWR", "Anyone been up Adams lately?"])


class MountainProject(unittest.TestCase):
    def test_refreshes_stalest_routes_with_a_pause(self):
        previous = {"1": {"fetched": "2026-11-29", "dates": []}, "2": {"fetched": "2026-11-20", "dates": []}}
        pauses, fetched = [], []

        def fetch(rid, today):
            fetched.append(rid)
            return [date(2026, 11, 28)]

        ids = ["1", "2", "3", "4", "5", "6"]
        got = trips.refresh_ticks(ids, previous, date(2026, 11, 30), fetch=fetch, sleep=pauses.append)
        self.assertEqual(fetched, ["3", "4", "5", "6"])
        self.assertEqual(pauses, [trips.MP_DELAY_S] * 3)
        self.assertEqual(got["1"], previous["1"])
        self.assertEqual(got["3"], {"fetched": "2026-11-30", "dates": ["2026-11-28"]})

    def test_route_summary(self):
        s = trips.route_summary({"id": 7, "name": "South Side"},
                                {"fetched": "2026-11-30", "dates": ["2026-11-28", "2026-11-10", "2026-08-01"]},
                                date(2026, 11, 30))
        self.assertEqual((s["recent"], s["latest"]), (2, "2026-11-28"))
        self.assertIsNone(trips.route_summary({"id": 7, "name": "x"}, None, date(2026, 11, 30))["recent"])
