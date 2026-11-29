"""GRIB .idx parsing: distinct-start ends, range selection and merging."""

from __future__ import annotations

import unittest

from analysis.wx.model import parse_idx, select_ranges


# RAP-style: UGRD and VGRD share a start byte (one GRIB message).
RAP_IDX = """\
1:0:d=2026112716:PRES:surface:anl
2:2000:d=2026112716:TMP:1000 mb:anl
3:4000:d=2026112716:UGRD:1000 mb:anl
4:4000:d=2026112716:VGRD:1000 mb:anl
5:8000:d=2026112716:HGT:1000 mb:anl
6:10000:d=2026112716:TMP:850 mb:anl
7:12000:d=2026112716:UGRD:850 mb:anl
8:12000:d=2026112716:VGRD:850 mb:anl
9:16000:d=2026112716:HGT:850 mb:anl
10:18000:d=2026112716:TMP:2 m above ground:anl
"""


class IdxParseTest(unittest.TestCase):
    def test_shared_start_uses_next_distinct(self) -> None:
        rows = parse_idx(RAP_IDX, size=20000)
        uv = [r for r in rows if r.param in {"UGRD", "VGRD"} and r.level_mb == 1000]
        self.assertEqual(len(uv), 2)
        self.assertEqual(uv[0].start, uv[1].start)
        self.assertEqual(uv[0].end, 7999)
        self.assertEqual(uv[1].end, 7999)
        # Not a zero-length range.
        self.assertGreater(uv[0].end - uv[0].start, 0)

    def test_last_message_uses_file_size(self) -> None:
        rows = parse_idx(RAP_IDX, size=20000)
        self.assertEqual(rows[-1].start, 18000)
        self.assertEqual(rows[-1].end, 19999)

    def test_select_iso_and_surface(self) -> None:
        rows = parse_idx(RAP_IDX, size=20000)
        ranges = select_ranges(rows, levels_mb=(1000, 850))
        starts = [s for s, _ in ranges]
        # Surface PRES (0), then the isobaric messages. Merged if close.
        self.assertTrue(ranges)
        # Every selected range should be non-empty.
        for start, end in ranges:
            self.assertIsNotNone(end)
            self.assertGreater(end, start)

    def test_merge_small_gaps(self) -> None:
        rows = parse_idx(RAP_IDX, size=20000)
        ranges = select_ranges(rows, levels_mb=(1000, 850))
        # With the default 128 kB gap, this tiny fixture should collapse
        # into a single range from the first wanted message.
        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0][0], 0)


if __name__ == "__main__":
    unittest.main()
