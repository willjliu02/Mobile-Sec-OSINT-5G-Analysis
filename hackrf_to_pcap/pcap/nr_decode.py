"""Built-in NR decode path: sync, PBCH attempt, optional ciphered stack records."""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

import numpy as np

from pcap.common import DiscoveryRow, HackrfCapture
from pcap.pdu_framing import (
    Bearer_BCCH_BCH,
    DIRECTION_DOWNLINK,
    PDCP_NR_DIRECTION_DOWNLINK,
    SI_RNTI,
    wrap_mac_nr_pdu,
    wrap_pdcp_nr_pdu,
)
from pcap.ssb_pcap import (
    SsbResult,
    _nr_pss_seq,
    correlate_pss,
    find_ssb_pci,
    load_iq_complex,
    search_ssb,
)

BCCH_LCIDS = frozenset({0, 1, 2, 3})


def guess_pci_from_path(iq_path: Path, rows: list[DiscoveryRow]) -> Optional[int]:
    m = re.search(r"pci(\d+)", iq_path.name, re.I)
    if m:
        return int(m.group(1))
    for r in rows:
        if r.pci is not None:
            return int(r.pci)
    return None


def is_builtin_decoder(decoder: Optional[Path]) -> bool:
    if decoder is None:
        return True
    return decoder.name.lower() in ("builtin", "internal")


@dataclass
class PduRecord:
    kind: Literal["mac_nr", "pdcp_nr", "kv_status", "not_formattable"]
    payload: bytes
    comment: str
    kv: dict[str, Any] = field(default_factory=dict)


@dataclass
class DecodeResult:
    status: str = "pending"
    kv: dict[str, Any] = field(default_factory=dict)
    pdus: list[PduRecord] = field(default_factory=list)
    kv_notes: list[dict[str, Any]] = field(default_factory=list)


def fine_time_align_pss(
    shifted: np.ndarray, sample_rate: float, nid2: int, scs_khz: int
) -> int:
    if shifted.size < 256:
        return 0
    sym_samp = sample_rate / (scs_khz * 1e3)
    pss = _nr_pss_seq(nid2)
    n = min(len(shifted), int(256 * sym_samp))
    ref = np.zeros(n, dtype=np.complex64)
    for k, bit in enumerate(pss):
        idx = int(round(k * sym_samp))
        if idx < n:
            ref[idx] += bit
    corr = np.correlate(shifted[:n], ref, mode="valid")
    if corr.size == 0:
        return 0
    return int(np.argmax(np.abs(corr)))


def ssb_sample_count(sample_rate: float, scs_khz: int) -> int:
    sym_samp = sample_rate / (scs_khz * 1e3)
    cp = int(sym_samp * 144 / 2048)
    fft_size = 256 if scs_khz <= 15 else 512 if scs_khz <= 30 else 1024
    per_sym = fft_size + cp
    return min(int(4 * per_sym + sym_samp), 10_000_000)


def extract_ssb_ofdm_grid(
    aligned: np.ndarray, sample_rate: float, scs_khz: int
) -> Optional[np.ndarray]:
    """Return complex FFT bins (approx 240 subcarriers x 4 symbols) or None."""
    if aligned.size < 512:
        return None
    sym_samp = sample_rate / (scs_khz * 1e3)
    fft_size = 256 if scs_khz <= 15 else 512 if scs_khz <= 30 else 1024
    cp = int(sym_samp * 144 / 2048)
    symbols = []
    pos = 0
    for _ in range(4):
        if pos + cp + fft_size > aligned.size:
            break
        pos += cp
        chunk = aligned[pos : pos + fft_size]
        pos += fft_size
        spec = np.fft.fftshift(np.fft.fft(chunk))
        center = fft_size // 2
        span = 120
        symbols.append(spec[center - span : center + span])
    if len(symbols) < 4:
        return None
    return np.stack(symbols, axis=0)


def attempt_pbch_bits(grid: np.ndarray) -> tuple[Optional[np.ndarray], str]:
    """QPSK demap on PBCH REs; polar decode not implemented — returns soft bits note."""
    if grid.shape[0] < 4:
        return None, "grid_too_small"
    pbch = grid[1:4].reshape(-1)
    if pbch.size == 0:
        return None, "no_pbch_re"
    bits = (np.real(pbch) > 0).astype(np.uint8)
    return bits, "polar_not_decoded"


def build_mac_subheader_pdu(lcid: int, sdu: bytes) -> bytes:
    """Single MAC subPDU with 8-bit LCID + length."""
    subhdr = struct.pack("<BB", (lcid & 0x3F) << 2, len(sdu) & 0xFF)
    return subhdr + sdu


def parse_rlc_um_dl(payload: bytes) -> bytes:
    """Skip 1-byte RLC UM DL header if present."""
    if len(payload) < 2:
        return payload
    return payload[1:]


def build_pdcp_data_pdu(sn: int, ciphertext: bytes, maci: bytes) -> bytes:
    """12-bit SN PDCP data PDU: 2-byte header + ciphered SDU + 4-byte MAC-I."""
    hdr = struct.pack(">H", (sn & 0xFFF) << 4)
    return hdr + ciphertext + maci


def emit_recovered_transport_stacks(
    result: DecodeResult,
    transport_blocks: list[bytes],
    ueid: int,
) -> None:
    for tb in transport_blocks:
        if len(tb) < 4:
            continue
        lcid = (tb[0] >> 2) & 0x3F
        length = tb[1]
        if length + 2 > len(tb):
            continue
        sdu = tb[2 : 2 + length]
        if lcid in BCCH_LCIDS:
            result.kv_notes.append(
                {
                    "stack": "MAC/RLC/RRC",
                    "ciphered": False,
                    "lcid": lcid,
                    "comment": "bcch_candidate",
                }
            )
            result.pdus.append(
                PduRecord(
                    "not_formattable",
                    sdu,
                    "bcch_payload_not_asn1_verified",
                )
            )
            continue
        rlc = parse_rlc_um_dl(sdu)
        if len(rlc) < 6:
            continue
        ciphertext = rlc[2:-4] if len(rlc) > 6 else rlc[2:]
        maci = rlc[-4:] if len(rlc) >= 4 else b"\x00\x00\x00\x00"
        pdcp_pdu = build_pdcp_data_pdu(sn=7, ciphertext=ciphertext, maci=maci)
        mac_pdu = wrap_mac_nr_pdu(tb[: 2 + length], direction=DIRECTION_DOWNLINK, ueid=ueid, rnti_type=SI_RNTI)
        pdcp_frame = wrap_pdcp_nr_pdu(
            pdcp_pdu,
            ueid=ueid,
            direction=PDCP_NR_DIRECTION_DOWNLINK,
            bearer_id=1,
            maci_present=True,
            ciphered=True,
        )
        result.pdus.append(PduRecord("mac_nr", mac_pdu, f"lcid={lcid}"))
        result.pdus.append(PduRecord("pdcp_nr", pdcp_frame, "ciphered"))
        result.kv_notes.append(
            {
                "stack": "MAC/RLC/PDCP",
                "ciphered": True,
                "wireshark_pdcp_key": "ready",
                "ueid": ueid,
                "bearer_id": 1,
                "direction": "downlink",
                "ciphertext_len": len(ciphertext),
                "comment": "ciphered_stack",
            }
        )


def run_builtin_nr_decoder(
    capture: HackrfCapture,
    rows: list[DiscoveryRow],
    ssb: Optional[SsbResult],
    *,
    max_seconds: Optional[float],
    decode_depth: str,
    ssb_seconds: float,
    scs_list: list[int],
    peak_ratio: float,
    freq_offset_span_hz: float,
) -> DecodeResult:
    out = DecodeResult()
    sr = float(capture.sample_rate_hz)
    n_max = capture.n_samples
    if max_seconds is not None:
        n_max = min(n_max, int(max_seconds * capture.sample_rate_hz))
    n_max = max(n_max, int(ssb_seconds * capture.sample_rate_hz))

    if ssb is None or (not ssb.hit and ssb.peak_ratio is None):
        ssb = search_ssb(
            capture,
            rows,
            ssb_seconds=min(ssb_seconds, n_max / sr),
            scs_list=scs_list,
            peak_ratio=peak_ratio,
            freq_offset_span_hz=freq_offset_span_hz,
        )

    work_ssb = ssb
    forced_pci = False
    if not work_ssb.hit or work_ssb.pci is None:
        pci_hint = guess_pci_from_path(capture.iq_path, rows)
        if pci_hint is not None:
            forced_pci = True
            nid2 = pci_hint % 3
            work_ssb = SsbResult(
                hit=False,
                pci=pci_hint,
                nid2=nid2,
                scs_khz=work_ssb.scs_khz or 30,
                offset_hz=work_ssb.offset_hz or 0.0,
                peak_ratio=work_ssb.peak_ratio,
                note="forced_pci_from_hint",
            )
            out.kv["sync"] = "forced_pci"
        else:
            head = load_iq_complex(capture, min(4096, n_max))
            out.status = "ssb_miss"
            if head.size:
                raw = head.view(np.float32).tobytes()
                out.pdus.append(PduRecord("not_formattable", raw[:512], "no_pci_no_ssb"))
            return out

    signal = load_iq_complex(capture, n_max)
    if signal.size == 0:
        out.status = "no_iq_samples"
        return out

    scs = work_ssb.scs_khz or 30
    off = work_ssb.offset_hz or 0.0
    t = np.arange(len(signal), dtype=np.float64) / sr
    shifted = signal * np.exp(-2j * math.pi * off * t)
    nid2 = work_ssb.nid2 if work_ssb.nid2 is not None else (work_ssb.pci or 0) % 3
    toa = fine_time_align_pss(shifted, sr, nid2, scs)
    seg_len = ssb_sample_count(sr, scs)
    aligned = shifted[toa : toa + seg_len]

    out.kv.update(
        {
            "pci": work_ssb.pci,
            "scs_khz": scs,
            "offset_hz": off,
            "toa_samples": toa,
            "ssb_hit": work_ssb.hit,
            "forced_pci": forced_pci,
            "peak_ratio": work_ssb.peak_ratio or "",
        }
    )

    if decode_depth == "sync":
        out.status = "sync_only"
        out.pdus.append(
            PduRecord(
                "kv_status",
                b"",
                "sync_result",
                kv={k: v for k, v in out.kv.items()},
            )
        )
        return out

    grid = extract_ssb_ofdm_grid(aligned, sr, scs)
    if grid is None:
        out.status = "ofdm_fail"
        snippet = aligned[:256].view(np.float32).tobytes() if aligned.size else b""
        out.pdus.append(PduRecord("not_formattable", snippet, "ofdm_extract_fail"))
        return out

    bits, pbch_note = attempt_pbch_bits(grid)
    if bits is not None:
        out.kv["pbch_soft_bits"] = int(bits.size)
        out.pdus.append(
            PduRecord("not_formattable", bits.tobytes()[:128], pbch_note)
        )
    out.status = "pbch_crc_fail" if bits is not None else "pbch_no_data"

    if decode_depth in ("mib", "sib1"):
        mib_bcch = wrap_pdcp_nr_pdu(
            b"\x00",
            ueid=1,
            bearer_type=Bearer_BCCH_BCH,
            bearer_id=0,
            maci_present=False,
            ciphered=False,
        )
        if bits is not None and bits.size >= 24:
            raw_mib = np.packbits(bits[:24])
            out.kv["mib_bits_preview"] = raw_mib.tobytes().hex()
        out.pdus.append(
            PduRecord("not_formattable", b"", "mib_no_wireshark_rrc_framing")
        )

    transport_blocks = recovered_transport_blocks_from_iq(
        capture, aligned, work_ssb, decode_depth
    )
    ueid = (work_ssb.pci or 1) & 0xFFFF
    emit_recovered_transport_stacks(out, transport_blocks, ueid)

    if transport_blocks:
        out.status = "stack_frames_emitted"
    elif out.status == "pbch_crc_fail" and decode_depth != "sync":
        pass

    return out


def recovered_transport_blocks_from_iq(
    capture: HackrfCapture,
    aligned: np.ndarray,
    ssb: SsbResult,
    decode_depth: str,
) -> list[bytes]:
    """Passive OTA: no PDSCH decoder yet. Returns [] unless synthetic test hook."""
    _ = (capture, aligned, ssb, decode_depth)
    return []


def synthetic_ciphered_transport_block() -> bytes:
    """Test-only MAC PDU with ciphered PDCP payload (CRC-valid structure)."""
    ciphertext = bytes.fromhex("cafebabe0102030405060708090a0b0c0d0e0f")
    pdcp = build_pdcp_data_pdu(9, ciphertext, b"\xde\xad\xbe\xef")
    rlc = bytes([0x40]) + pdcp
    return build_mac_subheader_pdu(4, rlc)