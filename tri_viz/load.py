"""Group per-method estimate CSVs into one stop per phone sample."""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

SHARED_KEYS = (
    "source_file",
    "line_no",
    "captured_time",
    "technology",
    "plmn",
    "gci_hex",
    "tac",
    "pci",
    "modem_timestamp_ms",
    "truth_lat",
    "truth_lon",
    "gps_quality",
)
METHOD_KEYS = (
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
    "error_m",
    "inside_range",
)
METHOD_ORDER = ("A", "B", "C", "R")
REQUIRED_COLUMNS = (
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
)
NUMERIC_COLUMNS = (
    "est_lat",
    "est_lon",
    "uncertainty_m",
    "r_min_m",
    "r_max_m",
    "truth_lat",
    "truth_lon",
)


def estimate_filename(method: str) -> str:
    if method not in METHOD_ORDER:
        raise ValueError(f"invalid method {method!r}")
    return f"estimates_{method}.csv"


def methods_present(run_dir: Path) -> tuple[str, ...]:
    return tuple(m for m in METHOD_ORDER if (run_dir / estimate_filename(m)).is_file())


def resolve_methods(run_dir: Path, selected: str | None) -> tuple[str, ...]:
    if selected is not None:
        if selected not in METHOD_ORDER:
            raise ValueError(f"invalid method {selected!r}")
        path = run_dir / estimate_filename(selected)
        if not path.is_file():
            raise FileNotFoundError(f"no {estimate_filename(selected)} in {run_dir}")
        return (selected,)
    present = methods_present(run_dir)
    if not present:
        raise FileNotFoundError(f"no estimates_{{A,B,C,R}}.csv in {run_dir}")
    return present


def _blank(value: str | None) -> bool:
    return value is None or str(value).strip() == ""


def _num(value: str | None) -> float | None:
    if _blank(value):
        return None
    return float(value)


def _parse_captured_time(path: Path, line_i: int, raw: str) -> datetime:
    text = raw.strip()
    try:
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{path}: line {line_i}: bad captured_time") from exc


def _check_header(path: Path, fieldnames: list[str] | None) -> list[str]:
    if not fieldnames:
        raise ValueError(f"{path}: missing header")
    names = set(fieldnames)
    required = set(REQUIRED_COLUMNS)
    missing = sorted(required - names)
    unexpected = sorted(names - required)
    if missing or unexpected:
        parts = []
        if missing:
            parts.append(f"missing columns: {', '.join(missing)}")
        if unexpected:
            parts.append(f"unexpected columns: {', '.join(unexpected)}")
        raise ValueError(f"{path}: {'; '.join(parts)}")
    return list(fieldnames)


def _require_numeric(path: Path, line_i: int, column: str, value: str | None) -> None:
    if _blank(value):
        return
    try:
        float(value)
    except ValueError as exc:
        raise ValueError(f"{path}: line {line_i}: bad {column}") from exc


def kind_of(lat: float | None, lon: float | None) -> str:
    if lat is not None and lon is not None:
        return "point"
    if lat is not None:
        return "line_lat"
    if lon is not None:
        return "line_lon"
    return "miss"


def title_time(raw: str | None) -> str:
    """captured_time as MM/DD/YYYY HH:MM:SS. Unparseable values stay as written."""
    if _blank(raw):
        return "tri_viz"
    text = str(raw).strip().replace("Z", "")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return str(raw).strip()
    return parsed.strftime("%m/%d/%Y %H:%M:%S")


def _same_point(a: dict, b: dict) -> bool:
    return (
        a["kind"] == "point"
        and b["kind"] == "point"
        and a["lat"] == b["lat"]
        and a["lon"] == b["lon"]
    )


def format_detail(stop: dict, index: int, total: int) -> str:
    """One sample as `key: value` lines, the way a JSON object is read aloud."""
    rows: dict[str, dict] = stop["rows"]
    methods = [name for name in METHOD_ORDER if name in rows]
    lines = [f"sample: {index}/{total}"]
    if not methods:
        return "\n".join(lines)
    present = set(methods)
    keys = list(stop["columns"])

    def values(key: str) -> set[str]:
        return {rows[name].get(key, "") for name in methods}

    for key in keys:
        if key == "method" or key in METHOD_KEYS:
            continue
        if len(values(key)) == 1:
            lines.append(f"{key}: {rows[methods[0]].get(key, '')}")
    for name in methods:
        lines.append(f"{name}:")
        row = rows[name]
        for key in keys:
            if key == "method":
                continue
            shared = key not in METHOD_KEYS and len(values(key)) == 1
            if shared:
                continue
            if key not in METHOD_KEYS and name not in present:
                continue
            lines.append(f"  {key}: {row.get(key, '')}")
    return "\n".join(lines)


def _read_method_file(
    path: Path,
    letter: str,
    grouped: dict[tuple[str, str], dict],
    seen_index: int,
) -> int:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        columns = _check_header(path, list(reader.fieldnames) if reader.fieldnames else None)
        for line_i, row in enumerate(reader, start=2):
            source = (row.get("source_file") or "").strip()
            line_no = (row.get("line_no") or "").strip()
            if _blank(source):
                raise ValueError(f"{path}: line {line_i}: blank source_file")
            if _blank(line_no):
                raise ValueError(f"{path}: line {line_i}: blank line_no")
            captured_raw = (row.get("captured_time") or "").strip()
            if _blank(captured_raw):
                raise ValueError(f"{path}: line {line_i}: blank captured_time")
            captured_parsed = _parse_captured_time(path, line_i, captured_raw)
            cell_method = (row.get("method") or "").strip()
            if cell_method != letter:
                raise ValueError(
                    f"{path}: line {line_i}: method column {cell_method!r} disagrees with "
                    f"filename {letter!r}"
                )
            for column in NUMERIC_COLUMNS:
                _require_numeric(path, line_i, column, row.get(column))

            key = (source, line_no)
            if key not in grouped:
                grouped[key] = {
                    "rows": {},
                    "columns": columns,
                    "captured_parsed": captured_parsed,
                    "first_seen": seen_index,
                }
                seen_index += 1
            bucket = grouped[key]
            if bucket["captured_parsed"] != captured_parsed:
                raise ValueError(
                    f"{path}: line {line_i}: captured_time disagrees for {source}:{line_no}"
                )
            if letter in bucket["rows"]:
                raise ValueError(
                    f"{path}: line {line_i}: duplicate method {letter} for {source}:{line_no}"
                )
            row_vals = {k: row.get(k, "") or "" for k in SHARED_KEYS}
            for other_row in bucket["rows"].values():
                for shared_key in SHARED_KEYS:
                    other_val = other_row.get(shared_key, "") or ""
                    if other_val != row_vals[shared_key]:
                        raise ValueError(
                            f"{path}: line {line_i}: {shared_key} disagrees for {source}:{line_no}"
                        )
            bucket["rows"][letter] = {k: row.get(k, "") or "" for k in columns}
    return seen_index


def load_stops(run_dir: Path, methods: tuple[str, ...] | None = None) -> list[dict]:
    if methods is None:
        methods = methods_present(run_dir)
        if not methods:
            raise ValueError(f"{run_dir}: no samples")
    required = methods
    grouped: dict[tuple[str, str], dict] = {}
    seen_index = 0
    for letter in required:
        path = run_dir / estimate_filename(letter)
        if not path.is_file():
            raise FileNotFoundError(f"no {estimate_filename(letter)} in {run_dir}")
        seen_index = _read_method_file(path, letter, grouped, seen_index)

    try:
        keys_sorted = sorted(
            grouped,
            key=lambda key: (grouped[key]["captured_parsed"], grouped[key]["first_seen"]),
        )
    except TypeError as exc:
        raise ValueError(f"{run_dir}: captured_time values are not comparable") from exc

    stops = []
    for key in keys_sorted:
        stop = grouped[key]
        rows = stop["rows"]
        missing = [name for name in required if name not in rows]
        if missing:
            source, line_no = key
            raise ValueError(
                f"{run_dir}: sample {source}:{line_no} missing method(s) {', '.join(missing)}"
            )
        first_name = next(m for m in METHOD_ORDER if m in rows)
        first = rows[first_name]
        truth_lat = _num(first.get("truth_lat"))
        truth_lon = _num(first.get("truth_lon"))
        methods_out = {}
        for name, row in rows.items():
            try:
                lat = _num(row.get("est_lat"))
                lon = _num(row.get("est_lon"))
                uncertainty = _num(row.get("uncertainty_m"))
                r_min = _num(row.get("r_min_m"))
                r_max = _num(row.get("r_max_m"))
            except ValueError as exc:
                raise ValueError(
                    f"{run_dir}: bad number for method {name} line {row.get('line_no')}"
                ) from exc
            kind = kind_of(lat, lon)
            methods_out[name] = {
                "kind": kind,
                "lat": lat,
                "lon": lon,
                "uncertainty_m": uncertainty,
                "r_min_m": r_min,
                "r_max_m": r_max,
                "half_m": uncertainty if uncertainty is not None else 1000.0,
                "lookup_status": row.get("lookup_status", ""),
                "error_m": row.get("error_m", ""),
                "inside_range": row.get("inside_range", ""),
            }
        method_a = methods_out.get("A")
        for name, method in methods_out.items():
            show = method["kind"] != "miss"
            if name == "B" and method_a is not None and _same_point(method_a, method):
                show = False
            method["show"] = show
        stops.append(
            {
                "columns": stop["columns"],
                "rows": rows,
                "title": title_time(first.get("captured_time")),
                "captured_time": first.get("captured_time", ""),
                "gps_quality": first.get("gps_quality", ""),
                "truth_lat": truth_lat,
                "truth_lon": truth_lon,
                "methods": methods_out,
            }
        )
    if not stops:
        raise ValueError(f"{run_dir}: no samples")
    return stops