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
from pathlib import Path

from approx_dev_loc.geo import haversine_m
from approx_dev_loc.metrics import _percentile
from approx_dev_loc.usage_text import COMPARE_OUTPUT_HELP, READ_APPROX_OUTPUTS

_ESTIMATE_FILE = re.compile(r"^estimates_([A-Z])\.csv$", re.IGNORECASE)
_TIE_M = 1.0
_SCORE_SCALE_M = 250.0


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


def compare_runs(
    first_dir: Path,
    second_dir: Path,
    *,
    first_label: str | None = None,
    second_label: str | None = None,
) -> dict:
    first_label = first_label or str(first_dir)
    second_label = second_label or str(second_dir)
    files_a = discover_method_files(first_dir)
    files_b = discover_method_files(second_dir)
    all_letters = sorted(set(files_a) | set(files_b))
    paired = sorted(set(files_a) & set(files_b))
    unpaired_a = sorted(set(files_a) - set(files_b))
    unpaired_b = sorted(set(files_b) - set(files_a))

    methods: dict[str, dict] = {}
    comparisons: dict[str, dict] = {}

    for letter in all_letters:
        entry: dict = {}
        if letter in files_a:
            rows = load_rows(files_a[letter])
            entry["first"] = summarize_file(rows, letter, first_label)
        if letter in files_b:
            rows = load_rows(files_b[letter])
            entry["second"] = summarize_file(rows, letter, second_label)
        methods[letter] = entry

        if letter in paired:
            comp_slices = {}
            for sk in entry["first"]["slices"]:
                if sk in entry["second"]["slices"]:
                    comp_slices[sk] = compare_paired(entry["first"], entry["second"], slice_key=sk)
            comparisons[letter] = comp_slices

    return {
        "first": first_label,
        "second": second_label,
        "paired_methods": paired,
        "unpaired_first_only": unpaired_a,
        "unpaired_second_only": unpaired_b,
        "methods": methods,
        "comparisons": comparisons,
    }


def _fmt_pct(x: float | None) -> str:
    if x is None:
        return "n/a"
    return f"{100.0 * x:.1f}%"


def _fmt_m(x: float | None) -> str:
    if x is None:
        return "n/a"
    return f"{x:.1f} m"


def _fmt_score(x: float | None) -> str:
    if x is None:
        return "n/a"
    return f"{x:.2f}"


def _print_slice(summary: dict, indent: str = "    ") -> None:
    pub = _public_slice(summary)
    print(f"{indent}{pub['label']}")
    print(
        f"{indent}  attempts={pub['attempts']} success={pub['successes']} "
        f"miss={pub['misses']} unavailable={pub['unavailable']}"
    )
    print(
        f"{indent}  success_rate={_fmt_pct(pub['success_rate'])} "
        f"no_estimate_rate={_fmt_pct(pub['no_estimate_rate'])}"
    )
    print(
        f"{indent}  score={_fmt_score(pub['score'])} "
        f"median={_fmt_m(pub['median_residual_m'])} "
        f"p90={_fmt_m(pub['p90_residual_m'])} "
        f"mean={_fmt_m(pub['mean_residual_m'])}"
    )
    print(
        f"{indent}  within 100/250/500 m: "
        f"{_fmt_pct(pub['frac_within_100m'])} / "
        f"{_fmt_pct(pub['frac_within_250m'])} / "
        f"{_fmt_pct(pub['frac_within_500m'])}"
    )
    if pub.get("distinct_cells"):
        print(
            f"{indent}  cells={pub['distinct_cells']} "
            f"no_success={pub['cells_no_success']} "
            f"median_cell_median={_fmt_m(pub['median_per_cell_median_residual_m'])} "
            f"cell_score={_fmt_score(pub['mean_cell_score'])}"
        )
    if pub.get("frac_inside_range") is not None:
        print(
            f"{indent}  inside_range={_fmt_pct(pub['frac_inside_range'])} "
            f"median_uncertainty={_fmt_m(pub['median_uncertainty_m'])}"
        )
    if pub.get("pci_mismatch_rate_hits") is not None:
        print(f"{indent}  pci_mismatch_among_hits={_fmt_pct(pub['pci_mismatch_rate_hits'])}")


def _print_comparison(result: dict) -> None:
    print(f"Run 1: {result['first']}")
    print(f"Run 2: {result['second']}")
    if result["unpaired_first_only"]:
        print(f"Methods only in run 1: {', '.join(result['unpaired_first_only'])}")
    if result["unpaired_second_only"]:
        print(f"Methods only in run 2: {', '.join(result['unpaired_second_only'])}")
    print()

    for letter in result["paired_methods"]:
        print(f"=== Method {letter} ===")
        m = result["methods"][letter]
        for run_name in ("first", "second"):
            run_stats = m[run_name]
            print(f"  {run_stats['run']}:")
            slice_order = list(run_stats["slices"].keys())
            if "gps_quality=strict" in slice_order:
                slice_order = ["gps_quality=strict", "all_rows"]
            for sk in slice_order:
                if sk in run_stats["slices"]:
                    _print_slice(run_stats["slices"][sk], indent="      ")

        comp = result["comparisons"].get(letter, {})
        for sk, paired in comp.items():
            if paired is None:
                continue
            print(f"  Paired ({sk}):")
            print(f"      common keys={paired['keys_common']} both_success={paired['both_success']}")
            print(
                f"      run2 closer={paired['second_closer']} farther={paired['second_farther']} "
                f"tie={paired['tie_within_1m']} changed={paired['changed_count']}"
            )
            print(
                f"      median (run1-run2) residual={_fmt_m(paired['median_delta_first_minus_second_m'])} "
                f"(positive => run2 closer)"
            )
            print(
                f"      estimates gained in run2={paired['estimates_gained_in_second']} "
                f"lost={paired['estimates_lost_in_second']}"
            )
        slice_keys = comp.keys()
        for sk in slice_keys:
            if sk not in comp:
                continue
            a = m["first"]["slices"][sk]
            b = m["second"]["slices"][sk]
            sa, sb = a.get("score"), b.get("score")
            if sa is not None and sb is not None:
                print(f"  Score delta run2-run1 ({sk}): {sb - sa:+.2f}")
        print()

    for letter in result["unpaired_second_only"]:
        print(f"=== Method {letter} (run 2 only) ===")
        run_stats = result["methods"][letter]["second"]
        for sk, summary in run_stats["slices"].items():
            _print_slice(summary, indent="    ")
        print()


def _json_ready(result: dict) -> dict:
    out = dict(result)

    def clean_method(m: dict) -> dict:
        cleaned = {"method": m["method"], "run": m["run"], "slices": {}}
        for sk, summary in m["slices"].items():
            cleaned["slices"][sk] = _public_slice(summary)
        return cleaned

    methods = {}
    for letter, entry in result["methods"].items():
        methods[letter] = {}
        if "first" in entry:
            methods[letter]["first"] = clean_method(entry["first"])
        if "second" in entry:
            methods[letter]["second"] = clean_method(entry["second"])
    out["methods"] = methods
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="approx_dev_loc.compare",
        description="Compare estimates_{A,B,C,R}.csv across two approx_dev_loc output directories.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"{READ_APPROX_OUTPUTS}\n\n{COMPARE_OUTPUT_HELP}",
    )
    p.add_argument("first", type=Path, help="First run directory (baseline)")
    p.add_argument("second", type=Path, help="Second run directory")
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
    first = args.first.resolve()
    second = args.second.resolve()

    if not discover_method_files(first) and not discover_method_files(second):
        print("No estimates_*.csv found in either directory.", file=sys.stderr)
        return 1

    result = compare_runs(
        first,
        second,
        first_label=args.first_label,
        second_label=args.second_label,
    )
    _print_comparison(result)
    if args.json:
        args.json.write_text(json.dumps(_json_ready(result), indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())