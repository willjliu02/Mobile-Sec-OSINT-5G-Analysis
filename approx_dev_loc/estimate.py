"""Position estimation methods A, B, C."""
from __future__ import annotations

from dataclasses import dataclass

from approx_dev_loc.geo import TA_HALF_WIDTH_M, TA_STEP_M, haversine_m, weighted_lat_lon
from approx_dev_loc.join import match_neighbor, match_observation
from approx_dev_loc.keys import parse_plmn
from approx_dev_loc.opencellid import CellEntry
from approx_dev_loc.traces import Observation


@dataclass
class EstimateRow:
    method: str
    lookup_status: str
    match_variant: str
    match_note: str
    est_lat: float | None
    est_lon: float | None
    uncertainty_m: float | None
    r_min_m: float | None
    r_max_m: float | None
    db_samples: int | None
    pci_mismatch: bool
    candidate_count: int


def _weight(rsrp_dbm: float | None) -> float:
    if rsrp_dbm is None:
        return 1.0
    return 10 ** (rsrp_dbm / 10.0)


def estimate_a(index, obs: Observation) -> EstimateRow:
    m = match_observation(index, obs)
    if m.entry is None:
        return EstimateRow(
            "A",
            m.status,
            m.match_variant,
            "",
            None,
            None,
            None,
            None,
            None,
            None,
            m.pci_mismatch,
            m.candidate_count,
        )
    e = m.entry
    return EstimateRow(
        "A",
        m.status,
        m.match_variant,
        "",
        e.lat,
        e.lon,
        float(e.range_m) if e.range_m is not None else None,
        None,
        None,
        e.samples,
        m.pci_mismatch,
        m.candidate_count,
    )


def estimate_b(index, obs: Observation) -> EstimateRow:
    points: list[tuple[float, float, float]] = []
    misses = 0
    base = match_observation(index, obs)
    if base.entry:
        points.append((base.entry.lat, base.entry.lon, _weight(obs.rsrp_dbm)))
    else:
        misses += 1

    for n in obs.neighbors:
        try:
            mcc, mnc = parse_plmn(n.plmn) if n.plmn else (obs.mcc, obs.mnc)
        except ValueError:
            mcc, mnc = obs.mcc, obs.mnc
        ent = match_neighbor(index, n, mcc, mnc)
        if ent:
            points.append((ent.lat, ent.lon, _weight(n.rsrp_dbm)))
        else:
            misses += 1

    if not points:
        return EstimateRow(
            "B",
            base.status,
            base.match_variant,
            "no_cells",
            None,
            None,
            None,
            None,
            None,
            None,
            base.pci_mismatch,
            base.candidate_count,
        )

    lat, lon, max_km = weighted_lat_lon(points)
    note = "single_cell" if len(points) == 1 else f"cells={len(points)};misses={misses};max_km={max_km:.3f}"
    unc = float(base.entry.range_m) if base.entry and base.entry.range_m is not None else None
    return EstimateRow(
        "B",
        base.status,
        base.match_variant,
        note,
        lat,
        lon,
        unc,
        None,
        None,
        base.entry.samples if base.entry else None,
        base.pci_mismatch,
        base.candidate_count,
    )


def estimate_c(index, obs: Observation) -> EstimateRow:
    base = match_observation(index, obs)
    if obs.technology != "lte":
        return EstimateRow(
            "C",
            "unavailable",
            base.match_variant,
            "nr_or_other",
            None,
            None,
            None,
            None,
            None,
            None,
            base.pci_mismatch,
            base.candidate_count,
        )
    if obs.timing_advance is None:
        return EstimateRow(
            "C",
            "unavailable",
            base.match_variant,
            "no_timing_advance",
            None,
            None,
            None,
            None,
            None,
            None,
            base.pci_mismatch,
            base.candidate_count,
        )
    if base.entry is None:
        return EstimateRow(
            "C",
            "miss",
            base.match_variant,
            "no_tower_for_ta",
            None,
            None,
            None,
            None,
            None,
            None,
            base.pci_mismatch,
            base.candidate_count,
        )
    ta = obs.timing_advance
    r = ta * TA_STEP_M
    return EstimateRow(
        "C",
        "hit",
        base.match_variant,
        f"ta={ta}",
        base.entry.lat,
        base.entry.lon,
        None,
        max(0.0, r - TA_HALF_WIDTH_M),
        r + TA_HALF_WIDTH_M,
        base.entry.samples,
        base.pci_mismatch,
        base.candidate_count,
    )


def all_estimates(
    index: dict[tuple[str, int, int, int, int], list],
    obs: Observation,
) -> list[EstimateRow]:
    return [
        estimate_a(index, obs),
        estimate_b(index, obs),
        estimate_c(index, obs),
    ]


def gps_quality(obs: Observation) -> str:
    if (
        obs.location_provider in ("gps", "gnss")
        and obs.accuracy_meters is not None
        and obs.accuracy_meters <= 10
    ):
        return "strict"
    return "other"


def score_row(er: EstimateRow, obs: Observation) -> tuple[float | None, bool | None]:
    if er.est_lat is None or er.est_lon is None:
        return None, None
    err = haversine_m(er.est_lat, er.est_lon, obs.latitude, obs.longitude)
    inside = None
    if er.uncertainty_m is not None:
        inside = err <= er.uncertainty_m
    elif er.method == "C" and er.r_max_m is not None:
        inside = er.r_min_m <= err <= er.r_max_m if er.r_min_m is not None else err <= er.r_max_m
    return err, inside