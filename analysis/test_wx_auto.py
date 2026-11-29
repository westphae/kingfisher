"""wx-auto is incremental, skips live DBs, and honors path env/flags."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
import urllib.error
from unittest import mock

from analysis.wx.auto import run_auto
from analysis.wx.const import WX_VERSION, default_cache_dir, default_flights_dir, default_ledger_path


def _stamp(name: str) -> datetime:
    # 20261127T161850Z
    return datetime.strptime(name.split("_")[0], "%Y%m%dT%H%M%SZ").replace(
        tzinfo=timezone.utc
    )


def _minimal_flight(path: Path, start: datetime, minutes: int = 3) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE gps (ts_ns INTEGER, lat REAL, lon REAL, alt_msl REAL, gs REAL)"
    )
    t0 = int(start.timestamp() * 1e9)
    rows = []
    for m in range(minutes):
        for s in range(0, 60, 10):
            ts = t0 + (m * 60 + s) * 1_000_000_000
            rows.append((ts, 30.3518, -95.4145, 80.0, 40.0))
    conn.executemany("INSERT INTO gps VALUES (?,?,?,?,?)", rows)
    conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    conn.close()


class PathConfigTest(unittest.TestCase):
    def test_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = {
                "KINGFISHER_FLIGHTS_DIR": str(root / "flights"),
                "KINGFISHER_WX_CACHE": str(root / "wxcache"),
                "KINGFISHER_WX_LEDGER": str(root / "ledger.json"),
            }
            with mock.patch.dict(os.environ, env, clear=False):
                self.assertEqual(default_flights_dir(), root / "flights")
                self.assertEqual(default_cache_dir(), root / "wxcache")
                self.assertEqual(default_ledger_path(), root / "ledger.json")


class AutoIncrementalTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.flights = root / "flights"
        self.flights.mkdir()
        self.cache = root / "cache"
        self.ledger = root / "ledger.json"
        self.db = self.flights / "20261127T161850Z_n456t.db"
        _minimal_flight(self.db, _stamp(self.db.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_skip_unchanged_then_resync(self) -> None:
        fake_result = {
            "name": self.db.name,
            "status": "ok",
            "reason": "",
            "n_samples": 3,
            "model": "none",
            "notes": [],
            "elapsed_s": 0.01,
            "wx_version": WX_VERSION,
        }
        with mock.patch("analysis.wx.auto.enrich_one", return_value=fake_result) as enrich:
            run_auto(self.flights, self.cache, self.ledger, apply=False, want_model=False)
            self.assertEqual(enrich.call_count, 1)
            run_auto(self.flights, self.cache, self.ledger, apply=False, want_model=False)
            self.assertEqual(enrich.call_count, 1)  # skipped
            run_auto(
                self.flights,
                self.cache,
                self.ledger,
                apply=False,
                want_model=False,
                resync=True,
            )
            self.assertEqual(enrich.call_count, 2)
        data = json.loads(self.ledger.read_text())
        self.assertEqual(data["wx_version"], WX_VERSION)
        self.assertEqual(data["dbs"][0]["status"], "ok")

    def test_skip_live_wal(self) -> None:
        wal = Path(str(self.db) + "-wal")
        wal.write_bytes(b"live")
        # mtime is now, so it is live.
        fake_result = {
            "name": self.db.name,
            "status": "ok",
            "reason": "",
            "n_samples": 3,
            "model": "none",
            "notes": [],
            "elapsed_s": 0.01,
            "wx_version": WX_VERSION,
        }
        with mock.patch("analysis.wx.auto.enrich_one", return_value=fake_result) as enrich:
            stats = run_auto(self.flights, self.cache, self.ledger, apply=False, want_model=False)
        self.assertEqual(enrich.call_count, 0)
        self.assertEqual(stats["live"], 1)


if __name__ == "__main__":
    unittest.main()


class IemRetryTest(unittest.TestCase):
    def test_http_get_retries_then_succeeds(self) -> None:
        from analysis.wx import iem
        n = {"i": 0}

        class _Resp:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return b"ok"

        def fake_urlopen(req, timeout=60.0):
            n["i"] += 1
            if n["i"] < 3:
                raise urllib.error.URLError(TimeoutError("handshake"))
            return _Resp()

        with mock.patch.object(iem, "_throttle", lambda: None), mock.patch.object(
            iem.urllib.request, "urlopen", side_effect=fake_urlopen
        ), mock.patch.object(iem.time, "sleep", lambda *_: None):
            body = iem.http_get("https://example.invalid/x")
        self.assertEqual(body, b"ok")
        self.assertEqual(n["i"], 3)
