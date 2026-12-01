import unittest
from datetime import datetime, timezone

from skireport.sources import nws


def utc(day, hour):
    return datetime(2026, 1, day, hour, tzinfo=timezone.utc)


PROPS = {
    "elevation": {"value": 1524.0},
    "maxTemperature": {"values": [
        {"validTime": "2026-01-02T15:00:00+00:00/PT13H", "value": 0},
        {"validTime": "2026-01-03T15:00:00+00:00/PT13H", "value": 5},
    ]},
    "minTemperature": {"values": [
        {"validTime": "2026-01-02T03:00:00+00:00/PT14H", "value": -10},
        {"validTime": "2026-01-03T03:00:00+00:00/PT14H", "value": -5},
    ]},
}


class TempsTest(unittest.TestCase):
    def test_same_elevation_converts_to_fahrenheit(self):
        self.assertEqual(nws.temps(PROPS, 5000, (utc(2, 0), utc(3, 0)), (utc(2, 0), utc(3, 0))), (32, 14))

    def test_higher_area_is_colder(self):
        hi, lo = nws.temps(PROPS, 7000, (utc(2, 0), utc(3, 0)), (utc(2, 0), utc(3, 0)))
        self.assertEqual((hi, lo), (25, 7))

    def test_windows_pick_warmest_high_and_coldest_low(self):
        self.assertEqual(nws.temps(PROPS, 5000, (utc(2, 0), utc(4, 0)), (utc(1, 0), utc(4, 0))), (41, 14))

    def test_nothing_in_window(self):
        self.assertEqual(nws.temps(PROPS, 5000, (utc(5, 0), utc(6, 0)), (utc(5, 0), utc(6, 0))), (None, None))


if __name__ == "__main__":
    unittest.main()


class Thaw(unittest.TestCase):
    def test_corn_cycle_and_freezing_level(self):
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        from skireport import analysis
        pac = ZoneInfo("America/Los_Angeles")
        # Grid cell at 5,000 ft; area also at 5,000 ft. Hourly °C from 00:00 PST Feb 10 (08Z).
        temps = [-5] * 10 + [-1, 1, 3, 4, 4, 3, 1, -1] + [-4] * 30
        props = {"elevation": {"value": 5000 / 3.28084},
                 "temperature": {"values": [{"validTime": f"2026-02-10T{8 + i:02d}:00:00+00:00/PT1H"
                                             if 8 + i < 24 else f"2026-02-11T{8 + i - 24:02d}:00:00+00:00/PT1H",
                                             "value": c} for i, c in enumerate(temps[:40])]}}
        day = analysis.thaw_days(props, 5000, datetime(2026, 2, 10, 8, tzinfo=timezone.utc), pac, days=1)[0]
        self.assertEqual((day["softens"], day["firms"]), ("11:00", "17:00"))
        self.assertEqual(day["freezing_level_ft"], round((5000 + (39.2 - 32) / 0.0035) / 100) * 100)
