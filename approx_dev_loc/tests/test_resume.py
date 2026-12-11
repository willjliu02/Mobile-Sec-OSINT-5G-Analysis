"""Checkpoint resume with a local OpenCelliD cache (no network)."""
from __future__ import annotations

import csv
import gzip
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from approx_dev_loc.pipeline import run
from approx_dev_loc.shutdown import reset_stop_state


def _write_trace(path: Path) -> None:
    rich = json.dumps(
        {
            "location_quality": {"provider": "gps"},
            "capture_context": {"sample_freshness_ms": 1},
            "serving_observation": {"modem_timestamp_ms": 42},
            "neighbor_cells": [],
        }
    )
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "plmn",
                "gci",
                "tac",
                "technology",
                "latitude",
                "longitude",
                "rsrpDbm",
                "accuracyMeters",
                "capturedTime",
                "richMeasurementJson",
                "pci",
            ]
        )
        w.writerow(
            [
                "310260",
                "00000001106F9139",
                "5898240",
                "nr",
                "40.71081",
                "-74.00902",
                "-86",
                "4",
                "2026-11-09T19:41:34",
                rich,
                "301",
            ]
        )


def _write_mcc_gz(path: Path) -> None:
    buf = BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        body = (
            "radio,mcc,net,area,cell,unit,lon,lat,range,samples,changeable,created,updated,averageSignal\n"
            "NR,310,260,5898240,4570714425,301,-74.01,40.72,800,25,1,0,0,0\n"
        )
        gz.write(body.encode())
    path.write_bytes(buf.getvalue())


class TestResume(unittest.TestCase):
    def setUp(self):
        reset_stop_state()

    def test_full_run_cached(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            traces = root / "traces"
            traces.mkdir()
            out = root / "out"
            cache = root / "cache"
            cache.mkdir()
            _write_trace(traces / "one.csv")
            _write_mcc_gz(cache / "310.csv.gz")

            code = run(traces=traces, output=out, token=None, restart=False, cache=cache)
            self.assertEqual(code, 0)
            est_a = out / "estimates_A.csv"
            self.assertTrue(est_a.is_file())
            text = est_a.read_text(encoding="utf-8")
            self.assertIn("est_lat", text)
            self.assertIn("40.72", text)

            code2 = run(traces=traces, output=out, token=None, restart=False, cache=cache)
            self.assertEqual(code2, 0)


if __name__ == "__main__":
    unittest.main()