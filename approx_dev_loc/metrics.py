"""Aggregate evaluation metrics."""
from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return s[int(k)]
    return s[f] + (s[c] - s[f]) * (k - f)


def samples_bucket(n: int | None) -> str:
    if n is None:
        return "unknown"
    if n <= 1:
        return "1"
    if n <= 10:
        return "2-10"
    if n <= 100:
        return "11-100"
    return "101+"


def range_bucket(r: float | None) -> str:
    if r is None:
        return "unknown"
    if r < 500:
        return "<500"
    if r <= 2000:
        return "500-2000"
    return ">2000"


def compute_metrics_from_paths(estimates_paths: list[Path]) -> dict:
    rows: list[dict] = []
    for path in estimates_paths:
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(row)
    return _compute_metrics_rows(rows)


def compute_metrics(estimates_path: Path) -> dict:
    rows: list[dict] = []
    with open(estimates_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)
    return _compute_metrics_rows(rows)


def _compute_metrics_rows(rows: list[dict]) -> dict:
    by_group: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        key = (
            row.get("method"),
            row.get("technology"),
            row.get("source_file"),
            samples_bucket(int(row["db_samples"]) if row.get("db_samples") else None),
            range_bucket(float(row["uncertainty_m"]) if row.get("uncertainty_m") else None),
            row.get("gps_quality"),
        )
        by_group[key].append(row)

    groups_out = []
    for key, items in sorted(by_group.items()):
        method, tech, src, sb, rb, gq = key
        errors = []
        inside = []
        hits = 0
        total_a_obs = set()
        for it in items:
            if it.get("lookup_status") == "hit" or it.get("lookup_status") == "ambiguous":
                if method == "A":
                    obs_id = (it.get("source_file"), it.get("modem_timestamp_ms"), it.get("gci_hex"))
                    total_a_obs.add(obs_id)
                    hits += 1
            err_raw = it.get("error_m")
            if err_raw not in (None, ""):
                errors.append(float(err_raw))
            ins_raw = it.get("inside_range")
            if ins_raw in ("True", "true", "1"):
                inside.append(True)
            elif ins_raw in ("False", "false", "0"):
                inside.append(False)

        def frac_within(m: float) -> float | None:
            if not errors:
                return None
            return sum(1 for e in errors if e <= m) / len(errors)

        groups_out.append(
            {
                "method": method,
                "technology": tech,
                "source_file": src,
                "samples_bucket": sb,
                "range_bucket": rb,
                "gps_quality": gq,
                "count": len(items),
                "hit_rate_method_a": (hits / len(items)) if method == "A" and items else None,
                "median_error_m": statistics.median(errors) if errors else None,
                "p67_error_m": _percentile(errors, 67),
                "p90_error_m": _percentile(errors, 90),
                "p95_error_m": _percentile(errors, 95),
                "frac_within_100m": frac_within(100),
                "frac_within_250m": frac_within(250),
                "frac_within_500m": frac_within(500),
                "frac_inside_range": (sum(inside) / len(inside)) if inside else None,
            }
        )

    # Global method A hit rate over unique observations
    a_rows = [r for r in rows if r.get("method") == "A"]
    unique_obs = {(r["source_file"], r.get("modem_timestamp_ms"), r.get("gci_hex")) for r in a_rows}
    a_hits = sum(
        1
        for r in a_rows
        if r.get("lookup_status") in ("hit", "ambiguous")
    )
    global_hit = a_hits / len(a_rows) if a_rows else None

    all_errors = [float(r["error_m"]) for r in rows if r.get("error_m") not in (None, "")]

    return {
        "global": {
            "rows": len(rows),
            "method_a_hit_rate": global_hit,
            "unique_observations_method_a": len(unique_obs),
            "median_error_m_all": statistics.median(all_errors) if all_errors else None,
            "p67_error_m_all": _percentile(all_errors, 67),
            "p90_error_m_all": _percentile(all_errors, 90),
            "p95_error_m_all": _percentile(all_errors, 95),
            "frac_within_500m_all": (
                sum(1 for e in all_errors if e <= 500) / len(all_errors) if all_errors else None
            ),
        },
        "groups": groups_out,
    }


def write_metrics(path: Path, metrics: dict) -> None:
    path.write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n", encoding="utf-8")