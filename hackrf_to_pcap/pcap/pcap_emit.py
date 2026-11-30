"""Emit builtin decode results into protocol.pcapng."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pcap.common import HackrfCapture, PcapngWriter, write_pcapng_atomic
from pcap.nr_decode import DecodeResult, PduRecord
from pcap.pdu_framing import wrap_mac_nr_pdu, wrap_pdcp_nr_pdu
from pcap.ssb_pcap import SsbResult

if TYPE_CHECKING:
    pass


def emit_builtin_protocol_pcap(
    out_path,
    capture: HackrfCapture,
    ssb: SsbResult | None,
    result: DecodeResult,
) -> None:
    section = f"builtin NR decode; status={result.status}"
    conf = "low" if capture.stdout.possible_sample_loss else "normal"

    def _build(w: PcapngWriter) -> None:
        summary: dict[str, Any] = {
            **result.kv,
            "decoder": "builtin",
            "status": result.status,
            "decode_confidence": conf,
            "possible_sample_loss": capture.stdout.possible_sample_loss,
            "center_hz": capture.center_hz,
            "sample_rate_hz": capture.sample_rate_hz,
        }
        if ssb is not None:
            summary["ssb_hit"] = ssb.hit
            if ssb.pci is not None:
                summary["pci"] = ssb.pci
        w.write_kv_udp(summary, packet_comment="decode_summary", ts_frac=0.0)
        for i, note in enumerate(result.kv_notes):
            w.write_kv_udp(note, packet_comment=note.get("comment", "decode_note"), ts_frac=(i + 1) * 1e-5)
        for i, rec in enumerate(result.pdus):
            ts = (i + 1) * 1e-6
            if rec.kind == "mac_nr":
                w.write_udp_payload(rec.payload, packet_comment=rec.comment, ts_frac=ts)
            elif rec.kind == "pdcp_nr":
                w.write_udp_payload(rec.payload, packet_comment=rec.comment, ts_frac=ts)
            elif rec.kind == "not_formattable":
                w.write_kv_udp(
                    {
                        "format": "not_dissectable",
                        "reason": rec.comment,
                        "hex": rec.payload.hex() if rec.payload else "",
                    },
                    packet_comment=rec.comment,
                    ts_frac=ts,
                )
            elif rec.kind == "kv_status":
                w.write_kv_udp(rec.kv, packet_comment=rec.comment, ts_frac=ts)

    write_pcapng_atomic(out_path, section, _build)