"""CLI --help epilog smoke tests."""
from __future__ import annotations

import unittest

from approx_dev_loc.cli import build_parser as build_loc_parser
from approx_dev_loc.compare import build_parser as build_compare_parser
from tri_viz.cli import build_parser as build_tri_viz_parser


class TestUsageHelp(unittest.TestCase):
    def test_approx_dev_loc_help_mentions_outputs(self):
        text = build_loc_parser().format_help()
        self.assertIn("estimates_A", text)
        self.assertIn("gps_quality=strict", text)

    def test_compare_help_mentions_scoring(self):
        text = build_compare_parser().format_help()
        self.assertIn("estimates_A", text)
        self.assertIn("compare_metrics.md", text)

    def test_tri_viz_help_mentions_legend(self):
        text = build_tri_viz_parser().format_help()
        self.assertIn("method R", text)
        self.assertIn("approx_dev_loc --help", text)


if __name__ == "__main__":
    unittest.main()