"""Synthetic tests without network."""
from __future__ import annotations

import csv
import gzip
import io
import json
import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from approx_dev_loc.estimate import estimate_a, estimate_b, estimate_c, score_row
from approx_dev_loc.geo import TA_STEP_M, haversine_m
from approx_dev_loc.join import match_observation
from approx_dev_loc.keys import parse_gci_hex, parse_plmn, technology_to_radio
from approx_dev_loc.io_util import truncate_partial_csv_to_last_newline
from approx_dev_loc.opencellid import CellEntry, build_download_url, is_gzip_file, load_mcc_index
from approx_dev_loc.shutdown import install_handlers, request_stop, stop_requested
from approx_dev_loc.traces import Observation, load_observations, parse_row
from approx_dev_loc.validate import ValidationError, validate_token


HEADER = (
    "plmn,gci,tac,technology,latitude,longitude,rsrpDbm,accuracyMeters,"
    "capturedTime,richMeasurementJson,pci\n"
)


def _obs(**kwargs) -> Observation:
    base = dict(
        source_file="t.csv",
        line_no=2,
        captured_time="2026-01-01T00:00:00",
        technology="nr",
        radio="NR",
        mcc=310,
        mnc=260,
        plmn="310260",
        gci=4570714425,
        gci_hex="00000001106f9139",
        tac=5898240,
        pci=301,
        rsrp_dbm=-80.0,
        latitude=40.71,
        longitude=-74.01,
        accuracy_meters=4.0,
        location_provider="gps",
        sample_freshness_ms=10,
        modem_timestamp_ms=100,
        timing_advance=None,
        neighbors=[],
    )
    base.update(kwargs)
    return Observation(**base)


class TestGeo(unittest.TestCase):
    def test_zero_distance(self):
        self.assertAlmostEqual(haversine_m(40.0, -74.0, 40.0, -74.0), 0.0)

    def test_ta_step(self):
        self.assertAlmostEqual(TA_STEP_M, 78.12, places=2)


class TestKeys(unittest.TestCase):
    def test_plmn_6(self):
        self.assertEqual(parse_plmn("310260"), (310, 260))

    def test_gci_hex(self):
        self.assertEqual(parse_gci_hex("00000001106F9139"), 4570714425)

    def test_radio(self):
        self.assertEqual(technology_to_radio("nr"), "NR")


class TestJoin(unittest.TestCase):
    def _index(self):
        e = CellEntry("NR", 310, 260, 5898240, 4570714425, 301, -74.0, 40.75, 1000, 50)
        return {("NR", 310, 260, 5898240, 4570714425): [e]}

    def test_exact_hit(self):
        m = match_observation(self._index(), _obs())
        self.assertEqual(m.status, "hit")
        self.assertIsNotNone(m.entry)

    def test_miss(self):
        m = match_observation(self._index(), _obs(gci=1, gci_hex="1"))
        self.assertEqual(m.status, "miss")


class TestTracesDedupe(unittest.TestCase):
    def test_dedupe_modem_ts(self):
        rich = json.dumps(
            {
                "location_quality": {"provider": "gps"},
                "capture_context": {"sample_freshness_ms": 5},
                "serving_observation": {"modem_timestamp_ms": 99},
            }
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.csv"
            with open(p, "w", newline="", encoding="utf-8") as f:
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
                row = [
                    "310260",
                    "1106F9139",
                    "5898240",
                    "nr",
                    "40.71",
                    "-74.01",
                    "-80",
                    "4",
                    "2026-01-01T00:00:00",
                    rich,
                    "301",
                ]
                w.writerow(row)
                w.writerow(row)
            obs = load_observations([p])
            self.assertEqual(len(obs), 1)


class TestEstimate(unittest.TestCase):
    def test_b_single_cell(self):
        idx = {
            ("NR", 310, 260, 5898240, 4570714425): [
                CellEntry("NR", 310, 260, 5898240, 4570714425, 301, -74.0, 40.75, 500, 10)
            ]
        }
        ob = _obs()
        a = estimate_a(idx, ob)
        b = estimate_b(idx, ob)
        self.assertEqual(b.match_note, "single_cell")
        self.assertAlmostEqual(a.est_lat, b.est_lat)
        self.assertAlmostEqual(a.est_lon, b.est_lon)

    def test_c_unavailable_nr(self):
        c = estimate_c({}, _obs())
        self.assertEqual(c.lookup_status, "unavailable")

    def test_c_ta(self):
        idx = {
            ("LTE", 310, 260, 1, 123): [
                CellEntry("LTE", 310, 260, 1, 123, 1, -74.0, 40.75, 500, 1)
            ]
        }
        ob = _obs(
            technology="lte",
            radio="LTE",
            gci=123,
            gci_hex="7b",
            tac=1,
            timing_advance=1,
        )
        c = estimate_c(idx, ob)
        self.assertEqual(c.lookup_status, "hit")
        self.assertAlmostEqual(c.r_min_m, 78.12 - 39)
        err, _ = score_row(c, ob)
        self.assertIsNotNone(err)


class TestValidate(unittest.TestCase):
    def test_token_bad(self):
        with self.assertRaises(ValidationError):
            validate_token("bad&token", required=True)

    def test_token_ok_cached_only(self):
        validate_token(None, required=False)


class TestShutdown(unittest.TestCase):
    def test_stop_flag(self):
        from approx_dev_loc.shutdown import reset_stop_state

        reset_stop_state()
        install_handlers()
        request_stop(signal.SIGINT)
        self.assertTrue(stop_requested())
        reset_stop_state()


class TestTruncatePartial(unittest.TestCase):
    def test_torn_line(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.csv"
            p.write_bytes(b"a,b\n1,2\npart")
            truncate_partial_csv_to_last_newline(p)
            self.assertEqual(p.read_text(), "a,b\n1,2\n")


class TestDownloadUrl(unittest.TestCase):
    def test_url_host(self):
        u = build_download_url("tok", 310)
        self.assertIn("opencellid.org/ocid/downloads", u)
        self.assertIn("file=310.csv.gz", u)
        self.assertIn("token=tok", u)


class TestOpenCelliDLoad(unittest.TestCase):
    def _write_gz(self, path: Path, body: str) -> None:
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
            gz.write(body.encode())
        path.write_bytes(buf.getvalue())

    def test_headerless_mcc_index(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            row = "LTE,310,260,5898240,4570714425,301,-74.01,40.72,800,25,1,0,0,0\n"
            self._write_gz(cache / "310.csv.gz", row)
            index = load_mcc_index(cache, {310})
            self.assertEqual(len(index), 1)
            key = ("LTE", 310, 260, 5898240, 4570714425)
            self.assertIn(key, index)
            m = match_observation(index, _obs())
            self.assertEqual(m.status, "hit")
            self.assertIsNotNone(m.entry)

    def test_headed_mcc_index_skips_header(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            body = (
                "radio,mcc,net,area,cell,unit,lon,lat,range,samples,changeable,created,updated,averageSignal\n"
                "NR,310,260,5898240,4570714425,301,-74.01,40.72,800,25,1,0,0,0\n"
            )
            self._write_gz(cache / "310.csv.gz", body)
            index = load_mcc_index(cache, {310})
            self.assertEqual(len(index), 1)


class TestGzipCache(unittest.TestCase):
    def test_gzip_header(self):
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
            gz.write(b"radio,mcc,net,area,cell,unit,lon,lat,range,samples\n")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "310.csv.gz"
            p.write_bytes(buf.getvalue())
            self.assertTrue(is_gzip_file(p))


if __name__ == "__main__":
    unittest.main()