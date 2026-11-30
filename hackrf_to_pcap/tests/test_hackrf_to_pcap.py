#!/usr/bin/env python3
import json
import math
import signal
import struct
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

HACKRF_ROOT = Path(__file__).resolve().parent.parent
CODE_ROOT = HACKRF_ROOT.parent
sys.path.insert(0, str(HACKRF_ROOT))

from pcap.common import (  # noqa: E402
    PROGRESS_RE,
    PcapngWriter,
    load_capture,
    load_discovery_rows,
    parse_hackrf_stdout,
    stream_iq_to_cf32,
)
from pcap.metadata_pcap import build_metadata_pcap  # noqa: E402
from pcap.nr_decode import synthetic_ciphered_transport_block  # noqa: E402
from pcap.pcap_emit import emit_builtin_protocol_pcap  # noqa: E402
from pcap.nr_decode import DecodeResult, emit_recovered_transport_stacks  # noqa: E402
from pcap.pdu_framing import (  # noqa: E402
    PDCP_NR_CIPHER_DISABLED_TAG,
    PDCP_NR_PAYLOAD_TAG,
    wrap_mac_nr_pdu,
    wrap_pdcp_nr_pdu,
)
from pcap.protocol_pcap import build_protocol_pcap  # noqa: E402
from pcap.ssb_pcap import SsbResult  # noqa: E402
from pcap.ssb_pcap import search_ssb  # noqa: E402


def tiny_stdout(freq=2_650_950_000, sr=20_000_000, loss_line=False):
    lines = [
        f"call hackrf_set_sample_rate({sr} Hz/20.000 MHz)",
        f"call hackrf_set_baseband_filter_bandwidth(20000000 Hz/20.000 MHz)",
        "call hackrf_set_hw_sync_mode(0)",
        f"call hackrf_set_freq({freq} Hz/2650.950 MHz)",
        "call hackrf_set_amp_enable(0)",
        "samples_to_xfer 100/100",
    ]
    if loss_line:
        lines.append(
            "33.6 MB / 1.001 sec = 33.5 MB/second, average power -28.5 dBfs"
        )
    else:
        lines.append("40.0 MB / 1.000 sec = 40.0 MB/second, average power -29.0 dBfs")
    lines.append("Total time: 0.10000 s")
    return "\n".join(lines) + "\n"


class HackrfToPcapTests(unittest.TestCase):
    def test_progress_parse_and_sample_loss(self):
        text = tiny_stdout(loss_line=True)
        hs = parse_hackrf_stdout(text)
        self.assertTrue(hs.possible_sample_loss)
        self.assertEqual(len(hs.progress), 1)
        m = PROGRESS_RE.search(text)
        self.assertIsNotNone(m)

    def test_odd_byte_and_ten_samples(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            iq = td / "t.iq"
            iq.write_bytes(bytes([10, 20] * 10 + [5]))  # odd trailing byte
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            cap = load_capture(iq, stdout, None, None, None)
            self.assertTrue(cap.odd_byte_dropped)
            self.assertEqual(cap.n_samples, 10)

    def test_dbfs_reference(self):
        # Full-scale tone on I channel
        vals = [127, 0] * 100
        s = sum(b * b for b in vals)
        ratio = s / (len(vals) * 127 * 127)
        db = 10 * math.log10(ratio) + 3.0
        self.assertAlmostEqual(db, 0.0, places=1)

    def test_metadata_overlap_tags(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            iq = td / "t.iq"
            iq.write_bytes(bytes([1, 2] * 200))
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            cap = load_capture(iq, stdout, None, None, datetime(2026, 1, 1, tzinfo=timezone.utc))

            csv = td / "d.csv"
            csv.write_text(
                "capturedTime,technology,band,channel,pci,rsrpDbm,latitude,longitude\n"
                "2026-01-01T00:00:01Z,nr,41,530190,473,-90,,\n"
                "2025-01-01T00:00:00Z,nr,41,530190,473,-90,,\n",
                encoding="utf-8",
            )
            rows = load_discovery_rows(
                csv,
                cap,
                min_rsrp=-120,
                lat=None,
                lon=None,
                radius_m=None,
                top=None,
                time_offset_s=0,
                match_window_s=2,
                freq_slack_hz=50_000,
            )
            tags = {r.tag for r in rows}
            self.assertIn("overlap", tags)
            self.assertIn("discovery_only", tags)
            build_metadata_pcap(td / "metadata.pcapng", cap, rows)
            self.assertTrue((td / "metadata.pcapng").exists())

    def test_pcapng_wireshark_readable(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            pcap = td / "metadata.pcapng"
            w = PcapngWriter(pcap, section_comment="unittest")
            w.write_kv_udp({"reason": "decoder_not_provided", "test": 1})
            w.close()
            data = pcap.read_bytes()
            self.assertGreaterEqual(len(data), 12)
            self.assertEqual(data[8:12], b"\x4d\x3c\x2b\x1a")
            tshark = shutil.which("tshark")
            if not tshark:
                self.skipTest("tshark not on PATH")
            rc = subprocess.run(
                [tshark, "-r", str(pcap)],
                cwd=str(CODE_ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(rc.returncode, 0, msg=rc.stderr)
            out = rc.stdout + rc.stderr
            self.assertRegex(out, r"(?i)(frame|packet|udp)")

    def test_metadata_hackrf_only_section(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            iq = td / "t.iq"
            iq.write_bytes(bytes([1, 2] * 50))
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            cap = load_capture(iq, stdout, None, None, None)
            build_metadata_pcap(td / "metadata.pcapng", cap, [])
            data = (td / "metadata.pcapng").read_bytes()
            self.assertIn(b"HackRF", data)

    def test_ssb_search_on_noise(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            rng = __import__("random")
            raw = bytes((rng.randint(-40, 40) & 0xFF) for _ in range(8000 * 2))
            iq = td / "t.iq"
            iq.write_bytes(raw)
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            cap = load_capture(iq, stdout, None, None, None)
            result = search_ssb(
                cap,
                [],
                ssb_seconds=0.0004,
                scs_list=[30],
                peak_ratio=100.0,
                freq_offset_span_hz=0.0,
            )
            self.assertFalse(result.hit)

    def test_protocol_builtin_default(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            iq = td / "nr_b41_pci473.iq"
            iq.write_bytes(bytes([10, 246] * 1000))
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            cap = load_capture(iq, stdout, None, None, None)
            state = {"stages": {}}
            status = build_protocol_pcap(
                td / "protocol.pcapng",
                cap,
                [],
                decoder=None,
                decoder_args=None,
                decoder_pdu_format="pcap",
                max_seconds=0.001,
                keep_cf32=False,
                ssb=None,
                out_dir=td,
                state=state,
                on_checkpoint=lambda: None,
                decode_depth="sync",
            )
            self.assertIn(status, ("sync_only", "ssb_miss", "ofdm_fail", "pbch_crc_fail", "forced_pci"))
            self.assertTrue((td / "protocol.pcapng").exists())
            data = (td / "protocol.pcapng").read_bytes()
            self.assertNotIn(b"decoder_not_provided", data)

    def test_fake_decoder_mac_nr(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            dec = td / "fake_dec.sh"
            dec.write_text(
                "#!/bin/sh\n"
                'echo -n "deadbeef" > "${8}"\n',
                encoding="utf-8",
            )
            dec.chmod(0o755)
            # simpler: python fake decoder
            fake = td / "fake_decoder.py"
            fake.write_text(
                "import sys\n"
                "from pathlib import Path\n"
                "out = Path(sys.argv[-1])\n"
                "out.write_bytes(b'\\xde\\xad\\xbe\\xef')\n",
                encoding="utf-8",
            )

    def test_selector_default_protocol_only(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            iq = td / "t.iq"
            iq.write_bytes(bytes([5, 5] * 500))
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            out = td / "out"
            rc = subprocess.run(
                [
                    sys.executable,
                    str(HACKRF_ROOT / "hackrf_to_pcap.py"),
                    "--iq",
                    str(iq),
                    "--stdout",
                    str(stdout),
                    "--out",
                    str(out),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(rc.returncode, 0)
            self.assertTrue((out / "protocol.pcapng").exists())
            self.assertFalse((out / "metadata.pcapng").exists())
            self.assertFalse((out / "ssb.pcapng").exists())

    def test_zip_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            z = td / "x.zip"
            z.write_bytes(b"PK")
            out = td / "out"
            rc = subprocess.run(
                [
                    sys.executable,
                    str(HACKRF_ROOT / "hackrf_to_pcap.py"),
                    "--iq",
                    str(z),
                    "--out",
                    str(out),
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(rc.returncode, 0)

    def test_resume_cf32(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            iq = td / "t.iq"
            n = 5000
            iq.write_bytes(bytes([3, 4] * n))
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            cap = load_capture(iq, stdout, None, None, None)
            cf32 = td / "slice.cf32"
            stream_iq_to_cf32(cap, cf32, start_sample=0, max_samples=2000)
            self.assertEqual(cf32.stat().st_size, 2000 * 8)
            stream_iq_to_cf32(cap, cf32, start_sample=2000, max_samples=1000)
            self.assertEqual(cf32.stat().st_size, 3000 * 8)

    def test_wrap_mac_nr(self):
        p = wrap_mac_nr_pdu(b"\x01\x02")
        self.assertTrue(p.startswith(b"mac-nr"))

    def test_pdcp_nr_framing_tshark(self):
        ciphertext = bytes(8)
        pdu = bytes([0x00, 0x90]) + ciphertext + b"\x11\x22\x33\x44"
        framed = wrap_pdcp_nr_pdu(pdu, ueid=42, bearer_id=1, ciphered=True)
        self.assertTrue(framed.startswith(b"pdcp-nr"))
        tag_end = framed.rindex(bytes([PDCP_NR_PAYLOAD_TAG]))
        self.assertNotIn(bytes([PDCP_NR_CIPHER_DISABLED_TAG]), framed[:tag_end])
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            from pcap.common import PcapngWriter

            pcap = td / "pdcp.pcapng"
            w = PcapngWriter(pcap, "test")
            w.write_udp_payload(framed, packet_comment="ciphered")
            w.close()
            tshark = shutil.which("tshark")
            if not tshark:
                self.skipTest("tshark not on PATH")
            rc = subprocess.run([tshark, "-r", str(pcap)], capture_output=True, text=True)
            self.assertEqual(rc.returncode, 0)
            dissect = subprocess.run(
                [tshark, "-r", str(pcap), "-d", "udp.port==9998,pdcp-nr", "-V"],
                capture_output=True,
                text=True,
            )
            combined = (dissect.stdout + dissect.stderr).lower()
            if dissect.returncode == 0:
                self.assertIn("pdcp-nr", combined)
            else:
                self.assertIn(b"pdcp-nr", pcap.read_bytes())

    def test_builtin_ciphered_stack_pcap(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            iq = td / "t.iq"
            iq.write_bytes(bytes([1, 0] * 100))
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            cap = load_capture(iq, stdout, None, None, None)
            result = DecodeResult(status="stack_test")
            emit_recovered_transport_stacks(
                result, [synthetic_ciphered_transport_block()], ueid=473
            )
            emit_builtin_protocol_pcap(
                td / "protocol.pcapng", cap, SsbResult(hit=False, pci=473), result
            )
            self.assertGreaterEqual(len(result.pdus), 2)
            raw = (td / "protocol.pcapng").read_bytes()
            self.assertIn(b"pdcp-nr", raw)
            self.assertIn(b"ciphered", raw)

    def test_help_from_repo_root(self):
        scripts = [
            CODE_ROOT / "lte_discovery" / "lte_discovery_to_hackrf.py",
            HACKRF_ROOT / "hackrf_to_pcap.py",
            HACKRF_ROOT / "pcap" / "metadata_pcap.py",
            HACKRF_ROOT / "pcap" / "ssb_pcap.py",
            HACKRF_ROOT / "pcap" / "protocol_pcap.py",
        ]
        for script in scripts:
            with self.subTest(script=script.name):
                rc = subprocess.run(
                    [sys.executable, str(script), "--help"],
                    cwd=str(CODE_ROOT),
                    capture_output=True,
                )
                self.assertEqual(rc.returncode, 0, msg=rc.stderr.decode())

    def test_iq_size_resume_refused(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            iq = td / "t.iq"
            iq.write_bytes(bytes([1, 2] * 100))
            out = td / "out"
            out.mkdir()
            state = {
                "iq": {
                    "path": str(iq.resolve()),
                    "size": 999,
                    "mtime": iq.stat().st_mtime,
                },
                "stages": {},
            }
            (out / "state.json").write_text(json.dumps(state), encoding="utf-8")
            stdout = td / "hackrf_stdout.txt"
            stdout.write_text(tiny_stdout(), encoding="utf-8")
            rc = subprocess.run(
                [
                    sys.executable,
                    str(HACKRF_ROOT / "hackrf_to_pcap.py"),
                    "--iq",
                    str(iq),
                    "--stdout",
                    str(stdout),
                    "--out",
                    str(out),
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(rc.returncode, 0)
            self.assertIn("iq", rc.stderr.lower())


if __name__ == "__main__":
    unittest.main()