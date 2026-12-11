"""Stateful filters A+, B+, C+, R+ on top of stateless snapshot estimates."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from approx_dev_loc.estimate import EstimateRow, score_row
from approx_dev_loc.geo import EARTH_RADIUS_M, haversine_m
from approx_dev_loc.gnss import captured_time_to_unix_ms
from approx_dev_loc.traces import Observation

HALF_LIFE_S = 60.0
GAP_RESET_S = 300.0
WARMUP_HITS = 3
A_MAX_M_S2 = 3.0
GATE_FLOOR_M = 40.0

_M_PER_DEG_LAT = math.pi * EARTH_RADIUS_M / 180.0


@dataclass
class StatefulEstimateRow(EstimateRow):
    speed_m_s: float | None = None
    accel_m_s2: float | None = None
    state_mode: str = "cold_miss"
    error_m: float | None = None
    inside_range: bool | None = None


def _meters_per_deg_lon(lat_deg: float) -> float:
    return _M_PER_DEG_LAT * math.cos(math.radians(lat_deg))


def _latlon_to_enu(lat: float, lon: float, lat0: float, lon0: float) -> tuple[float, float]:
    east = (lon - lon0) * _meters_per_deg_lon(lat0)
    north = (lat - lat0) * _M_PER_DEG_LAT
    return east, north


def _enu_to_latlon(east: float, north: float, lat0: float, lon0: float) -> tuple[float, float]:
    lat = lat0 + north / _M_PER_DEG_LAT
    lon = lon0 + east / _meters_per_deg_lon(lat0)
    return lat, lon


def _zeros3() -> list[list[float]]:
    return [[0.0, 0.0, 0.0] for _ in range(3)]


def _vec3() -> list[float]:
    return [0.0, 0.0, 0.0]


def _mat3_vec(m: list[list[float]], v: list[float]) -> list[float]:
    return [
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    ]


def _mat3_mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    out = _zeros3()
    for i in range(3):
        for j in range(3):
            out[i][j] = a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j]
    return out


def _mat3_transpose(m: list[list[float]]) -> list[list[float]]:
    return [[m[j][i] for j in range(3)] for i in range(3)]


def _basis_T(delta_s: float) -> list[list[float]]:
    d = delta_s
    return [
        [1.0, 0.0, 0.0],
        [-d, 1.0, 0.0],
        [0.5 * d * d, -d, 1.0],
    ]


def _phi(u_s: float) -> list[float]:
    u = u_s
    return [1.0, u, 0.5 * u * u]


def _scale_mat3(m: list[list[float]], s: float) -> None:
    for i in range(3):
        for j in range(3):
            m[i][j] *= s


def _scale_vec3(v: list[float], s: float) -> None:
    for i in range(3):
        v[i] *= s


def _gram_add(G: list[list[float]], b: list[float], phi: list[float], y: float, weight: float) -> None:
    w = weight
    for i in range(3):
        wi = w * phi[i]
        b[i] += wi * y
        for j in range(3):
            G[i][j] += wi * phi[j]


def _solve3(G: list[list[float]], b: list[float]) -> list[float] | None:
    a = [row[:] + [b[i]] for i, row in enumerate(G)]
    for col in range(3):
        pivot = col
        for row in range(col + 1, 3):
            if abs(a[row][col]) > abs(a[pivot][col]):
                pivot = row
        if abs(a[pivot][col]) < 1e-15:
            return None
        if pivot != col:
            a[col], a[pivot] = a[pivot], a[col]
        div = a[col][col]
        for j in range(col, 4):
            a[col][j] /= div
        for row in range(3):
            if row == col:
                continue
            factor = a[row][col]
            if factor == 0.0:
                continue
            for j in range(col, 4):
                a[row][j] -= factor * a[col][j]
    return [a[0][3], a[1][3], a[2][3]]


def _vec2_mag(vx: float, vy: float) -> float:
    return math.hypot(vx, vy)


@dataclass
class _AxisTrack:
    G: list[list[float]] = field(default_factory=_zeros3)
    b: list[float] = field(default_factory=_vec3)
    t_origin_ms: int | None = None

    def clear(self) -> None:
        self.G = _zeros3()
        self.b = _vec3()
        self.t_origin_ms = None

    def shift_origin(self, delta_s: float) -> None:
        if delta_s == 0.0:
            return
        decay = 0.5 ** (delta_s / HALF_LIFE_S)
        _scale_mat3(self.G, decay)
        _scale_vec3(self.b, decay)
        T = _basis_T(delta_s)
        Tt = _mat3_transpose(T)
        self.G = _mat3_mul(T, _mat3_mul(self.G, Tt))
        self.b = _mat3_vec(T, self.b)

    def insert(self, phi: list[float], y: float, weight: float) -> None:
        _gram_add(self.G, self.b, phi, y, weight)

    def solve(self) -> list[float] | None:
        return _solve3([row[:] for row in self.G], self.b[:])


@dataclass
class _TrackState:
    source_file: str | None = None
    lat0: float | None = None
    lon0: float | None = None
    east: _AxisTrack = field(default_factory=_AxisTrack)
    north: _AxisTrack = field(default_factory=_AxisTrack)
    positioned_hits: int = 0
    warmup_samples: list[tuple[int, float, float]] = field(default_factory=list)
    has_history: bool = False
    pub_e: float = 0.0
    pub_n: float = 0.0
    pub_ve: float = 0.0
    pub_vn: float = 0.0
    pub_ae: float = 0.0
    pub_an: float = 0.0
    pub_lat: float | None = None
    pub_lon: float | None = None
    uncertainty_m: float | None = None
    r_min_m: float | None = None
    r_max_m: float | None = None
    last_ms: int | None = None
    last_gci: int | None = None
    in_track: bool = False

    def clear(self) -> None:
        self.source_file = None
        self.lat0 = None
        self.lon0 = None
        self.east.clear()
        self.north.clear()
        self.positioned_hits = 0
        self.warmup_samples.clear()
        self.has_history = False
        self.pub_e = 0.0
        self.pub_n = 0.0
        self.pub_ve = 0.0
        self.pub_vn = 0.0
        self.pub_ae = 0.0
        self.pub_an = 0.0
        self.pub_lat = None
        self.pub_lon = None
        self.uncertainty_m = None
        self.r_min_m = None
        self.r_max_m = None
        self.last_ms = None
        self.last_gci = None
        self.in_track = False


def _snapshot_has_point(er: EstimateRow) -> bool:
    return er.est_lat is not None and er.est_lon is not None


def _decay_mult(dt_s: float) -> float:
    return 0.5 ** (dt_s / HALF_LIFE_S)


def _gate_m(speed: float, dt_s: float) -> float:
    return max(GATE_FLOOR_M, speed * dt_s + 0.5 * A_MAX_M_S2 * dt_s * dt_s)


def _ensure_origin(st: _TrackState, lat: float, lon: float, t_ms: int) -> None:
    if st.lat0 is None:
        st.lat0 = lat
        st.lon0 = lon
        st.east.t_origin_ms = t_ms
        st.north.t_origin_ms = t_ms


def _sync_origins(st: _TrackState, t_ms: int) -> None:
    st.east.t_origin_ms = t_ms
    st.north.t_origin_ms = t_ms


def _shift_to(st: _TrackState, t_ms: int) -> None:
    if st.east.t_origin_ms is None:
        _sync_origins(st, t_ms)
        return
    delta_s = (t_ms - st.east.t_origin_ms) / 1000.0
    if delta_s > 0:
        st.east.shift_origin(delta_s)
        st.north.shift_origin(delta_s)
        _sync_origins(st, t_ms)


def _seed_gram(st: _TrackState, t_ms: int) -> None:
    st.east.clear()
    st.north.clear()
    _sync_origins(st, t_ms)
    for t_i, e_i, n_i in st.warmup_samples:
        age_s = (t_ms - t_i) / 1000.0
        if age_s < 0:
            continue
        u = -age_s
        phi = _phi(u)
        w = 0.5 ** (age_s / HALF_LIFE_S)
        st.east.insert(phi, e_i, w)
        st.north.insert(phi, n_i, w)
    st.warmup_samples.clear()
    st.in_track = True


def _solve_position(st: _TrackState) -> tuple[float, float, float, float, float, float] | None:
    ce = st.east.solve()
    cn = st.north.solve()
    if ce is None or cn is None:
        return None
    return ce[0], cn[0], ce[1], cn[1], ce[2], cn[2]


def _predict_enu(st: _TrackState, dt_s: float) -> tuple[float, float]:
    return (
        st.pub_e + st.pub_ve * dt_s + 0.5 * st.pub_ae * dt_s * dt_s,
        st.pub_n + st.pub_vn * dt_s + 0.5 * st.pub_an * dt_s * dt_s,
    )


def _innovation_m(pred_e: float, pred_n: float, snap_e: float, snap_n: float) -> float:
    return math.hypot(snap_e - pred_e, snap_n - pred_n)


def _append_state_note(base: str, mode: str, jitter: bool, cell_change: bool) -> str:
    note = base or ""
    suffix = f"state={mode};jitter={1 if jitter else 0};cell_change={1 if cell_change else 0}"
    if note:
        return f"{note};{suffix}"
    return suffix


def _copy_row(er: EstimateRow, method: str) -> StatefulEstimateRow:
    return StatefulEstimateRow(
        method=method,
        lookup_status=er.lookup_status,
        match_variant=er.match_variant,
        match_note=er.match_note,
        est_lat=er.est_lat,
        est_lon=er.est_lon,
        uncertainty_m=er.uncertainty_m,
        r_min_m=er.r_min_m,
        r_max_m=er.r_max_m,
        db_samples=er.db_samples,
        pci_mismatch=er.pci_mismatch,
        candidate_count=er.candidate_count,
    )


def _finalize(
    row: StatefulEstimateRow,
    obs: Observation,
    *,
    mode: str,
    jitter: bool,
    cell_change: bool,
    speed: float | None,
    accel: float | None,
) -> StatefulEstimateRow:
    row.state_mode = mode
    row.speed_m_s = speed
    row.accel_m_s2 = accel
    row.match_note = _append_state_note(row.match_note, mode, jitter, cell_change)
    err, inside = score_row(row, obs)
    row.error_m = err
    row.inside_range = inside
    return row


def _update_published_kin(
    st: _TrackState,
    lat: float,
    lon: float,
    ve: float,
    vn: float,
    ae: float,
    an: float,
) -> None:
    e, n = _latlon_to_enu(lat, lon, st.lat0, st.lon0)
    st.pub_lat = lat
    st.pub_lon = lon
    st.pub_e = e
    st.pub_n = n
    st.pub_ve = ve
    st.pub_vn = vn
    st.pub_ae = ae
    st.pub_an = an
    st.has_history = True


class _StatefulFilter:
    def __init__(self, plus_method: str) -> None:
        self.plus_method = plus_method
        self.st = _TrackState()

    def step(self, obs: Observation, snap: EstimateRow) -> StatefulEstimateRow:
        st = self.st
        row = _copy_row(snap, self.plus_method)
        t_ms = captured_time_to_unix_ms(obs.captured_time)

        cell_change = st.last_gci is not None and obs.gci is not None and obs.gci != st.last_gci
        st.last_gci = obs.gci

        if st.source_file is not None and obs.source_file != st.source_file:
            st.clear()
        st.source_file = obs.source_file

        has_snap = _snapshot_has_point(snap)
        dt_s: float | None = None
        if t_ms is not None and st.last_ms is not None:
            dt_s = (t_ms - st.last_ms) / 1000.0
            if dt_s > GAP_RESET_S:
                st.clear()
                st.source_file = obs.source_file
                dt_s = None

        if t_ms is None:
            if has_snap:
                st.clear()
                st.source_file = obs.source_file
                row.state_mode = "warmup"
                return _finalize(row, obs, mode="warmup", jitter=False, cell_change=cell_change, speed=None, accel=None)
            row.est_lat = None
            row.est_lon = None
            st.clear()
            st.source_file = obs.source_file
            return _finalize(row, obs, mode="cold_miss", jitter=False, cell_change=cell_change, speed=None, accel=None)

        if not has_snap and not st.has_history:
            row.est_lat = None
            row.est_lon = None
            st.last_ms = t_ms
            return _finalize(row, obs, mode="cold_miss", jitter=False, cell_change=cell_change, speed=None, accel=None)

        if not has_snap and st.has_history:
            if dt_s is None or dt_s <= 0 or dt_s > GAP_RESET_S:
                st.last_ms = t_ms
                row.est_lat = st.pub_lat
                row.est_lon = st.pub_lon
                return _finalize(
                    row,
                    obs,
                    mode="held",
                    jitter=False,
                    cell_change=cell_change,
                    speed=_vec2_mag(st.pub_ve, st.pub_vn),
                    accel=_vec2_mag(st.pub_ae, st.pub_an),
                )
            coast_e = st.pub_e + st.pub_ve * dt_s + 0.5 * st.pub_ae * dt_s * dt_s
            coast_n = st.pub_n + st.pub_vn * dt_s + 0.5 * st.pub_an * dt_s * dt_s
            coast_dist = math.hypot(coast_e - st.pub_e, coast_n - st.pub_n)
            d = _decay_mult(dt_s)
            st.pub_ve *= d
            st.pub_vn *= d
            st.pub_ae *= d
            st.pub_an *= d
            st.pub_e = coast_e
            st.pub_n = coast_n
            lat, lon = _enu_to_latlon(coast_e, coast_n, st.lat0, st.lon0)
            st.pub_lat = lat
            st.pub_lon = lon
            row.est_lat = lat
            row.est_lon = lon
            if st.uncertainty_m is not None:
                st.uncertainty_m += coast_dist + dt_s
            row.uncertainty_m = st.uncertainty_m
            if self.plus_method == "C+" and st.r_max_m is not None:
                st.r_max_m += coast_dist
                st.r_min_m = max(0.0, (st.r_min_m or 0.0) - coast_dist)
                row.r_max_m = st.r_max_m
                row.r_min_m = st.r_min_m
            st.last_ms = t_ms
            return _finalize(
                row,
                obs,
                mode="held",
                jitter=False,
                cell_change=cell_change,
                speed=_vec2_mag(st.pub_ve, st.pub_vn),
                accel=_vec2_mag(st.pub_ae, st.pub_an),
            )

        assert has_snap
        lat_s, lon_s = snap.est_lat, snap.est_lon
        _ensure_origin(st, lat_s, lon_s, t_ms)
        snap_e, snap_n = _latlon_to_enu(lat_s, lon_s, st.lat0, st.lon0)

        if st.positioned_hits < WARMUP_HITS:
            st.warmup_samples.append((t_ms, snap_e, snap_n))
            st.positioned_hits += 1
            speed: float | None = None
            accel: float | None = None
            if st.positioned_hits >= 2 and dt_s is not None and dt_s > 0:
                t0, e0, n0 = st.warmup_samples[-2]
                dist = math.hypot(snap_e - e0, snap_n - n0)
                speed = dist / dt_s
            if st.positioned_hits >= 3 and dt_s is not None and dt_s > 0:
                t1, e1, n1 = st.warmup_samples[-2]
                t0, e0, n0 = st.warmup_samples[-3]
                dt1 = (t1 - t0) / 1000.0
                dt2 = (t_ms - t1) / 1000.0
                if dt1 > 0 and dt2 > 0:
                    v0 = math.hypot(e1 - e0, n1 - n0) / dt1
                    v1 = math.hypot(snap_e - e1, snap_n - n1) / dt2
                    accel = (v1 - v0) / dt2
                _seed_gram(st, t_ms)
                st.positioned_hits = WARMUP_HITS
            ve = st.pub_ve
            vn = st.pub_vn
            ae = st.pub_ae
            an = st.pub_an
            if speed is not None and st.positioned_hits == 2:
                # chord direction for warmup kinematics hint only on pub for hold later
                if dt_s and dt_s > 0:
                    ve = (snap_e - st.warmup_samples[-2][1]) / dt_s
                    vn = (snap_n - st.warmup_samples[-2][2]) / dt_s
            _update_published_kin(st, lat_s, lon_s, ve, vn, ae, an)
            st.uncertainty_m = snap.uncertainty_m
            st.r_min_m = snap.r_min_m
            st.r_max_m = snap.r_max_m
            st.last_ms = t_ms
            return _finalize(
                row,
                obs,
                mode="warmup",
                jitter=False,
                cell_change=cell_change,
                speed=speed,
                accel=accel,
            )

        # Track phase
        jitter = False
        if not st.in_track:
            _seed_gram(st, t_ms)

        _shift_to(st, t_ms)

        snap_weight = 1.0
        if dt_s is not None and dt_s > 0 and st.has_history:
            pred_e, pred_n = _predict_enu(st, dt_s)
            innov = _innovation_m(pred_e, pred_n, snap_e, snap_n)
            speed = _vec2_mag(st.pub_ve, st.pub_vn)
            gate = _gate_m(speed, dt_s)
            if innov > gate and innov > 1e-9:
                jitter = True
                snap_weight = gate / innov
                dx = snap_e - pred_e
                dy = snap_n - pred_n
                ux = dx / innov
                uy = dy / innov
                new_e = st.pub_e + ux * gate
                new_n = st.pub_n + uy * gate
                lat_p, lon_p = _enu_to_latlon(new_e, new_n, st.lat0, st.lon0)
                row.est_lat = lat_p
                row.est_lon = lon_p
                st.pub_e = new_e
                st.pub_n = new_n
                st.pub_lat = lat_p
                st.pub_lon = lon_p
                st.east.insert(_phi(0.0), snap_e, snap_weight)
                st.north.insert(_phi(0.0), snap_n, snap_weight)
                st.last_ms = t_ms
                row.uncertainty_m = snap.uncertainty_m
                row.r_min_m = snap.r_min_m
                row.r_max_m = snap.r_max_m
                st.uncertainty_m = snap.uncertainty_m
                st.r_min_m = snap.r_min_m
                st.r_max_m = snap.r_max_m
                return _finalize(
                    row,
                    obs,
                    mode="track",
                    jitter=True,
                    cell_change=cell_change,
                    speed=_vec2_mag(st.pub_ve, st.pub_vn),
                    accel=_vec2_mag(st.pub_ae, st.pub_an),
                )

        st.east.insert(_phi(0.0), snap_e, snap_weight)
        st.north.insert(_phi(0.0), snap_n, snap_weight)
        solved = _solve_position(st)
        if solved is None:
            row.est_lat = lat_s
            row.est_lon = lon_s
            st.last_ms = t_ms
            return _finalize(row, obs, mode="track", jitter=jitter, cell_change=cell_change, speed=None, accel=None)

        e0, n0, ve, vn, ae, an = solved
        lat_p, lon_p = _enu_to_latlon(e0, n0, st.lat0, st.lon0)
        row.est_lat = lat_p
        row.est_lon = lon_p
        row.uncertainty_m = snap.uncertainty_m
        row.r_min_m = snap.r_min_m
        row.r_max_m = snap.r_max_m
        _update_published_kin(st, lat_p, lon_p, ve, vn, ae, an)
        st.uncertainty_m = snap.uncertainty_m
        st.r_min_m = snap.r_min_m
        st.r_max_m = snap.r_max_m
        st.last_ms = t_ms
        return _finalize(
            row,
            obs,
            mode="track",
            jitter=jitter,
            cell_change=cell_change,
            speed=_vec2_mag(ve, vn),
            accel=_vec2_mag(ae, an),
        )


def apply_stateful(
    observations: list[Observation],
    snapshots: list[EstimateRow],
    plus_method: str,
) -> list[StatefulEstimateRow]:
    if len(observations) != len(snapshots):
        raise ValueError("observations and snapshots length mismatch")
    filt = _StatefulFilter(plus_method)
    return [filt.step(obs, snap) for obs, snap in zip(observations, snapshots)]


def batch_weighted_fit_at_now(
    samples: list[tuple[float, float, float]],
) -> tuple[float, float, float, float] | None:
    """samples: (age_s, east, north) with age from now backward. For tests."""
    if len(samples) < 1:
        return None
    east = _AxisTrack()
    north = _AxisTrack()
    east.t_origin_ms = 0
    north.t_origin_ms = 0
    for age_s, e_i, n_i in samples:
        u = -age_s
        phi = _phi(u)
        w = 0.5 ** (age_s / HALF_LIFE_S)
        east.insert(phi, e_i, w)
        north.insert(phi, n_i, w)
    ce = east.solve()
    cn = north.solve()
    if ce is None or cn is None:
        return None
    return ce[0], cn[0], ce[1], cn[1]