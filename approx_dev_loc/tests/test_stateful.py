"""Tests for stateful method filters."""
from __future__ import annotations

import math
import unittest

from approx_dev_loc.estimate import EstimateRow, score_row
from approx_dev_loc.stateful import (
    HALF_LIFE_S,
    StatefulEstimateRow,
    _StatefulFilter,
    apply_stateful,
    batch_weighted_fit_at_now,
)
from approx_dev_loc.tests.test_core import _obs


def _snap(lat: float | None, lon: float | None, **kwargs) -> EstimateRow:
    base = dict(
        method="A",
        lookup_status="hit" if lat is not None else "miss",
        match_variant="exact",
        match_note="",
        est_lat=lat,
        est_lon=lon,
        uncertainty_m=500.0,
        r_min_m=None,
        r_max_m=None,
        db_samples=1,
        pci_mismatch=False,
        candidate_count=1,
    )
    base.update(kwargs)
    return EstimateRow(**base)


class TestStateful(unittest.TestCase):
    def test_warmup_matches_snapshot(self):
        obs_list = []
        snaps = []
        lats = [40.71, 40.7101, 40.7102]
        for i, lat in enumerate(lats):
            t = f"2026-01-01T00:00:{i:02d}"
            obs_list.append(_obs(captured_time=t, latitude=40.72, longitude=-74.0, gci=100 + i))
            snaps.append(_snap(lat, -74.01))
        out = apply_stateful(obs_list, snaps, "A+")
        for i in range(3):
            self.assertAlmostEqual(out[i].est_lat, lats[i], places=6)
            self.assertEqual(out[i].state_mode, "warmup")

    def test_truth_does_not_move_plus(self):
        obs = _obs(latitude=40.81, longitude=-74.0)
        snap = _snap(40.71, -74.01)
        row = apply_stateful([obs], [snap], "A+")[0]
        self.assertAlmostEqual(row.est_lat, 40.71, places=6)

    def test_held_after_hit(self):
        obs1 = _obs(captured_time="2026-01-01T00:00:00", gci=1)
        obs2 = _obs(captured_time="2026-01-01T00:00:05", gci=1)
        snap1 = _snap(40.71, -74.01)
        snap2 = _snap(None, None, lookup_status="miss")
        out = apply_stateful([obs1, obs2], [snap1, snap2], "A+")
        self.assertIsNotNone(out[1].est_lat)
        self.assertEqual(out[1].state_mode, "held")

    def test_cold_miss(self):
        obs = _obs()
        snap = _snap(None, None, lookup_status="miss")
        out = apply_stateful([obs], [snap], "A+")[0]
        self.assertIsNone(out.est_lat)
        self.assertEqual(out.state_mode, "cold_miss")

    def test_gap_resets(self):
        obs1 = _obs(captured_time="2026-01-01T00:00:00")
        obs2 = _obs(captured_time="2026-01-01T00:10:00")
        snap1 = _snap(40.71, -74.01)
        snap2 = _snap(40.80, -74.01)
        out = apply_stateful([obs1, obs2], [snap1, snap2], "A+")
        self.assertAlmostEqual(out[1].est_lat, 40.80, places=6)
        self.assertEqual(out[1].state_mode, "warmup")

    def test_jitter_clamp(self):
        obs_list = []
        snaps = []
        base_lat = 40.71
        for i in range(4):
            t = f"2026-01-01T00:00:{i:02d}"
            obs_list.append(_obs(captured_time=t, latitude=40.72, longitude=-74.0, gci=1))
            snaps.append(_snap(base_lat, -74.01))
        # spike on 5th second
        obs_list.append(_obs(captured_time="2026-01-01T00:00:04", latitude=40.72, longitude=-74.0, gci=1))
        snaps.append(_snap(base_lat + 0.01, -74.01))
        out = apply_stateful(obs_list, snaps, "A+")
        prev = out[3]
        spike = out[4]
        self.assertIsNotNone(prev.est_lat)
        self.assertIsNotNone(spike.est_lat)
        if prev.est_lat is not None and spike.est_lat is not None:
            dist = abs(spike.est_lat - prev.est_lat) * 111320
            self.assertLessEqual(dist, 41.0)
        self.assertIn("jitter=1", spike.match_note)

    def test_batch_parity(self):
        samples = [(1.0, 10.0, 0.0), (2.0, 20.0, 0.0), (3.0, 30.0, 0.0)]
        fit = batch_weighted_fit_at_now(samples)
        self.assertIsNotNone(fit)
        e0, n0, ve, vn = fit
        self.assertAlmostEqual(e0, 0.0, delta=2.0)
        self.assertAlmostEqual(abs(ve), 10.0, delta=1.0)

    def test_c_plus_ring_scoring(self):
        obs = _obs(latitude=40.71, longitude=-74.01)
        row = StatefulEstimateRow(
            method="C+",
            lookup_status="hit",
            match_variant="exact",
            match_note="",
            est_lat=40.71,
            est_lon=-74.00,
            uncertainty_m=50.0,
            r_min_m=10.0,
            r_max_m=200.0,
            db_samples=1,
            pci_mismatch=False,
            candidate_count=1,
        )
        _, inside = score_row(row, obs)
        self.assertIsNotNone(inside)

    def test_c_disk_before_ring(self):
        obs = _obs(latitude=40.71, longitude=-74.01)
        row = EstimateRow(
            method="C",
            lookup_status="hit",
            match_variant="exact",
            match_note="",
            est_lat=40.71,
            est_lon=-74.01,
            uncertainty_m=5.0,
            r_min_m=10.0,
            r_max_m=200.0,
            db_samples=1,
            pci_mismatch=False,
            candidate_count=1,
        )
        err, inside = score_row(row, obs)
        self.assertIsNotNone(err)
        self.assertTrue(inside)

    def test_dt_zero_no_raise(self):
        obs_list = [
            _obs(captured_time="2026-01-01T00:00:00", gci=1),
            _obs(captured_time="2026-01-01T00:00:00", gci=2),
        ]
        snaps = [_snap(40.71, -74.01), _snap(40.7102, -74.01)]
        apply_stateful(obs_list, snaps, "A+")


if __name__ == "__main__":
    unittest.main()