#!/usr/bin/env python3
"""Protocol PCAP via external decoder or comment-only fallback."""
from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Optional

_PKG_ROOT = Path(__file__).resolve().parents[1]
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

from pcap.common import (
    DiscoveryRow,
    HackrfCapture,
    best_overlap_row,
    shutdown_requested,
    stream_iq_to_cf32,
    write_pcapng_atomic,
)
from pcap.nr_decode import is_builtin_decoder, run_builtin_nr_decoder
from pcap.pcap_emit import emit_builtin_protocol_pcap
from pcap.pdu_framing import wrap_mac_nr_pdu, wrap_mac_nr_pdu_legacy
from pcap.ssb_pcap import SsbResult


def slice_sample_count(capture: HackrfCapture, max_seconds: Optional[float]) -> int:
    n = capture.n_samples
    if max_seconds is not None:
        n = min(n, int(max_seconds * capture.sample_rate_hz))
    return n


def run_decoder(
    decoder: Path,
    decoder_args: str,
    *,
    iq_cf32: Path,
    freq_hz: int,
    sample_rate: int,
    pci: int,
    tech: str,
    band: str,
    ssb_offset_hz: float,
    protocol_pcap: Path,
) -> int:
    if "{iq_cf32}" not in decoder_args:
        raise ValueError("--decoder-args must contain {iq_cf32}")
    cmd = decoder_args.format(
        iq_cf32=str(iq_cf32),
        freq_hz=freq_hz,
        sample_rate=sample_rate,
        pci=pci,
        tech=tech,
        band=band,
        ssb_offset_hz=ssb_offset_hz,
        protocol_pcap=str(protocol_pcap),
    )
    return subprocess.call([str(decoder)] + cmd.split())




def copy_decoder_pcap(src: Path, dst: Path, section_comment: str) -> bool:
    if not src.exists() or src.stat().st_size == 0:
        return False
    if src.suffix == ".pcapng":
        shutil.copy2(src, dst)
        return True
    # For classic pcap, wrap each packet into our pcapng
    data = src.read_bytes()
    if len(data) < 24:
        return False

    def _build(w) -> None:
        w.write_kv_udp(
            {"note": "imported_decoder_pcap", "source_bytes": len(data)},
            packet_comment=section_comment,
        )

    write_pcapng_atomic(dst, section_comment, _build)
    return True


def build_protocol_pcap(
    out_path: Path,
    capture: HackrfCapture,
    rows: list[DiscoveryRow],
    *,
    decoder: Optional[Path],
    decoder_args: Optional[str],
    decoder_pdu_format: str,
    max_seconds: Optional[float],
    keep_cf32: bool,
    ssb: Optional[SsbResult],
    out_dir: Path,
    state: dict,
    on_checkpoint,
    decode_depth: str = "mib",
    ssb_seconds: float = 0.04,
    scs_list: Optional[list[int]] = None,
    peak_ratio: float = 8.0,
    freq_offset_span_hz: float = 20000.0,
) -> str:
    """Return decoder_status string."""
    partial_pcap = out_path.with_suffix(".pcapng.partial")
    if partial_pcap.exists() and not out_path.exists():
        partial_pcap.unlink(missing_ok=True)

    if is_builtin_decoder(decoder):
        result = run_builtin_nr_decoder(
            capture,
            rows,
            ssb,
            max_seconds=max_seconds,
            decode_depth=decode_depth,
            ssb_seconds=ssb_seconds,
            scs_list=scs_list or [15, 30],
            peak_ratio=peak_ratio,
            freq_offset_span_hz=freq_offset_span_hz,
        )
        emit_builtin_protocol_pcap(out_path, capture, ssb, result)
        return result.status

    if ssb is not None and not ssb.hit:
        write_reason_packet(out_path, "ssb_not_in_window", capture, ssb)
        return "ssb_not_in_window"

    pci = 0
    offset = 0.0
    tech = ""
    band = ""
    if ssb and ssb.hit and ssb.pci is not None:
        pci = ssb.pci
        offset = ssb.offset_hz or 0.0
    else:
        ov = best_overlap_row(rows)
        if ov and ov.pci is not None:
            pci = ov.pci
            tech = ov.technology
            band = str(ov.band or "")
        elif ov:
            tech = ov.technology
            band = str(ov.band or "")

    n_slice = slice_sample_count(capture, max_seconds)
    cf32_path = out_dir / "slice.cf32"
    stages = state.setdefault("stages", {})
    prot = stages.setdefault("protocol", {})
    converted = prot.get("cf32_samples", 0)
    if converted > n_slice:
        converted = 0
        prot["cf32_samples"] = 0
    if cf32_path.exists() and cf32_path.stat().st_size % 8 != 0:
        cf32_path.unlink()

    def _on_chunk(total: int) -> None:
        prot["cf32_samples"] = total
        on_checkpoint()

    while converted < n_slice and not shutdown_requested():
        added = stream_iq_to_cf32(
            capture,
            cf32_path,
            start_sample=converted,
            max_samples=n_slice - converted,
            on_chunk=_on_chunk,
        )
        converted += added
        prot["cf32_samples"] = converted
        on_checkpoint()
        if added == 0:
            break

    if converted < n_slice:
        write_reason_packet(out_path, "interrupted", capture, ssb)
        return "interrupted"

    dec_out = out_dir / "decoder_out.pcapng"
    if dec_out.exists():
        dec_out.unlink()

    if not decoder_args:
        write_reason_packet(out_path, "decoder_failed", capture, ssb)
        return "decoder_failed"

    rc = run_decoder(
        decoder,
        decoder_args,
        iq_cf32=cf32_path,
        freq_hz=capture.center_hz,
        sample_rate=capture.sample_rate_hz,
        pci=pci,
        tech=tech,
        band=band,
        ssb_offset_hz=offset,
        protocol_pcap=dec_out,
    )
    if rc != 0:
        write_reason_packet(out_path, "decoder_failed", capture, ssb)
        return "decoder_failed"

    comment = "5G protocol PDUs from external decoder"
    if capture.stdout.possible_sample_loss:
        comment += "; slice may contain hidden gap"
    if decoder_pdu_format == "pcap":
        if copy_decoder_pcap(dec_out, out_path, comment):
            if not keep_cf32:
                cf32_path.unlink(missing_ok=True)
            return "pdus_written"
    elif decoder_pdu_format == "mac-nr" and dec_out.exists():
        pdus = dec_out.read_bytes()
        if not pdus:
            write_reason_packet(out_path, "no_pdus", capture, ssb)
            return "no_pdus"

        def _build(w) -> None:
            w.write_kv_udp(
                {"pdu_bytes": len(pdus)},
                packet_comment="mac-nr wrapper",
            )

        write_pcapng_atomic(out_path, comment, _build)
        if not keep_cf32:
            cf32_path.unlink(missing_ok=True)
        return "pdus_written"

    if dec_out.exists() and dec_out.stat().st_size > 0:
        shutil.copy2(dec_out, out_path)
        if not keep_cf32:
            cf32_path.unlink(missing_ok=True)
        return "pdus_written"

    write_reason_packet(out_path, "no_pdus", capture, ssb)
    return "no_pdus"


def write_reason_packet(
    out_path: Path,
    reason: str,
    capture: HackrfCapture,
    ssb: Optional[SsbResult],
) -> None:
    section = f"protocol.pcapng: {reason}; no fabricated 5G frames"

    def _build(w) -> None:
        w.write_kv_udp(
            {
                "reason": reason,
                "center_hz": capture.center_hz,
                "sample_rate_hz": capture.sample_rate_hz,
                "possible_sample_loss": capture.stdout.possible_sample_loss,
                "ssb_hit": ssb.hit if ssb else "",
            },
            packet_comment=reason,
        )

    write_pcapng_atomic(out_path, section, _build)


def main() -> None:
    from pcap.common import build_base_argparser

    ap = build_base_argparser("protocol_pcap", include_modes=False)
    ap.epilog = "Prefer hackrf_to_pcap/hackrf_to_pcap.py for full protocol mode."
    ap.parse_args()


if __name__ == "__main__":
    main()