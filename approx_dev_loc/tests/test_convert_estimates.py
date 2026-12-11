"""Legacy combined estimate CSV conversion."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from approx_dev_loc.convert_estimates import convert_directory
from tri_viz.tests.test_load import HEADER, _row


class ConvertEstimatesTests(unittest.TestCase):
    def test_split_and_rename(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            combined = run_dir / "estimates.csv"
            gap = run_dir / "gap_estimates.csv"
            combined.write_text(
                HEADER + "\n" + "\n".join(_row(m) for m in "ABC") + "\n",
                encoding="utf-8",
            )
            gap.write_text(HEADER + "\n" + _row("R") + "\n", encoding="utf-8")
            convert_directory(run_dir)
            self.assertFalse(combined.is_file())
            self.assertFalse(gap.is_file())
            for letter in "ABC":
                path = run_dir / f"estimates_{letter}.csv"
                self.assertTrue(path.is_file())
                lines = path.read_text(encoding="utf-8").strip().split("\n")
                self.assertEqual(len(lines), 2)
                self.assertIn(f",{letter},", lines[1])
            r_path = run_dir / "estimates_R.csv"
            self.assertTrue(r_path.is_file())
            self.assertIn(",R,", r_path.read_text(encoding="utf-8"))

    def test_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            combined = run_dir / "estimates.csv"
            combined.write_text(HEADER + "\n" + _row("A") + "\n", encoding="utf-8")
            convert_directory(run_dir)
            before = (run_dir / "estimates_A.csv").read_bytes()
            convert_directory(run_dir)
            self.assertEqual((run_dir / "estimates_A.csv").read_bytes(), before)

    def test_rejects_bad_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "estimates.csv").write_text("bad\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                convert_directory(run_dir)
            self.assertTrue((run_dir / "estimates.csv").is_file())


if __name__ == "__main__":
    unittest.main()