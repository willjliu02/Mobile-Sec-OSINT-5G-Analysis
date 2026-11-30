"""Fail-fast validation before downloads or estimation."""
from __future__ import annotations

import os
import re
from pathlib import Path

from approx_dev_loc.keys import parse_gci_hex, parse_plmn, technology_to_radio

REQUIRED_COLUMNS = (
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
)

TOKEN_BAD = re.compile(r"[\s&?#\r\n]")
KNOWN_STAGES = frozenset(
    {
        "init",
        "observations",
        "download",
        "estimate",
        "metrics",
        "done",
        "interrupted",
        "error",
    }
)


class ValidationError(Exception):
  pass


def validate_output_dir(output: Path, *, is_file_ok: bool = False) -> None:
    if output.exists() and output.is_file():
        raise ValidationError(f"--output is a file, need a directory: {output}")
    if output.exists() and not os.access(output, os.W_OK):
        raise ValidationError(f"--output is not writable: {output}")
    try:
        output.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ValidationError(f"cannot create --output {output}: {e}") from e
    if not os.access(output, os.W_OK):
        raise ValidationError(f"--output is not writable: {output}")


def validate_traces_dir(traces: Path) -> list[Path]:
    if not traces.is_dir():
        raise ValidationError(f"--traces is not a directory: {traces}")
    files = sorted(traces.glob("*.csv"))
    if not files:
        raise ValidationError(f"no .csv files under --traces: {traces}")
    return files


def validate_token(token: str | None, *, required: bool) -> None:
    if not required:
        return
    if token is None or token == "":
        raise ValidationError(
            "OPENCELLID_TOKEN is required when an MCC file is not cached; "
            "set it to a free token from opencellid.org"
        )
    if TOKEN_BAD.search(token):
        raise ValidationError(
            "OPENCELLID_TOKEN must not contain whitespace or &, ?, #, or newlines"
        )


def validate_checkpoint(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValidationError(f"invalid checkpoint.json: {e}") from e
    stage = data.get("stage")
    if stage not in KNOWN_STAGES:
        raise ValidationError(f"unknown checkpoint stage: {stage!r}")
    return data


def scan_csv_headers_and_rows(files: list[Path]) -> tuple[set[int], list[str]]:
    """Return (mccs, errors)."""
    errors: list[str] = []
    mccs: set[int] = set()
    for path in files:
        try:
            with open(path, newline="", encoding="utf-8") as f:
                import csv

                reader = csv.DictReader(f)
                if reader.fieldnames is None:
                    errors.append(f"{path}: empty or missing header")
                    continue
                missing = [c for c in REQUIRED_COLUMNS if c not in reader.fieldnames]
                if missing:
                    errors.append(f"{path}: missing columns {missing}")
                    continue
                for line_no, row in enumerate(reader, start=2):
                    try:
                        mcc, _mnc = parse_plmn(row["plmn"])
                        if mcc < 200 or mcc > 999:
                            errors.append(f"{path}:{line_no}: mcc out of range {mcc}")
                            continue
                        mccs.add(mcc)
                        _ = parse_gci_hex(row["gci"])
                        tac = row["tac"].strip()
                        if not tac.isdigit():
                            errors.append(f"{path}:{line_no}: tac not an integer")
                            continue
                        _ = technology_to_radio(row["technology"])
                    except ValueError as e:
                        errors.append(f"{path}:{line_no}: {e}")
        except OSError as e:
            errors.append(f"{path}: {e}")
    return mccs, errors