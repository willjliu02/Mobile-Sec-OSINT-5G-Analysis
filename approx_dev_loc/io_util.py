"""Atomic writes and checkpoint-friendly file ops."""
from __future__ import annotations

import json
import os
from pathlib import Path


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_json(path: Path, data: dict) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def fsync_path(path: Path) -> None:
    with open(path, "ab") as f:
        os.fsync(f.fileno())


def truncate_partial_csv_to_last_newline(path: Path) -> None:
    if not path.is_file():
        return
    data = path.read_bytes()
    if not data:
        return
    if data.endswith(b"\n"):
        return
    last_nl = data.rfind(b"\n")
    if last_nl < 0:
        path.write_bytes(b"")
        return
    path.write_bytes(data[: last_nl + 1])