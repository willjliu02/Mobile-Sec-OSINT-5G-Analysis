"""Whole-walk map: GNSS discovery, payload, and page output."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tri_viz.cli import main
from tri_viz.load import load_stops
from tri_viz.tests.test_load import LoadTests, _row
from tri_viz.walk import gnss_paths_from_checkpoint, load_track, walk_page, walk_payload, write_walk

GNSS_HEADER = (
    "# Fix,Provider,LatitudeDegrees,LongitudeDegrees,AltitudeMeters,SpeedMps,AccuracyMeters,"
    "BearingDegrees,UnixTimeMillis\n"
)


def _fix(lat: float, lon: float, unix_ms: int) -> str:
    return f"Fix,GPS,{lat},{lon},10.0,1.0,5.0,,{unix_ms}\n"


class WalkTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.run = self.root / "run"
        self.run.mkdir()
        body = "\n".join(
            [_row(m) for m in "AR"]
            + [
                _row("A", line_no="2", captured_time="2026-12-02T20:39:00.000",
                     est_lat="", est_lon="", lookup_status="miss", error_m=""),
                _row("R", line_no="2", captured_time="2026-12-02T20:39:00.000", error_m="150"),
            ]
        )
        present = LoadTests()._write_run(self.run, body + "\n")
        self.stops = load_stops(self.run, present)
        self.gnss = self.root / "gnss.txt"
        self.gnss.write_text(
            GNSS_HEADER + _fix(40.70, -73.99, 2000) + "Status,ignored\n" + _fix(40.69, -73.98, 1000),
            encoding="utf-8",
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _checkpoint(self, paths):
        entries = [{"name": p.name, "path": p.as_posix()} for p in paths]
        (self.run / "checkpoint.json").write_text(
            json.dumps({"trace_fingerprints": entries}), encoding="utf-8"
        )

    def test_checkpoint_lists_existing_non_csv_traces(self):
        csv = self.root / "session.csv"
        csv.write_text("x", encoding="utf-8")
        self._checkpoint([csv, self.gnss, self.root / "gone.txt"])
        self.assertEqual(gnss_paths_from_checkpoint(self.run), [self.gnss])

    def test_checkpoint_missing_or_bad(self):
        self.assertEqual(gnss_paths_from_checkpoint(self.run), [])
        (self.run / "checkpoint.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(gnss_paths_from_checkpoint(self.run), [])

    def test_track_sorted_by_time(self):
        track = load_track([self.gnss])
        self.assertEqual([t[2] for t in track], [1000, 2000])

    def test_payload_summary_and_misses(self):
        payload = walk_payload(self.stops, load_track([self.gnss]))
        self.assertEqual(payload["track_source"], "gnss")
        self.assertEqual(payload["track"], [[40.69, -73.98], [40.70, -73.99]])
        self.assertEqual(payload["methods"], ["A", "R"])
        self.assertEqual(payload["summary"]["A"]["hits"], 1)
        self.assertEqual(payload["summary"]["A"]["total"], 2)
        self.assertEqual(payload["summary"]["R"]["hits"], 2)
        self.assertEqual(payload["summary"]["R"]["median_error_m"], 100)
        miss = payload["samples"][1]["methods"]["A"]
        self.assertIsNone(miss["lat"])
        self.assertEqual(miss["lookup_status"], "miss")
        self.assertEqual(payload["samples"][0]["truth"], [40.69, -73.99])

    def test_payload_without_gnss_falls_back_to_truth(self):
        payload = walk_payload(self.stops, [])
        self.assertEqual(payload["track_source"], "truth")
        self.assertEqual(payload["track"], [])

    def test_page_escapes_script_close(self):
        payload = walk_payload(self.stops, [])
        payload["samples"][0]["gci_hex"] = "</script><b>"
        html = walk_page(payload, "a<b")
        self.assertNotIn("</script><b>", html)
        self.assertIn("<title>a&lt;b</title>", html)
        self.assertNotIn("__DATA__", html)

    def test_write_walk_uses_checkpoint(self):
        self._checkpoint([self.gnss])
        out, payload = write_walk(self.run, self.stops)
        self.assertEqual(out, self.run / "walk.html")
        self.assertTrue(out.is_file())
        self.assertEqual(len(payload["track"]), 2)

    def test_cli_walk_no_open(self):
        code = main([str(self.run), "--walk", "--gnss", str(self.gnss), "--no-open"])
        self.assertEqual(code, 0)
        self.assertTrue((self.run / "walk.html").is_file())

    def test_cli_walk_missing_gnss(self):
        code = main([str(self.run), "--walk", "--gnss", str(self.root / "nope.txt"), "--no-open"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
