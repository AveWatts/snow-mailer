import unittest
from datetime import date, datetime, timezone

import numpy as np

from skireport import verify
from skireport.sources.snotel import Station

LATS = np.array([45.02, 45.01, 45.0])
LONS = np.array([-121.02, -121.01, -121.0])
STATION = Station("1:OR:SNTL", "Test", 45.011, -121.009, 5000)


def saved(model="snowpack", view="ahead", valid="2027-01-12", predicted=30.0):
    return {"station": STATION.triplet, "model": model, "view": view, "valid": valid, "predicted": predicted,
            "made": "2027-01-10"}


class AtStations(unittest.TestCase):
    def test_reads_the_station_cell_and_skips_missing(self):
        grid = np.full((3, 3), np.nan)
        grid[1, 1] = 24.0
        afternoon = datetime(2027, 1, 11, 0, tzinfo=timezone.utc)
        out = verify.at_stations([STATION], LATS, LONS, {("snowpack", "now"): (afternoon, grid),
                                                         ("nohrsc", "now"): (afternoon, np.full((3, 3), np.nan))},
                                 date(2027, 1, 10))
        self.assertEqual([(p["model"], p["predicted"], p["valid"]) for p in out], [("snowpack", 24.0, "2027-01-11")])

    def test_reading_date_is_the_nearest_midnight(self):
        self.assertEqual([verify.reading_date(datetime(2027, 1, d, h, tzinfo=timezone.utc)).isoformat() for d, h in
                          ((11, 0), (11, 18), (10, 6))], ["2027-01-11", "2027-01-11", "2027-01-10"])


class Update(unittest.TestCase):
    def test_waits_for_the_station_then_scores(self):
        first = verify.update({}, [saved()], {STATION.triplet: {"2027-01-11": 25}}, date(2027, 1, 11))
        self.assertEqual((len(first["pending"]), first["scored"]), (1, []))
        later = verify.update(first, [], {STATION.triplet: {"2027-01-12": 27}}, date(2027, 1, 12))
        self.assertEqual((later["pending"], later["scored"][0]["measured"]), ({}, 27))
        self.assertEqual(later["summary"]["models"]["snowpack"]["ahead"], {"mae_in": 3.0, "bias_in": 3.0, "n": 1})

    def test_a_later_value_for_the_same_date_replaces_the_earlier(self):
        out = verify.update({}, [saved(predicted=30), saved(predicted=20)], {}, date(2027, 1, 11))
        self.assertEqual([p["predicted"] for p in out["pending"].values()], [20])

    def test_old_values_drop_off(self):
        out = verify.update({"pending": {}, "scored": [{**saved(valid="2026-11-01"), "measured": 1}]}, [], {},
                            date(2027, 1, 11))
        self.assertEqual(out["scored"], [])


if __name__ == "__main__":
    unittest.main()
