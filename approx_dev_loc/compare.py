"""Compare per-method estimate CSVs across runs."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from approx_dev_loc.geo import haversine_m
from approx_dev_loc.metrics import _percentile
from approx_dev_loc.usage_text import COMPARE_OUTPUT_HELP, READ_APPROX_OUTPUTS

_ESTIMATE_FILE = re.compile(r"^estimates_([A-Z]\+?)\.csv$", re.IGNORECASE)
_TIE_M = 1.0
_SCORE_SCALE_M = 250.0
_NA = "n/a"
_DASH = "—"

METRIC_ROWS: tuple[str, ...] = (
    "attempts",
    "successes",
    "misses",
    "unavailable",
    "excluded",
    "success_rate",
    "no_estimate_rate",
    "mean_residual_m",
    "median_residual_m",
    "p90_residual_m",
    "frac_within_100m",
    "frac_within_250m",
    "frac_within_500m",
    "distinct_cells",
    "cells_no_success",
    "median_per_cell_median_residual_m",
    "mean_cell_score",
    "frac_inside_range",
    "median_uncertainty_m",
    "pci_mismatch_rate_hits",
)

PAIRED_ROW_KEYS: tuple[tuple[str, str], ...] = (
    ("paired:keys_common", "keys_common"),
    ("paired:both_success", "both_success"),
    ("paired:run2_closer", "second_closer"),
    ("paired:run2_farther", "second_farther"),
    ("paired:tie_within_1m", "tie_within_1m"),
    ("paired:changed_count", "changed_count"),
    ("paired:median_delta_run1_minus_run2_m", "median_delta_first_minus_second_m"),
    ("paired:estimates_gained_run2", "estimates_gained_in_second"),
    ("paired:estimates_lost_run2", "estimates_lost_in_second"),
)

_COUNT_KEYS = frozenset(
    {
        "attempts",
        "successes",
        "misses",
        "unavailable",
        "excluded",
        "distinct_cells",
        "cells_no_success",
    }
)
_RATE_KEYS = frozenset(
    {
        "success_rate",
        "no_estimate_rate",
        "frac_within_100m",
        "frac_within_250m",
        "frac_within_500m",
        "frac_inside_range",
        "pci_mismatch_rate_hits",
    }
)
_RESIDUAL_KEYS = frozenset(
    {
        "mean_residual_m",
        "median_residual_m",
        "p90_residual_m",
        "median_per_cell_median_residual_m",
        "median_uncertainty_m",
    }
)
_SCORE_KEYS = frozenset({"score", "mean_cell_score"})


def discover_method_files(run_dir: Path) -> dict[str, Path]:
    if not run_dir.is_dir():
        return {}
    out: dict[str, Path] = {}
    for path in sorted(run_dir.iterdir()):
        m = _ESTIMATE_FILE.match(path.name)
        if m:
            out[m.group(1).upper()] = path
    return out


def load_rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _parse_float(raw: str | None) -> float | None:
    if raw is None or raw == "":
        return None
    return float(raw)


def _has_truth(row: dict[str, str]) -> bool:
    return row.get("truth_lat") not in (None, "") and row.get("truth_lon") not in (None, "")


def _has_point(row: dict[str, str]) -> bool:
    return row.get("est_lat") not in (None, "") and row.get("est_lon") not in (None, "")


def point_error_m(row: dict[str, str]) -> float | None:
    raw = row.get("error_m")
    if raw not in (None, ""):
        return float(raw)
    if _has_point(row) and _has_truth(row):
        return haversine_m(
            float(row["est_lat"]),
            float(row["est_lon"]),
            float(row["truth_lat"]),
            float(row["truth_lon"]),
        )
    return None


def residual_m(row: dict[str, str], point_err: float) -> float:
    r_min = row.get("r_min_m")
    r_max = row.get("r_max_m")
    if r_min not in (None, "") and r_max not in (None, ""):
        lo, hi = float(r_min), float(r_max)
        if lo <= point_err <= hi:
            return 0.0
        if point_err < lo:
            return lo - point_err
        return point_err - hi
    return point_err


def classify_row(row: dict[str, str]) -> tuple[str, float | None]:
    """Return row class and residual when successful."""
    point_err = point_error_m(row)
    if point_err is not None:
        return "success", residual_m(row, point_err)

    if row.get("lookup_status") == "unavailable":
        return "unavailable", None

    if _has_truth(row) or row.get("lookup_status") == "miss":
        return "miss", None

    return "excluded", None


def obs_key(row: dict[str, str]) -> tuple[str, str, str] | None:
    if "source_file" not in row or "modem_timestamp_ms" not in row or "gci_hex" not in row:
        return None
    return (row["source_file"], row["modem_timestamp_ms"], row["gci_hex"])


def row_closeness(residual: float) -> float:
    return math.exp(-residual / _SCORE_SCALE_M)


def _inside_bool(raw: str | None) -> bool | None:
    if raw in ("True", "true", "1"):
        return True
    if raw in ("False", "false", "0"):
        return False
    return None


def _frac_within(residuals: list[float], limit: float) -> float | None:
    if not residuals:
        return None
    return sum(1 for r in residuals if r <= limit) / len(residuals)


def _per_cell_stats(
    rows: list[dict[str, str]],
    row_meta: list[tuple[str, float | None]],
) -> dict:
    if not rows or rows[0].get("gci_hex") is None:
        return {}
    by_cell: dict[str, list[tuple[str, float | None]]] = defaultdict(list)
    for row, meta in zip(rows, row_meta):
        cls, _ = meta
        if cls == "excluded":
            continue
        gci = row.get("gci_hex") or ""
        by_cell[gci].append(meta)

    cell_scores: list[float] = []
    cell_medians: list[float] = []
    cells_no_success = 0

    for _gci, items in by_cell.items():
        n = len(items)
        succ_res = [res for cls, res in items if cls == "success" and res is not None]
        hit_rate = len(succ_res) / n if n else 0.0
        if succ_res:
            med = statistics.median(succ_res)
            cell_medians.append(med)
            cell_scores.append(100.0 * hit_rate * math.exp(-med / _SCORE_SCALE_M))
        else:
            cells_no_success += 1
            cell_scores.append(0.0)

    return {
        "distinct_cells": len(by_cell),
        "cells_no_success": cells_no_success,
        "median_per_cell_median_residual_m": statistics.median(cell_medians) if cell_medians else None,
        "mean_cell_score": statistics.mean(cell_scores) if cell_scores else None,
    }


def summarize_rows(rows: list[dict[str, str]], *, slice_label: str) -> dict:
    attempts = successes = misses = unavailable = excluded = 0
    residuals: list[float] = []
    inside_range: list[bool] = []
    uncertainty_m: list[float] = []
    pci_mismatch_hits = 0
    hit_rows = 0
    match_variant_hits: dict[str, int] = defaultdict(int)
    row_meta: list[tuple[str, float | None]] = []
    by_key: dict[tuple[str, str, str], tuple[str, float | None]] = {}
    score_sum = 0.0

    for row in rows:
        cls, res = classify_row(row)
        row_meta.append((cls, res))
        key = obs_key(row)
        if key is not None:
            by_key[key] = (cls, res)

        if cls == "excluded":
            excluded += 1
            continue

        attempts += 1
        if cls == "success":
            successes += 1
            assert res is not None
            residuals.append(res)
            score_sum += row_closeness(res)
            ins = _inside_bool(row.get("inside_range"))
            if ins is not None:
                inside_range.append(ins)
            u = _parse_float(row.get("uncertainty_m"))
            if u is not None:
                uncertainty_m.append(u)
        elif cls == "unavailable":
            unavailable += 1
        else:
            misses += 1

        if row.get("lookup_status") in ("hit", "ambiguous"):
            hit_rows += 1
            mv = row.get("match_variant") or "unknown"
            match_variant_hits[mv] += 1
            if row.get("pci_mismatch") in ("True", "true", "1"):
                pci_mismatch_hits += 1

    score = (100.0 * score_sum / attempts) if attempts else None
    cell = _per_cell_stats(rows, row_meta)

    return {
        "label": slice_label,
        "attempts": attempts,
        "successes": successes,
        "misses": misses,
        "unavailable": unavailable,
        "excluded": excluded,
        "success_rate": successes / attempts if attempts else None,
        "no_estimate_rate": (misses + unavailable) / attempts if attempts else None,
        "score": score,
        "mean_residual_m": statistics.mean(residuals) if residuals else None,
        "median_residual_m": statistics.median(residuals) if residuals else None,
        "p90_residual_m": _percentile(residuals, 90),
        "frac_within_100m": _frac_within(residuals, 100),
        "frac_within_250m": _frac_within(residuals, 250),
        "frac_within_500m": _frac_within(residuals, 500),
        "frac_inside_range": (sum(inside_range) / len(inside_range)) if inside_range else None,
        "median_uncertainty_m": statistics.median(uncertainty_m) if uncertainty_m else None,
        "pci_mismatch_rate_hits": (pci_mismatch_hits / hit_rows) if hit_rows else None,
        "match_variant_hits": dict(match_variant_hits),
        "by_key": by_key,
        **cell,
    }


def _filter_gps(rows: list[dict[str, str]], quality: str | None) -> list[dict[str, str]]:
    if quality is None:
        return rows
    return [r for r in rows if r.get("gps_quality") == quality]


def summarize_file(rows: list[dict[str, str]], method: str, run_label: str) -> dict:
    has_gps = any(r.get("gps_quality") for r in rows)
    slices: dict[str, dict] = {}
    order = ["strict", "all"] if has_gps else ["all"]
    for name in order:
        if name == "strict":
            subset = _filter_gps(rows, "strict")
        else:
            subset = rows
        label = f"gps_quality={name}" if name == "strict" else "all_rows"
        summary = summarize_rows(subset, slice_label=label)
        by_key = summary.pop("by_key")
        slices[label] = summary
        summary["_by_key"] = by_key
    return {"method": method, "run": run_label, "slices": slices}


def _public_slice(summary: dict) -> dict:
    return {k: v for k, v in summary.items() if not k.startswith("_")}


def compare_paired(
    first: dict,
    second: dict,
    *,
    slice_key: str,
) -> dict | None:
    a = first["slices"].get(slice_key)
    b = second["slices"].get(slice_key)
    if a is None or b is None:
        return None
    keys_a = a.get("_by_key", {})
    keys_b = b.get("_by_key", {})
    common = set(keys_a) & set(keys_b)
    closer = farther = tie = 0
    deltas_both: list[float] = []
    gained = lost = 0

    for key in common:
        cls_a, res_a = keys_a[key]
        cls_b, res_b = keys_b[key]
        if cls_a == "success" and cls_b == "success":
            assert res_a is not None and res_b is not None
            delta = res_a - res_b
            deltas_both.append(delta)
            if abs(delta) < _TIE_M:
                tie += 1
            elif delta > 0:
                closer += 1
            else:
                farther += 1
        elif cls_a != "success" and cls_b == "success":
            gained += 1
        elif cls_a == "success" and cls_b != "success":
            lost += 1

    changed = closer + farther
    return {
        "keys_common": len(common),
        "both_success": len(deltas_both),
        "second_closer": closer,
        "second_farther": farther,
        "tie_within_1m": tie,
        "changed_count": changed,
        "median_delta_first_minus_second_m": statistics.median(deltas_both) if deltas_both else None,
        "estimates_gained_in_second": gained,
        "estimates_lost_in_second": lost,
    }


_METHOD_LETTERS = frozenset("ABCR")
_OPERAND_METHOD = re.compile(r"^[A-Za-z]\+?$")


@dataclass(frozen=True)
class CompareOperand:
    path: Path
    method: str | None


@dataclass(frozen=True)
class ComparisonPairSpec:
    left_path: Path
    left_method: str
    right_path: Path
    right_method: str
    pair_id: str


def parse_operand(raw: str) -> CompareOperand:
    if ":" in raw:
        path_part, suffix = raw.rsplit(":", 1)
        if _OPERAND_METHOD.match(suffix):
            upper = suffix.upper()
            if upper in _METHOD_LETTERS or upper in ("A+", "B+", "C+", "R+"):
                return CompareOperand(Path(path_part), upper)
    return CompareOperand(Path(raw), None)


def resolve_operand(op: CompareOperand, cwd: Path) -> CompareOperand:
    path = op.path
    if not path.is_absolute():
        path = (cwd / path).resolve()
    else:
        path = path.resolve()
    return CompareOperand(path, op.method)


def build_comparison_plan(
    left: CompareOperand,
    right: CompareOperand,
    files_left: dict[str, Path],
    files_right: dict[str, Path],
) -> tuple[str, list[ComparisonPairSpec]]:
    lm, rm = left.method, right.method
    if lm is None and rm is None:
        mode = "legacy"
        letters = sorted(set(files_left) | set(files_right))
        plan: list[ComparisonPairSpec] = []
        for letter in letters:
            if letter in files_left and letter in files_right:
                plan.append(
                    ComparisonPairSpec(left.path, letter, right.path, letter, f"{letter}_vs_{letter}")
                )
            elif letter in files_left:
                plan.append(
                    ComparisonPairSpec(left.path, letter, right.path, letter, f"{letter}_run1_only")
                )
            else:
                plan.append(
                    ComparisonPairSpec(left.path, letter, right.path, letter, f"{letter}_run2_only")
                )
        return mode, plan

    if lm is not None and rm is not None:
        return "single", [
            ComparisonPairSpec(left.path, lm, right.path, rm, f"{lm}_vs_{rm}"),
        ]

    if lm is not None:
        mode = "expand_right"
        return mode, [
            ComparisonPairSpec(left.path, lm, right.path, m, f"{lm}_vs_{m}")
            for m in sorted(files_right)
        ]

    assert rm is not None
    mode = "expand_left"
    return mode, [
        ComparisonPairSpec(left.path, m, right.path, rm, f"{m}_vs_{rm}")
        for m in sorted(files_left)
    ]


def compare_one_pair(
    spec: ComparisonPairSpec,
    *,
    files_left: dict[str, Path],
    files_right: dict[str, Path],
    left_dir_label: str,
    right_dir_label: str,
) -> dict:
    item: dict = {
        "id": spec.pair_id,
        "left_method": spec.left_method,
        "right_method": spec.right_method,
        "left_path": str(spec.left_path),
        "right_path": str(spec.right_path),
        "left_label": _column_label(left_dir_label, spec.left_method),
        "right_label": _column_label(right_dir_label, spec.right_method),
    }
    left_stats = None
    right_stats = None
    if spec.left_method in files_left:
        rows = load_rows(files_left[spec.left_method])
        left_stats = summarize_file(rows, spec.left_method, item["left_label"])
        item["left"] = left_stats
    if spec.right_method in files_right:
        rows = load_rows(files_right[spec.right_method])
        right_stats = summarize_file(rows, spec.right_method, item["right_label"])
        item["right"] = right_stats

    paired_slices: dict[str, dict] = {}
    if left_stats and right_stats:
        for sk in left_stats["slices"]:
            if sk in right_stats["slices"]:
                paired_slices[sk] = compare_paired(left_stats, right_stats, slice_key=sk)
    item["paired"] = paired_slices
    return item


def compare_from_operands(
    left: CompareOperand,
    right: CompareOperand,
    *,
    first_label: str | None = None,
    second_label: str | None = None,
) -> dict:
    left_dir_label = first_label or str(left.path)
    right_dir_label = second_label or str(right.path)
    files_left = discover_method_files(left.path)
    files_right = discover_method_files(right.path)
    mode, plan = build_comparison_plan(left, right, files_left, files_right)

    items = [
        compare_one_pair(
            spec,
            files_left=files_left,
            files_right=files_right,
            left_dir_label=left_dir_label,
            right_dir_label=right_dir_label,
        )
        for spec in plan
    ]

    shared = sorted(set(files_left) & set(files_right))
    return {
        "mode": mode,
        "first": _operand_display(left, left_dir_label),
        "second": _operand_display(right, right_dir_label),
        "left_operand": {"path": str(left.path), "method": left.method},
        "right_operand": {"path": str(right.path), "method": right.method},
        "paired_methods": shared if mode == "legacy" else None,
        "unpaired_first_only": sorted(set(files_left) - set(files_right)) if mode == "legacy" else [],
        "unpaired_second_only": sorted(set(files_right) - set(files_left)) if mode == "legacy" else [],
        "items": items,
    }


def _operand_display(op: CompareOperand, dir_label: str) -> str:
    if op.method:
        return f"{dir_label}:{op.method}"
    return dir_label


def compare_runs(
    first_dir: Path,
    second_dir: Path,
    *,
    first_label: str | None = None,
    second_label: str | None = None,
) -> dict:
    return compare_from_operands(
        CompareOperand(first_dir, None),
        CompareOperand(second_dir, None),
        first_label=first_label,
        second_label=second_label,
    )


def _fmt_pct(x: float | None) -> str:
    if x is None:
        return _NA
    return f"{100.0 * x:.1f}%"


def _fmt_m(x: float | None) -> str:
    if x is None:
        return _NA
    return f"{x:.1f} m"


def _fmt_score(x: float | None) -> str:
    if x is None:
        return _NA
    return f"{x:.2f}"


def _short_run_label(label: str, *, max_len: int = 28) -> str:
    path = Path(label)
    name = path.name if path.name else label
    if len(name) > max_len:
        return name[: max_len - 1] + "…"
    return name


def _column_label(dir_label: str, method: str) -> str:
    return f"{_short_run_label(dir_label)}:{method}"


def _format_metric_value(key: str, value: int | float | None) -> str:
    if value is None:
        return _NA
    if key in _COUNT_KEYS:
        return str(int(value))
    if key in _RATE_KEYS:
        return _fmt_pct(float(value))
    if key in _SCORE_KEYS:
        return _fmt_score(float(value))
    if key in _RESIDUAL_KEYS:
        return _fmt_m(float(value))
    if key.startswith("match_variant_hits:"):
        return str(int(value))
    return str(value)


def _metric_delta(key: str, left: int | float | None, right: int | float | None) -> str:
    if left is None or right is None:
        return _DASH
    if key in _COUNT_KEYS or key.startswith("match_variant_hits:"):
        d = int(right) - int(left)
        return f"{d:+d}" if d else "0"
    if key in _RATE_KEYS:
        d = (float(right) - float(left)) * 100.0
        return f"{d:+.1f} pp" if abs(d) >= 0.05 else "+0.0 pp"
    if key in _SCORE_KEYS or key == "score_delta_run2_minus_run1":
        d = float(right) - float(left)
        return f"{d:+.2f}" if abs(d) >= 0.005 else "+0.00"
    if key in _RESIDUAL_KEYS:
        d = float(right) - float(left)
        return f"{d:+.1f} m" if abs(d) >= 0.05 else "+0.0 m"
    return _DASH


def _ascii_table(
    headers: list[str],
    rows: list[list[str]],
    footer_rows: list[list[str]] | None = None,
) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    if footer_rows:
        for row in footer_rows:
            for i, cell in enumerate(row):
                widths[i] = max(widths[i], len(cell))
    sep = "  ".join("-" * w for w in widths)
    head = "  ".join(headers[i].ljust(widths[i]) for i in range(len(headers)))

    def fmt(row: list[str]) -> str:
        return "  ".join(row[i].ljust(widths[i]) for i in range(len(headers)))

    lines = [head, sep, *[fmt(row) for row in rows]]
    if footer_rows:
        lines.extend([sep, *[fmt(row) for row in footer_rows]])
    return "\n".join(lines)


def _slice_order(slice_keys: list[str]) -> list[str]:
    if "gps_quality=strict" in slice_keys:
        out = ["gps_quality=strict"]
        if "all_rows" in slice_keys:
            out.append("all_rows")
        for k in slice_keys:
            if k not in out:
                out.append(k)
        return out
    return list(slice_keys)


def _match_variant_names(*summaries: dict | None) -> list[str]:
    names: set[str] = set()
    for summary in summaries:
        if not summary:
            continue
        names.update((summary.get("match_variant_hits") or {}).keys())
    return sorted(names)


def _format_paired_value(internal_key: str, value: int | float | None) -> str:
    if value is None:
        return _NA
    if internal_key == "median_delta_first_minus_second_m":
        return _fmt_m(float(value))
    return str(int(value))


def build_metric_table_rows(
    sum_first: dict | None,
    sum_second: dict | None,
    paired: dict | None,
) -> tuple[list[list[str]], list[list[str]]]:
    """Return (body rows, footer rows). Footer holds composite score."""
    two_runs = sum_first is not None and sum_second is not None
    rows: list[list[str]] = []

    def triple(
        key: str,
        v1: int | float | None,
        v2: int | float | None,
        *,
        delta_key: str | None = None,
    ) -> list[str]:
        dk = delta_key or key
        if two_runs:
            return [
                key,
                _format_metric_value(key, v1),
                _format_metric_value(key, v2),
                _metric_delta(dk, v1, v2),
            ]
        if sum_second is not None:
            return [key, _format_metric_value(key, v2)]
        return [key, _format_metric_value(key, v1)]

    for key in METRIC_ROWS:
        v1 = sum_first.get(key) if sum_first else None
        v2 = sum_second.get(key) if sum_second else None
        rows.append(triple(key, v1, v2))

    for variant in _match_variant_names(sum_first, sum_second):
        row_key = f"match_variant_hits:{variant}"
        hits1 = (sum_first or {}).get("match_variant_hits") or {}
        hits2 = (sum_second or {}).get("match_variant_hits") or {}
        v1 = hits1.get(variant) if sum_first else None
        v2 = hits2.get(variant) if sum_second else None
        rows.append(triple(row_key, v1, v2))

    if paired and two_runs:
        for display_key, internal_key in PAIRED_ROW_KEYS:
            val = paired.get(internal_key)
            formatted = _format_paired_value(internal_key, val)
            rows.append([display_key, _DASH, formatted, _DASH])

    footer: list[list[str]] = []
    s1 = sum_first.get("score") if sum_first else None
    s2 = sum_second.get("score") if sum_second else None
    footer.append(
        triple(
            "score",
            s1,
            s2,
            delta_key="score",
        )
    )
    return rows, footer


def format_method_slice_table(
    sum_first: dict | None,
    sum_second: dict | None,
    paired: dict | None,
    *,
    label_first: str,
    label_second: str,
) -> str:
    body, footer = build_metric_table_rows(sum_first, sum_second, paired)
    if sum_first is not None and sum_second is not None:
        headers = ["metric", _short_run_label(label_first), _short_run_label(label_second), "Δ (run2−run1)"]
    elif sum_second is not None:
        headers = ["metric", _short_run_label(label_second)]
    else:
        headers = ["metric", _short_run_label(label_first)]
    return _ascii_table(headers, body, footer_rows=footer)


def _comparison_title(item: dict, slice_key: str) -> str:
    has_left = "left" in item
    has_right = "right" in item
    if has_left and has_right:
        return f"=== {item['left_label']} vs {item['right_label']} — {slice_key} ==="
    if has_right:
        return f"=== {item['right_label']} — {slice_key} ==="
    return f"=== {item['left_label']} — {slice_key} ==="


def _print_comparison(result: dict) -> None:
    print(f"Left:  {result['first']}")
    print(f"Right: {result['second']}")
    print(f"Mode:  {result['mode']}")
    if result.get("unpaired_first_only"):
        print(f"Methods only on left (legacy): {', '.join(result['unpaired_first_only'])}")
    if result.get("unpaired_second_only"):
        print(f"Methods only on right (legacy): {', '.join(result['unpaired_second_only'])}")
    print("Metric glossary: approx_dev_loc/docs/compare_metrics.md")
    print()

    for item in result["items"]:
        slice_keys: set[str] = set()
        if "left" in item:
            slice_keys.update(item["left"]["slices"])
        if "right" in item:
            slice_keys.update(item["right"]["slices"])
        paired_slices = item.get("paired") or {}

        for sk in _slice_order(list(slice_keys)):
            print(_comparison_title(item, sk))
            s1 = item["left"]["slices"].get(sk) if "left" in item else None
            s2 = item["right"]["slices"].get(sk) if "right" in item else None
            pub1 = _public_slice(s1) if s1 else None
            pub2 = _public_slice(s2) if s2 else None
            paired = paired_slices.get(sk)
            label_left = item.get("left_label", "")
            label_right = item.get("right_label", "")
            print(
                format_method_slice_table(
                    pub1,
                    pub2,
                    paired,
                    label_first=label_left,
                    label_second=label_right,
                )
            )
            print()


def _json_ready(result: dict) -> dict:
    def clean_side(side: dict | None) -> dict | None:
        if side is None:
            return None
        cleaned = {"method": side["method"], "run": side["run"], "slices": {}}
        for sk, summary in side["slices"].items():
            cleaned["slices"][sk] = _public_slice(summary)
        return cleaned

    items_out = []
    for item in result["items"]:
        items_out.append(
            {
                "id": item["id"],
                "left_method": item["left_method"],
                "right_method": item["right_method"],
                "left_path": item["left_path"],
                "right_path": item["right_path"],
                "left": clean_side(item.get("left")),
                "right": clean_side(item.get("right")),
                "paired": item.get("paired") or {},
            }
        )
    return {
        "mode": result["mode"],
        "first": result["first"],
        "second": result["second"],
        "left_operand": result["left_operand"],
        "right_operand": result["right_operand"],
        "items": items_out,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="approx_dev_loc.compare",
        description="Compare estimates_{A,B,C,R}.csv across two approx_dev_loc output directories.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"{READ_APPROX_OUTPUTS}\n\n{COMPARE_OUTPUT_HELP}",
    )
    p.add_argument(
        "first",
        help="Left operand: RUN_DIR or RUN_DIR:METHOD (METHOD is A, B, C, or R)",
    )
    p.add_argument(
        "second",
        help="Right operand: RUN_DIR or RUN_DIR:METHOD",
    )
    p.add_argument(
        "--json",
        type=Path,
        default=None,
        help="Write machine-readable comparison JSON to this path",
    )
    p.add_argument("--first-label", default=None, help="Display label for first run")
    p.add_argument("--second-label", default=None, help="Display label for second run")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cwd = Path.cwd()
    left = resolve_operand(parse_operand(args.first), cwd)
    right = resolve_operand(parse_operand(args.second), cwd)

    if not discover_method_files(left.path) and not discover_method_files(right.path):
        print("No estimates_*.csv found in either directory.", file=sys.stderr)
        return 1

    result = compare_from_operands(
        left,
        right,
        first_label=args.first_label,
        second_label=args.second_label,
    )
    _print_comparison(result)
    if args.json:
        args.json.write_text(json.dumps(_json_ready(result), indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())