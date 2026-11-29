"""Airport lookup, display idents, and takeoff/landing detection."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from analysis.airports import (
    AIRPORT_MAX_NM,
    detect_airports,
    display_ident,
    nearest,
    route_label,
    speed_to_kt,
)


def _gps_db(rows: list[tuple]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE gps (ts_ns INTEGER, lat REAL, lon REAL, gs REAL, fix REAL)"
    )
    conn.executemany("INSERT INTO gps VALUES (?,?,?,?,?)", rows)
    conn.commit()
    return conn


class IdentTest(unittest.TestCase):
    def test_us_lid(self) -> None:
        self.assertEqual(display_ident("KT74"), "T74")
        self.assertEqual(display_ident("KCXO"), "CXO")
        self.assertEqual(display_ident("T74"), "T74")
        self.assertEqual(display_ident("EGLL"), "EGLL")


class NearestTest(unittest.TestCase):
    def test_t74_at_flight_340_landing(self) -> None:
        ref = nearest(30.5710, -97.4417)
        self.assertIsNotNone(ref)
        self.assertEqual(ref.lid, "T74")
        self.assertLess(ref.dist_nm, 0.5)

    def test_cxo_ramp(self) -> None:
        ref = nearest(30.3518, -95.4145)
        self.assertIsNotNone(ref)
        self.assertEqual(ref.lid, "CXO")

    def test_desk_is_unlabeled(self) -> None:
        # Mid-Gulf, well beyond 4 nm of any field.
        self.assertIsNone(nearest(25.5, -90.0, max_nm=AIRPORT_MAX_NM))

    def test_zero_fix_ignored(self) -> None:
        self.assertIsNone(nearest(0.0, 0.0))


class DetectTest(unittest.TestCase):
    def test_cxo_to_t74(self) -> None:
        t0 = 1_000_000_000_000
        rows = []
        # 30 s parked at CXO, gs 1 m/s (~2 kt)
        for i in range(30):
            rows.append((t0 + i * 1_000_000_000, 30.3518, -95.4145, 1.0, 3.0))
        # airborne toward T74, 50 m/s (~97 kt)
        for i in range(30, 90):
            frac = (i - 30) / 60
            lat = 30.3518 + (30.5710 - 30.3518) * frac
            lon = -95.4145 + (-97.4417 - -95.4145) * frac
            rows.append((t0 + i * 1_000_000_000, lat, lon, 50.0, 3.0))
        # parked at T74
        for i in range(90, 120):
            rows.append((t0 + i * 1_000_000_000, 30.5710, -97.4417, 0.5, 3.0))
        conn = _gps_db(rows)
        ends = detect_airports(conn)
        conn.close()
        self.assertFalse(ends.ground)
        self.assertEqual(ends.takeoff.lid, "CXO")
        self.assertEqual(ends.landing.lid, "T74")
        self.assertEqual(route_label(ends), "CXO to T74")

    def test_ground_at_airport_is_labeled(self) -> None:
        t0 = 1_000_000_000_000
        rows = [
            (t0 + i * 1_000_000_000, 30.3518, -95.4145, 0.4, 3.0) for i in range(60)
        ]
        conn = _gps_db(rows)
        ends = detect_airports(conn)
        conn.close()
        self.assertTrue(ends.ground)
        self.assertIsNotNone(ends.takeoff)
        self.assertEqual(ends.takeoff.lid, "CXO")
        self.assertEqual(route_label(ends), "CXO")

    def test_ground_far_from_airport_unlabeled(self) -> None:
        t0 = 1_000_000_000_000
        rows = [(t0 + i * 1_000_000_000, 25.5, -90.0, 0.2, 3.0) for i in range(30)]
        conn = _gps_db(rows)
        ends = detect_airports(conn)
        conn.close()
        self.assertTrue(ends.ground)
        self.assertIsNone(ends.takeoff)
        self.assertIsNone(ends.landing)
        self.assertIsNone(route_label(ends))

    def test_speed_to_kt(self) -> None:
        self.assertAlmostEqual(speed_to_kt("gs", 10.0), 19.438, places=2)
        self.assertAlmostEqual(speed_to_kt("speed_kt", 40.0), 40.0, places=4)


if __name__ == "__main__":
    unittest.main()
