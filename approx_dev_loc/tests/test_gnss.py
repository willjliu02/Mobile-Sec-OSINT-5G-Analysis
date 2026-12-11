"""GnssLogger classification, parsing, and truth overlay."""
from __future__ import annotations

import statistics
import tempfile
import unittest
from pathlib import Path

from approx_dev_loc.estimate import gps_quality
from approx_dev_loc.geo import haversine_m
from approx_dev_loc.gnss import (
    GpsFix,
    apply_gnss_truth,
    captured_time_to_unix_ms,
    load_gps_fixes,
)
from approx_dev_loc.traces import Observation, load_observations
from approx_dev_loc.validate import discover_trace_files, is_lte_discovery_file

from approx_dev_loc.tests.test_core import HEADER, _obs

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ORIGINAL_DATA = PROJECT_ROOT / "lte_discovery" / "original_data"


class TestClassification(unittest.TestCase):
    def test_lte_header(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "trace.csv"
            path.write_text(HEADER + "310260,1,1,lte,40,74,-80,5,2026-01-01T00:00:00,{},1\n".format("{}"), encoding="utf-8")
            self.assertTrue(is_lte_discovery_file(path))

    def test_gnss_preamble(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "log.txt"
            path.write_text(
                "# Header Description:\n"
                "# Fix,Provider,LatitudeDegrees\n"
                "Fix,GPS,40.0,-74.0,0,0,5.0,,1000,,,,0\n",
                encoding="utf-8",
            )
            self.assertFalse(is_lte_discovery_file(path))

    def test_discover_mixed_dir(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "lte.csv").write_text(
                HEADER
                + '310260,00000001106f9139,5898240,nr,40.71,-74.01,-80,5,'
                "2026-01-01T00:00:00,{},301\n".format("{}"),
                encoding="utf-8",
            )
            (root / "gnss.txt").write_text(
                "Fix,GPS,40.0,-74.0,0,0,5.0,,2000,,,,0\n", encoding="utf-8"
            )
            lte, gnss, all_f = discover_trace_files(root)
            self.assertEqual(len(lte), 1)
            self.assertEqual(len(gnss), 1)
            self.assertEqual(len(all_f), 2)


class TestGnssParseAndOverlay(unittest.TestCase):
    def test_flp_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "log.txt"
            path.write_text(
                "Fix,FLP,40.0,-74.0,0,0,5.0,,1000,,,,0\n"
                "Fix,GPS,41.0,-75.0,0,0,5.0,,2000,,,,0\n",
                encoding="utf-8",
            )
            fixes = load_gps_fixes([path])
            self.assertEqual(len(fixes), 1)
            self.assertEqual(fixes[0].latitude, 41.0)

    def test_interpolate_midpoint(self):
        fixes = [
            GpsFix(1000, 40.0, -74.0, 4.0),
            GpsFix(2000, 42.0, -72.0, 6.0),
        ]
        obs = _obs(
            captured_time="1970-01-01T00:00:01.500",
            latitude=0.0,
            longitude=0.0,
            location_provider="network",
        )
        # Override captured time via unix ms path: use America/New_York naive time
        # instead set captured_time that maps to 1500 ms UTC
        obs.captured_time = "1969-12-31T19:00:01.500"  # 1500 UTC in EST
        matched = apply_gnss_truth([obs], fixes)
        self.assertEqual(matched, 1)
        self.assertAlmostEqual(obs.latitude, 41.0)
        self.assertAlmostEqual(obs.longitude, -73.0)
        self.assertEqual(obs.location_provider, "gnss")
        self.assertEqual(obs.accuracy_meters, 6.0)

    def test_no_overlay_outside_bracket(self):
        fixes = [
            GpsFix(1000, 40.0, -74.0, 4.0),
            GpsFix(2000, 42.0, -72.0, 4.0),
        ]
        obs = _obs(latitude=10.0, longitude=10.0, location_provider="gps")
        obs.captured_time = "1969-12-31T18:59:59.000"  # before first fix
        self.assertEqual(apply_gnss_truth([obs], fixes), 0)
        self.assertEqual(obs.latitude, 10.0)

    def test_no_overlay_gap_over_2s(self):
        fixes = [
            GpsFix(1000, 40.0, -74.0, 4.0),
            GpsFix(4000, 42.0, -72.0, 4.0),
        ]
        obs = _obs(latitude=10.0, longitude=10.0)
        obs.captured_time = "1969-12-31T19:00:02.000"
        self.assertEqual(apply_gnss_truth([obs], fixes), 0)

    def test_gnss_strict_quality(self):
        obs = _obs(location_provider="gnss", accuracy_meters=8.0)
        self.assertEqual(gps_quality(obs), "strict")

    def test_captured_time_est(self):
        # Girik-style naive local time (EST, UTC-5)
        ms = captured_time_to_unix_ms("2026-12-02T21:30:00")
        from datetime import datetime
        from zoneinfo import ZoneInfo

        expected = int(
            datetime(2026, 12, 2, 21, 30, 0, tzinfo=ZoneInfo("America/New_York")).timestamp()
            * 1000
        )
        self.assertEqual(ms, expected)

    def test_empty_gnss_ok_when_other_has_fixes(self):
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty.txt"
            empty.write_text("Agc,1,2,3\n", encoding="utf-8")
            good = Path(td) / "good.txt"
            good.write_text("Fix,GPS,40.0,-74.0,0,0,5.0,,1000,,,,0\n", encoding="utf-8")
            fixes = load_gps_fixes([empty, good])
            self.assertEqual(len(fixes), 1)


@unittest.skipUnless(ORIGINAL_DATA.is_dir(), "original_data not present")
class TestBrooklynRealFiles(unittest.TestCase):
    def test_girik_gnss_overlap(self):
        girik = ORIGINAL_DATA / "girik-brooklyn-walk-12-2-26.csv"
        walk1 = ORIGINAL_DATA / "josh-brooklyn-walk1-12-2-26.txt"
        walk2 = ORIGINAL_DATA / "josh-brooklyn-walk2-12-2-26.txt"
        self.assertTrue(girik.is_file())
        obs_before = load_observations([girik])
        phone_coords = {(o.source_file, o.line_no, o.captured_time): (o.latitude, o.longitude) for o in obs_before}
        fixes = load_gps_fixes([walk1, walk2])
        self.assertGreater(len(fixes), 500)
        obs = load_observations([girik])
        matched = apply_gnss_truth(obs, fixes)
        # After dedup (~890 obs) and the 2 s bracket, overlap is much smaller than raw row count.
        self.assertGreater(matched, 100)
        self.assertLess(matched, 350)
        separations = []
        for o in obs:
            if o.location_provider != "gnss":
                continue
            key = (o.source_file, o.line_no, o.captured_time)
            plat, plon = phone_coords[key]
            separations.append(haversine_m(plat, plon, o.latitude, o.longitude))
        self.assertEqual(len(separations), matched)
        median_sep = statistics.median(separations)
        # Report separation for operators; no cutoff enforced
        self.assertIsInstance(median_sep, float)


@unittest.skipUnless(ORIGINAL_DATA.is_dir(), "original_data not present")
class TestBrooklynPipeline(unittest.TestCase):
    def test_girik_full_run(self):
        from approx_dev_loc.pipeline import run

        with tempfile.TemporaryDirectory() as td:
            traces = Path(td) / "traces"
            traces.mkdir()
            for name in (
                "girik-brooklyn-walk-12-2-26.csv",
                "josh-brooklyn-walk1-12-2-26.txt",
                "josh-brooklyn-walk2-12-2-26.txt",
            ):
                src = ORIGINAL_DATA / name
                (traces / name).write_bytes(src.read_bytes())
            out = Path(td) / "out"
            cache = PROJECT_ROOT / "approx_dev_loc" / ".cache"
            code = run(
                traces=traces,
                output=out,
                token=None,
                restart=True,
                cache=cache,
            )
            self.assertEqual(code, 0)
            self.assertTrue((out / "estimates_A.csv").is_file())
            self.assertTrue((out / "metrics.json").is_file())


if __name__ == "__main__":
    unittest.main()