"""Fail-fast validation tests."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from approx_dev_loc.validate import (
    ValidationError,
    scan_csv_headers_and_rows,
    validate_output_dir,
    validate_token,
    validate_traces_dir,
)


class TestFailFast(unittest.TestCase):
    def test_missing_traces(self):
        with self.assertRaises(ValidationError):
            validate_traces_dir(Path("/nonexistent/traces"))

    def test_output_is_file(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "out"
            f.write_text("x", encoding="utf-8")
            with self.assertRaises(ValidationError):
                validate_output_dir(f)

    def test_missing_column(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.csv"
            p.write_text("plmn,gci\n310260,ab\n", encoding="utf-8")
            _, errs = scan_csv_headers_and_rows([p])
            self.assertTrue(errs)

    def test_token_whitespace(self):
        with self.assertRaises(ValidationError):
            validate_token(" \n", required=True)


if __name__ == "__main__":
    unittest.main()