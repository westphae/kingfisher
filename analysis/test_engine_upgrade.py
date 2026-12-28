"""A version-3 cache plus a partial refresh must not duplicate flights."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from analysis.engine.cache import db_stamp, file_stamp, flight_cache_path, limits_fingerprint
from analysis.engine.limits import Limits
from analysis.engine.run import review_all
from analysis.engine.summary import summarize


# Hours apart so the 900 s raw-JPI overlap slack cannot merge neighbours.
_T0 = {
    349: 1_798_300_000.0,
    350: 1_798_314_400.0,
    351: 1_798_328_800.0,
    352: 1_798_343_200.0,
    353: 1_798_357_600.0,
}
_DUR = 3600.0

_DB_349 = "20261225T164050Z_n456t.db"
_DB_350 = "20261226T033401Z_n456t.db"
_DB_172 = "20261226T172557Z_n456t.db"
_DB_191 = "20261226T191825Z_n456t.db"


def _write_db(path: Path, captures: list[str]) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE jpi_edm930 (ts_ns INTEGER, rpm REAL, capture_id TEXT)")
    conn.execute("CREATE TABLE metadata (key TEXT, value TEXT)")
    for i, cid in enumerate(captures):
        conn.execute("INSERT INTO jpi_edm930 VALUES (?,?,?)", (i + 1, 2000.0, cid))
    conn.execute(
        "INSERT INTO metadata VALUES ('jpi_edm930_capture_ids', ?)",
        (",".join(captures),),
    )
    conn.commit()
    conn.close()


def _v3_review(session: str, t0: float, t1: float) -> dict:
    return {
        "session": session,
        "source": "db",
        "overall": "pass",
        "counts": {"pass": 1, "caution": 0, "fail": 0, "skip": 0},
        "phases": [{"name": "cruise"}],
        "checks": [{"id": "mag_check", "status": "pass", "observed": "ok"}],
        "events": [],
        "metrics": {
            "cht3_offset_cruise_f": 14.0,
            "cruise_ff_gph": 16.5,
            "vapor_events": 0,
            "boost_lo": 0,
            "boost_hi": 0,
            "boost_lo_ff_drop": 0,
        },
        "notes": [],
        "alt_source": "gps.alt_msl",
        "t0_unix": t0,
        "t1_unix": t1,
        "n_samples": 20,
    }


def _v3_summary_row(review: dict) -> dict:
    """Version-3 summary rows stored t0 and the DB filename, not t1 or capture_id."""
    row = summarize([review])["flights"][0]
    row.pop("t1_unix", None)
    row.pop("capture_id", None)
    row.pop("flight_start", None)
    row.pop("sessions", None)
    return row


def _capture_review(capture_id: str, members: list[Path], n_captures_here: int) -> dict:
    fid = int(capture_id.rsplit("#", 1)[1])
    t0 = _T0[fid]
    review = _v3_review(members[0].name, t0, t0 + _DUR)
    review["capture_id"] = capture_id
    review["sessions"] = [p.name for p in members]
    review["flight_start"] = f"flight-{fid}"
    review["jpi_flight_id"] = fid
    if len(members) > 1 or n_captures_here > 1:
        review["session"] = review["flight_start"]
    return review


class UpgradeRefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.flights = root / "flights"
        self.raw = root / "raw"
        self.cache = root / "cache"
        self.flights.mkdir()
        self.raw.mkdir()
        self.cache.mkdir()
        _write_db(self.flights / _DB_349, ["U261226.JPI#349"])
        _write_db(self.flights / _DB_350, ["U261226.JPI#350"])
        _write_db(
            self.flights / _DB_172,
            ["U261226.JPI#351", "U261226.JPI#352", "U261226.JPI#353"],
        )
        _write_db(self.flights / _DB_191, ["U261226.JPI#353"])
        (self.raw / "U261226.JPI").write_bytes(b"raw-jpi")
        self.calls: list[str] = []
        self.parsed: list[str] = []

    def tearDown(self):
        self.tmp.cleanup()

    def _write_v3_cache(self) -> None:
        reviews = [
            _v3_review(_DB_349, _T0[349], _T0[349] + _DUR),
            _v3_review(_DB_350, _T0[350], _T0[350] + _DUR),
            _v3_review(_DB_172, _T0[351], _T0[353] + _DUR),
            _v3_review(_DB_191, _T0[353], _T0[353] + _DUR),
        ]
        rows = [_v3_summary_row(r) for r in reviews]
        (self.cache / "summary.json").write_text(
            json.dumps({"flights": rows, "n": len(rows), "flags": []}),
            encoding="utf-8",
        )
        limits = Limits()
        fp = limits_fingerprint(limits)
        stamps = {}
        for review in reviews:
            path = self.flights / review["session"]
            stamps[path.name] = db_stamp(path)
            payload = {
                "cache_stamp": stamps[path.name],
                "limits_fingerprint": fp,
                "reviewer_version": "3",
                "review": review,
            }
            flight_cache_path(self.cache, path.name).write_text(
                json.dumps(payload), encoding="utf-8"
            )
        (self.cache / "state.json").write_text(
            json.dumps(
                {
                    "reviewer_version": "3",
                    "limits_fingerprint": fp,
                    "dbs": stamps,
                    "jpi": {"U261226.JPI": file_stamp(self.raw / "U261226.JPI")},
                }
            ),
            encoding="utf-8",
        )
        raw_flights = []
        for fid in (349, 350, 351, 352, 353):
            t0 = _T0[fid]
            raw_flights.append(
                {
                    "session": f"U261226.JPI#flight{fid}",
                    "source": "jpi",
                    "overall": "pass",
                    "counts": {"pass": 1, "caution": 0, "fail": 0, "skip": 0},
                    "phases": [{"name": "cruise"}],
                    "checks": [],
                    "events": [],
                    "metrics": {},
                    "notes": [],
                    "t0_unix": t0,
                    "t1_unix": t0 + _DUR,
                    "n_samples": 3,
                }
            )
        jpi_dir = self.cache / "jpi"
        jpi_dir.mkdir()
        (jpi_dir / "U261226.JPI.json").write_text(
            json.dumps(
                {
                    "stamp": file_stamp(self.raw / "U261226.JPI"),
                    "reviewer_version": "3",
                    "limits_fingerprint": fp,
                    "flights": raw_flights,
                }
            ),
            encoding="utf-8",
        )

    def _run(self, refresh: set[str]):
        def fake_capture(capture_id, members, limits, cache_dir=None, *, force=False, n_captures_here=1):
            self.calls.append(capture_id)
            review = _capture_review(capture_id, members, n_captures_here)
            if cache_dir is not None:
                from analysis.engine.cache import store_cached
                from analysis.engine.flights import group_stamp

                store_cached(
                    flight_cache_path(cache_dir, capture_id),
                    review,
                    stamp=group_stamp(members),
                    limits=limits,
                )
            return review

        def fake_parse(path):
            self.parsed.append(Path(path).name)
            return SimpleNamespace(
                flights=[
                    SimpleNamespace(flight_id=fid, samples=[1, 2, 3])
                    for fid in (349, 350, 351, 352, 353)
                ]
            )

        def fake_jpi(flight, session, limits):
            fid = int(flight.flight_id)
            t0 = _T0[fid]
            return {
                "session": session,
                "source": "jpi",
                "overall": "pass",
                "counts": {"pass": 1, "caution": 0, "fail": 0, "skip": 0},
                "phases": [{"name": "cruise"}],
                "checks": [],
                "events": [],
                "metrics": {},
                "notes": [],
                "t0_unix": t0,
                "t1_unix": t0 + _DUR,
                "n_samples": 3,
            }

        with (
            mock.patch("analysis.engine.run._review_capture", side_effect=fake_capture),
            mock.patch("analysis.engine.run.parse_file", side_effect=fake_parse),
            mock.patch("analysis.engine.run.review_jpi_flight", side_effect=fake_jpi),
        ):
            return review_all(
                self.flights,
                Limits(),
                cache_dir=self.cache,
                jpi_dir=self.raw,
                force=False,
                refresh=refresh,
            )

    def _assert_one_row_per_flight(self, reviews: list[dict]) -> None:
        summary = summarize(reviews)
        rows = summary["flights"]
        sessions = [r.get("session") for r in rows]
        self.assertEqual(len(rows), 5, sessions)
        self.assertEqual(len(set(sessions)), 5, sessions)
        raw = [s for s in sessions if s and "#flight" in str(s)]
        self.assertEqual(raw, [], sessions)
        db_reviews = [r for r in reviews if r.get("source") != "jpi"]
        self.assertEqual(len(db_reviews), 5, [r.get("session") for r in db_reviews])
        starts = sorted(r.get("t0_unix") for r in db_reviews)
        self.assertEqual(starts, [_T0[n] for n in (349, 350, 351, 352, 353)])
        for review in db_reviews:
            self.assertIsNotNone(review.get("t1_unix"), review.get("session"))
        self.assertNotIn(_DB_172, sessions)
        self.assertNotIn(_DB_191, sessions)
        self.assertEqual(self.parsed, [])

    def _assert_conflict_group_rescored(self) -> None:
        self.assertFalse(flight_cache_path(self.cache, _DB_172).is_file())
        self.assertFalse(flight_cache_path(self.cache, _DB_191).is_file())
        for cid in ("U261226.JPI#351", "U261226.JPI#352", "U261226.JPI#353"):
            self.assertIn(cid, self.calls)

    def test_refresh_349_after_v3_cache(self):
        self._write_v3_cache()
        reviews, _stats = self._run({_DB_349})
        self._assert_one_row_per_flight(reviews)
        self._assert_conflict_group_rescored()
        self.assertIn("U261226.JPI#349", self.calls)
        self.assertNotIn("U261226.JPI#350", self.calls)
        self.assertFalse(flight_cache_path(self.cache, _DB_349).is_file())
        self.assertTrue(flight_cache_path(self.cache, _DB_350).is_file())

    def test_refresh_350_after_v3_cache(self):
        self._write_v3_cache()
        reviews, _stats = self._run({_DB_350})
        self._assert_one_row_per_flight(reviews)
        self._assert_conflict_group_rescored()
        self.assertIn("U261226.JPI#350", self.calls)
        self.assertNotIn("U261226.JPI#349", self.calls)
        self.assertTrue(flight_cache_path(self.cache, _DB_349).is_file())
        self.assertFalse(flight_cache_path(self.cache, _DB_350).is_file())

    def test_refresh_191825_after_v3_cache(self):
        self._write_v3_cache()
        reviews, _stats = self._run({_DB_191})
        self._assert_one_row_per_flight(reviews)
        self._assert_conflict_group_rescored()
        self.assertEqual(
            sorted(self.calls),
            ["U261226.JPI#351", "U261226.JPI#352", "U261226.JPI#353"],
        )
        self.assertTrue(flight_cache_path(self.cache, _DB_349).is_file())
        self.assertTrue(flight_cache_path(self.cache, _DB_350).is_file())

    def test_refresh_172557_after_v3_cache(self):
        self._write_v3_cache()
        reviews, _stats = self._run({_DB_172})
        self._assert_one_row_per_flight(reviews)
        self._assert_conflict_group_rescored()
        self.assertEqual(
            sorted(self.calls),
            ["U261226.JPI#351", "U261226.JPI#352", "U261226.JPI#353"],
        )
        self.assertTrue(flight_cache_path(self.cache, _DB_349).is_file())
        self.assertTrue(flight_cache_path(self.cache, _DB_350).is_file())


if __name__ == "__main__":
    unittest.main()
