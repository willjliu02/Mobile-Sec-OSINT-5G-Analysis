"""Grouping, partial coordinates, titles, and mode flags."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tri_viz.cli import resolve_mode
from tri_viz.load import format_detail, kind_of, load_stops, title_time

HEADER = (
    "source_file,line_no,captured_time,technology,plmn,gci_hex,tac,pci,"
    "modem_timestamp_ms,method,lookup_status,match_variant,match_note,"
    "est_lat,est_lon,uncertainty_m,r_min_m,r_max_m,db_samples,pci_mismatch,"
    "candidate_count,truth_lat,truth_lon,gps_quality,error_m,inside_range"
)


def _row(method, **overrides) -> str:
    fields = {
        "source_file": "walk.csv",
        "line_no": "1",
        "captured_time": "2026-12-02T20:38:55.006",
        "technology": "lte",
        "plmn": "310260",
        "gci_hex": "abc",
        "tac": "1",
        "pci": "2",
        "modem_timestamp_ms": "3",
        "method": method,
        "lookup_status": "hit",
        "match_variant": "exact",
        "match_note": "",
        "est_lat": "40.68",
        "est_lon": "-73.98",
        "uncertainty_m": "1000",
        "r_min_m": "",
        "r_max_m": "",
        "db_samples": "4",
        "pci_mismatch": "False",
        "candidate_count": "1",
        "truth_lat": "40.69",
        "truth_lon": "-73.99",
        "gps_quality": "other",
        "error_m": "50",
        "inside_range": "True",
    }
    fields.update(overrides)
    return ",".join(fields[name] for name in HEADER.split(","))


class LoadTests(unittest.TestCase):
    def _stops(self, body: str):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "estimates.csv"
            path.write_text(HEADER + "\n" + body, encoding="utf-8")
            return load_stops(path)

    def test_groups_trio_and_hides_identical_b(self):
        stops = self._stops("\n".join(_row(m) for m in "ABC") + "\n")
        self.assertEqual(len(stops), 1)
        self.assertTrue(stops[0]["methods"]["A"]["show"])
        self.assertFalse(stops[0]["methods"]["B"]["show"])
        self.assertEqual(stops[0]["title"], "12/02/2026 20:38:55")

    def test_shows_b_when_it_moves(self):
        stops = self._stops(
            "\n".join([_row("A"), _row("B", est_lat="40.70"), _row("C")]) + "\n"
        )
        self.assertTrue(stops[0]["methods"]["B"]["show"])

    def test_partial_coordinates_are_lines(self):
        self.assertEqual(kind_of(1.0, None), "line_lat")
        self.assertEqual(kind_of(None, 2.0), "line_lon")
        self.assertEqual(kind_of(None, None), "miss")
        stops = self._stops(
            "\n".join(
                [
                    _row("A", est_lon="", uncertainty_m=""),
                    _row("B", est_lat="", est_lon="-73.5"),
                    _row("C", est_lat="", est_lon=""),
                ]
            )
            + "\n"
        )
        methods = stops[0]["methods"]
        self.assertEqual(methods["A"]["kind"], "line_lat")
        self.assertEqual(methods["A"]["half_m"], 1000.0)
        self.assertTrue(methods["A"]["show"])
        self.assertEqual(methods["B"]["kind"], "line_lon")
        self.assertEqual(methods["C"]["kind"], "miss")
        self.assertFalse(methods["C"]["show"])

    def test_detail_is_key_value(self):
        stops = self._stops("\n".join(_row(m, match_note="ta=1" if m == "C" else "") for m in "ABC") + "\n")
        text = format_detail(stops[0], 1, 4)
        self.assertIn("sample: 1/4", text)
        self.assertIn("source_file: walk.csv", text)
        self.assertIn("captured_time: 2026-12-02T20:38:55.006", text)
        self.assertIn("\nA:\n", text)
        self.assertIn("  est_lat: 40.68", text)
        self.assertIn("  match_note: ta=1", text)
        self.assertNotIn("{", text)
        self.assertNotIn(",", text.split("\nA:")[0])

    def test_title_time(self):
        self.assertEqual(title_time("2026-12-02T20:38:55.006"), "12/02/2026 20:38:55")
        self.assertEqual(title_time(""), "tri_viz")
        self.assertEqual(title_time("not-a-time"), "not-a-time")

    def test_empty_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "estimates.csv"
            path.write_text(HEADER + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_stops(path)


class ModeTests(unittest.TestCase):
    def test_defaults_to_stream(self):
        interactive, speed, note = resolve_mode(False, False, 1, None)
        self.assertFalse(interactive)
        self.assertEqual(speed, 2.0)
        self.assertIsNone(note)

    def test_rejects_bad_flags(self):
        with self.assertRaises(ValueError):
            resolve_mode(True, True, 1, None)
        with self.assertRaises(ValueError):
            resolve_mode(False, False, 0, None)
        with self.assertRaises(ValueError):
            resolve_mode(False, False, 1, 0)

    def test_speed_ignored_when_interactive(self):
        interactive, speed, note = resolve_mode(True, False, 3, 5)
        self.assertTrue(interactive)
        self.assertEqual(speed, 0.0)
        self.assertIn("ignored", note or "")


if __name__ == "__main__":
    unittest.main()
