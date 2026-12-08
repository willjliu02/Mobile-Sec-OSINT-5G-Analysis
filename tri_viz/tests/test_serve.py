"""Chunked stop payloads for the map server."""
from __future__ import annotations

import unittest

from tri_viz.load import load_stops
from tri_viz.serve import CHUNK_SIZE, public_stop, stops_chunk
from tri_viz.tests.test_load import HEADER, _row


class ServeTests(unittest.TestCase):
    def _one_stop_file(self):
        body = "\n".join(_row(m) for m in "ABC") + "\n"
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "estimates.csv"
            path.write_text(HEADER + "\n" + body, encoding="utf-8")
            return load_stops(path)

    def test_stops_chunk_offset_and_length(self):
        stops = self._one_stop_file()
        chunk = stops_chunk(stops, 0, CHUNK_SIZE)
        self.assertEqual(chunk["total"], 1)
        self.assertEqual(chunk["offset"], 0)
        self.assertEqual(len(chunk["stops"]), 1)

    def test_detail_uses_global_index(self):
        stops = self._one_stop_file()
        # Fabricate a second sample by duplicating with another line_no/time.
        import copy

        extra = copy.deepcopy(stops[0])
        extra["rows"]["A"]["line_no"] = "2"
        extra["rows"]["B"]["line_no"] = "2"
        extra["rows"]["C"]["line_no"] = "2"
        extra["captured_time"] = "2026-12-02T21:00:00.000"
        extra["title"] = "12/02/2026 21:00:00"
        two = stops + [extra]

        at_offset = stops_chunk(two, 1, 1)
        self.assertEqual(at_offset["offset"], 1)
        self.assertIn("sample: 2/2", at_offset["stops"][0]["detail"])

    def test_public_stop_matches_chunk_item(self):
        stops = self._one_stop_file()
        direct = public_stop(stops[0], 1, 1)
        via_chunk = stops_chunk(stops, 0, 10)["stops"][0]
        self.assertEqual(direct["title"], via_chunk["title"])
        self.assertEqual(direct["detail"], via_chunk["detail"])


if __name__ == "__main__":
    unittest.main()