#!/usr/bin/env python3
"""NR SSB sync search; writes ssb.pcapng. Requires NumPy when this mode runs."""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_PKG_ROOT = Path(__file__).resolve().parents[1]
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

import numpy as np

from pcap.common import (
    DiscoveryRow,
    HackrfCapture,
    read_iq_chunk,
    write_pcapng_atomic,
)


@dataclass
class SsbResult:
    hit: bool
    pci: Optional[int] = None
    nid2: Optional[int] = None
    nid1: Optional[int] = None
    scs_khz: Optional[int] = None
    offset_hz: Optional[float] = None
    peak_ratio: Optional[float] = None
    score: Optional[float] = None
    discovery_pci_match: Optional[bool] = None
    note: str = ""


def _nr_pss_seq(n_id_2: int) -> np.ndarray:
    """BPSK NR PSS (length 127), 3GPP TS 38.211 7.4.2.2.2."""
    x = np.zeros(127, dtype=np.int8)
    init = [1, 1, 1, 0, 1, 1, 0]
    for i, v in enumerate(init):
        x[i] = v
    for i in range(120):
        x[i + 7] = (x[i + 4] + x[i]) % 2
    shift = 43 * n_id_2
    d = 1 - 2 * x[(np.arange(127) + shift) % 127]
    return d.astype(np.float64)


def _nr_sss_seq(n_id_1: int, n_id_2: int) -> np.ndarray:
    """Simplified NR SSS from paired m-sequences (38.211 7.4.2.3.2)."""
    x0 = np.zeros(127, dtype=np.int8)
    x1 = np.zeros(127, dtype=np.int8)
    x0[:7] = [1, 1, 1, 0, 1, 1, 0]
    x1[:7] = [1, 1, 1, 0, 1, 1, 0]
    for i in range(120):
        x0[i + 7] = (x0[i + 4] + x0[i]) % 2
        x1[i + 7] = (x1[i + 1] + x1[i]) % 2
    m0 = 15 * (n_id_1 // 112) + 5 * n_id_2
    m1 = n_id_1 % 112
    d0 = 1 - 2 * np.roll(x0, m0)[:127]
    d1 = 1 - 2 * np.roll(x1, m1)[:127]
    return (d0 * d1).astype(np.float64)


def ssb_width_hz(scs_khz: int) -> float:
    return 20 * scs_khz * 1e3  # 240 subcarriers at SCS


def ssb_center_limit_hz(scs_khz: int, usable_hz: float) -> float:
    return usable_hz / 2 - ssb_width_hz(scs_khz) / 2


def sync_raster_candidates(center_hz: float, half_span_hz: float) -> list[float]:
    """GSCN sync positions as Hz offset from the tuned center, within half_span."""
    cands: list[float] = []
    margin = half_span_hz + 2e6
    if center_hz < 3000e6:
        n_min = max(0, int((center_hz - margin) / 1.2e6) - 1)
        n_max = int((center_hz + margin) / 1.2e6) + 2
        for n in range(n_min, n_max):
            base = n * 1.2e6
            for m in range(3):
                f_abs = base + m * 50e3
                off = f_abs - center_hz
                if abs(off) <= half_span_hz:
                    cands.append(off)
    else:
        n_min = max(0, int((center_hz - 3000e6 - margin) / 1.44e6) - 1)
        n_max = int((center_hz - 3000e6 + margin) / 1.44e6) + 2
        for n in range(n_min, n_max):
            f_abs = 3000e6 + n * 1.44e6
            off = f_abs - center_hz
            if abs(off) <= half_span_hz:
                cands.append(off)
    uniq: list[float] = []
    for c in sorted(cands):
        if not uniq or abs(c - uniq[-1]) > 500:
            uniq.append(c)
    return uniq


def load_iq_complex(
    capture: HackrfCapture, max_samples: int
) -> np.ndarray:
    with open(capture.iq_path, "rb") as fh:
        if capture.is_wav:
            fh.seek(44)
        pairs = read_iq_chunk(fh, max_samples, capture.is_wav)
    if not pairs:
        return np.array([], dtype=np.complex64)
    i = np.array([p[0] for p in pairs], dtype=np.float64) / 127.0
    q = np.array([p[1] for p in pairs], dtype=np.float64) / 127.0
    return (i + 1j * q).astype(np.complex64)


def correlate_pss(
    signal: np.ndarray,
    sample_rate: float,
    freq_offset_hz: float,
    scs_khz: int,
) -> tuple[int, float, float]:
    """Return (nid2, peak_score, peak_ratio)."""
    n = len(signal)
    if n < 256:
        return -1, 0.0, 0.0
    t = np.arange(n, dtype=np.float64) / sample_rate
    shifted = signal * np.exp(-2j * math.pi * freq_offset_hz * t)

    sym_samp = sample_rate / (scs_khz * 1e3)
    fft_n = int(2 ** math.ceil(math.log2(n)))
    best_nid2 = 0
    best_peak = 0.0
    scores: list[float] = []

    for nid2 in range(3):
        ref = _nr_pss_seq(nid2)
        ref_up = np.zeros(fft_n, dtype=np.complex64)
        step = sym_samp
        for k, bit in enumerate(ref):
            idx = int(round(k * step)) % fft_n
            ref_up[idx] += bit
        spec = np.fft.fft(shifted, fft_n)
        ref_spec = np.fft.fft(ref_up)
        corr = np.fft.ifft(spec * np.conj(ref_spec))
        peak = float(np.max(np.abs(corr)))
        scores.append(peak)
        if peak > best_peak:
            best_peak = peak
            best_nid2 = nid2

    med = float(np.median(scores)) if scores else 1e-12
    ratio = best_peak / med if med > 0 else 0.0
    return best_nid2, best_peak, ratio


def find_ssb_pci(
    shifted: np.ndarray,
    sample_rate: float,
    nid2: int,
    scs_khz: int,
    peak_ratio_threshold: float,
    peak_ratio: float,
) -> tuple[Optional[int], float]:
    if peak_ratio < peak_ratio_threshold:
        return None, 0.0
    sym_samp = sample_rate / (scs_khz * 1e3)
    best_pci = None
    best_score = 0.0
    for nid1 in range(336):
        sss = _nr_sss_seq(nid1, nid2)
        n = min(len(shifted), int(256 * sym_samp))
        seg = shifted[:n]
        ref = np.zeros(n, dtype=np.complex64)
        for k, bit in enumerate(sss):
            idx = int(k * sym_samp)
            if idx < n:
                ref[idx] += bit
        score = abs(np.vdot(seg, ref)) / (np.linalg.norm(ref) + 1e-12)
        if score > best_score:
            best_score = score
            best_pci = 3 * nid1 + nid2
    return best_pci, best_score


def search_ssb(
    capture: HackrfCapture,
    rows: list[DiscoveryRow],
    *,
    ssb_seconds: float,
    scs_list: list[int],
    peak_ratio: float,
    freq_offset_span_hz: float,
) -> SsbResult:
    max_samples = int(ssb_seconds * capture.sample_rate_hz)
    signal = load_iq_complex(capture, max_samples)
    if signal.size == 0:
        return SsbResult(hit=False, note="no_iq_samples")

    sr = float(capture.sample_rate_hz)
    center = capture.center_hz
    usable = capture.usable_hz

    best = SsbResult(hit=False)
    best_metric = 0.0

    fine_steps = 5 if freq_offset_span_hz else 1
    for scs in scs_list:
        limit = ssb_center_limit_hz(scs, usable)
        if limit <= 0:
            continue
        width = ssb_width_hz(scs)
        extras = [0.0]
        extras += sync_raster_candidates(center, limit)
        seen_off: set[int] = set()
        for raster_off in extras:
            for fine in np.linspace(
                -freq_offset_span_hz, freq_offset_span_hz, num=fine_steps
            ):
                total_off = raster_off + fine
                key = int(total_off)
                if key in seen_off:
                    continue
                seen_off.add(key)
                if abs(total_off) < width / 2:
                    continue
                if abs(total_off) > limit:
                    continue
                nid2, _peak, ratio = correlate_pss(signal, sr, total_off, scs)
                if ratio <= best_metric:
                    continue
                best_metric = ratio
                if ratio < 1.5:
                    best = SsbResult(
                        hit=False,
                        nid2=nid2,
                        scs_khz=scs,
                        offset_hz=total_off,
                        peak_ratio=ratio,
                        note="ssb_inside_window=false",
                    )
                    continue
                t = np.arange(len(signal), dtype=np.float64) / sr
                shifted = signal * np.exp(-2j * math.pi * total_off * t)
                pci, sss_score = find_ssb_pci(
                    shifted, sr, nid2, scs, peak_ratio, ratio
                )
                if ratio > best_metric - 1e-9:
                    disc_pci = next((r.pci for r in rows if r.pci is not None), None)
                    best = SsbResult(
                        hit=ratio >= peak_ratio and pci is not None,
                        pci=pci,
                        nid2=nid2,
                        nid1=pci // 3 if pci is not None else None,
                        scs_khz=scs,
                        offset_hz=total_off,
                        peak_ratio=ratio,
                        score=sss_score,
                        discovery_pci_match=(
                            pci == disc_pci if pci is not None and disc_pci else None
                        ),
                        note="sync_measurement_not_5g_pdu",
                    )
    if best.peak_ratio is None:
        best.peak_ratio = best_metric if best_metric > 0 else None
    if not best.hit:
        best.note = best.note or "ssb_inside_window=false"
    return best


def build_ssb_pcap(out_path: Path, result: SsbResult) -> None:
    section = (
        "NR SSB sync measurement only; not MIB/SIB/RRC. "
        "Wireshark will not dissect as 5G PDU."
    )

    def _build(w) -> None:
        kv = {
            "ssb_inside_window": result.hit,
            "pci": result.pci if result.pci is not None else "",
            "scs_khz": result.scs_khz if result.scs_khz is not None else "",
            "ssb_offset_hz": result.offset_hz if result.offset_hz is not None else "",
            "peak_ratio": result.peak_ratio if result.peak_ratio is not None else "",
            "score": result.score if result.score is not None else "",
            "discovery_pci_match": result.discovery_pci_match
            if result.discovery_pci_match is not None
            else "",
            "note": result.note,
        }
        w.write_kv_udp(kv, packet_comment="ssb_search_result")

    write_pcapng_atomic(out_path, section, _build)


def plant_pss_iq(
    sample_rate: float,
    freq_offset_hz: float,
    nid2: int,
    n_samples: int,
    scale: float = 0.8,
    noise: float = 0.05,
) -> bytes:
    """Build signed int8 IQ with planted NR PSS for tests."""
    rng = np.random.default_rng(42)
    t = np.arange(n_samples, dtype=np.float64) / sample_rate
    pss = _nr_pss_seq(nid2)
    sym_samp = sample_rate / 30e3
    sig = np.zeros(n_samples, dtype=np.complex64)
    for k, bit in enumerate(pss):
        idx = int(k * sym_samp)
        if idx < n_samples:
            sig[idx] += bit * scale
    sig *= np.exp(2j * math.pi * freq_offset_hz * t)
    sig += (rng.normal(size=n_samples) + 1j * rng.normal(size=n_samples)) * noise
    sig = np.clip(sig.real, -1, 1)
    sig = np.clip(sig.imag, -1, 1)
    out = bytearray()
    for c in sig:
        out.append(int(round(c.real * 127)))
        out.append(int(round(c.imag * 127)))
    return bytes(out)


def main() -> None:
    import argparse

    from pcap.common import (
        build_base_argparser,
        load_capture,
        load_discovery_rows,
        parse_capture_start,
        resolve_stdout_path,
    )

    ap = build_base_argparser("ssb_pcap", include_modes=False)
    args = ap.parse_args()
    if not args.iq:
        raise SystemExit("--iq required")
    stdout = resolve_stdout_path(args.iq, str(args.stdout) if args.stdout else None)
    cap = load_capture(
        args.iq,
        stdout,
        args.freq,
        args.sample_rate,
        parse_capture_start(args.capture_start),
    )
    rows = []
    if args.discovery:
        rows = load_discovery_rows(
            args.discovery,
            cap,
            min_rsrp=args.min_rsrp,
            lat=args.lat,
            lon=args.lon,
            radius_m=args.radius_m,
            top=args.top,
            time_offset_s=args.time_offset_s,
            match_window_s=args.match_window_s,
            freq_slack_hz=args.freq_slack_hz,
        )
    scs_list = [int(x) for x in args.scs.split(",")]
    result = search_ssb(
        cap,
        rows,
        ssb_seconds=args.ssb_seconds,
        scs_list=scs_list,
        peak_ratio=args.ssb_peak_ratio,
        freq_offset_span_hz=args.freq_offset_span_hz,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    build_ssb_pcap(args.out / "ssb.pcapng", result)


if __name__ == "__main__":
    main()