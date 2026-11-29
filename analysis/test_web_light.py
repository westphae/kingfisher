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


if __name__ == "__main__":
    unittest.main()
