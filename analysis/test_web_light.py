"""The viewer service must not walk every flight DB on page load."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from analysis import browse, web


def _db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE gps (ts_ns INTEGER)")
    conn.execute("INSERT INTO gps VALUES (1)")
    conn.commit()
    conn.close()


class ViewerLightTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.flights = root / "flights"
        self.flights.mkdir()
        self.cache = root / "analysis-cache"
        (self.cache / "engine").mkdir(parents=True)
        for i in range(3):
            _db(self.flights / f"2026010{i}T000000Z_n456t.db")
        browse._HEADER_CACHE.clear()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _get(self, path: str) -> tuple[int, dict]:
        web.Handler.flights_dir = self.flights
        web.Handler.catalog_path = self.cache / "catalog.json"
        web.Handler.engine_cache = self.cache / "engine"
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{httpd.server_address[1]}{path}"
            try:
                with urllib.request.urlopen(url) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_session_list_reopens_only_changed_dbs(self) -> None:
        real = browse.connect_ro
        with mock.patch.object(browse, "connect_ro", side_effect=real) as opened:
            code, body = self._get("/api/sessions")
            self.assertEqual(code, 200)
            self.assertEqual(len(body["sessions"]), 3)
            self.assertEqual(opened.call_count, 3)
            self._get("/api/sessions")
            self.assertEqual(opened.call_count, 3)
            _db(self.flights / "20260109T000000Z_n456t.db")
            code, body = self._get("/api/sessions")
            self.assertEqual(len(body["sessions"]), 4)
            self.assertEqual(opened.call_count, 4)

    def test_engine_summary_serves_cache_without_reviewing(self) -> None:
        summary = {"flights": [{"session": "x.db", "overall": "pass"}], "flags": []}
        (self.cache / "engine" / "summary.json").write_text(json.dumps(summary))
        with mock.patch("analysis.engine.run.review_all") as ra, mock.patch(
            "analysis.jpi.duplicates.flag_sessions"
        ) as fs:
            code, body = self._get("/api/engine/summary")
        self.assertEqual(code, 200)
        self.assertEqual(body, summary)
        ra.assert_not_called()
        fs.assert_not_called()

    def test_engine_summary_missing_is_503(self) -> None:
        code, body = self._get("/api/engine/summary")
        self.assertEqual(code, 503)
        self.assertIn("engine --changed", body["error"])


    def test_rows_and_at_endpoints(self):
        path = self.flights / "20260100T000000Z_n456t.db"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE wx_metar (id INTEGER PRIMARY KEY, station TEXT, ts_ns INTEGER, valid_unix REAL, raw TEXT)")
        conn.execute("INSERT INTO wx_metar(station, ts_ns, valid_unix, raw) VALUES ('KT74', 1000, 1.0, 'METAR KT74')")
        conn.commit()
        conn.close()
        code, body = self._get("/api/sessions/20260100T000000Z_n456t.db/rows?table=wx_metar&limit=10")
        self.assertEqual(code, 200)
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["rows"][0]["station"], "KT74")
        code, body = self._get("/api/sessions/20260100T000000Z_n456t.db/at?t=1000&tables=wx_metar")
        self.assertEqual(code, 200)
        self.assertEqual(body["tables"][0]["row"]["station"], "KT74")



if __name__ == "__main__":
    unittest.main()


class TableSpanAndFlightHeaderTest(unittest.TestCase):
    def test_wx_sample_row_count_uses_count_not_rowid(self):
        """ts_ns INTEGER PRIMARY KEY makes rowid a timestamp; the UI must not."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wx.db"
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE wx_sample (ts_ns INTEGER PRIMARY KEY, tmp_c REAL)")
            conn.execute("CREATE TABLE wx_model (id INTEGER PRIMARY KEY, ts_ns INTEGER, tmp_c REAL)")
            ts = 1795796436159622981
            conn.execute("INSERT INTO wx_sample(ts_ns, tmp_c) VALUES (?, ?)", (ts, 9.5))
            conn.execute("INSERT INTO wx_sample(ts_ns, tmp_c) VALUES (?, ?)", (ts + 60_000_000_000, 9.6))
            conn.execute("INSERT INTO wx_model(ts_ns, tmp_c) VALUES (?, ?)", (ts, 9.5))
            conn.commit()
            a, b, n = browse._table_span_fast(conn, "wx_sample")
            self.assertEqual(n, 2)
            self.assertLess(n, 10_000)
            self.assertEqual(a, ts)
            self.assertEqual(b, ts + 60_000_000_000)
            _, _, n_model = browse._table_span_fast(conn, "wx_model")
            self.assertEqual(n_model, 1)
            conn.close()

    def test_session_detail_includes_flight_id_and_wx_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "20261127T161850Z_n456t.db"
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE gps (ts_ns INTEGER, lat REAL, lon REAL, alt_msl REAL, speed REAL)")
            t0 = 1795796331194489510
            conn.execute("INSERT INTO gps VALUES (?, 30.35, -95.42, 100, 1)", (t0,))
            conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO metadata VALUES ('jpi_edm930_flight_id', '340')")
            conn.execute("CREATE TABLE wx_sample (ts_ns INTEGER PRIMARY KEY, tmp_c REAL)")
            conn.execute("INSERT INTO wx_sample VALUES (?, 9.5)", (t0 + 10**11,))
            conn.execute("INSERT INTO wx_sample VALUES (?, 9.6)", (t0 + 2 * 10**11,))
            conn.execute(
                "CREATE TABLE wx_metar (id INTEGER PRIMARY KEY, station TEXT, ts_ns INTEGER, tmp_c REAL)"
            )
            conn.execute("INSERT INTO wx_metar (station, ts_ns, tmp_c) VALUES ('KT74', ?, 10)", (t0,))
            conn.commit()
            conn.close()
            with mock.patch("analysis.browse.session_weather", return_value={}):
                detail = browse.session_detail(path)
            self.assertEqual(detail["flight_id"], "340")
            by = {t["name"]: t for t in detail["tables"]}
            self.assertEqual(by["wx_sample"]["rows"], 2)
            self.assertEqual(by["wx_metar"]["rows"], 1)
