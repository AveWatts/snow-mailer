import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import numpy as np

from skireport import snowpack
from skireport.sources import hrrr

CELL = snowpack.Cell("1_2", 45.3, -121.7, 1800.0, 0, (1, 2))
START = datetime(2027, 1, 10, 12, tzinfo=timezone.utc)


class Profiles(unittest.TestCase):
    def test_initial_profile_layers_and_date(self):
        sno = snowpack.initial_profile(CELL, START, 0.23, 69.0)
        layers = sno.split("[DATA]\n")[1].strip().splitlines()
        self.assertEqual((len(layers), snowpack.profile_date(sno)), (4, START))
        self.assertIn(f"{300 / 917:.4f}", layers[0])

    def test_too_little_snow_is_bare_ground(self):
        self.assertIn("nSnowLayerData = 0", snowpack.initial_profile(CELL, START, 0.03, 5.0))

    def test_needs_start(self):
        sno = snowpack.initial_profile(CELL, START, 0.1, 30.0)
        self.assertEqual([snowpack.needs_start(s, START - timedelta(hours=1)) for s in
                          (None, {}, {"sno": sno}, {"sno": sno.replace("ProfileDate = 2027", "ProfileDate = x")})],
                         [True, True, False, True])
        self.assertTrue(snowpack.needs_start({"sno": sno}, START + timedelta(hours=1)))


class Output(unittest.TestCase):
    def test_top_layer_of_the_last_profile(self):
        pro = ("0500,10.01.2027 11:00\n0506,2,0.0,0.0\n0513,3,330,110,0\n"
               "0500,10.01.2027 12:00\n0506,2,0.0,6.5\n0513,3,330,770,0\n")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x.pro"
            path.write_text(pro)
            grain, lwc = snowpack._pro_surface(path)
        self.assertEqual((grain, lwc, snowpack.surface(grain, lwc)), (770, 6.5, "Wet snow"))

    def test_surface_names(self):
        self.assertEqual([snowpack.surface(g, w) for g, w in ((None, None), (110, 0), (720, 0), (460, 0))],
                         ["No snow", "New snow", "Melt-freeze crust", "Facets"])


def series(hours, offset=0):
    times = [START + timedelta(hours=h) for h in range(offset, offset + hours)]
    fields = {k: np.arange(offset, offset + hours, dtype=float)[:, None] for k in hrrr.WEATHER}
    return hrrr.Series(times, fields, np.array([1800.0]), np.array([7]), np.array([0]))


class HistoryWindow(unittest.TestCase):
    def test_never_asks_for_runs_nomads_has_deleted(self):
        now = datetime(2027, 1, 11, 2, 5, tzinfo=timezone.utc)
        with mock.patch.object(hrrr, "_published", return_value=True), \
                mock.patch.object(hrrr, "_fetch", side_effect=lambda jobs, points: jobs):
            jobs = hrrr.history(now, [(45.0, -121.0)])
        self.assertEqual((min(r for r, _ in jobs), len(jobs)), (datetime(2027, 1, 10, tzinfo=timezone.utc), 27))


class SeriesTests(unittest.TestCase):
    def test_after_keeps_later_hours(self):
        self.assertEqual(series(5).after(START + timedelta(hours=2)).fields["ta_k"][:, 0].tolist(), [3.0, 4.0])

    def test_join_appends_only_newer_hours(self):
        joined = series(3).join(series(4, offset=2))
        self.assertEqual(joined.fields["ta_k"][:, 0].tolist(), [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
        self.assertIs(series(3).join(series(0)).fields["ta_k"].shape[0], 3)


if __name__ == "__main__":
    unittest.main()
