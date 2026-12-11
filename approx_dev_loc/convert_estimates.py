"""One-time conversion of legacy combined estimate CSVs to per-method files."""
from __future__ import annotations

import csv
import os
import sys
import tempfile
from pathlib import Path

from approx_dev_loc.output import ESTIMATE_FIELDS

CONVERT_DIRS = (
    Path("approx_outputs/girik_walk_out"),
    Path("approx_outputs/girik_walk_out_post_neighbor_resolve"),
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _header_ok(fieldnames: list[str] | None) -> bool:
    return list(fieldnames or []) == list(ESTIMATE_FIELDS)


def _already_converted(run_dir: Path) -> bool:
    combined = run_dir / "estimates.csv"
    gap = run_dir / "gap_estimates.csv"
    if (run_dir / "estimates_A.csv").is_file() and not combined.is_file() and not gap.is_file():
        return True
    return False


def _split_estimates_csv(run_dir: Path, combined: Path) -> None:
    writers: dict[str, csv.DictWriter] = {}
    handles: dict[str, object] = {}
    temps: dict[str, Path] = {}
    try:
        with combined.open(newline="", encoding="utf-8") as src:
            reader = csv.DictReader(src)
            if not _header_ok(list(reader.fieldnames) if reader.fieldnames else None):
                raise ValueError(f"{combined}: header does not match ESTIMATE_FIELDS")
            for line_i, row in enumerate(reader, start=2):
                method = (row.get("method") or "").strip()
                if method not in ("A", "B", "C"):
                    raise ValueError(f"{combined}: line {line_i}: unexpected method {method!r}")
                if method not in writers:
                    fd, tmp_name = tempfile.mkstemp(
                        dir=run_dir, prefix=f"estimates_{method}.", suffix=".tmp"
                    )
                    os.close(fd)
                    tmp_path = Path(tmp_name)
                    temps[method] = tmp_path
                    handle = tmp_path.open("w", newline="", encoding="utf-8")
                    handles[method] = handle
                    w = csv.DictWriter(handle, fieldnames=ESTIMATE_FIELDS)
                    w.writeheader()
                    writers[method] = w
                out_row = {k: row.get(k, "") if row.get(k) is not None else "" for k in ESTIMATE_FIELDS}
                writers[method].writerow(out_row)
        for method in sorted(writers):
            handles[method].close()
            final = run_dir / f"estimates_{method}.csv"
            os.replace(temps[method], final)
    except Exception:
        for handle in handles.values():
            handle.close()
        for tmp in temps.values():
            tmp.unlink(missing_ok=True)
        raise


def _rename_gap_to_r(run_dir: Path, gap: Path) -> None:
    dest = run_dir / "estimates_R.csv"
    if dest.is_file():
        return
    with gap.open(newline="", encoding="utf-8") as src:
        reader = csv.DictReader(src)
        if not _header_ok(list(reader.fieldnames) if reader.fieldnames else None):
            raise ValueError(f"{gap}: header does not match ESTIMATE_FIELDS")
        for line_i, row in enumerate(reader, start=2):
            method = (row.get("method") or "").strip()
            if method != "R":
                raise ValueError(f"{gap}: line {line_i}: expected method R, got {method!r}")
    os.replace(gap, dest)


def convert_directory(run_dir: Path) -> None:
    if not run_dir.is_dir():
        print(f"skip: not a directory: {run_dir}", file=sys.stderr)
        return
    if _already_converted(run_dir):
        print(f"skip: already converted: {run_dir}", file=sys.stderr)
        return

    combined = run_dir / "estimates.csv"
    gap = run_dir / "gap_estimates.csv"

    if combined.is_file():
        _split_estimates_csv(run_dir, combined)
        combined.unlink()

    if gap.is_file():
        _rename_gap_to_r(run_dir, gap)


def main(argv: list[str] | None = None) -> int:
    root = _repo_root()
    for rel in CONVERT_DIRS:
        run_dir = (root / rel).resolve()
        try:
            convert_directory(run_dir)
            print(f"converted: {run_dir}", flush=True)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr, flush=True)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())