"""Parse GnssLogger files and overlay GPS truth on LTE observations."""
from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from approx_dev_loc.traces import Observation

NY_TZ = ZoneInfo("America/New_York")
MAX_BRACKET_GAP_S = 2.0


@dataclass(frozen=True)
class GpsFix:
    unix_time_ms: int
    latitude: float
    longitude: float
    accuracy_meters: float | None


def _parse_fix_line(line: str) -> GpsFix | None:
    parts = line.rstrip("\n").split(",")
    if len(parts) < 9:
        return None
    if parts[0] != "Fix" or parts[1] != "GPS":
        return None
    try:
        lat = float(parts[2])
        lon = float(parts[3])
        acc_raw = parts[6]
        acc = float(acc_raw) if acc_raw not in ("", None) else None
        unix_ms = int(parts[8])
    except (ValueError, IndexError):
        return None
    return GpsFix(unix_ms, lat, lon, acc)


def load_gps_fixes(paths: list[Path]) -> list[GpsFix]:
    fixes: list[GpsFix] = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if not line.startswith("Fix,"):
                    continue
                fix = _parse_fix_line(line)
                if fix is not None:
                    fixes.append(fix)
    fixes.sort(key=lambda f: f.unix_time_ms)
    return fixes


def fixes_per_file(paths: list[Path]) -> dict[Path, int]:
    counts: dict[Path, int] = {p: 0 for p in paths}
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if _parse_fix_line(line) is not None:
                    counts[path] += 1
    return counts


def captured_time_to_unix_ms(captured_time: str) -> int | None:
    if not captured_time or not captured_time.strip():
        return None
    try:
        dt = datetime.fromisoformat(captured_time.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=NY_TZ)
    return int(dt.timestamp() * 1000)


def apply_gnss_truth(
    observations: list[Observation],
    fixes: list[GpsFix],
    *,
    max_gap_s: float = MAX_BRACKET_GAP_S,
) -> int:
    if not fixes:
        return 0
    times = [f.unix_time_ms for f in fixes]
    max_gap_ms = int(max_gap_s * 1000)
    matched = 0
    for obs in observations:
        t = captured_time_to_unix_ms(obs.captured_time)
        if t is None:
            continue
        i = bisect.bisect_left(times, t) - 1
        if i < 0 or i + 1 >= len(fixes):
            continue
        f0, f1 = fixes[i], fixes[i + 1]
        if not (f0.unix_time_ms < t < f1.unix_time_ms):
            continue
        gap = f1.unix_time_ms - f0.unix_time_ms
        if gap > max_gap_ms:
            continue
        frac = (t - f0.unix_time_ms) / gap
        obs.latitude = f0.latitude + frac * (f1.latitude - f0.latitude)
        obs.longitude = f0.longitude + frac * (f1.longitude - f0.longitude)
        accs = [a for a in (f0.accuracy_meters, f1.accuracy_meters) if a is not None]
        obs.accuracy_meters = max(accs) if accs else None
        obs.location_provider = "gnss"
        matched += 1
    return matched