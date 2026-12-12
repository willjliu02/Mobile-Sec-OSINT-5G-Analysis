"""Per-method estimate CSV schema and writing."""
from __future__ import annotations

import csv
from pathlib import Path

METHOD_LETTERS = ("A", "B", "C", "R")
STATEFUL_METHODS = ("A+", "B+", "C+", "R+")
ALL_METHOD_IDS = METHOD_LETTERS + STATEFUL_METHODS


def _valid_method_id(method: str) -> bool:
    return method in METHOD_LETTERS or method in STATEFUL_METHODS


def estimate_csv_name(method: str, *, partial: bool = False) -> str:
    if not _valid_method_id(method):
        raise ValueError(f"invalid method {method!r}")
    suffix = ".csv.partial" if partial else ".csv"
    return f"estimates_{method}{suffix}"


def estimate_path(out_dir: Path, method: str, *, partial: bool = False) -> Path:
    return out_dir / estimate_csv_name(method, partial=partial)

ESTIMATE_FIELDS = [
    "source_file",
    "line_no",
    "captured_time",
    "technology",
    "plmn",
    "gci_hex",
    "tac",
    "pci",
    "modem_timestamp_ms",
    "method",
    "lookup_status",
    "match_variant",
    "match_note",
    "est_lat",
    "est_lon",
    "uncertainty_m",
    "r_min_m",
    "r_max_m",
    "db_samples",
    "pci_mismatch",
    "candidate_count",
    "truth_lat",
    "truth_lon",
    "gps_quality",
    "error_m",
    "inside_range",
]


def ensure_estimate_header(path: Path) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=ESTIMATE_FIELDS).writeheader()


def observation_to_csv_rows(obs, estimates, errors_inside) -> list[dict]:
    from approx_dev_loc.estimate import gps_quality

    rows = []
    for er, (err, inside) in zip(estimates, errors_inside):
        rows.append(
            {
                "source_file": obs.source_file,
                "line_no": obs.line_no,
                "captured_time": obs.captured_time,
                "technology": obs.technology,
                "plmn": obs.plmn,
                "gci_hex": obs.gci_hex,
                "tac": obs.tac,
                "pci": obs.pci,
                "modem_timestamp_ms": obs.modem_timestamp_ms,
                "method": er.method,
                "lookup_status": er.lookup_status,
                "match_variant": er.match_variant,
                "match_note": er.match_note,
                "est_lat": er.est_lat,
                "est_lon": er.est_lon,
                "uncertainty_m": er.uncertainty_m,
                "r_min_m": er.r_min_m,
                "r_max_m": er.r_max_m,
                "db_samples": er.db_samples,
                "pci_mismatch": er.pci_mismatch,
                "candidate_count": er.candidate_count,
                "truth_lat": obs.latitude,
                "truth_lon": obs.longitude,
                "gps_quality": gps_quality(obs),
                "error_m": err,
                "inside_range": inside,
            }
        )
    return rows


STATEFUL_EXTRA_FIELDS = ("speed_m_s", "accel_m_s2", "state_mode")
STATEFUL_ESTIMATE_FIELDS = list(ESTIMATE_FIELDS) + list(STATEFUL_EXTRA_FIELDS)


def stateful_observation_to_csv_rows(obs, estimates) -> list[dict]:
    from approx_dev_loc.estimate import gps_quality
    from approx_dev_loc.stateful import StatefulEstimateRow

    rows = []
    for er in estimates:
        if not isinstance(er, StatefulEstimateRow):
            raise TypeError("expected StatefulEstimateRow")
        rows.append(
            {
                "source_file": obs.source_file,
                "line_no": obs.line_no,
                "captured_time": obs.captured_time,
                "technology": obs.technology,
                "plmn": obs.plmn,
                "gci_hex": obs.gci_hex,
                "tac": obs.tac,
                "pci": obs.pci,
                "modem_timestamp_ms": obs.modem_timestamp_ms,
                "method": er.method,
                "lookup_status": er.lookup_status,
                "match_variant": er.match_variant,
                "match_note": er.match_note,
                "est_lat": er.est_lat,
                "est_lon": er.est_lon,
                "uncertainty_m": er.uncertainty_m,
                "r_min_m": er.r_min_m,
                "r_max_m": er.r_max_m,
                "db_samples": er.db_samples,
                "pci_mismatch": er.pci_mismatch,
                "candidate_count": er.candidate_count,
                "truth_lat": obs.latitude,
                "truth_lon": obs.longitude,
                "gps_quality": gps_quality(obs),
                "error_m": er.error_m,
                "inside_range": er.inside_range,
                "speed_m_s": er.speed_m_s,
                "accel_m_s2": er.accel_m_s2,
                "state_mode": er.state_mode,
            }
        )
    return rows


def write_stateful_estimates(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=STATEFUL_ESTIMATE_FIELDS)
        w.writeheader()
        w.writerows(rows)


RADIO_INDEX_FIELDS = [
    "plmn",
    "earfcn",
    "pci",
    "eci",
    "tac",
    "lat",
    "lon",
    "range_m",
    "samples",
    "source",
    "votes",
    "filled_pass",
]


def write_radio_index(path: Path, radio: dict) -> None:
    from approx_dev_loc.resolve import RadioKey

    path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    for rk, fix in sorted(radio.items(), key=lambda kv: (kv[0].plmn, kv[0].earfcn, kv[0].pci)):
        if not isinstance(rk, RadioKey):
            continue
        rows.append(
            {
                "plmn": rk.plmn,
                "earfcn": rk.earfcn,
                "pci": rk.pci,
                "eci": fix.eci if fix.eci is not None else "",
                "tac": fix.tac if fix.tac is not None else "",
                "lat": fix.lat,
                "lon": fix.lon,
                "range_m": fix.range_m,
                "samples": fix.samples,
                "source": fix.source,
                "votes": fix.votes,
                "filled_pass": fix.filled_pass,
            }
        )
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RADIO_INDEX_FIELDS)
        w.writeheader()
        w.writerows(rows)


def write_method_estimates(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=ESTIMATE_FIELDS)
        w.writeheader()
        w.writerows(rows)


def append_estimate_row(path: Path, row: dict) -> None:
    ensure_estimate_header(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=ESTIMATE_FIELDS)
        w.writerow(row)
        f.flush()


def append_observation_estimate_rows(out_dir: Path, rows: list[dict], *, partial: bool = True) -> None:
    for row in rows:
        method = row["method"]
        append_estimate_row(estimate_path(out_dir, method, partial=partial), row)