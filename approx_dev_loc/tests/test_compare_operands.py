"""Compare path:METHOD operand tests."""
from __future__ import annotations

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from approx_dev_loc.compare import (
    build_comparison_plan,
    compare_from_operands,
    CompareOperand,
    discover_method_files,
    main,
    parse_operand,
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


class TestCompareOperands(unittest.TestCase):
    def test_parse_operand(self):
        self.assertEqual(parse_operand("foo:A").method, "A")
        self.assertEqual(parse_operand("foo:A+").method, "A+")
        self.assertIsNone(parse_operand("foo").method)
        self.assertIsNone(parse_operand("foo:XY").method)

    def test_discover_a_plus_and_compare_pair(self):
        with tempfile.TemporaryDirectory() as td:
            run = Path(td) / "run"
            run.mkdir()
            for method in ("A", "A+"):
                row = _row(method=method, error_m="100", lookup_status="hit")
                fields = list(ESTIMATE_FIELDS)
                if method == "A+":
                    row.update({"speed_m_s": "1", "accel_m_s2": "0", "state_mode": "track"})
                    fields = fields + ["speed_m_s", "accel_m_s2", "state_mode"]
                with open(run / f"estimates_{method}.csv", "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                    w.writeheader()
                    w.writerow(row)
            files = discover_method_files(run)
            self.assertIn("A+", files)
            result = compare_from_operands(
                CompareOperand(run, "A"),
                CompareOperand(run, "A+"),
            )
            self.assertEqual(result["mode"], "single")
            self.assertEqual(result["items"][0]["id"], "A_vs_A+")

    def test_build_plan_single_and_expand(self):
        left = Path("/a")
        right = Path("/b")
        files_l = {"A": Path("x")}
        files_r = {"A": Path("y"), "B": Path("z")}
        mode, plan = build_comparison_plan(
            CompareOperand(left, "A"),
            CompareOperand(right, "R"),
            files_l,
            {"A": Path("y"), "R": Path("z")},
        )
        self.assertEqual(mode, "single")
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0].pair_id, "A_vs_R")

        mode, plan = build_comparison_plan(
            CompareOperand(left, "A"),
            CompareOperand(right, None),
            files_l,
            files_r,
        )
        self.assertEqual(mode, "expand_right")
        self.assertEqual([p.pair_id for p in plan], ["A_vs_A", "A_vs_B"])

    def test_single_pair_a_vs_r(self):
        with tempfile.TemporaryDirectory() as td:
            run = Path(td) / "run"
            run.mkdir()
            for method, err in (("A", "100"), ("R", "90")):
                row = _row(method=method, error_m=err, lookup_status="hit")
                with open(run / f"estimates_{method}.csv", "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=ESTIMATE_FIELDS)
                    w.writeheader()
                    w.writerow(row)

            result = compare_from_operands(
                CompareOperand(run, "A"),
                CompareOperand(run, "R"),
            )
            self.assertEqual(result["mode"], "single")
            self.assertEqual(len(result["items"]), 1)
            self.assertEqual(result["items"][0]["id"], "A_vs_R")

            buf = io.StringIO()
            with redirect_stdout(buf):
                main([f"{run}:A", f"{run}:R"])
            self.assertIn("A vs", buf.getvalue())
            self.assertIn(":R", buf.getvalue())

    def test_legacy_item_count(self):
        with tempfile.TemporaryDirectory() as td:
            run1 = Path(td) / "run1"
            run2 = Path(td) / "run2"
            run1.mkdir()
            run2.mkdir()
            for d in (run1, run2):
                with open(d / "estimates_A.csv", "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=ESTIMATE_FIELDS)
                    w.writeheader()
                    w.writerow(_row(lookup_status="hit", error_m="50"))
            with open(run2 / "estimates_R.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=ESTIMATE_FIELDS)
                w.writeheader()
                w.writerow(_row(method="R", lookup_status="hit", error_m="50"))

            result = compare_from_operands(CompareOperand(run1, None), CompareOperand(run2, None))
            self.assertEqual(result["mode"], "legacy")
            ids = {i["id"] for i in result["items"]}
            self.assertIn("A_vs_A", ids)
            self.assertIn("R_run2_only", ids)


if __name__ == "__main__":
    unittest.main()