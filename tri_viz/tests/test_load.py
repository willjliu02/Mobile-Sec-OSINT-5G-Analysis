"""Grouping, partial coordinates, titles, and mode flags."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tri_viz.cli import resolve_mode
from tri_viz.load import format_detail, kind_of, load_stops, methods_present, resolve_methods, title_time

HEADER = (
    "source_file,line_no,captured_time,technology,plmn,gci_hex,tac,pci,"
    "modem_timestamp_ms,method,lookup_status,match_variant,match_note,"
    "est_lat,est_lon,uncertainty_m,r_min_m,r_max_m,db_samples,pci_mismatch,"
    "candidate_count,truth_lat,truth_lon,gps_quality,error_m,inside_range"
)

METHOD_COL = HEADER.split(",").index("method")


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
    def _write_run(self, run_dir: Path, body: str, header: str = HEADER) -> tuple[str, ...]:
        by_method: dict[str, list[str]] = {}
        for ln in body.strip().split("\n"):
            if not ln.strip():
                continue
            letter = ln.split(",")[METHOD_COL]
            by_method.setdefault(letter, []).append(ln)
        for letter, rows in by_method.items():
            (run_dir / f"estimates_{letter}.csv").write_text(
                header + "\n" + "\n".join(rows) + "\n", encoding="utf-8"
            )
        return tuple(m for m in "ABCR" if (run_dir / f"estimates_{m}.csv").is_file())

    def _stops(self, body: str, header: str = HEADER, load_methods: tuple[str, ...] | None = None):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            present = self._write_run(run_dir, body, header=header)
            letters = load_methods if load_methods is not None else present
            return load_stops(run_dir, letters)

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
            run_dir = Path(tmp)
            (run_dir / "estimates_A.csv").write_text(HEADER + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_stops(run_dir, ("A",))

    def test_rejects_missing_header_column(self):
        header = ",".join(name for name in HEADER.split(",") if name != "method")
        with self.assertRaisesRegex(ValueError, "missing columns: method"):
            self._stops(_row("A") + "\n", header=header)

    def test_allows_extra_header_column(self):
        header = HEADER + ",extra"
        stops = self._stops(_row("A") + "\n", header=header, load_methods=("A",))
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["rows"]["A"].get("extra"), "")

    def test_rejects_missing_method(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            self._write_run(run_dir, "\n".join([_row("A"), _row("C")]) + "\n")
            (run_dir / "estimates_B.csv").write_text(HEADER + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing method"):
                load_stops(run_dir, ("A", "B", "C"))

    def test_rejects_method_cell_vs_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "estimates_A.csv").write_text(HEADER + "\n" + _row("B") + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "disagrees with"):
                load_stops(run_dir, ("A",))

    def test_rejects_duplicate_method(self):
        body = "\n".join([_row("A"), _row("A", lookup_status="miss"), _row("C")]) + "\n"
        with self.assertRaisesRegex(ValueError, "duplicate method A"):
            self._stops(body)

    def test_rejects_blank_line_no(self):
        with self.assertRaisesRegex(ValueError, "blank line_no"):
            self._stops("\n".join(_row(m, line_no="") for m in "ABC") + "\n")

    def test_rejects_bad_captured_time(self):
        with self.assertRaisesRegex(ValueError, "bad captured_time"):
            self._stops("\n".join(_row(m, captured_time="not-a-time") for m in "ABC") + "\n")

    def test_rejects_bad_est_lat(self):
        with self.assertRaisesRegex(ValueError, "bad est_lat"):
            self._stops("\n".join(_row(m, est_lat="abc") for m in "ABC") + "\n")

    def test_sorts_stops_by_captured_time(self):
        late = _row("A", line_no="2", captured_time="2026-12-02T22:00:00.000")
        early = _row("A", line_no="1", captured_time="2026-12-02T20:00:00.000")
        body = "\n".join(
            [
                late,
                _row("B", line_no="2", captured_time="2026-12-02T22:00:00.000"),
                _row("C", line_no="2", captured_time="2026-12-02T22:00:00.000"),
                early,
                _row("B", line_no="1", captured_time="2026-12-02T20:00:00.000"),
                _row("C", line_no="1", captured_time="2026-12-02T20:00:00.000"),
            ]
        ) + "\n"
        stops = self._stops(body)
        self.assertEqual(len(stops), 2)
        self.assertEqual(stops[0]["captured_time"], "2026-12-02T20:00:00.000")
        self.assertEqual(stops[1]["captured_time"], "2026-12-02T22:00:00.000")

    def test_discovers_a_plus(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "estimates_A.csv").write_text(HEADER + "\n" + _row("A") + "\n", encoding="utf-8")
            (run_dir / "estimates_A+.csv").write_text(
                HEADER + "\n" + _row("A+", est_lat="41.0", est_lon="-73.98") + "\n",
                encoding="utf-8",
            )
            present = methods_present(run_dir)
            self.assertEqual(present, ("A", "A+"))
            stops = load_stops(run_dir, ("A", "A+"))
            self.assertTrue(stops[0]["methods"]["A+"]["show"])
            (run_dir / "estimates_A+.csv").write_text(
                HEADER + "\n" + _row("A+") + "\n",
                encoding="utf-8",
            )
            stops_same = load_stops(run_dir, ("A", "A+"))
            self.assertFalse(stops_same[0]["methods"]["A+"]["show"])

    def test_resolve_a_plus_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "estimates_A+.csv").write_text(HEADER + "\n" + _row("A+") + "\n")
            self.assertEqual(resolve_methods(run_dir, "A+"), ("A+",))

    def test_equal_time_keeps_file_order(self):
        first = _row("A", source_file="a.csv", line_no="1", captured_time="2026-12-02T20:00:00.000")
        second = _row("A", source_file="b.csv", line_no="1", captured_time="2026-12-02T20:00:00.000")
        body = "\n".join(
            [
                first,
                _row("B", source_file="a.csv", line_no="1", captured_time="2026-12-02T20:00:00.000"),
                _row("C", source_file="a.csv", line_no="1", captured_time="2026-12-02T20:00:00.000"),
                second,
                _row("B", source_file="b.csv", line_no="1", captured_time="2026-12-02T20:00:00.000"),
                _row("C", source_file="b.csv", line_no="1", captured_time="2026-12-02T20:00:00.000"),
            ]
        ) + "\n"
        stops = self._stops(body)
        self.assertEqual(stops[0]["rows"]["A"]["source_file"], "a.csv")
        self.assertEqual(stops[1]["rows"]["A"]["source_file"], "b.csv")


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
