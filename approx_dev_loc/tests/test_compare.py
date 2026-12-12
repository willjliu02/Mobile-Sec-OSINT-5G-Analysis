"""Tests for run comparison."""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from approx_dev_loc.compare import (
    classify_row,
    compare_runs,
    discover_method_files,
    main,
    point_error_m,
    residual_m,
    summarize_rows,
)
from approx_dev_loc.output import ESTIMATE_FIELDS


def _row(**kwargs) -> dict[str, str]:
    base = {f: "" for f in ESTIMATE_FIELDS}
    base.update(
        {
            "source_file": "t.csv",
            "line_no": "1",
            "modem_timestamp_ms": "100",
            "gci_hex": "abc",
            "truth_lat": "40.0",
            "truth_lon": "-74.0",
            "gps_quality": "strict",
            "method": "A",
        }
    )
    for k, v in kwargs.items():
        base[k] = str(v) if v is not None else ""
    return base


class TestCompareLogic(unittest.TestCase):
    def test_unavailable_not_miss(self):
        row = _row(lookup_status="unavailable", match_variant="exact")
        cls, res = classify_row(row)
        self.assertEqual(cls, "unavailable")
        self.assertIsNone(res)

        summary = summarize_rows([row], slice_label="all")
        self.assertEqual(summary["misses"], 0)
        self.assertEqual(summary["unavailable"], 1)
        self.assertEqual(summary["attempts"], 1)

    def test_c_ring_residual_zero_when_truth_in_band(self):
        row = _row(
            method="C",
            lookup_status="hit",
            est_lat="40.01",
            est_lon="-74.01",
            error_m="500",
            r_min_m="400",
            r_max_m="600",
        )
        err = point_error_m(row)
        self.assertEqual(err, 500.0)
        self.assertEqual(residual_m(row, err), 0.0)
        cls, res = classify_row(row)
        self.assertEqual(cls, "success")
        self.assertEqual(res, 0.0)

    def test_c_ring_residual_outside_band(self):
        row = _row(
            method="C",
            lookup_status="hit",
            error_m="300",
            r_min_m="400",
            r_max_m="600",
        )
        self.assertEqual(residual_m(row, 300.0), 100.0)

    def test_two_rows_one_cell_scores_differently(self):
        hit = _row(
            modem_timestamp_ms="1",
            error_m="50",
            lookup_status="hit",
            gci_hex="cell1",
        )
        miss = _row(
            modem_timestamp_ms="2",
            lookup_status="miss",
            gci_hex="cell1",
            error_m="",
        )
        summary = summarize_rows([hit, miss], slice_label="all")
        self.assertEqual(summary["distinct_cells"], 1)
        self.assertLess(summary["score"], 100.0)


class TestCompareRuns(unittest.TestCase):
    def test_pairing_and_unpaired_r(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run1 = root / "run1"
            run2 = root / "run2"
            run1.mkdir()
            run2.mkdir()

            def write_est(path: Path, rows: list[dict[str, str]]) -> None:
                with open(path, "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=ESTIMATE_FIELDS)
                    w.writeheader()
                    for r in rows:
                        w.writerow(r)

            a1 = _row(modem_timestamp_ms="1", error_m="100", lookup_status="hit")
            b1 = _row(modem_timestamp_ms="1", error_m="100", lookup_status="hit", method="B")
            write_est(run1 / "estimates_A.csv", [a1])
            write_est(run1 / "estimates_B.csv", [b1])

            a2 = _row(modem_timestamp_ms="1", error_m="80", lookup_status="hit")
            b2 = _row(modem_timestamp_ms="1", error_m="80", lookup_status="hit", method="B")
            r2 = _row(modem_timestamp_ms="1", error_m="90", lookup_status="hit", method="R")
            write_est(run2 / "estimates_A.csv", [a2])
            write_est(run2 / "estimates_B.csv", [b2])
            write_est(run2 / "estimates_R.csv", [r2])

            self.assertEqual(discover_method_files(run1), {"A": run1 / "estimates_A.csv", "B": run1 / "estimates_B.csv"})

            result = compare_runs(run1, run2)
            self.assertEqual(result["mode"], "legacy")
            self.assertEqual(result["paired_methods"], ["A", "B"])
            self.assertEqual(result["unpaired_second_only"], ["R"])

            a_item = next(i for i in result["items"] if i["id"] == "A_vs_A")
            paired = a_item["paired"]["all_rows"]
            self.assertEqual(paired["second_closer"], 1)
            self.assertGreater(paired["median_delta_first_minus_second_m"], 0)

            out_json = root / "out.json"
            code = main([str(run1), str(run2), "--json", str(out_json)])
            self.assertEqual(code, 0)
            data = json.loads(out_json.read_text())
            self.assertIn("items", data)


if __name__ == "__main__":
    unittest.main()