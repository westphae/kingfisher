"""JPI rows already on the final clock, and raw-review duplicates."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from analysis.clockalign import load_clock
from analysis.engine.limits import Limits
from analysis.engine.run import review_all, review_session
from analysis.engine.trace import from_connection
from analysis.jpi.clock import align_jpi_stamps
from analysis.test_engine_flights import _flight_profile, _unix, _write_db


# F348 / 20261220T204330Z_n456t.db: RTC did not hold, chrony stepped
# +21,287 s at 20:43:54Z. The first JPI rows sit on the final clock at
# 20:43:38Z, sixteen seconds before that step timestamp.
_ANCHOR_TS = 1_797_778_123_033_044_619
_ANCHOR_MONO = 8_802_965_858
_STEP_TS = 1_797_799_434_658_527_382
_STEP_MONO = 33_270_886_834
_STEP_DELTA = 21_287_157_561_787
_JPI0_TS = 1_797_799_418_483_027_456
_JPI0_TIME = "2026-12-20T20:41:40"
_OFFSET_S = 118.6
_DRIFT = 1.52905199e-04
_T_REF = 1_797_800_065.0
_CAPTURE = "U261221.JPI#348"


def _write_f348_like(path: Path, *, stored_on_pre_step: bool = False) -> None:
    """Clock map and a short capture matching F348's first stamps."""
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE clock_offsets (ts_ns INTEGER, monotonic_ns INTEGER, delta_ns INTEGER, note TEXT)"
    )
    conn.execute(
        "INSERT INTO clock_offsets VALUES (?,?,?,?)",
        (_ANCHOR_TS, _ANCHOR_MONO, 0, "anchor"),
    )
    conn.execute(
        "INSERT INTO clock_offsets VALUES (?,?,?,?)",
        (_STEP_TS, _STEP_MONO, _STEP_DELTA, "step"),
    )
    conn.execute("CREATE TABLE gps (ts_ns INTEGER, lat REAL, lon REAL, gs REAL, alt_msl REAL)")
    conn.execute("CREATE TABLE press_alt (ts_ns INTEGER, pressure_alt_ft REAL)")
    conn.execute(
        "CREATE TABLE jpi_edm930 ("
        "ts_ns INTEGER, jpi_time TEXT, capture_id TEXT, rpm REAL, map_inhg REAL, "
        "fuel_flow_gph REAL, tit1_f REAL, oil_temp_f REAL, oil_press_psi REAL, "
        "oat_c REAL, egt1_f REAL, cht1_f REAL, lat_deg REAL, lon_deg REAL)"
    )
    conn.execute("CREATE TABLE metadata (key TEXT, value TEXT)")
    conn.execute("CREATE TABLE _session (start_time TEXT)")
    conn.execute("INSERT INTO _session VALUES (?)", ("2026-12-20T14:48:43Z",))

    profile = _flight_profile(90, cruise_ff=16.5)
    n = int(profile["rpm"].size)
    step_s = _STEP_DELTA / 1e9
    for i in range(n):
        true_ts = _JPI0_TS + i * 2_000_000_000
        stored = true_ts - _STEP_DELTA if stored_on_pre_step and true_ts < _STEP_TS else true_ts
        # Invert t_kf = t_jpi + offset + drift*(t_jpi - t_ref) at drift≈0.
        jpi_t = datetime.fromtimestamp(
            true_ts / 1e9 - _OFFSET_S, tz=timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%S")
        if i == 0:
            jpi_t = _JPI0_TIME
        conn.execute(
            "INSERT INTO jpi_edm930 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                stored,
                jpi_t if i else _JPI0_TIME,
                _CAPTURE,
                float(profile["rpm"][i]),
                float(profile["map"][i]),
                float(profile["ff"][i]),
                1280.0,
                180.0,
                50.0,
                15.0,
                1400.0,
                340.0,
                33.4 + 0.001 * i,
                -112.0 - 0.001 * i,
            ),
        )
        gps_ts = true_ts - _STEP_DELTA if true_ts < _STEP_TS else true_ts
        conn.execute(
            "INSERT INTO gps VALUES (?,?,?,?,?)",
            (
                gps_ts,
                33.4 + 0.001 * i,
                -112.0 - 0.001 * i,
                float(profile["gs"][i]) / 1.9438444924406,
                float(profile["alt"][i]) / 3.280839895,
            ),
        )
        conn.execute(
            "INSERT INTO press_alt VALUES (?,?)",
            (gps_ts, float(profile["alt"][i])),
        )
    # Pre-step GPS so the recording span still needs clock_offsets.
    for k in range(3):
        conn.execute(
            "INSERT INTO gps VALUES (?,?,?,?,?)",
            (_ANCHOR_TS + k * 1_000_000_000, 33.4, -112.0, 0.0, 90.0),
        )

    meta = {
        "clock_true_start_utc": "2026-12-20T20:43:30.19060622Z",
        "jpi_edm930_capture_ids": _CAPTURE,
        "jpi_edm930_captures": "1",
        "jpi_edm930_source": "U261221.JPI",
        "jpi_edm930_flight_id": "348",
        "jpi_edm930_offset_s": f"{_OFFSET_S:.6f}",
        "jpi_edm930_drift_s_per_s": f"{_DRIFT:.8e}",
        "jpi_edm930_t_ref_unix": f"{_T_REF:.3f}",
        "jpi_edm930_captures_json": (
            '[{"id":"%s","source":"U261221.JPI","flight_id":"348",'
            '"offset_s":%s,"drift_s_per_s":%s,"t_ref_unix":%s}]'
            % (_CAPTURE, _OFFSET_S, _DRIFT, _T_REF)
        ),
    }
    conn.executemany("INSERT INTO metadata VALUES (?,?)", list(meta.items()))
    conn.commit()
    conn.close()
    del step_s


class JpiClockCorrectionTests(unittest.TestCase):
    def test_final_clock_rows_before_step_are_not_shifted(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "20261220T204330Z_n456t.db"
            _write_f348_like(db, stored_on_pre_step=False)
            conn = sqlite3.connect(db)
            try:
                model = load_clock(conn)
                self.assertTrue(model.needs_align)
                rows = conn.execute(
                    "SELECT ts_ns, jpi_time, capture_id FROM jpi_edm930 ORDER BY ts_ns"
                ).fetchall()
                stamps = [int(r[0]) for r in rows]
                # Generic mapping would add the step to the first rows.
                self.assertGreater(model.align_ts_ns(stamps[0]) - stamps[0], 20_000 * 10**9)
                aligned = align_jpi_stamps(
                    conn,
                    stamps,
                    [r[1] for r in rows],
                    [r[2] for r in rows],
                )
                self.assertEqual(aligned[0], stamps[0])
                self.assertEqual(aligned, stamps)
                tr = from_connection(conn, db.name, capture_id=_CAPTURE)
            finally:
                conn.close()
            self.assertIsNotNone(tr)
            self.assertEqual(tr.flight_start, "2026-12-20T20:43:38Z")
            self.assertTrue(all(tr.t[i] < tr.t[i + 1] for i in range(tr.n - 1)))
            self.assertAlmostEqual(float(tr.t[0]), _JPI0_TS / 1e9, delta=0.01)

            reviews = review_session(db, Limits(), flights_dir=db.parent)
            self.assertEqual(len(reviews), 1)
            self.assertEqual(reviews[0]["flight_start"], "2026-12-20T20:43:38Z")
            self.assertGreater(reviews[0]["t1_unix"], reviews[0]["t0_unix"])
            phases = [p["name"] for p in reviews[0]["phases"]]
            self.assertIn("taxi", phases)

    def test_pre_step_stored_rows_are_still_corrected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "20261220T204330Z_n456t.db"
            _write_f348_like(db, stored_on_pre_step=True)
            conn = sqlite3.connect(db)
            try:
                rows = conn.execute(
                    "SELECT ts_ns, jpi_time, capture_id FROM jpi_edm930 ORDER BY ts_ns"
                ).fetchall()
                stamps = [int(r[0]) for r in rows]
                self.assertLess(stamps[0], _STEP_TS - _STEP_DELTA + 5_000_000_000)
                aligned = align_jpi_stamps(
                    conn,
                    stamps,
                    [r[1] for r in rows],
                    [r[2] for r in rows],
                )
                self.assertAlmostEqual(aligned[0] / 1e9, _JPI0_TS / 1e9, delta=0.01)
                tr = from_connection(conn, db.name, capture_id=_CAPTURE)
            finally:
                conn.close()
            self.assertEqual(tr.flight_start, "2026-12-20T20:43:38Z")
            self.assertTrue(all(tr.t[i] < tr.t[i + 1] for i in range(tr.n - 1)))

            reviews = review_session(db, Limits(), flights_dir=db.parent)
            self.assertEqual(reviews[0]["flight_start"], "2026-12-20T20:43:38Z")

    def test_raw_jpi_is_not_duplicated_when_db_review_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            flights = root / "flights"
            raw = root / "raw"
            flights.mkdir()
            raw.mkdir()
            db = flights / "20261220T204330Z_n456t.db"
            _write_f348_like(db, stored_on_pre_step=False)
            (raw / "U261221.JPI").write_bytes(b"raw")

            def fake_parse(path):
                return SimpleNamespace(
                    flights=[
                        SimpleNamespace(flight_id=347, samples=[1, 2, 3]),
                        SimpleNamespace(flight_id=348, samples=[1, 2, 3]),
                    ]
                )

            def fake_review(flight, session, limits):
                # Hours away from the DB review so time overlap cannot hide a duplicate.
                t0 = 1_700_000_000.0 + int(flight.flight_id)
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
                    "t1_unix": t0 + 600,
                    "n_samples": 3,
                    "jpi_flight_id": flight.flight_id,
                }

            with (
                mock.patch("analysis.engine.run.parse_file", side_effect=fake_parse),
                mock.patch("analysis.engine.run.review_jpi_flight", side_effect=fake_review),
            ):
                reviews, _stats = review_all(
                    flights, Limits(), jpi_dir=raw, force=True
                )
            sources = [(r.get("source"), r.get("session"), r.get("jpi_flight_id")) for r in reviews]
            db_rows = [r for r in reviews if r.get("source") == "db"]
            raw_rows = [r for r in reviews if r.get("source") == "jpi"]
            self.assertEqual(len(db_rows), 1, sources)
            self.assertEqual(db_rows[0]["capture_id"], _CAPTURE)
            self.assertEqual(db_rows[0]["flight_start"], "2026-12-20T20:43:38Z")
            raw_ids = {r.get("jpi_flight_id") for r in raw_rows}
            self.assertNotIn(348, raw_ids, sources)
            self.assertIn(347, raw_ids, sources)

    def test_pre_step_clock_fixture_from_earlier_flight_still_corrects(self):
        """The 25 Dec synthetic path stores JPI on the pre-step clock."""
        with tempfile.TemporaryDirectory() as tmp:
            flights = Path(tmp)
            true_start = "2026-12-25T16:40:50Z"
            pre_start = "2026-12-25T15:44:30Z"
            t0 = _unix(true_start) + 120.0
            db = flights / "20261225T164050Z_n456t.db"
            _write_db(
                db,
                start_iso=true_start,
                captures=[("U261225.JPI#349", t0, _flight_profile(120, cruise_ff=16.5))],
                clock_step_s=3381.0,
                start_time=pre_start,
            )
            reviews = review_session(db, Limits(), flights_dir=flights)
            self.assertEqual(len(reviews), 1)
            self.assertAlmostEqual(reviews[0]["t0_unix"], t0, delta=3.0)
            self.assertTrue(str(reviews[0]["flight_start"]).startswith("2026-12-25T16:"))


if __name__ == "__main__":
    unittest.main()
