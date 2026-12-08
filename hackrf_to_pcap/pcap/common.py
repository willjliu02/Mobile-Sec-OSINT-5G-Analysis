#!/usr/bin/env python3
"""Shared HackRF parsing, discovery overlap, PCAPNG, and resume helpers."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import signal
import struct
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

# Import frequency helpers from lte_discovery (repo sibling package dir)
_PKG_ROOT = Path(__file__).resolve().parents[1]
_CODE_ROOT = _PKG_ROOT.parent
_LTE_DISCOVERY = _CODE_ROOT / "lte_discovery"
if str(_LTE_DISCOVERY) not in sys.path:
    sys.path.insert(0, str(_LTE_DISCOVERY))
from lte_discovery_to_hackrf import (  # noqa: E402
    LTE_BANDS,
    earfcn_to_mhz,
    haversine_m,
    nrarfcn_to_mhz,
    parse_band,
    to_float,
    to_int,
)

FREQ_MIN_HZ = 1_000_000
FREQ_MAX_HZ = 6_000_000_000
SAMPLE_RATE_MIN = 2_000_000
SAMPLE_RATE_MAX = 20_000_000
CF32_CHUNK_SAMPLES = 1_000_000
STATE_VERSION = 1

_shutdown_requested = False
_shutdown_signum: Optional[int] = None


def request_shutdown(signum: int) -> None:
    global _shutdown_requested, _shutdown_signum
    _shutdown_requested = True
    _shutdown_signum = signum


def shutdown_requested() -> bool:
    return _shutdown_requested


def shutdown_signum() -> Optional[int]:
    return _shutdown_signum


def install_signal_handlers() -> None:
    def _handler(signum, _frame):
        request_shutdown(signum)

    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)


def flush_stdio() -> None:
    sys.stdout.flush()
    sys.stderr.flush()


def fsync_path(path: Path) -> None:
    with open(path, "rb") as fh:
        os.fsync(fh.fileno())


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


@dataclass
class ProgressLine:
    mb: float
    sec: float
    mb_per_sec: float
    dbfs: float


@dataclass
class HackrfStdout:
    center_hz: Optional[int] = None
    if_hz: Optional[int] = None
    lo_hz: Optional[int] = None
    image_reject: Optional[str] = None
    sample_rate_hz: Optional[int] = None
    filter_hz: Optional[int] = None
    samples_to_xfer: Optional[int] = None
    total_time_s: Optional[float] = None
    amp_enable: Optional[int] = None
    hw_sync: Optional[int] = None
    progress: list[ProgressLine] = field(default_factory=list)
    possible_sample_loss: bool = False
    raw_text: str = ""


@dataclass
class HackrfCapture:
    iq_path: Path
    stdout_path: Optional[Path]
    stdout: HackrfStdout
    file_bytes: int
    n_samples: int
    sample_duration_s: float
    odd_byte_dropped: bool
    is_wav: bool
    capture_start: Optional[datetime] = None

    @property
    def center_hz(self) -> int:
        if self.stdout.center_hz is not None:
            return self.stdout.center_hz
        raise ValueError("no center frequency")

    @property
    def sample_rate_hz(self) -> int:
        if self.stdout.sample_rate_hz is not None:
            return self.stdout.sample_rate_hz
        raise ValueError("no sample rate")

    @property
    def usable_hz(self) -> float:
        filt = self.stdout.filter_hz
        sr = self.sample_rate_hz
        if filt is None:
            return 0.75 * sr
        return min(float(filt), 0.75 * sr)

    @property
    def nyquist_hz(self) -> float:
        return float(self.sample_rate_hz)


PROGRESS_RE = re.compile(
    r"(?P<mb>[0-9.]+)\s+MB\s+/\s+(?P<sec>[0-9.]+)\s+sec\s+=\s+"
    r"(?P<rate>[0-9.]+)\s+MB/second,\s+average power\s+(?P<db>-?[0-9.]+)\s+dBfs"
)


def _parse_hz_from_line(line: str, prefix: str) -> Optional[int]:
    m = re.search(rf"{re.escape(prefix)}\((\d+)\s+Hz", line)
    if m:
        return int(m.group(1))
    return None


def parse_hackrf_stdout(text: str, sample_rate_hint: Optional[int] = None) -> HackrfStdout:
    out = HackrfStdout(raw_text=text)
    for line in text.splitlines():
        if "hackrf_set_freq_explicit" in line:
            m = re.search(
                r"hackrf_set_freq_explicit\(\) with (\d+) Hz IF, (\d+) Hz LO, (\S+)",
                line,
            )
            if m:
                out.if_hz = int(m.group(1))
                out.lo_hz = int(m.group(2))
                out.image_reject = m.group(3)
        elif "hackrf_set_freq(" in line:
            hz = _parse_hz_from_line(line, "hackrf_set_freq")
            if hz is not None:
                out.center_hz = hz
        elif "hackrf_set_sample_rate(" in line:
            hz = _parse_hz_from_line(line, "hackrf_set_sample_rate")
            if hz is not None:
                out.sample_rate_hz = hz
        elif "hackrf_set_baseband_filter_bandwidth(" in line:
            hz = _parse_hz_from_line(line, "hackrf_set_baseband_filter_bandwidth")
            if hz is not None:
                out.filter_hz = hz
        elif "hackrf_set_hw_sync_mode(" in line:
            m = re.search(r"hackrf_set_hw_sync_mode\((\d+)\)", line)
            if m:
                out.hw_sync = int(m.group(1))
        elif "hackrf_set_amp_enable(" in line:
            m = re.search(r"hackrf_set_amp_enable\((\d+)\)", line)
            if m:
                out.amp_enable = int(m.group(1))
        elif "samples_to_xfer" in line:
            m = re.search(r"samples_to_xfer\s+(\d+)/", line)
            if m:
                out.samples_to_xfer = int(m.group(1))
        elif line.startswith("Total time:"):
            m = re.search(r"Total time:\s*([0-9.]+)\s*s", line)
            if m:
                out.total_time_s = float(m.group(1))
        else:
            pm = PROGRESS_RE.search(line)
            if pm:
                out.progress.append(
                    ProgressLine(
                        mb=float(pm.group("mb")),
                        sec=float(pm.group("sec")),
                        mb_per_sec=float(pm.group("rate")),
                        dbfs=float(pm.group("db")),
                    )
                )

    sr = out.sample_rate_hz or sample_rate_hint
    if sr:
        threshold = 0.9 * 2 * sr
        for pl in out.progress:
            if pl.mb * 1e6 < threshold:
                out.possible_sample_loss = True
                break
    if out.total_time_s and sr and out.samples_to_xfer:
        expected = out.samples_to_xfer / sr
        if out.total_time_s > expected + 0.05:
            out.possible_sample_loss = True

    if out.center_hz is not None and not (FREQ_MIN_HZ <= out.center_hz <= FREQ_MAX_HZ):
        raise ValueError(f"center frequency out of range: {out.center_hz}")
    if out.sample_rate_hz is not None and not (
        SAMPLE_RATE_MIN <= out.sample_rate_hz <= SAMPLE_RATE_MAX
    ):
        raise ValueError(f"sample rate out of range: {out.sample_rate_hz}")
    return out


def resolve_stdout_path(iq_path: Path, stdout_arg: Optional[str]) -> Optional[Path]:
    if stdout_arg:
        return Path(stdout_arg).resolve()
    candidate = iq_path.parent / "hackrf_stdout.txt"
    if candidate.exists():
        return candidate.resolve()
    return None


def load_capture(
    iq_path: Path,
    stdout_path: Optional[Path],
    freq_override: Optional[int],
    rate_override: Optional[int],
    capture_start: Optional[datetime],
) -> HackrfCapture:
    iq_path = iq_path.resolve()
    if iq_path.suffix.lower() == ".zip":
        raise ValueError("zip paths are not supported; extract the .iq file first")
    if not iq_path.exists():
        raise FileNotFoundError(iq_path)

    raw_size = iq_path.stat().st_size
    is_wav = False
    with open(iq_path, "rb") as fh:
        head = fh.read(4)
    if head == b"RIFF":
        is_wav = True

    file_bytes = raw_size
    odd_drop = file_bytes % 2 == 1
    if odd_drop:
        file_bytes -= 1

    text = ""
    if stdout_path and stdout_path.exists():
        text = stdout_path.read_text(encoding="utf-8", errors="replace")
    stdout = parse_hackrf_stdout(text, sample_rate_hint=rate_override)

    if stdout.center_hz is None and freq_override is not None:
        stdout.center_hz = freq_override
    if stdout.sample_rate_hz is None and rate_override is not None:
        stdout.sample_rate_hz = rate_override

    if stdout.center_hz is None or stdout.sample_rate_hz is None:
        raise ValueError(
            "need hackrf stdout with freq and sample rate, or pass --freq and --sample-rate"
        )

    n_samples = file_bytes // 2
    sample_duration_s = n_samples / stdout.sample_rate_hz

    if capture_start is None and stdout_path and stdout.total_time_s:
        mtime = iq_path.stat().st_mtime
        start_ts = mtime - stdout.total_time_s
        capture_start = datetime.fromtimestamp(start_ts, tz=timezone.utc)
    elif capture_start is not None and capture_start.tzinfo is None:
        capture_start = capture_start.replace(tzinfo=timezone.utc)

    return HackrfCapture(
        iq_path=iq_path,
        stdout_path=stdout_path,
        stdout=stdout,
        file_bytes=file_bytes,
        n_samples=n_samples,
        sample_duration_s=sample_duration_s,
        odd_byte_dropped=odd_drop,
        is_wav=is_wav,
        capture_start=capture_start,
    )


@dataclass
class DiscoveryRow:
    captured_time: Optional[datetime]
    technology: str
    band: Optional[int]
    channel: Optional[int]
    pci: Optional[int]
    rsrp: Optional[float]
    downlink_hz: Optional[float]
    tag: str
    tag_reason: str
    raw: dict


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    ts = ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _downlink_hz_from_row(row: dict) -> Optional[float]:
    tech = (row.get("technology") or "").strip().upper()
    channel = to_int(row.get("channel"))
    band = parse_band(row.get("band"))
    mhz = None
    rich = row.get("richMeasurementJson") or ""
    if rich:
        try:
            j = json.loads(rich)
            cells = j.get("serving_cells") or []
            if cells:
                dm = cells[0].get("downlink_mhz")
                if dm is not None:
                    mhz = float(dm)
        except json.JSONDecodeError:
            pass
    if mhz is None and channel is not None:
        if "NR" in tech or "5G" in tech:
            mhz = nrarfcn_to_mhz(channel)
        elif band is not None:
            mhz = earfcn_to_mhz(channel, band)
    if mhz is None:
        return None
    return mhz * 1e6


def load_discovery_rows(
    csv_path: Path,
    capture: Optional[HackrfCapture],
    *,
    min_rsrp: float,
    lat: Optional[float],
    lon: Optional[float],
    radius_m: Optional[float],
    top: Optional[int],
    time_offset_s: float,
    match_window_s: float,
    freq_slack_hz: float,
) -> list[DiscoveryRow]:
    if not csv_path.exists():
        return []

    raw_rows: list[dict] = []
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            rsrp = to_float(row.get("rsrpDbm"))
            if rsrp is not None and rsrp < min_rsrp:
                continue
            if lat is not None and lon is not None and radius_m is not None:
                la, lo = to_float(row.get("latitude")), to_float(row.get("longitude"))
                if la is None or lo is None:
                    continue
                if haversine_m(lat, lon, la, lo) > radius_m:
                    continue
            raw_rows.append(row)

    if top is not None:
        groups: dict[tuple, list[float]] = {}
        for row in raw_rows:
            key = (
                row.get("technology"),
                row.get("band"),
                row.get("channel"),
                row.get("pci"),
            )
            r = to_float(row.get("rsrpDbm")) or -200.0
            groups.setdefault(key, []).append(r)
        ranked = sorted(
            groups.items(), key=lambda kv: sum(kv[1]) / len(kv[1]), reverse=True
        )
        keep = {k for k, _ in ranked[:top]}
        raw_rows = [
            r
            for r in raw_rows
            if (
                r.get("technology"),
                r.get("band"),
                r.get("channel"),
                r.get("pci"),
            )
            in keep
        ]

    cap_start = None
    cap_end = None
    center = None
    usable = None
    nyq = None
    loss = False
    if capture:
        cap_start = capture.capture_start
        if cap_start:
            cap_start = cap_start.timestamp() + time_offset_s
            cap_end = cap_start + capture.sample_duration_s
        center = capture.center_hz
        usable = capture.usable_hz
        nyq = capture.nyquist_hz
        loss = capture.stdout.possible_sample_loss

    out: list[DiscoveryRow] = []
    for row in raw_rows:
        dl = _downlink_hz_from_row(row)
        ct = _parse_iso(row.get("capturedTime") or "")
        pci = to_int(row.get("pci"))
        if pci is not None and pci < 0:
            pci = None
        tag = "discovery_only"
        reason = "no_hackrf"
        if capture and dl is not None and center is not None:
            df = abs(dl - center)
            in_usable = df <= usable / 2 + freq_slack_hz
            in_nyq = df <= nyq / 2 + freq_slack_hz
            time_ok = False
            if ct and cap_start is not None and cap_end is not None:
                ts = ct.timestamp()
                time_ok = (cap_start - match_window_s) <= ts <= (cap_end + match_window_s)
            if in_usable and time_ok:
                tag = "overlap"
                reason = "time_and_freq"
                if loss:
                    reason = "time_and_freq_unreliable_sample_loss"
            elif in_nyq and not in_usable:
                tag = "edge"
                reason = "freq_edge"
            elif in_usable and not time_ok:
                tag = "discovery_only"
                reason = "time_mismatch"
            elif time_ok and not in_nyq:
                tag = "discovery_only"
                reason = "freq_mismatch"
            else:
                tag = "discovery_only"
                reason = "time_mismatch"
        out.append(
            DiscoveryRow(
                captured_time=ct,
                technology=(row.get("technology") or "").strip(),
                band=parse_band(row.get("band")),
                channel=to_int(row.get("channel")),
                pci=pci,
                rsrp=to_float(row.get("rsrpDbm")),
                downlink_hz=dl,
                tag=tag,
                tag_reason=reason,
                raw=row,
            )
        )
    return out


def best_overlap_row(rows: list[DiscoveryRow]) -> Optional[DiscoveryRow]:
    overlaps = [r for r in rows if r.tag == "overlap"]
    if not overlaps:
        return None
    return max(overlaps, key=lambda r: r.rsrp if r.rsrp is not None else -200.0)


def metadata_section_comment(
    has_hackrf: bool, rows: list[DiscoveryRow]
) -> str:
    if has_hackrf and not rows:
        return "Records exclusively from HackRF capture. Wireshark will not dissect as 5G."
    if rows and not has_hackrf:
        return "Records exclusively from LTE discovery log. Wireshark will not dissect as 5G."
    tags = {r.tag for r in rows}
    if tags == {"overlap"}:
        return "Mixed sources with overlap tags. Wireshark will not dissect as 5G."
    return (
        "Mixed HackRF and discovery records with per-packet tags. "
        "Wireshark will not dissect as 5G."
    )


# --- PCAPNG (minimal, Ethernet link type) ---

PCAPNG_SHB = 0x0A0D0D0A
PCAPNG_IDB = 1
PCAPNG_EPB = 6
PCAPNG_OPT_COMMENT = 1
PCAPNG_IF_NAME = 2
PCAPNG_IF_TSRESOL = 9
PCAPNG_BYTE_ORDER_MAGIC = 0x1A2B3C4D
LINKTYPE_ETHERNET = 1


def _ipv4_checksum(hdr20: bytes) -> int:
    total = 0
    for i in range(0, 20, 2):
        total += (hdr20[i] << 8) + hdr20[i + 1]
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


class PcapngWriter:
    def __init__(self, path: Path, section_comment: str = ""):
        self.path = path
        self._fh = open(path, "wb")
        self._packet_index = 0
        self._write_shb(section_comment)
        self._write_idb()

    def close(self) -> None:
        if self._fh:
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self._fh.close()
            self._fh = None

    def _pad4(self, n: int) -> int:
        return (4 - (n % 4)) % 4

    def _opt_end(self) -> bytes:
        return struct.pack("<HH", 0, 0)

    def _pack_options(self, comment: str = "", extra: bytes = b"") -> bytes:
        opts = extra
        if comment:
            cb = comment.encode("utf-8")
            opts += struct.pack("<HH", PCAPNG_OPT_COMMENT, len(cb)) + cb
            opts += b"\x00" * self._pad4(len(cb))
        opts += self._opt_end()
        return opts

    def _write_block(self, block_type: int, body: bytes) -> None:
        pad = self._pad4(len(body))
        block_total = 12 + len(body) + pad
        self._fh.write(struct.pack("<II", block_type, block_total))
        self._fh.write(body)
        if pad:
            self._fh.write(b"\x00" * pad)
        self._fh.write(struct.pack("<I", block_total))

    def _write_shb(self, comment: str) -> None:
        body = struct.pack(
            "<IHHQ", PCAPNG_BYTE_ORDER_MAGIC, 1, 0, 0xFFFFFFFFFFFFFFFF
        )
        body += self._pack_options(comment)
        self._write_block(PCAPNG_SHB, body)

    def _write_idb(self) -> None:
        body = struct.pack("<HHI", LINKTYPE_ETHERNET, 0, 65535)
        name = b"eth0"
        tsresol = b"\x06"  # 10^6: timestamp in microseconds
        extra = (
            struct.pack("<HH", PCAPNG_IF_NAME, len(name))
            + name
            + b"\x00" * self._pad4(len(name))
            + struct.pack("<HH", PCAPNG_IF_TSRESOL, len(tsresol))
            + tsresol
            + b"\x00" * self._pad4(len(tsresol))
        )
        body += self._pack_options(extra=extra)
        self._write_block(PCAPNG_IDB, body)

    def _write_epb(self, pkt: bytes, packet_comment: str = "", ts_frac: Optional[float] = None) -> None:
        ts_usec = int(time.time() * 1_000_000)
        if ts_frac:
            ts_usec += int(ts_frac * 1_000_000) % 1_000_000
        ts_high = (ts_usec // 1_000_000) & 0xFFFFFFFF
        ts_low = (ts_usec % 1_000_000) & 0xFFFFFFFF
        cap_len = len(pkt)
        body = struct.pack("<IIIII", 0, ts_high, ts_low, cap_len, cap_len)
        body += pkt + (b"\x00" * self._pad4(len(pkt)))
        body += self._pack_options(packet_comment)
        self._write_block(PCAPNG_EPB, body)
        self._packet_index += 1

    def write_udp_payload(
        self,
        payload: bytes,
        packet_comment: str = "",
        ts_frac: Optional[float] = None,
    ) -> None:
        self._write_epb(self._build_udp_packet(payload), packet_comment, ts_frac)

    def write_kv_udp(
        self,
        kv: dict[str, Any],
        packet_comment: str = "",
        ts_frac: Optional[float] = None,
    ) -> None:
        payload = "\n".join(f"{k}={v}" for k, v in kv.items()).encode("utf-8")
        self._write_epb(self._build_udp_packet(payload), packet_comment, ts_frac)

    def _build_udp_packet(self, payload: bytes) -> bytes:
        udp_len = 8 + len(payload)
        ip_len = 20 + udp_len
        eth = b"\xff" * 6 + b"\x00" * 6 + struct.pack(">H", 0x0800)
        ip_hdr = bytearray(
            struct.pack(
                ">BBHHHBBH4s4s",
                0x45,
                0,
                ip_len,
                0,
                0,
                64,
                17,
                0,
                bytes([127, 0, 0, 1]),
                bytes([127, 0, 0, 1]),
            )
        )
        csum = _ipv4_checksum(bytes(ip_hdr))
        ip_hdr[10:12] = struct.pack(">H", csum)
        udp_hdr = struct.pack(">HHHH", 9999, 9998, udp_len, 0)
        return eth + bytes(ip_hdr) + udp_hdr + payload


def write_pcapng_atomic(
    final: Path, section_comment: str, build: Callable[[PcapngWriter], None]
) -> None:
    partial = final.with_suffix(final.suffix + ".partial")
    w = PcapngWriter(partial, section_comment=section_comment)
    try:
        build(w)
    finally:
        w.close()
    os.replace(partial, final)
    fsync_path(final)


def kv_lines_to_payload(kv: dict[str, Any]) -> bytes:
    return "\n".join(f"{k}={v}" for k, v in kv.items()).encode("utf-8")


def read_iq_chunk(
    fh,
    max_samples: int,
    is_wav: bool,
) -> list[tuple[int, int]]:
    """Return up to max_samples (i,q) int8 pairs."""
    out: list[tuple[int, int]] = []
    while len(out) < max_samples:
        b = fh.read(2)
        if len(b) < 2:
            break
        i, q = b[0], b[1]
        if is_wav:
            i, q = i ^ 0x80, q ^ 0x80
        if i >= 128:
            i -= 256
        if q >= 128:
            q -= 256
        out.append((i, q))
    return out


def stream_iq_to_cf32(
    capture: HackrfCapture,
    out_path: Path,
    *,
    start_sample: int = 0,
    max_samples: Optional[int] = None,
    on_chunk: Optional[Callable[[int], None]] = None,
) -> int:
    """Append int8 IQ to complex64 file; return total samples written this run."""
    mode = "r+b" if out_path.exists() and start_sample > 0 else "wb"
    samples_written = 0
    with open(capture.iq_path, "rb") as iq_fh:
        if capture.is_wav:
            iq_fh.seek(44)  # minimal WAV skip
        iq_fh.seek(start_sample * 2)
        with open(out_path, mode) as out_fh:
            if mode == "r+b":
                out_fh.seek(start_sample * 8)
            while not shutdown_requested():
                if max_samples is not None and samples_written >= max_samples:
                    break
                chunk = min(CF32_CHUNK_SAMPLES, max_samples - samples_written if max_samples else CF32_CHUNK_SAMPLES)
                pairs = read_iq_chunk(iq_fh, chunk, capture.is_wav)
                if not pairs:
                    break
                for i, q in pairs:
                    out_fh.write(struct.pack("<ff", i / 127.0, q / 127.0))
                samples_written += len(pairs)
                out_fh.flush()
                os.fsync(out_fh.fileno())
                if on_chunk:
                    on_chunk(start_sample + samples_written)
    return samples_written


class RunLock:
    def __init__(self, out_dir: Path):
        self.path = out_dir / "run.lock"
        self.acquired = False

    def acquire(self) -> None:
        out_dir = self.path.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                old_pid = int(self.path.read_text().strip())
                try:
                    os.kill(old_pid, 0)
                    raise RuntimeError(
                        f"another process holds {self.path} (pid {old_pid})"
                    )
                except OSError:
                    pass
            except ValueError:
                pass
        self.path.write_text(str(os.getpid()))
        self.acquired = True

    def release(self) -> None:
        if self.acquired and self.path.exists():
            try:
                if int(self.path.read_text().strip()) == os.getpid():
                    self.path.unlink()
            except (ValueError, OSError):
                pass
        self.acquired = False


def validate_resume_state(state: dict, capture: HackrfCapture, restart: bool) -> dict:
    if restart:
        return {"version": STATE_VERSION, "stages": {}}
    meta = state.get("iq") or {}
    if meta:
        if meta.get("path") != str(capture.iq_path):
            raise RuntimeError("iq path mismatch; use --restart or new --out")
        st = capture.iq_path.stat()
        if meta.get("size") != st.st_size or meta.get("mtime") != st.st_mtime:
            raise RuntimeError("iq file changed; use --restart or new --out")
    return state


def build_base_argparser(prog: str, *, include_modes: bool) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description="Convert one HackRF -r .iq file (signed int8 I/Q) to PCAPNG.",
    )
    ap.add_argument(
        "--iq",
        type=Path,
        help="Single hackrf_transfer -r capture (.iq). Not a zip.",
    )
    ap.add_argument(
        "--stdout",
        type=Path,
        help="hackrf_transfer stderr log; defaults to hackrf_stdout.txt beside --iq",
    )
    ap.add_argument(
        "--discovery",
        type=Path,
        help="Optional LTE discovery CSV (e.g. mob_sec_lte_discovery_collection)",
    )
    ap.add_argument("--out", type=Path, required=True, help="Output directory")
    ap.add_argument(
        "--freq",
        type=int,
        help="LO in Hz if missing from stdout",
    )
    ap.add_argument(
        "--sample-rate",
        type=int,
        help="Sample rate in Hz if missing from stdout",
    )
    ap.add_argument(
        "--capture-start",
        type=str,
        help="ISO-8601 HackRF capture start (overrides mtime minus Total time)",
    )
    ap.add_argument(
        "--time-offset-s",
        type=float,
        default=0.0,
        help="Seconds added to HackRF interval before phone CSV time match",
    )
    ap.add_argument(
        "--match-window-s",
        type=float,
        default=2.0,
        help="Extra seconds slack on capture interval for overlap",
    )
    ap.add_argument(
        "--freq-slack-hz",
        type=float,
        default=50000.0,
        help="Added to half usable bandwidth for discovery overlap",
    )
    ap.add_argument(
        "--min-rsrp",
        type=float,
        default=-120.0,
        help="Drop discovery rows below this dBm",
    )
    ap.add_argument("--lat", type=float, help="Location filter latitude (with --lon)")
    ap.add_argument("--lon", type=float, help="Location filter longitude (with --lat)")
    ap.add_argument(
        "--radius-m",
        type=float,
        help="Location filter radius in meters (requires --lat and --lon)",
    )
    ap.add_argument(
        "--top",
        type=int,
        help="Keep only N strongest discovery cells by mean RSRP",
    )
    ap.add_argument(
        "--ssb-seconds",
        type=float,
        default=0.04,
        help="IQ seconds for SSB search (requires NumPy)",
    )
    ap.add_argument(
        "--scs",
        type=str,
        default="15,30",
        help="Subcarrier spacings to try, e.g. 15,30 (SSB mode; NumPy)",
    )
    ap.add_argument(
        "--ssb-peak-ratio",
        type=float,
        default=8.0,
        help="PSS peak/median threshold for SSB hit",
    )
    ap.add_argument(
        "--freq-offset-span-hz",
        type=float,
        default=20000.0,
        help="Crystal error search around sync raster (Hz)",
    )
    ap.add_argument(
        "--decoder",
        type=Path,
        help="protocol: builtin (default), or path to external NR/LTE decoder executable",
    )
    ap.add_argument(
        "--decode-depth",
        choices=("sync", "mib", "sib1"),
        default="mib",
        help="Builtin decoder: stop at sync metrics, MIB attempt, or SIB1 stage",
    )
    ap.add_argument(
        "--decoder-args",
        type=str,
        help="Decoder command template with placeholders: "
        "{iq_cf32} {freq_hz} {sample_rate} {pci} {tech} {band} "
        "{ssb_offset_hz} {protocol_pcap}",
    )
    ap.add_argument(
        "--decoder-pdu-format",
        choices=("pcap", "mac-nr", "nr-rrc"),
        default="pcap",
        help="How decoder output is wrapped into protocol.pcapng",
    )
    ap.add_argument(
        "--max-seconds",
        type=float,
        help="Cap IQ slice length for decoder",
    )
    ap.add_argument(
        "--keep-cf32",
        action="store_true",
        help="Keep slice.cf32 after decoder finishes",
    )
    ap.add_argument(
        "--restart",
        action="store_true",
        help="Discard partial stage files and state for incomplete stages",
    )
    if include_modes:
        ap.add_argument(
            "--modes",
            type=str,
            help="Comma-separated: protocol, metadata, ssb. Default: protocol",
        )
    return ap


def parse_modes(s: Optional[str]) -> list[str]:
    if not s:
        return ["protocol"]
    modes = [m.strip().lower() for m in s.split(",") if m.strip()]
    known = {"protocol", "metadata", "ssb"}
    bad = set(modes) - known
    if bad:
        raise ValueError(f"unknown modes: {bad}")
    return modes


def parse_capture_start(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    return _parse_iso(s)


def nearest_discovery_gap(rows: list[DiscoveryRow], capture: HackrfCapture) -> Optional[float]:
    if not capture.capture_start or not rows:
        return None
    cap = capture.capture_start.timestamp()
    best = None
    for r in rows:
        if r.captured_time:
            d = abs(r.captured_time.timestamp() - cap)
            if best is None or d < best:
                best = d
    return best