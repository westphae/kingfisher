"""Flight separation, split recordings, and clock-step correction."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from analysis.clockalign import load_clock
from analysis.engine.limits import Limits
from analysis.engine.run import review_all, review_session
from analysis.jpi.align import _db_span


def _unix(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _flight_profile(n: int, *, cruise_ff: float, cruise_rpm: float = 2500.0) -> dict[str, np.ndarray]:
    """A short taxi-takeoff-climb-cruise-land profile, 2 s samples."""
    t = np.arange(n, dtype=np.float64)
    rpm = np.full(n, 1100.0)
    mp = np.full(n, 14.0)
    ff = np.full(n, 4.0)
    alt = np.full(n, 300.0)
    gs = np.full(n, 6.0)
    # fractions of the recording
    i_to = int(0.12 * n)
    i_cl = int(0.20 * n)
    i_cr = int(0.40 * n)
    i_de = int(0.70 * n)
    i_ld = int(0.85 * n)
    rpm[i_to:i_ld] = 2700.0
    mp[i_to:i_cr] = 29.6
    ff[i_to:i_cr] = 35.0
    gs[i_to:i_ld] = 120.0
    alt[i_to:i_cl] = np.linspace(300, 800, i_cl - i_to)
    alt[i_cl:i_cr] = np.linspace(800, 5200, i_cr - i_cl)
    rpm[i_cr:i_de] = cruise_rpm
    mp[i_cr:i_de] = 29.5
    ff[i_cr:i_de] = cruise_ff
    alt[i_cr:i_de] = 5200.0
    gs[i_cr:i_de] = 150.0
    rpm[i_de:i_ld] = 2000.0
    mp[i_de:i_ld] = 20.0
    ff[i_de:i_ld] = 12.0
    alt[i_de:i_ld] = np.linspace(5200, 400, i_ld - i_de)
    gs[i_de:i_ld] = 110.0
    rpm[i_ld:] = 1100.0
    mp[i_ld:] = 14.0
    ff[i_ld:] = 4.0
    alt[i_ld:] = 300.0
    gs[i_ld:] = 8.0
    return {"rpm": rpm, "map": mp, "ff": ff, "alt": alt, "gs": gs, "t": t}


def _write_clock(conn: sqlite3.Connection, *, anchor_ts: int, step_s: float, step_at: int) -> None:
    conn.execute(
        "CREATE TABLE clock_offsets (ts_ns INTEGER, monotonic_ns INTEGER, delta_ns INTEGER, note TEXT)"
    )
    # o_anchor = 1000 s, arbitrary but consistent.
    mono0 = anchor_ts - 1_000_000_000_000
    conn.execute(
        "INSERT INTO clock_offsets VALUES (?,?,?,?)",
        (anchor_ts, mono0, 0, "anchor"),
    )
    step_ns = int(round(step_s * 1e9))
    mono_step = mono0 + (step_at - anchor_ts)
    conn.execute(
        "INSERT INTO clock_offsets VALUES (?,?,?,?)",
        (step_at + step_ns, mono_step, step_ns, "step"),
    )


def _write_db(
    path: Path,
    *,
    start_iso: str,
    captures: list[tuple[str, float, dict[str, np.ndarray]]],
    kf_t0: float | None = None,
    kf_t1: float | None = None,
    clock_step_s: float | None = None,
    jpi_shift_s: float = 0.0,
    start_time: str | None = None,
) -> None:
    """Write one synthetic flight DB.

    ``captures`` is ``(capture_id, t0_unix, profile)``. Kingfisher GPS/alt
    are written only on ``[kf_t0, kf_t1]`` when those bounds are set, so a
    split recording can hold the full JPI capture and only part of the
    Kingfisher series. ``clock_step_s`` stores pre-step timestamps: true
    time minus the step, matching a clock that had not yet been set.
    """
    conn = sqlite3.connect(path)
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
    stored_start = start_time or start_iso
    conn.execute("INSERT INTO _session VALUES (?)", (stored_start,))

    step = float(clock_step_s or 0.0)
    true0 = _unix(start_iso)
    step_true = true0 + 2.0
    if clock_step_s:
        # Session opened on the pre-step clock; chrony steps +step_s shortly after.
        anchor = int((true0 - step) * 1e9)
        _write_clock(conn, anchor_ts=anchor, step_s=step, step_at=anchor + 2_000_000_000)
        # A few pre-step GPS rows so MIN(ts_ns) is on the old clock.
        for k in range(3):
            stored = int((true0 - step + k) * 1e9)
            conn.execute(
                "INSERT INTO gps VALUES (?,?,?,?,?)",
                (stored, 33.4, -112.0, 0.0, 300.0 / 3.280839895),
            )

    ids = []
    for capture_id, t0, profile in captures:
        ids.append(capture_id)
        n = int(profile["rpm"].size)
        for i in range(n):
            true_t = t0 + 2.0 * i + jpi_shift_s
            stored_t = true_t - step if (clock_step_s and true_t < step_true) else true_t
            ts = int(round(stored_t * 1e9))
            conn.execute(
                "INSERT INTO jpi_edm930 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ts,
                    datetime.fromtimestamp(true_t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
                    capture_id,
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
            if kf_t0 is not None and true_t < kf_t0:
                continue
            if kf_t1 is not None and true_t > kf_t1:
                continue
            conn.execute(
                "INSERT INTO gps VALUES (?,?,?,?,?)",
                (
                    ts,
                    33.4 + 0.001 * i,
                    -112.0 - 0.001 * i,
                    float(profile["gs"][i]) / 1.9438444924406,
                    float(profile["alt"][i]) / 3.280839895,
                ),
            )
            conn.execute(
                "INSERT INTO press_alt VALUES (?,?)",
                (ts, float(profile["alt"][i])),
            )
        # 1 Hz Kingfisher fill between JPI samples, same coverage window.
        t_end = t0 + 2.0 * (n - 1)
        for k in range(int(t_end - t0) + 1):
            true_t = t0 + float(k)
            if kf_t0 is not None and true_t < kf_t0:
                continue
            if kf_t1 is not None and true_t > kf_t1:
                continue
            stored_t = true_t - step if (clock_step_s and true_t < step_true) else true_t
            ts = int(round(stored_t * 1e9))
            alt = float(np.interp(true_t, t0 + 2.0 * profile["t"], profile["alt"]))
            gs = float(np.interp(true_t, t0 + 2.0 * profile["t"], profile["gs"]))
            conn.execute(
                "INSERT INTO gps VALUES (?,?,?,?,?)",
                (ts, 33.4, -112.0, gs / 1.9438444924406, alt / 3.280839895),
            )
            conn.execute("INSERT INTO press_alt VALUES (?,?)", (ts, alt))

    conn.execute(
        "INSERT INTO metadata VALUES ('jpi_edm930_capture_ids', ?)",
        (",".join(ids),),
    )
    conn.execute(
        "INSERT INTO metadata VALUES ('jpi_edm930_captures', ?)",
        (str(len(ids)),),
    )
    conn.commit()
    conn.close()


class FlightSeparationTests(unittest.TestCase):
    def test_three_flights_in_one_recording_are_scored_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            flights = Path(tmp)
            start = "2026-12-26T17:25:57Z"
            t0 = _unix(start)
            profiles = [
                ("U261226.JPI#351", t0 + 60, _flight_profile(180, cruise_ff=16.5)),
                ("U261226.JPI#352", t0 + 60 + 180 * 2 + 200, _flight_profile(180, cruise_ff=16.2)),
                ("U261226.JPI#353", t0 + 60 + 2 * (180 * 2 + 200), _flight_profile(180, cruise_ff=31.2)),
            ]
            db = flights / "20261226T172557Z_n456t.db"
            _write_db(db, start_iso=start, captures=profiles)
            reviews = review_session(db, Limits(), flights_dir=flights)
            self.assertEqual(len(reviews), 3, [r.get("session") for r in reviews])
            starts = [r["flight_start"] for r in reviews]
            self.assertEqual(starts, sorted(starts))
            self.assertEqual(len(set(starts)), 3)
            # Each flight keeps its own cruise fuel flow; 31.2 gph belongs to 353.
            by_id = {r["jpi_flight_id"]: r for r in reviews}
            self.assertEqual(set(by_id), {351, 352, 353})
            self.assertAlmostEqual(by_id[352]["metrics"].get("cruise_ff_gph") or 0, 16.2, delta=1.5)
            self.assertAlmostEqual(by_id[351]["metrics"].get("cruise_ff_gph") or 0, 16.5, delta=1.5)
            # 31.2 gph is 353's high-power cruise attempt; it must not leak onto 352.
            self.assertNotAlmostEqual(by_id[352]["metrics"].get("cruise_ff_gph") or 0, 31.2, delta=2.0)
            self.assertEqual(by_id[353]["n_samples"], 180)
            for review in reviews:
                self.assertEqual(review["session"], review["flight_start"])
                self.assertNotEqual(review["jpi_flight_id"], None)

            all_reviews, _stats = review_all(flights, Limits(), force=True)
            self.assertEqual(len(all_reviews), 3)

    def test_split_flight_is_scored_once_from_both_recordings(self):
        with tempfile.TemporaryDirectory() as tmp:
            flights = Path(tmp)
            start = "2026-12-26T18:53:00Z"
            t0 = _unix(start)
            profile = _flight_profile(240, cruise_ff=16.4)
            duration = 2.0 * (profile["rpm"].size - 1)
            mid = t0 + duration * 0.5
            cap = "U261226.JPI#353"
            a = flights / "20261226T172557Z_n456t.db"
            b = flights / "20261226T191825Z_n456t.db"
            # Full JPI copy in both DBs; Kingfisher coverage stops at the split.
            _write_db(
                a,
                start_iso=start,
                captures=[(cap, t0, profile)],
                kf_t1=mid,
                jpi_shift_s=0.0,
            )
            _write_db(
                b,
                start_iso="2026-12-26T19:18:25Z",
                captures=[(cap, t0, profile)],
                kf_t0=mid + 90.0,
                jpi_shift_s=1.1,
            )
            reviews_a = review_session(a, Limits(), flights_dir=flights)
            reviews_b = review_session(b, Limits(), flights_dir=flights)
            self.assertEqual(len(reviews_a), 1)
            self.assertEqual(len(reviews_b), 1)
            self.assertEqual(reviews_a[0]["capture_id"], cap)
            self.assertEqual(reviews_a[0]["sessions"], [a.name, b.name])
            self.assertEqual(reviews_a[0]["flight_start"], reviews_b[0]["flight_start"])
            self.assertEqual(reviews_a[0]["n_samples"], int(profile["rpm"].size))
            # Altitude from the second recording fills the back half, so the
            # flight is not treated as taxi after the first recording ends.
            phases = [p["name"] for p in reviews_a[0]["phases"]]
            self.assertIn("cruise", phases, phases)
            self.assertIn("landing", phases, phases)
            level = reviews_a[0]["metrics"].get("level_off_s") or []
            if level:
                self.assertGreater(max(level), 0)

            all_reviews, _stats = review_all(flights, Limits(), force=True)
            captures = [r.get("capture_id") for r in all_reviews]
            self.assertEqual(captures.count(cap), 1)

    def test_clock_step_uses_corrected_start_and_span(self):
        with tempfile.TemporaryDirectory() as tmp:
            flights = Path(tmp)
            true_start = "2026-12-25T16:40:50Z"
            pre_start = "2026-12-25T15:44:30Z"
            step_s = 3381.0
            t0 = _unix(true_start) + 120.0
            profile = _flight_profile(120, cruise_ff=16.5)
            db = flights / "20261225T164050Z_n456t.db"
            _write_db(
                db,
                start_iso=true_start,
                captures=[("U261225.JPI#349", t0, profile)],
                clock_step_s=step_s,
                start_time=pre_start,
            )
            conn = sqlite3.connect(db)
            try:
                model = load_clock(conn)
                self.assertTrue(model.needs_align)
                span = _db_span(conn)
            finally:
                conn.close()
            self.assertIsNotNone(span)
            # Corrected span sits on 25 Dec afternoon, not the pre-step morning.
            self.assertGreater(span[0], _unix("2026-12-25T16:00:00Z"))
            # A JPI window that only overlaps the pre-step clock must miss.
            pre_t0 = _unix(pre_start)
            pre_t1 = pre_t0 + 600.0
            overlap = min(span[1], pre_t1) - max(span[0], pre_t0)
            self.assertLessEqual(overlap, 0.0)

            reviews = review_session(db, Limits(), flights_dir=flights)
            self.assertEqual(len(reviews), 1)
            review = reviews[0]
            self.assertTrue(review.get("clock_aligned"))
            self.assertAlmostEqual(review["t0_unix"], t0, delta=3.0)
            self.assertTrue(str(review["flight_start"]).startswith("2026-12-25T16:"))
            # Single-flight recording keeps the DB filename.
            self.assertEqual(review["session"], db.name)

            # The unalign path round-trips a stored pre-step stamp.
            conn = sqlite3.connect(db)
            try:
                raw = conn.execute("SELECT MIN(ts_ns) FROM gps").fetchone()[0]
                model = load_clock(conn)
                aligned = model.align_ts_ns(int(raw))
                self.assertEqual(model.unalign_ts_ns(aligned), int(raw))
                self.assertAlmostEqual((aligned - int(raw)) / 1e9, step_s, delta=0.01)
            finally:
                conn.close()

    def test_single_flight_recording_still_one_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            flights = Path(tmp)
            start = "2026-11-27T18:00:00Z"
            t0 = _unix(start) + 30
            db = flights / "20261127T180000Z_n456t.db"
            _write_db(
                db,
                start_iso=start,
                captures=[("U261127.JPI#340", t0, _flight_profile(150, cruise_ff=16.5))],
            )
            reviews = review_session(db, Limits(), flights_dir=flights)
            self.assertEqual(len(reviews), 1)
            self.assertEqual(reviews[0]["session"], db.name)
            self.assertEqual(reviews[0]["jpi_flight_id"], 340)


if __name__ == "__main__":
    unittest.main()
