"""Great-circle distance."""
from __future__ import annotations

import math

EARTH_RADIUS_M = 6_371_000
TA_STEP_M = 78.12
TA_HALF_WIDTH_M = 39.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def weighted_lat_lon(
    points: list[tuple[float, float, float]],
) -> tuple[float, float, float]:
    """Return (lat, lon, max_pairwise_km) from (lat, lon, weight) tuples."""
    if not points:
        return float("nan"), float("nan"), 0.0
    w_sum = sum(p[2] for p in points)
    if w_sum <= 0:
        lat = sum(p[0] for p in points) / len(points)
        lon = sum(p[1] for p in points) / len(points)
    else:
        lat = sum(p[0] * p[2] for p in points) / w_sum
        lon = sum(p[1] * p[2] for p in points) / w_sum
    max_km = 0.0
    for i, a in enumerate(points):
        for b in points[i + 1 :]:
            d = haversine_m(a[0], a[1], b[0], b[1]) / 1000.0
            max_km = max(max_km, d)
    return lat, lon, max_km