"""Chunked stop payloads for the map server."""
from __future__ import annotations

import unittest

from tri_viz.load import load_stops
from tri_viz.serve import (
    CHUNK_SIZE,
    VIEW_MARGIN_SCALE,
    _haversine_m,
    predicted_chunk_view,
    public_stop,
    stops_chunk,
)
from tri_viz.tests.test_load import HEADER, _row


class ServeTests(unittest.TestCase):
    def _one_stop_file(self):
        body = "\n".join(_row(m) for m in "ABC") + "\n"
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            from tri_viz.tests.test_load import LoadTests

            run_dir = Path(tmp)
            present = LoadTests()._write_run(run_dir, body)
            return load_stops(run_dir, present)

    def test_stops_chunk_offset_and_length(self):
        stops = self._one_stop_file()
        chunk = stops_chunk(stops, 0, CHUNK_SIZE)
        self.assertEqual(chunk["total"], 1)
        self.assertEqual(chunk["offset"], 0)
        self.assertEqual(len(chunk["stops"]), 1)

    def test_detail_uses_global_index(self):
        stops = self._one_stop_file()
        # Fabricate a second sample by duplicating with another line_no/time.
        import copy

        extra = copy.deepcopy(stops[0])
        extra["rows"]["A"]["line_no"] = "2"
        extra["rows"]["B"]["line_no"] = "2"
        extra["rows"]["C"]["line_no"] = "2"
        extra["captured_time"] = "2026-12-02T21:00:00.000"
        extra["title"] = "12/02/2026 21:00:00"
        two = stops + [extra]

        at_offset = stops_chunk(two, 1, 1)
        self.assertEqual(at_offset["offset"], 1)
        self.assertIn("sample: 2/2", at_offset["stops"][0]["detail"])

    def test_public_stop_matches_chunk_item(self):
        stops = self._one_stop_file()
        direct = public_stop(stops[0], 1, 1)
        via_chunk = stops_chunk(stops, 0, 10)["stops"][0]
        self.assertEqual(direct["title"], via_chunk["title"])
        self.assertEqual(direct["detail"], via_chunk["detail"])

    def test_chunk_view_ignores_uncertainty_radius(self):
        stops = self._one_stop_file()
        bounds = stops_chunk(stops, 0, CHUNK_SIZE, memory=1)["bounds"]
        self.assertIsNotNone(bounds)
        south, west = bounds[0]
        north, east = bounds[1]
        lat_span_m = (north - south) * 111_320
        lon_span_m = (east - west) * 111_320 * 0.75
        uncertainty_span = 2 * VIEW_MARGIN_SCALE * 1000
        self.assertLess(lat_span_m, uncertainty_span)
        self.assertLess(lon_span_m, uncertainty_span)

    def test_chunk_view_centroid_and_max_distance_scale(self):
        truth_lat, truth_lon = 40.0, -74.0
        sep_m = 100.0
        est_lat = truth_lat + sep_m / 111_320
        body = "\n".join(
            [
                _row("A", est_lat=f"{est_lat}", est_lon=f"{truth_lon}", truth_lat=f"{truth_lat}", truth_lon=f"{truth_lon}"),
                _row("B", est_lat=f"{est_lat}", est_lon=f"{truth_lon}", truth_lat=f"{truth_lat}", truth_lon=f"{truth_lon}"),
                _row("C", est_lat="", est_lon="", truth_lat=f"{truth_lat}", truth_lon=f"{truth_lon}"),
            ]
        ) + "\n"
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            from tri_viz.tests.test_load import LoadTests

            run_dir = Path(tmp)
            present = LoadTests()._write_run(run_dir, body)
            stops = load_stops(run_dir, present)
        chunk = stops_chunk(stops, 0, CHUNK_SIZE, memory=1)
        center = chunk["center"]
        bounds = chunk["bounds"]
        self.assertIsNotNone(center)
        self.assertIsNotNone(bounds)
        points = [(truth_lat, truth_lon), (est_lat, truth_lon)]
        mean_lat = sum(p[0] for p in points) / len(points)
        mean_lon = sum(p[1] for p in points) / len(points)
        self.assertAlmostEqual(center["lat"], mean_lat)
        self.assertAlmostEqual(center["lon"], mean_lon)
        max_dist = max(_haversine_m(mean_lat, mean_lon, lat, lon) for lat, lon in points)
        south, _ = bounds[0]
        north, _ = bounds[1]
        lat_span_m = (north - south) * 111_320
        self.assertAlmostEqual(lat_span_m, 2 * VIEW_MARGIN_SCALE * max_dist, delta=20)

    def test_chunk_view_center_is_bounds_midpoint(self):
        stops = self._one_stop_file()
        chunk = stops_chunk(stops, 0, CHUNK_SIZE, memory=1)
        center = chunk["center"]
        bounds = chunk["bounds"]
        self.assertIsNotNone(center)
        self.assertIsNotNone(bounds)
        south, west = bounds[0]
        north, east = bounds[1]
        self.assertAlmostEqual(center["lat"], (south + north) / 2)
        self.assertAlmostEqual(center["lon"], (west + east) / 2)
        self.assertLess(south, north)
        self.assertLess(west, east)
        truth_lat, truth_lon = 40.69, -73.99
        est_lat, est_lon = 40.68, -73.98
        mean_lat = (truth_lat + est_lat + est_lat) / 3
        mean_lon = (truth_lon + est_lon + est_lon) / 3
        self.assertAlmostEqual(center["lat"], mean_lat, places=5)
        self.assertAlmostEqual(center["lon"], mean_lon, places=5)

    def test_chunk_view_includes_memory_overlap(self):
        import copy

        stops = self._one_stop_file()
        far = copy.deepcopy(stops[0])
        far["rows"]["A"]["line_no"] = "2"
        far["rows"]["B"]["line_no"] = "2"
        far["rows"]["C"]["line_no"] = "2"
        far["captured_time"] = "2026-12-02T21:00:00.000"
        far["title"] = "12/02/2026 21:00:00"
        far["truth_lat"] = 41.0
        far["truth_lon"] = -72.0
        far["methods"]["A"]["lat"] = 41.01
        far["methods"]["A"]["lon"] = -72.01
        far["methods"]["B"]["lat"] = 41.01
        far["methods"]["B"]["lon"] = -72.01
        far["methods"]["C"]["lat"] = 41.01
        far["methods"]["C"]["lon"] = -72.01
        two = stops + [far]

        narrow_center, _ = predicted_chunk_view(two, 1, 2, memory=1)
        wide_center, _ = predicted_chunk_view(two, 1, 2, memory=2)
        self.assertIsNotNone(narrow_center)
        self.assertIsNotNone(wide_center)
        self.assertLess(wide_center["lat"], narrow_center["lat"])

    def test_chunk_view_empty_when_nothing_drawable(self):
        body = "\n".join(
            [
                _row("A", est_lat="", est_lon="", truth_lat="", truth_lon=""),
                _row("B", est_lat="", est_lon="", truth_lat="", truth_lon=""),
                _row("C", est_lat="", est_lon="", truth_lat="", truth_lon=""),
            ]
        ) + "\n"
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            from tri_viz.tests.test_load import LoadTests

            run_dir = Path(tmp)
            present = LoadTests()._write_run(run_dir, body)
            stops = load_stops(run_dir, present)
        chunk = stops_chunk(stops, 0, CHUNK_SIZE, memory=1)
        self.assertIsNone(chunk["center"])
        self.assertIsNone(chunk["bounds"])


if __name__ == "__main__":
    unittest.main()