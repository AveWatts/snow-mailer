import unittest
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from skireport import summit
from skireport.sources import avalanche, gfs

PACIFIC = ZoneInfo("America/Los_Angeles")
DAY = date(2027, 2, 6)
NOW = datetime(2027, 2, 4, 14, tzinfo=timezone.utc)
CLIMB = [{"route": "South Side", "aspects": ["S", "SE"]}, {"route": "Sunshine Route", "aspects": ["N", "NE"]}]


def series(wind=10, temp=20, rh=50, start=datetime(2027, 2, 5, 12, tzinfo=timezone.utc), hours=60):
    return {start + timedelta(hours=h): {"wind_mph": wind, "wind_from_deg": 225, "temp_f": temp, "rh": rh}
            for h in range(0, hours, 3)}


def props(**fields):
    return {k: {"values": [{"validTime": "2027-02-05T00:00:00+00:00/P3D", "value": v}]} for k, v in fields.items()}


def window(gfs_series=None, nws_props=None, avy=None, loading=None):
    return summit.day_window(DAY, CLIMB, NOW, PACIFIC, gfs_series or series(), nws_props, avy, loading, NOW.date())


class Rules(unittest.TestCase):
    def test_calm_clear_day_is_good(self):
        w = window(nws_props=props(windSpeed=10, windGust=20, probabilityOfPrecipitation=5,
                                   quantitativePrecipitation=0, probabilityOfThunder=0, skyCover=10))
        self.assertEqual((w["good"], w["outside"]), (True, []))

    def test_values_outside_thresholds_are_listed(self):
        w = window(series(wind=40), props(windSpeed=10, windGust=30, probabilityOfPrecipitation=60))
        self.assertEqual((w["good"], w["outside"]), (False, ["Wind 40 mph", "Gusts 52 mph", "Precip 60%"]))

    def test_nws_gust_spread_moves_to_summit_wind(self):
        self.assertEqual(window(series(wind=18), props(windSpeed=10, windGust=50))["gust_mph"], 43)

    def test_no_avalanche_rating_does_not_count(self):
        self.assertTrue(window(avy={"upper": {}, "problems": []})["good"])

    def test_considerable_and_route_problems(self):
        avy = {"upper": {DAY: 3}, "problems": [{"name": "Wind Slab", "location": ["south upper", "east upper"]}]}
        w = window(avy=avy)
        self.assertEqual((w["outside"], w["on_route"]), (["Considerable avalanche danger"], [{"route": "South Side", "problems": ["Wind Slab on S aspects"]},
                                                {"route": "Sunshine Route", "problems": []}]))

    def test_earlier_rating_is_the_weekend_baseline(self):
        w = window(avy={"upper": {DAY - timedelta(days=2): 2}, "problems": []})
        self.assertEqual((w["good"], w["avalanche_text"]), (True, "Moderate Thu, Sat not issued"))

    def test_cloud_cold_refreeze_and_loading(self):
        self.assertEqual(window(series(rh=99))["outside"], ["Summit in cloud"])
        self.assertEqual(window(series(temp=-15, wind=19))["outside"], ["Wind chill -41°F"])
        self.assertEqual(window(series(temp=36))["outside"], ["No refreeze"])
        self.assertEqual(window(loading=14)["outside"], ["Fresh snow 14 in"])

    def test_gust_is_never_below_sustained(self):
        windy = series(wind=10) | {datetime(2027, 2, 6, 15, tzinfo=timezone.utc): {
            "wind_mph": 25, "wind_from_deg": 0, "temp_f": 20, "rh": 50}}
        self.assertEqual(window(windy, props(windSpeed=10, windGust=10))["gust_mph"], 25)

    def test_today_uses_the_rest_of_the_day(self):
        windy = series(wind=10) | {datetime(2027, 2, 6, 15, tzinfo=timezone.utc): {
            "wind_mph": 40, "wind_from_deg": 0, "temp_f": 20, "rh": 50}}
        at = lambda hour: summit.day_window(DAY, CLIMB, datetime(2027, 2, 6, tzinfo=timezone.utc) + timedelta(hours=hour),
                                            PACIFIC, windy, None, None, None, DAY)
        self.assertEqual((at(14)["wind_mph"], at(17)["wind_mph"]), (40, 10))
        self.assertIsNone(at(27))

    def test_beyond_forecast(self):
        self.assertIsNone(window(series(hours=12)))


class FreezingLevels(unittest.TestCase):
    def test_each_thaw_day_takes_its_daytime_gfs_steps(self):
        from types import SimpleNamespace
        from skireport import report
        day = datetime(2027, 2, 6, 20, tzinfo=timezone.utc)
        steps = {day: {"freezing_ft": 6040, "below_ft": None},
                 day + timedelta(hours=12): {"freezing_ft": 9000, "below_ft": None}}
        rows = {"x": {"area": SimpleNamespace(id="x"), "thaw": [{"date": "2027-02-06"}, {"date": "2027-02-08"}]}}
        report.freezing_levels(rows, {"x": steps})
        self.assertEqual([(t["freezing_level_ft"], t["freezing_below_ft"]) for t in rows["x"]["thaw"]],
                         [(6000, None), (None, None)])


class Avalanche(unittest.TestCase):
    def test_current_is_the_day_the_product_expires(self):
        prod = {"expires_time": "2027-02-06T02:00:00+00:00",
                "danger": [{"upper": 2, "valid_day": "current"}, {"upper": 3, "valid_day": "tomorrow"}],
                "forecast_avalanche_problems": []}
        self.assertEqual(avalanche.detail(prod, PACIFIC)["upper"], {date(2027, 2, 5): 2, date(2027, 2, 6): 3})


class Interpolation(unittest.TestCase):
    def test_between_levels(self):
        levels = [{"z_m": 3000, "t_k": 263.15, "rh": 50, "u": 10, "v": 0},
                  {"z_m": 4000, "t_k": 253.15, "rh": 70, "u": 20, "v": 0}]
        v = gfs.at_height(levels, 3500)
        self.assertEqual((round(v["temp_f"]), round(v["rh"]), round(v["wind_mph"]), round(v["wind_from_deg"])),
                         (5, 60, 34, 270))

    def test_freezing_level_is_the_highest_crossing(self):
        levels = [{"z_m": 2000, "t_k": 271.15}, {"z_m": 3000, "t_k": 275.15}, {"z_m": 4000, "t_k": 263.15}]
        self.assertEqual(round(gfs.freezing_ft(levels)), round((3000 + 1000 / 6) * 3.28084))
        cold = [{"z_m": 2000, "t_k": 270}, {"z_m": 3000, "t_k": 260}]
        self.assertIsNone(gfs.freezing_ft(cold))
        self.assertEqual(round(gfs.below_ft(cold)), round(2000 * 3.28084))
        self.assertIsNone(gfs.below_ft(levels))

    def test_day_takes_the_highest_freezing_level(self):
        s = {t: v | {"freezing_ft": 7000 + t.hour * 10} for t, v in series().items()}
        self.assertEqual(window(s)["freezing_level_ft"], 7200)
        cold = {t: v | {"freezing_ft": None, "below_ft": 4800} for t, v in series().items()}
        self.assertEqual((window(cold)["freezing_level_ft"], window(cold)["freezing_below_ft"]), (None, 4800))


if __name__ == "__main__":
    unittest.main()
