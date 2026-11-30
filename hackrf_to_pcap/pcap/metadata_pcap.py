#!/usr/bin/env python3
"""Write HackRF stdout and discovery rows to metadata.pcapng."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

_PKG_ROOT = Path(__file__).resolve().parents[1]
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

from pcap.common import (
    DiscoveryRow,
    HackrfCapture,
    PcapngWriter,
    metadata_section_comment,
    write_pcapng_atomic,
)


def build_metadata_pcap(
    out_path: Path,
    capture: Optional[HackrfCapture],
    rows: list[DiscoveryRow],
) -> None:
    has_hackrf = capture is not None
    section = metadata_section_comment(has_hackrf, rows)

    def _build(w: PcapngWriter) -> None:
        if capture:
            s = capture.stdout
            kv = {
                "source": "hackrf_config",
                "iq_path": str(capture.iq_path),
                "stdout_path": str(capture.stdout_path or ""),
                "center_hz": capture.center_hz,
                "sample_rate_hz": capture.sample_rate_hz,
                "filter_hz": s.filter_hz or "",
                "usable_hz": capture.usable_hz,
                "samples_in_file": capture.n_samples,
                "sample_duration_s": capture.sample_duration_s,
                "samples_to_xfer": s.samples_to_xfer or "",
                "total_wall_time_s": s.total_time_s or "",
                "amp_enable": s.amp_enable if s.amp_enable is not None else "",
                "lna_gain_db": "unknown",
                "vga_gain_db": "unknown",
                "possible_sample_loss": capture.stdout.possible_sample_loss,
                "odd_byte_dropped": capture.odd_byte_dropped,
                "is_wav_capture": capture.is_wav,
            }
            if s.if_hz is not None:
                kv["if_hz"] = s.if_hz
                kv["lo_hz"] = s.lo_hz or ""
                kv["image_reject"] = s.image_reject or ""
            w.write_kv_udp(kv, packet_comment="hackrf_only: config")

            for i, pl in enumerate(s.progress):
                w.write_kv_udp(
                    {
                        "source": "hackrf_progress",
                        "interval_index": i,
                        "mb": pl.mb,
                        "interval_s": pl.sec,
                        "mb_per_s": pl.mb_per_sec,
                        "average_power_dbfs": pl.dbfs,
                    },
                    packet_comment="hackrf_only: progress",
                )

        for row in rows:
            w.write_kv_udp(
                {
                    "source": "discovery",
                    "tag": row.tag,
                    "tag_reason": row.tag_reason,
                    "capturedTime": row.captured_time.isoformat() if row.captured_time else "",
                    "technology": row.technology,
                    "band": row.band if row.band is not None else "",
                    "channel": row.channel if row.channel is not None else "",
                    "pci": row.pci if row.pci is not None else "",
                    "rsrp_dbm": row.rsrp if row.rsrp is not None else "",
                    "downlink_hz": row.downlink_hz if row.downlink_hz is not None else "",
                },
                packet_comment=f"{row.tag}: {row.tag_reason}",
            )

    write_pcapng_atomic(out_path, section, _build)


def main() -> None:
    import argparse

    from pcap.common import (
        build_base_argparser,
        load_capture,
        load_discovery_rows,
        parse_capture_start,
        resolve_stdout_path,
    )

    ap = build_base_argparser("metadata_pcap", include_modes=False)
    args = ap.parse_args()
    stdout = resolve_stdout_path(args.iq, str(args.stdout) if args.stdout else None)
    cap = None
    if args.iq:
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
    args.out.mkdir(parents=True, exist_ok=True)
    build_metadata_pcap(args.out / "metadata.pcapng", cap, rows)


if __name__ == "__main__":
    main()