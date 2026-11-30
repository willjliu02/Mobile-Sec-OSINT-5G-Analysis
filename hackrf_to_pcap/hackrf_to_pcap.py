#!/usr/bin/env python3
"""
Convert one HackRF .iq file (+ hackrf_stdout.txt) to PCAPNG outputs.

Default mode: protocol only.
"""
from __future__ import annotations

import signal
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from pcap.common import (  # noqa: E402
    STATE_VERSION,
    RunLock,
    atomic_write_json,
    build_base_argparser,
    flush_stdio,
    install_signal_handlers,
    load_capture,
    load_discovery_rows,
    load_json,
    nearest_discovery_gap,
    parse_capture_start,
    parse_modes,
    request_shutdown,
    resolve_stdout_path,
    shutdown_requested,
    shutdown_signum,
    validate_resume_state,
)
from pcap.metadata_pcap import build_metadata_pcap  # noqa: E402
from pcap.protocol_pcap import build_protocol_pcap  # noqa: E402
from pcap.ssb_pcap import build_ssb_pcap, search_ssb  # noqa: E402


def write_summary(
    out_dir: Path,
    *,
    modes: list[str],
    iq_path: Path,
    stdout_path,
    rows,
    capture,
    ssb_result,
    decoder_status: dict,
    unused: list[str],
) -> None:
    lines = [
        f"modes={','.join(modes)}",
        f"iq={iq_path}",
        f"stdout={stdout_path or ''}",
    ]
    if capture:
        lines.append(f"possible_sample_loss={capture.stdout.possible_sample_loss}")
        lines.append(f"iq_scale=1/127")
    if rows:
        tags = {r.tag for r in rows}
        lines.append(f"discovery_tags={tags}")
        gap = nearest_discovery_gap(rows, capture) if capture else None
        if gap is not None:
            lines.append(f"nearest_discovery_gap_s={gap:.3f}")
    if ssb_result is not None:
        lines.append(f"ssb_hit={ssb_result.hit}")
        if ssb_result.pci is not None:
            lines.append(f"ssb_pci={ssb_result.pci}")
    for mode, status in decoder_status.items():
        lines.append(f"decoder_status_{mode}={status}")
    if unused:
        lines.append(f"unused_flags={','.join(unused)}")
    (out_dir / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def checkpoint_state(state_path: Path, state: dict, out_dir: Path, summary_kwargs: dict) -> None:
    atomic_write_json(state_path, state)
    write_summary(out_dir, **summary_kwargs)


def clear_partials(out_dir: Path, modes: list[str], restart: bool) -> None:
    if not restart:
        return
    names = []
    if "metadata" in modes:
        names.append("metadata.pcapng.partial")
    if "ssb" in modes:
        names.append("ssb.pcapng.partial")
    if "protocol" in modes:
        names.append("protocol.pcapng.partial")
        (out_dir / "slice.cf32").unlink(missing_ok=True)
    for n in names:
        p = out_dir / n
        if p.exists():
            p.unlink()


def stage_complete(state: dict, name: str, final: Path) -> bool:
    st = state.get("stages", {}).get(name, {})
    return st.get("status") == "complete" and final.exists()


def main() -> int:
    install_signal_handlers()
    ap = build_base_argparser("hackrf_to_pcap", include_modes=True)
    args = ap.parse_args()
    modes = parse_modes(args.modes)

    if args.iq and str(args.iq).endswith(".zip"):
        print("error: zip paths are not supported; extract the .iq file", file=sys.stderr)
        return 2

    needs_iq = (
        "protocol" in modes
        or "ssb" in modes
        or ("metadata" in modes and not args.discovery)
    )
    if needs_iq and not args.iq:
        print("error: --iq required for selected modes", file=sys.stderr)
        return 2

    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = out_dir / "state.json"
    lock = RunLock(out_dir)

    stdout_path = None
    capture = None
    if args.iq:
        stdout_path = resolve_stdout_path(
            args.iq, str(args.stdout) if args.stdout else None
        )
        capture = load_capture(
            args.iq.resolve(),
            stdout_path,
            args.freq,
            args.sample_rate,
            parse_capture_start(args.capture_start),
        )

    rows = []
    if args.discovery:
        rows = load_discovery_rows(
            args.discovery.resolve(),
            capture,
            min_rsrp=args.min_rsrp,
            lat=args.lat,
            lon=args.lon,
            radius_m=args.radius_m,
            top=args.top,
            time_offset_s=args.time_offset_s,
            match_window_s=args.match_window_s,
            freq_slack_hz=args.freq_slack_hz,
        )
    state = load_json(state_path)
    try:
        state = validate_resume_state(state, capture, args.restart)
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if capture:
        st = capture.iq_path.stat()
        state["iq"] = {
            "path": str(capture.iq_path),
            "size": st.st_size,
            "mtime": st.st_mtime,
        }
    state["version"] = STATE_VERSION
    state.setdefault("stages", {})
    if args.restart:
        state["stages"] = {}

    clear_partials(out_dir, modes, args.restart)

    unused: list[str] = []
    if "ssb" not in modes:
        if args.ssb_seconds != 0.04:
            unused.append("--ssb-seconds")
    if "protocol" not in modes:
        for flag in (
            "decoder",
            "decoder_args",
            "decoder_pdu_format",
            "max_seconds",
            "keep_cf32",
            "decode_depth",
        ):
            if getattr(args, flag, None) and flag != "decode_depth":
                unused.append(f"--{flag.replace('_', '-')}")
            elif flag == "decode_depth" and getattr(args, "decode_depth", "mib") != "mib":
                unused.append("--decode-depth")

    try:
        lock.acquire()
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    ssb_result = None
    decoder_status: dict[str, str] = {}

    summary_kwargs = {
        "modes": modes,
        "iq_path": args.iq.resolve() if args.iq else Path(""),
        "stdout_path": stdout_path,
        "rows": rows,
        "capture": capture,
        "ssb_result": None,
        "decoder_status": decoder_status,
        "unused": unused,
    }

    def on_ckpt():
        checkpoint_state(state_path, state, out_dir, summary_kwargs)

    try:
        if "metadata" in modes:
            final = out_dir / "metadata.pcapng"
            if not stage_complete(state, "metadata", final):
                build_metadata_pcap(final, capture, rows)
                state["stages"]["metadata"] = {"status": "complete"}
                on_ckpt()
            else:
                decoder_status["metadata"] = "skipped_complete"
        else:
            decoder_status["metadata"] = "not_run"

        if "ssb" in modes and capture:
            final = out_dir / "ssb.pcapng"
            if not stage_complete(state, "ssb", final):
                scs_list = [int(x) for x in args.scs.split(",")]
                ssb_result = search_ssb(
                    capture,
                    rows,
                    ssb_seconds=args.ssb_seconds,
                    scs_list=scs_list,
                    peak_ratio=args.ssb_peak_ratio,
                    freq_offset_span_hz=args.freq_offset_span_hz,
                )
                build_ssb_pcap(final, ssb_result)
                state["stages"]["ssb"] = {"status": "complete", "hit": ssb_result.hit}
                on_ckpt()
            else:
                decoder_status["ssb"] = "skipped_complete"
        elif "ssb" in modes:
            decoder_status["ssb"] = "no_iq"
        else:
            decoder_status["ssb"] = "not_run"

        summary_kwargs["ssb_result"] = ssb_result

        if "protocol" in modes and capture:
            if ssb_result is None:
                scs_list = [int(x) for x in args.scs.split(",")]
                win = args.ssb_seconds
                if args.max_seconds is not None:
                    win = min(win, args.max_seconds)
                ssb_result = search_ssb(
                    capture,
                    rows,
                    ssb_seconds=win,
                    scs_list=scs_list,
                    peak_ratio=args.ssb_peak_ratio,
                    freq_offset_span_hz=args.freq_offset_span_hz,
                )
                summary_kwargs["ssb_result"] = ssb_result
            final = out_dir / "protocol.pcapng"
            if not stage_complete(state, "protocol", final) or args.restart:
                scs_list = [int(x) for x in args.scs.split(",")]
                status = build_protocol_pcap(
                    final,
                    capture,
                    rows,
                    decoder=args.decoder,
                    decoder_args=args.decoder_args,
                    decoder_pdu_format=args.decoder_pdu_format,
                    max_seconds=args.max_seconds,
                    keep_cf32=args.keep_cf32,
                    ssb=ssb_result,
                    out_dir=out_dir,
                    state=state,
                    on_checkpoint=on_ckpt,
                    decode_depth=args.decode_depth,
                    ssb_seconds=args.ssb_seconds,
                    scs_list=scs_list,
                    peak_ratio=args.ssb_peak_ratio,
                    freq_offset_span_hz=args.freq_offset_span_hz,
                )
                if status != "interrupted":
                    state["stages"]["protocol"] = {"status": "complete", "decoder": status}
                decoder_status["protocol"] = status
                on_ckpt()
            else:
                decoder_status["protocol"] = "skipped_complete"
        elif "protocol" in modes:
            decoder_status["protocol"] = "no_iq"
        else:
            decoder_status["protocol"] = "not_run"

        summary_kwargs["decoder_status"] = decoder_status
        on_ckpt()
    except KeyboardInterrupt:
        request_shutdown(signal.SIGINT)
    finally:
        flush_stdio()
        lock.release()

    if shutdown_requested():
        code = 130 if shutdown_signum() == signal.SIGINT else 143
        return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())