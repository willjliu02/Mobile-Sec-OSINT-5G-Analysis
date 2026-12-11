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

from approx_dev_loc.estimate import estimate_a, estimate_b, estimate_c, estimate_r, score_row
from approx_dev_loc.resolve import RadioKey, resolve
from approx_dev_loc.geo import TA_STEP_M, haversine_m
from approx_dev_loc.join import match_observation
from approx_dev_loc.keys import parse_gci_hex, parse_plmn, technology_to_radio
from approx_dev_loc.io_util import truncate_partial_csv_to_last_newline
from approx_dev_loc.opencellid import CellEntry, build_download_url, is_gzip_file, load_mcc_index
from approx_dev_loc.shutdown import install_handlers, request_stop, stop_requested
from approx_dev_loc.traces import NeighborObs, Observation, load_observations, parse_row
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


def _lte_obs(
    gci: int,
    tac: int,
    pci: int,
    earfcn: int | None,
    *,
    heard: list[NeighborObs] | None = None,
    lat: float = 40.72,
    lon: float = -74.01,
) -> Observation:
    return Observation(
        source_file="t.csv",
        line_no=2,
        captured_time="2026-01-01T00:00:00",
        technology="lte",
        radio="LTE",
        mcc=310,
        mnc=260,
        plmn="310260",
        gci=gci,
        gci_hex=f"{gci:08x}",
        tac=tac,
        pci=pci,
        rsrp_dbm=-90.0,
        latitude=lat,
        longitude=lon,
        accuracy_meters=5.0,
        location_provider="gps",
        sample_freshness_ms=10,
        modem_timestamp_ms=100,
        timing_advance=None,
        neighbors=[],
        earfcn=earfcn,
        heard=heard or [],
    )


class TestResolve(unittest.TestCase):
    def _idx(self, *cells: tuple[int, int, float, float, int, int]) -> dict:
        index = {}
        for tac, eci, lon, lat, rng, samples in cells:
            key = ("LTE", 310, 260, tac, eci)
            index[key] = [CellEntry("LTE", 310, 260, tac, eci, None, lon, lat, rng, samples)]
        return index

    def test_bind_same_site_majority(self):
        eci_a = 0xC8A201
        eci_b = 0xC8A207
        obs = [_lte_obs(eci_b, 22755, 276, 925)] * 6 + [_lte_obs(eci_a, 22755, 276, 925)]
        radio, _ = resolve(obs, {})
        self.assertEqual(radio[RadioKey("310260", 925, 276)].eci, eci_b)

    def test_bind_rejects_split_sites(self):
        eci_a = (0xAA << 8) | 1
        eci_b = (0xBB << 8) | 1
        obs = [_lte_obs(eci_a, 1, 10, 925)] * 6 + [_lte_obs(eci_b, 1, 10, 925)] * 6
        radio, _ = resolve(obs, {})
        self.assertNotIn(RadioKey("310260", 925, 10), radio)

    def test_cosite_inherits_sibling(self):
        eci_donor = 0xC8A208
        eci_miss = 0xC8A207
        index = self._idx((22755, eci_donor, -73.99, 40.68, 1000, 30))
        obs = [
            _lte_obs(eci_miss, 22755, 276, 925),
            _lte_obs(eci_donor, 22755, 277, 925),
        ]
        radio, _ = resolve(obs, index)
        self.assertAlmostEqual(radio[RadioKey("310260", 925, 276)].lat, 40.68)
        self.assertEqual(radio[RadioKey("310260", 925, 276)].source, "cosite")

    def test_coheard_neighbor_pci(self):
        eci_a = 0xC8A207
        eci_b = 0xC8A208
        index = self._idx((22755, eci_b, -73.99, 40.68, 1000, 30))
        heard = [NeighborObs("", 278, "lte", earfcn=925)]
        obs = [
            _lte_obs(eci_a, 22755, 276, 925, heard=heard),
            _lte_obs(eci_b, 22755, 277, 925, heard=heard),
        ]
        radio, passes = resolve(obs, index)
        self.assertGreaterEqual(passes, 2)
        key278 = RadioKey("310260", 925, 278)
        self.assertIsNotNone(radio[key278].lat)
        self.assertEqual(radio[key278].source, "coheard")

    def test_estimate_r_uses_heard_and_scores(self):
        eci = 0xC8A208
        index = self._idx((22755, eci, -74.0, 40.75, 200, 5))
        heard = [NeighborObs("", 277, "lte", earfcn=925, rsrp_dbm=-100.0)]
        ob = _lte_obs(eci, 22755, 276, 925, heard=heard, lat=40.75, lon=-74.0)
        radio, _ = resolve(
            [_lte_obs(eci, 22755, 276, 925)] * 3 + [_lte_obs(eci, 22755, 277, 925)],
            index,
        )
        er = estimate_r(radio, ob)
        self.assertEqual(er.lookup_status, "hit")
        self.assertIsNotNone(er.est_lat)
        err, inside = score_row(er, ob)
        self.assertIsNotNone(err)
        self.assertIsNotNone(inside)
        self.assertIsNone(er.r_min_m)

    def test_resolve_stops_when_idle(self):
        _, passes = resolve([], {})
        self.assertEqual(passes, 1)

    def test_observation_from_json_without_heard(self):
        ob = _obs()
        raw = ob.to_json()
        data = json.loads(raw)
        data.pop("heard", None)
        data.pop("earfcn", None)
        loaded = Observation.from_json(json.dumps(data))
        self.assertEqual(loaded.heard, [])
        self.assertIsNone(loaded.earfcn)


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