import struct
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import numpy as np
from bs4 import BeautifulSoup

from skireport.sources import dem, resorts, synoptic


def tiff(pixels, tile=None):
    """A little-endian float32 TIFF of `pixels`, in one strip or in tiles of `tile` x `tile`."""
    h, w = pixels.shape
    if tile:
        across, down = -(-w // tile), -(-h // tile)
        padded = np.zeros((down * tile, across * tile), "<f4")
        padded[:h, :w] = pixels
        chunks = [padded[r * tile:(r + 1) * tile, c * tile:(c + 1) * tile].tobytes()
                  for r in range(down) for c in range(across)]
    else:
        chunks = [pixels.astype("<f4").tobytes()]
    data_at = 8
    offsets = []
    for c in chunks:
        offsets.append(data_at)
        data_at += len(c)
    arrays_at = data_at
    offsets_blob = struct.pack(f"<{len(chunks)}I", *offsets)
    counts_blob = struct.pack(f"<{len(chunks)}I", *(len(c) for c in chunks))
    ifd_at = arrays_at + len(offsets_blob) + len(counts_blob)
    one = len(chunks) == 1
    entries = [(256, 4, 1, w), (257, 4, 1, h), (259, 3, 1, 1)]
    if tile:
        entries += [(322, 4, 1, tile), (323, 4, 1, tile)]
    off_tag, count_tag = (324, 325) if tile else (273, 279)
    entries += [(off_tag, 4, len(chunks), offsets[0] if one else arrays_at),
                (count_tag, 4, len(chunks), len(chunks[0]) if one else arrays_at + len(offsets_blob))]
    ifd = struct.pack("<H", len(entries)) + b"".join(struct.pack("<HHII", *e) for e in entries) + b"\0\0\0\0"
    return b"II*\0" + struct.pack("<I", ifd_at) + b"".join(chunks) + offsets_blob + counts_blob + ifd


class Tiff(unittest.TestCase):
    PIXELS = np.arange(15, dtype=float).reshape(3, 5)

    def test_strip(self):
        np.testing.assert_array_equal(dem._tiff_floats(tiff(self.PIXELS)), self.PIXELS)

    def test_tiles(self):
        np.testing.assert_array_equal(dem._tiff_floats(tiff(self.PIXELS, tile=2)), self.PIXELS)


class Synoptic(unittest.TestCase):
    def test_keeps_stations_with_snow_depth(self):
        body = {"SUMMARY": {"RESPONSE_CODE": 1}, "STATION": [
            {"STID": "TIM", "NAME": "TIMBERLINE", "SHORTNAME": "NWAC", "LATITUDE": "45.33", "LONGITUDE": "-121.71",
             "ELEVATION": "5880", "OBSERVATIONS": {
                 "snow_depth_value_1": {"value": 12.04, "date_time": "2027-01-10T08:00:00-0800"},
                 "air_temp_value_1": {"value": 28.3, "date_time": "2027-01-10T08:00:00-0800"}}},
            {"STID": "RAWS", "NAME": "NO DEPTH", "LATITUDE": "45", "LONGITUDE": "-121",
             "OBSERVATIONS": {"air_temp_value_1": {"value": 30, "date_time": "2027-01-10T08:00:00-0800"}}},
        ]}
        reply = mock.Mock(json=lambda: body, raise_for_status=lambda: None)
        with mock.patch("requests.get", return_value=reply):
            out = synoptic.latest("t")
        self.assertEqual([(s["id"], s["name"], s["snow_depth_in"], s["air_temp_f"], s["wind_mph"]) for s in out],
                         [("TIM", "Timberline", 12.0, 28.3, None)])

    def test_errors_never_quote_the_token(self):
        with mock.patch("requests.get", side_effect=ConnectionError("https://x/?token=secret")):
            with self.assertRaises(RuntimeError) as err:
                synoptic.latest("secret")
        self.assertNotIn("secret", str(err.exception))


class RunningToday(unittest.TestCase):
    now = datetime(2026, 12, 18, 15, tzinfo=timezone.utc)

    def test_open_lifts_count_by_day(self):
        lifts = [("open", None), ("open", None), ("scheduled", None), ("closed", self.now)]
        self.assertEqual(resorts.running_today(lifts, self.now), 2)

    def test_scheduled_or_recently_changed_count_overnight(self):
        yesterday = self.now - timedelta(hours=15)
        lifts = [("scheduled", None), ("closed", yesterday), ("closed", datetime(2026, 11, 10, tzinfo=timezone.utc))]
        self.assertEqual(resorts.running_today(lifts, self.now), 2)

    def test_preseason_is_closed(self):
        lifts = [("closed", datetime(2026, 11, 10, tzinfo=timezone.utc)), ("closed", None)]
        self.assertEqual(resorts.running_today(lifts, self.now), 0)


class Timberline(unittest.TestCase):
    def test_only_lifts_count(self):
        rows = [("Pucci", "Quad Express", "green"), ("Summit Pass", "Double Chair", "red"),
                ("Heidi's at Summit Pass", "Conveyor", "red"), ("Summit Pass Lot", "Open", "green"),
                ("Schoolyard", "Closed", "green"), ("Palmer Snowcat", "Snowcat", "green")]
        html = "<table>" + "".join(f'<tr><td>{n}</td><td>{k}</td><td><span class="status__color--{c}"></span></td></tr>'
                                   for n, k, c in rows) + "</table>"
        with mock.patch.object(resorts, "_soup", return_value=BeautifulSoup(html, "html.parser")):
            out = resorts.timberline(datetime(2027, 1, 10, tzinfo=timezone.utc))
        self.assertEqual({a: (v["status"], v["lifts_open"], v["lifts_total"]) for a, v in out.items()},
                         {"timberline": ("Open", 1, 1), "summit-pass": ("Closed", 0, 2)})

    def test_scheduled_lifts_count_overnight(self):
        rows = [("Pucci", "Quad Express", "yellow"), ("Bruno's", "Double Chair", "yellow"),
                ("Jeff Flood", "Quad Express", "red"), ("Summit Pass", "Double Chair", "red")]
        html = "<table>" + "".join(f'<tr><td>{n}</td><td>{k}</td><td><span class="status__color--{c}"></span></td></tr>'
                                   for n, k, c in rows) + "</table>"
        with mock.patch.object(resorts, "_soup", return_value=BeautifulSoup(html, "html.parser")):
            out = resorts.timberline(datetime(2027, 1, 10, 9, tzinfo=timezone.utc))
        self.assertEqual((out["timberline"]["status"], out["timberline"]["lifts_open"]), ("Open", 2))
        self.assertEqual(out["summit-pass"]["status"], "Closed")


class Skibowl(unittest.TestCase):
    def test_lifts_skip_tubing_and_grooming(self):
        html = """<table class="sbc-weather"><tr><td>Snow Depth</td><td>17"</td></tr></table>
        <table class="sbc-lifts"><tr><th>Lift</th></tr>
        <tr><td>Upper Bowl Chair</td><td>Open</td><td>9am - 10pm</td></tr>
        <tr><td>West Rope Tow Terrain Park</td><td>Closed</td><td>Waiting for snow</td></tr>
        <tr><td>Snow Tube Conveyor Lift</td><td>Open</td><td>Cosmic Tubing</td></tr></table>
        <table class="sbc-groom"><tr><td>Upper Bowl Chair</td><td>Groomed</td><td></td></tr></table>"""
        with mock.patch.object(resorts, "_soup", return_value=BeautifulSoup(html, "html.parser")), \
                mock.patch.object(resorts.http, "get_json", side_effect=Exception):
            out = resorts.skibowl(datetime(2027, 1, 10, tzinfo=timezone.utc))["skibowl"]
        self.assertEqual((out["status"], out["lifts_open"], out["lifts_total"], out["base_in"]), ("Open", 1, 2, 17.0))


if __name__ == "__main__":
    unittest.main()
