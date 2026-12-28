"""Missing JPI-only reviews: seeded empty caches and close sequential flights."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from analysis.engine.cache import file_stamp, limits_fingerprint
from analysis.engine.limits import Limits
from analysis.engine.run import review_all
from analysis.engine.summary import summarize


# F342 / F343 on 12/10/26: 528 s apart, inside the 900 s clock window.
_F342_T0 = 1_796_937_918.0
_F342_T1 = 1_796_938_200.0
_F343_T0 = 1_796_938_728.0
_F343_T1 = 1_796_942_028.0

# F333 on 11/09/26, about two hours before the afternoon recording.
_F333_T0 = 1_794_231_682.0
_F333_T1 = 1_794_232_212.0
_F334_T0 = 1_794_238_470.0
_F334_T1 = 1_794_248_262.0


def _write_db(path: Path, captures: list[str]) -> None:
    if path.exists():
        path.unlink()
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


def _jpi_review(session: str, t0: float, t1: float, flight_id: int) -> dict:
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
        "t1_unix": t1,
        "n_samples": 3,
        "jpi_flight_id": flight_id,
    }


def _db_review(session: str, capture_id: str, t0: float, t1: float) -> dict:
    return {
        "session": session,
        "source": "db",
        "overall": "pass",
        "counts": {"pass": 1, "caution": 0, "fail": 0, "skip": 0},
        "phases": [{"name": "cruise"}],
        "checks": [],
        "events": [],
        "metrics": {},
        "notes": [],
        "alt_source": "gps.alt_msl",
        "t0_unix": t0,
        "t1_unix": t1,
        "n_samples": 20,
        "capture_id": capture_id,
        "flight_start": session,
        "sessions": [session],
    }


class MissingReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.flights = root / "flights"
        self.raw = root / "raw"
        self.cache = root / "cache"
        self.flights.mkdir()
        self.raw.mkdir()
        self.parsed: list[str] = []

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, flights_by_file: dict[str, list[tuple[int, float, float]]], **kw):
        def fake_parse(path):
            name = Path(path).name
            self.parsed.append(name)
            rows = flights_by_file.get(name) or []
            return SimpleNamespace(
                flights=[
                    SimpleNamespace(flight_id=fid, samples=[1, 2, 3])
                    for fid, _t0, _t1 in rows
                ]
            )

        def fake_review(flight, session, limits):
            name = session.split("#", 1)[0]
            for fid, t0, t1 in flights_by_file.get(name) or []:
                if fid == flight.flight_id:
                    return _jpi_review(session, t0, t1, fid)
            raise AssertionError(session)

        with (
            mock.patch("analysis.engine.run.parse_file", side_effect=fake_parse),
            mock.patch("analysis.engine.run.review_jpi_flight", side_effect=fake_review),
        ):
            return review_all(
                self.flights,
                Limits(),
                cache_dir=self.cache,
                jpi_dir=self.raw,
                **kw,
            )

    def test_close_sequential_raw_flights_both_appear(self):
        (self.raw / "U261210.JPI").write_bytes(b"raw-210")
        flights = {
            "U261210.JPI": [
                (342, _F342_T0, _F342_T1),
                (343, _F343_T0, _F343_T1),
            ]
        }
        reviews, _stats = self._run(flights)
        sessions = [r.get("session") for r in reviews]
        self.assertEqual(
            sessions,
            ["U261210.JPI#flight342", "U261210.JPI#flight343"],
            sessions,
        )

    def test_same_flight_in_overlapping_downloads_is_one_review(self):
        (self.raw / "U261210.JPI").write_bytes(b"raw-a")
        (self.raw / "U261211.JPI").write_bytes(b"raw-b")
        flights = {
            "U261210.JPI": [(343, _F343_T0, _F343_T1)],
            "U261211.JPI": [(343, _F343_T0 + 2, _F343_T1 + 2)],
        }
        reviews, _stats = self._run(flights)
        raw = [r.get("session") for r in reviews if r.get("source") == "jpi"]
        self.assertEqual(len(raw), 1, raw)

    def test_db_backed_raw_flight_is_hidden_by_capture_id(self):
        db = self.flights / "20261220T204330Z_n456t.db"
        _write_db(db, ["U261221.JPI#348"])
        (self.raw / "U261221.JPI").write_bytes(b"raw-348")
        flights = {
            "U261221.JPI": [
                (347, 1_700_000_000.0, 1_700_000_600.0),
                (348, 1_700_100_000.0, 1_700_100_600.0),
            ]
        }

        def fake_capture(capture_id, members, limits, cache_dir=None, *, force=False, n_captures_here=1):
            return _db_review(members[0].name, capture_id, 1_797_799_418.0, 1_797_800_000.0)

        with mock.patch("analysis.engine.run._review_capture", side_effect=fake_capture):
            reviews, _stats = self._run(flights, force=True)
        raw_ids = {r.get("jpi_flight_id") for r in reviews if r.get("source") == "jpi"}
        self.assertNotIn(348, raw_ids)
        self.assertIn(347, raw_ids)

    def test_db_backed_raw_flight_is_hidden_by_clock_offset_overlap(self):
        db = self.flights / "leg.db"
        _write_db(db, ["U261210.JPI#343"])
        (self.raw / "U261299.JPI").write_bytes(b"later-download")
        flights = {"U261299.JPI": [(343, _F343_T0, _F343_T1)]}

        def fake_capture(capture_id, members, limits, cache_dir=None, *, force=False, n_captures_here=1):
            # Clock-corrected DB span sits 10 min after the raw JPI clock.
            return _db_review(members[0].name, capture_id, _F343_T0 + 600, _F343_T1 + 600)

        with mock.patch("analysis.engine.run._review_capture", side_effect=fake_capture):
            reviews, _stats = self._run(flights, force=True)
        raw = [r.get("session") for r in reviews if r.get("source") == "jpi"]
        self.assertEqual(raw, [])

    def test_later_raw_flight_is_not_hidden_by_nearby_db_flight(self):
        db = self.flights / "hop.db"
        _write_db(db, ["U261210.JPI#342"])
        (self.raw / "U261210.JPI").write_bytes(b"raw-210")
        flights = {
            "U261210.JPI": [
                (342, _F342_T0, _F342_T1),
                (343, _F343_T0, _F343_T1),
            ]
        }

        def fake_capture(capture_id, members, limits, cache_dir=None, *, force=False, n_captures_here=1):
            return _db_review(members[0].name, capture_id, _F342_T0, _F342_T1)

        with mock.patch("analysis.engine.run._review_capture", side_effect=fake_capture):
            reviews, _stats = self._run(flights, force=True)
        sessions = [r.get("session") for r in reviews]
        self.assertIn("U261210.JPI#flight343", sessions)
        self.assertNotIn("U261210.JPI#flight342", sessions)

    def _seed_empty_jpi(self, name: str, extra_raw: tuple[str, ...] = ()) -> None:
        self.cache.mkdir()
        (self.cache / "jpi").mkdir()
        stamps = {p.name: file_stamp(p) for p in sorted(self.raw.iterdir())}
        fp = limits_fingerprint(Limits())
        state = {
            "reviewer_version": "9",
            "limits_fingerprint": fp,
            "dbs": {},
            "jpi": stamps,
            "captures": {},
        }
        (self.cache / "state.json").write_text(json.dumps(state), encoding="utf-8")
        (self.cache / "summary.json").write_text(json.dumps({"flights": []}), encoding="utf-8")
        entry = {
            "stamp": stamps[name],
            "reviewer_version": "1",
            "limits_fingerprint": fp,
            "seeded": True,
            "flights": [],
        }
        (self.cache / "jpi" / f"{name}.json").write_text(json.dumps(entry), encoding="utf-8")
        for other in extra_raw:
            other_entry = {
                "stamp": stamps[other],
                "reviewer_version": "9",
                "limits_fingerprint": fp,
                "flights": [
                    _jpi_review(f"{other}#flight1", 1_600_000_000.0, 1_600_000_600.0, 1)
                ],
            }
            (self.cache / "jpi" / f"{other}.json").write_text(
                json.dumps(other_entry), encoding="utf-8"
            )

    def test_dropped_db_capture_reparses_only_that_download(self):
        db = self.flights / "20261109T152135Z_n456t.db"
        _write_db(db, ["U261112.JPI#333", "U261112.JPI#334"])
        (self.raw / "U261112.JPI").write_bytes(b"raw-112")
        (self.raw / "U261210.JPI").write_bytes(b"raw-210")
        flights = {
            "U261112.JPI": [
                (333, _F333_T0, _F333_T1),
                (334, _F334_T0, _F334_T1),
            ],
            "U261210.JPI": [(342, _F342_T0, _F342_T1)],
        }

        def fake_capture(capture_id, members, limits, cache_dir=None, *, force=False, n_captures_here=1):
            fid = int(capture_id.rsplit("#", 1)[1])
            t0 = _F333_T0 if fid == 333 else _F334_T0
            t1 = _F333_T1 if fid == 333 else _F334_T1
            review = _db_review(members[0].name, capture_id, t0, t1)
            if n_captures_here > 1:
                review["session"] = f"flight-{fid}"
            return review

        with mock.patch("analysis.engine.run._review_capture", side_effect=fake_capture):
            reviews, _stats = self._run(flights, force=True)
            (self.cache / "summary.json").write_text(
                json.dumps(summarize(reviews)), encoding="utf-8"
            )
            self.parsed.clear()
            _write_db(db, ["U261112.JPI#334"])
            reviews, stats = self._run(flights)
        self.assertEqual(self.parsed, ["U261112.JPI"])
        self.assertEqual(stats["n_jpi_parsed"], 1)
        sessions = {r.get("session") for r in reviews}
        self.assertIn("U261112.JPI#flight333", sessions)
        raw_334 = [
            r for r in reviews if r.get("session") == "U261112.JPI#flight334"
        ]
        self.assertEqual(raw_334, [])

    def test_refresh_jpi_repairs_seeded_empty_cache(self):
        (self.raw / "U261112.JPI").write_bytes(b"raw-112")
        (self.raw / "U261210.JPI").write_bytes(b"raw-210")
        self._seed_empty_jpi("U261112.JPI", extra_raw=("U261210.JPI",))
        flights = {
            "U261112.JPI": [
                (333, _F333_T0, _F333_T1),
                (334, _F334_T0, _F334_T1),
            ],
            "U261210.JPI": [(342, _F342_T0, _F342_T1)],
        }
        reviews, stats = self._run(flights)
        self.assertEqual(self.parsed, [])
        self.assertEqual(stats["n_jpi_parsed"], 0)
        sessions = {r.get("session") for r in reviews}
        self.assertNotIn("U261112.JPI#flight333", sessions)
        self.assertIn("U261210.JPI#flight1", sessions)

        self.parsed.clear()
        reviews, stats = self._run(flights, refresh_jpi={"U261112.JPI"})
        self.assertEqual(self.parsed, ["U261112.JPI"])
        self.assertEqual(stats["n_jpi_parsed"], 1)
        sessions = {r.get("session") for r in reviews}
        self.assertIn("U261112.JPI#flight333", sessions)
        self.assertIn("U261112.JPI#flight334", sessions)
        self.assertIn("U261210.JPI#flight1", sessions)
        cached = json.loads((self.cache / "jpi" / "U261112.JPI.json").read_text())
        self.assertFalse(cached.get("seeded"))
        self.assertEqual(len(cached.get("flights") or []), 2)


if __name__ == "__main__":
    unittest.main()
