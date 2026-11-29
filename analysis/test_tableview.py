"""Paginated table reads and nearest-row lookups."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from analysis.tableview import nearest_rows, query_rows


class TableViewTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "f.db"
        conn = sqlite3.connect(self.path)
        conn.execute(
            "CREATE TABLE wx_metar ("
            "id INTEGER PRIMARY KEY, station TEXT, ts_ns INTEGER, "
            "valid_unix REAL, tmp_c REAL, raw TEXT)"
        )
        conn.execute("CREATE INDEX wx_metar_ts ON wx_metar(ts_ns)")
        t0 = 1_795_796_436_000_000_000
        for i in range(25):
            ts = t0 + i * 60_000_000_000
            conn.execute(
                "INSERT INTO wx_metar(station, ts_ns, valid_unix, tmp_c, raw) VALUES (?,?,?,?,?)",
                ("KT74" if i % 2 == 0 else "KCXO", ts, ts / 1e9, 10 + i, f"METAR {'KT74' if i % 2 == 0 else 'KCXO'}"),
            )
        conn.commit()
        conn.close()
        self.t0 = t0

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_page_and_seek(self):
        conn = sqlite3.connect(self.path)
        page = query_rows(conn, "wx_metar", limit=10, offset=0)
        self.assertEqual(page["total"], 25)
        self.assertEqual(len(page["rows"]), 10)
        self.assertEqual(page["rows"][0]["station"], "KT74")
        self.assertTrue(page["rows"][0]["ts_utc"])
        self.assertTrue(page["rows"][0]["valid_unix_utc"])
        mid = self.t0 + 12 * 60_000_000_000
        jumped = query_rows(conn, "wx_metar", limit=10, seek_ns=mid)
        self.assertEqual(jumped["offset"], 10)
        self.assertTrue(any(r["ts_ns"] == mid for r in jumped["rows"]))
        conn.close()

    def test_nearest_includes_station_and_observation_time(self):
        conn = sqlite3.connect(self.path)
        t = self.t0 + 3 * 60_000_000_000 + 10_000_000_000
        out = nearest_rows(conn, ["wx_metar"], t)
        rec = out["tables"][0]
        self.assertEqual(rec["table"], "wx_metar")
        self.assertEqual(rec["row"]["station"], "KCXO")
        labels = {k: v for k, v in rec["display"]}
        self.assertIn("station", labels)
        self.assertEqual(labels["station"], "KCXO")
        self.assertIn("observation", labels)
        conn.close()

    def test_rejects_bad_table(self):
        conn = sqlite3.connect(self.path)
        with self.assertRaises(ValueError):
            query_rows(conn, "not_a_table")
        with self.assertRaises(ValueError):
            query_rows(conn, "wx_metar;drop")
        conn.close()


if __name__ == "__main__":
    unittest.main()
