"""ASCII compare table tests."""
from __future__ import annotations

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from approx_dev_loc.compare import (
    METRIC_ROWS,
    build_metric_table_rows,
    compare_runs,
    format_method_slice_table,
    main,
    _ascii_table,
)
from approx_dev_loc.output import ESTIMATE_FIELDS


def _row(**kwargs) -> dict[str, str]:
    base = {f: "" for f in ESTIMATE_FIELDS}
    base.update(
        {
            "source_file": "t.csv",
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


class TestCompareTables(unittest.TestCase):
    def test_ascii_table_aligns(self):
        text = _ascii_table(["metric", "a"], [["attempts", "10"]])
        self.assertIn("metric", text)
        self.assertIn("attempts", text)
        self.assertIn("10", text)

    def test_build_metric_table_includes_all_metric_rows(self):
        summary = {
            "attempts": 2,
            "successes": 1,
            "misses": 1,
            "unavailable": 0,
            "excluded": 0,
            "success_rate": 0.5,
            "no_estimate_rate": 0.5,
            "score": 50.0,
            "mean_residual_m": 100.0,
            "median_residual_m": 100.0,
            "p90_residual_m": 100.0,
            "frac_within_100m": 1.0,
            "frac_within_250m": 1.0,
            "frac_within_500m": 1.0,
            "distinct_cells": 1,
            "cells_no_success": 0,
            "median_per_cell_median_residual_m": 100.0,
            "mean_cell_score": 40.0,
            "frac_inside_range": 1.0,
            "median_uncertainty_m": 500.0,
            "pci_mismatch_rate_hits": 1.0,
            "match_variant_hits": {"exact": 1},
        }
        body, footer = build_metric_table_rows(summary, summary, None)
        labels = [r[0] for r in body] + [r[0] for r in footer]
        for key in METRIC_ROWS:
            self.assertIn(key, labels)
        self.assertIn("match_variant_hits:exact", labels)
        self.assertEqual(footer[0][0], "score")
        self.assertEqual(labels[-1], "score")

    def test_ascii_table_double_separator_for_footer(self):
        text = _ascii_table(
            ["metric", "a"],
            [["attempts", "1"]],
            footer_rows=[["score", "50.00"]],
        )
        lines = text.splitlines()
        sep_lines = [ln for ln in lines if set(ln.replace(" ", "")) == {"-"}]
        self.assertEqual(len(sep_lines), 2)

    def test_delta_column_on_differing_scores(self):
        s1 = {"score": 50.0, "attempts": 1, "successes": 1, "misses": 0, "unavailable": 0}
        s2 = {"score": 55.0, "attempts": 1, "successes": 1, "misses": 0, "unavailable": 0}
        text = format_method_slice_table(s1, s2, None, label_first="r1", label_second="r2")
        self.assertIn("+5.00", text)

    def test_main_stdout_contains_metric_rows(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run1 = root / "run1"
            run2 = root / "run2"
            run1.mkdir()
            run2.mkdir()

            def write(path: Path, err: str) -> None:
                row = _row(error_m=err, lookup_status="hit")
                with open(path, "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=ESTIMATE_FIELDS)
                    w.writeheader()
                    w.writerow(row)

            write(run1 / "estimates_A.csv", "100")
            write(run2 / "estimates_A.csv", "80")

            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main([str(run1), str(run2)])
            self.assertEqual(code, 0)
            out = buf.getvalue()
            self.assertIn("vs", out)
            self.assertIn(":A", out)
            self.assertIn("attempts", out)
            self.assertIn("\nscore", out)
            self.assertGreaterEqual(out.count("-----"), 2)
            self.assertIn("paired:keys_common", out)


if __name__ == "__main__":
    unittest.main()