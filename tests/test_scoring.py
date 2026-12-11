import unittest
from datetime import date, timedelta

from skireport import analysis, scoring
from skireport.sources.snotel import Station, StationObs


def obs(depths, tmax=None, tmin=None, prec=None):
    start = date(2026, 1, 1)
    days = [start + timedelta(days=i) for i in range(len(depths))]
    series = {"SNWD": dict(zip(days, depths))}
    if tmax:
        series["TMAX"] = dict(zip(days, tmax))
    if tmin:
        series["TMIN"] = dict(zip(days, tmin))
    if prec:
        series["PREC"] = dict(zip(days, prec))
    return StationObs(Station("1:OR:SNTL", "Test", 45, -121, 5000), 1.0, series)


class Condition(unittest.TestCase):
    def test_thin(self):
        self.assertEqual(scoring.condition("nordic", scoring.SnowState(depth_in=5), 1), (1, "Too thin"))
        self.assertEqual(scoring.condition("backcountry", scoring.SnowState(depth_in=18), 1), (2, "Uncovered hazards"))
        self.assertEqual(scoring.condition("nordic", scoring.SnowState(depth_in=0), 1), (1, "No snow"))

    def test_powder(self):
        s = scoring.SnowState(depth_in=60, new_3d_in=8, new_7d_in=8)
        self.assertEqual(scoring.condition("downhill", s, 1), (5, "Fresh powder"))

    def test_rain_crust_beats_new_snow(self):
        s = scoring.SnowState(depth_in=60, new_3d_in=8, new_7d_in=8, rain_since_snow=True)
        self.assertEqual(scoring.condition("downhill", s, 1), (3, "Rain crust"))

    def test_deep_crust_or_wind_is_not_a_2(self):
        self.assertEqual(scoring.condition("backcountry", scoring.SnowState(depth_in=60, thaw_since_snow=True), 1),
                         (3, "Melt-freeze crust"))
        self.assertEqual(scoring.condition("backcountry", scoring.SnowState(depth_in=60, strong_wind=True), 1),
                         (3, "Wind affected"))
        self.assertEqual(scoring.condition("backcountry", scoring.SnowState(depth_in=60), 1), (3, "Firm, no new snow"))

    def test_deep_ice(self):
        s = scoring.SnowState(depth_in=60, rain_since_snow=True, ice=True)
        self.assertEqual(scoring.condition("downhill", s, 1), (2, "Rain-glazed ice"))

    def test_thin_crust(self):
        s = scoring.SnowState(depth_in=20, thaw_since_snow=True)
        self.assertEqual(scoring.condition("backcountry", s, 1), (2, "Icy, uncovered hazards"))

    def test_spring_corn(self):
        s = scoring.SnowState(depth_in=60, thaw_since_snow=True)
        self.assertEqual(scoring.condition("downhill", s, 4), (3, "Spring corn"))

    def test_groomed(self):
        s = scoring.SnowState(depth_in=40, groomed_hours=20)
        self.assertEqual(scoring.condition("nordic", s, 1), (4, "Freshly groomed"))


class History(unittest.TestCase):
    def test_new_snow_then_rain(self):
        h = analysis.observed_history(obs(
            [40, 40, 46, 50, 49], tmax=[30, 30, 28, 28, 38], tmin=[20, 20, 20, 22, 31],
            prec=[10, 10, 10.6, 11.0, 11.5]))
        self.assertEqual(h["new_3d_in"], 10)
        self.assertTrue(h["rain_since_snow"])

    def test_cold_snow_no_crust(self):
        h = analysis.observed_history(obs([40, 44, 44], tmax=[25, 25, 25], tmin=[10, 10, 10], prec=[1, 1.5, 1.5]))
        self.assertFalse(h["rain_since_snow"] or h["thaw_since_snow"])

    def test_rain_then_freeze_is_ice(self):
        h = analysis.observed_history(obs([60, 66, 64, 63], tmax=[25, 25, 38, 28], tmin=[10, 10, 32, 15],
                                          prec=[1, 2, 2.8, 2.8]))
        self.assertTrue(h["rain_since_snow"] and h["ice"])

    def test_warmth_at_station_is_cold_higher_up(self):
        h = analysis.observed_history(obs([60, 66, 64, 63], tmax=[25, 25, 38, 28], tmin=[10, 10, 32, 15],
                                          prec=[1, 2, 2.8, 2.8]), elev_gap_ft=3300)
        self.assertFalse(h["rain_since_snow"] or h["thaw_since_snow"] or h["ice"])


class Status(unittest.TestCase):
    def test_inferred_follows_condition(self):
        self.assertEqual([scoring.status_now("backcountry", None, None, 40, False, s, 60).value for s in (1, 2, 3, 5)],
                         ["Closed", "Sketchy", "Open", "Open"])
        self.assertEqual(scoring.status_now("backcountry", None, None, 40, False, 2, 60).confidence, 60)

    def test_road_closed_wins(self):
        self.assertEqual(scoring.status_now("nordic", None, None, 40, True, 5, 80).value, "Closed")

    def test_road_closure_is_now_only(self):
        now = scoring.status_now("backcountry", None, None, 200, True, 4, 60)
        ahead = scoring.status_weekend("backcountry", now, None, 220, None, 0.8, 5, 60)
        self.assertEqual((now.value, now.basis, ahead.value), ("Closed", [scoring.ROAD_CLOSED], "Open"))

    def test_downhill_uses_resort_only(self):
        resort = {"status": "Open", "lifts_open": 1, "lifts_total": 8, "age_hours": 2}
        self.assertEqual(scoring.status_now("downhill", resort, None, 5, False, 1, 80).value, "Open")
        self.assertEqual(scoring.status_now("downhill", None, None, 90, False, 5, 80).value, "Unknown")

    def test_grooming_report_decides(self):
        fresh = scoring.status_now("nordic", None, {"age_hours": 20}, 5, False, 1, 80, grooming_reported=True)
        stale = scoring.status_now("nordic", None, {"age_hours": 400}, 90, False, 5, 80, grooming_reported=True)
        self.assertEqual((fresh.value, stale.value), ("Open", "Closed"))


    def test_open_per_operator_upgrades_too_thin(self):
        thin = scoring.Rated("Too thin", 70)
        groomed = scoring.status_now("nordic", None, {"age_hours": 20}, 4, False, 1, 70, grooming_reported=True)
        resort = scoring.status_now("downhill", {"status": "Open", "age_hours": 2}, None, 5, False, 1, 70)
        inferred = scoring.status_from_condition(3, 70, "inferred from condition")
        self.assertEqual([(s, c.value) for s, c in (scoring.operator_condition(1, thin, groomed),
                                                     scoring.operator_condition(1, thin, resort),
                                                     scoring.operator_condition(1, thin, inferred))],
                         [(2, "Thin"), (2, "Thin"), (1, "Too thin")])


class Confidence(unittest.TestCase):

    def test_spread(self):
        self.assertGreater(scoring.forecast_spread({10: 0.9, 50: 1.0, 90: 1.1}),
                           scoring.forecast_spread({10: 0.1, 50: 1.0, 90: 3.0}))


class ResortBase(unittest.TestCase):
    def test_closed_resort_with_stale_base_is_ignored(self):
        from skireport.report import resort_base
        self.assertIsNone(resort_base({"status": "Closed", "base_in": 0.0, "new_24h_in": 12.5}))

    def test_open_or_consistent_base_is_kept(self):
        from skireport.report import resort_base
        self.assertEqual(resort_base({"status": "Open", "base_in": 0.0, "new_24h_in": 12.5}), 0.0)
        self.assertEqual(resort_base({"status": "Closed", "base_in": 30.0, "new_24h_in": 4}), 30.0)
        self.assertIsNone(resort_base(None))


if __name__ == "__main__":
    unittest.main()

