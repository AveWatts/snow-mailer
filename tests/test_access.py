import json
import unittest
from datetime import date

from skireport.sources import gates, nwac


class Gates(unittest.TestCase):
    def test_road_table(self):
        page = ("<table><tr><th>ROAD</th><th>STATUS</th><th>MANAGEMENT</th></tr>"
                "<tr><td>Forest Service Road 16 (Access to Three Creek Lake)</td><td>Open</td><td>FS</td></tr>"
                "<tr><td>Paulina Lake Road</td><td> Closed </td><td>County</td></tr></table>")
        self.assertEqual(gates.parse_table(page), {
            "Forest Service Road 16 (Access to Three Creek Lake)": "Open", "Paulina Lake Road": "Closed"})

    def test_seasonal_window_across_new_year(self):
        closes, opens = (12, 1), (4, 1)
        self.assertTrue(gates.in_season(date(2026, 12, 1), closes, opens))
        self.assertTrue(gates.in_season(date(2027, 3, 31), closes, opens))
        self.assertFalse(gates.in_season(date(2027, 4, 1), closes, opens))
        self.assertFalse(gates.in_season(date(2026, 11, 30), closes, opens))


class Nwac(unittest.TestCase):
    def test_newest_values_from_page_payload(self):
        tables = {"tables": {"default": {
            "columns": [{"key": "nwac:35_air_temp", "variable": "air_temp", "elevation": 5400},
                        {"key": "nwac:35_snow_depth_24h", "variable": "snow_depth_24h", "elevation": 5400}],
            "rows": [{"timestamp": 2, "values": {"nwac:35_air_temp": 30}},
                     {"timestamp": 1, "values": {"nwac:35_air_temp": 28, "nwac:35_snow_depth_24h": 4}}]}}}
        payload = json.dumps(json.dumps(tables)[1:-1])[1:-1]
        page = f'<script>self.__next_f.push([1,"{payload}"])</script>'
        got = nwac.parse(page)
        self.assertEqual(got["time"], 2)
        self.assertEqual(got["values"], {"air_temp": (30, 5400), "snow_depth_24h": (4, 5400)})

    def test_nearest_station(self):
        self.assertEqual(nwac.nearest(45.331, -121.711), "timberline-base")
        self.assertIsNone(nwac.nearest(44.0, -121.68))
        self.assertEqual(nwac.compass(273), "W")
