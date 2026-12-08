"""CC BY-SA 4.0 attribution for OpenCelliD."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path


def write_attribution(
    path: Path,
    *,
    mccs: list[int],
    retrieved_utc: str,
    sha256_by_mcc: dict[int, str],
) -> None:
    lines = [
        "Data contains estimated cell positions from OpenCelliD",
        "(https://opencellid.org/), used under CC BY-SA 4.0",
        "(https://creativecommons.org/licenses/by-sa/4.0/).",
        "",
        f"Snapshot retrieved (UTC): {retrieved_utc}",
        f"MCC files: {', '.join(str(m) for m in sorted(mccs))}",
        "",
    ]
    for mcc in sorted(mccs):
        h = sha256_by_mcc.get(mcc, "")
        lines.append(f"  {mcc}.csv.gz sha256={h}")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")