"""bmp581 rows at hub and pod share one table, distinguished by location."""

from __future__ import annotations

import sqlite3
import unittest

from analysis.db import (
    has_location_rows,
    location_predicate,
    migrate_cabin_baro_table,
    present_locations,
    stream_id,
)


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE bmp581 ("
        "ts_ns INTEGER, static_pressure_pa REAL, static_temp_c REAL, location TEXT"
        ")"
    )
    conn.executemany(
        "INSERT INTO bmp581 VALUES (?, ?, ?, ?)",
        [
            (1, 101325.0, 15.0, "pod"),
            (2, 100599.0, 26.2, "hub"),
            (3, 101300.0, 15.1, ""),
        ],
    )
    return conn


class LocationPredicateTests(unittest.TestCase):
    def test_pod_includes_empty(self):
        conn = _conn()
        pred, params = location_predicate(conn, "bmp581", "pod")
        n = conn.execute(
            f"SELECT COUNT(*) FROM bmp581 WHERE 1=1{pred}", params
        ).fetchone()[0]
        self.assertEqual(n, 2)

    def test_hub_only(self):
        conn = _conn()
        pred, params = location_predicate(conn, "bmp581", "hub")
        rows = conn.execute(
            f"SELECT static_pressure_pa FROM bmp581 WHERE 1=1{pred}", params
        ).fetchall()
        self.assertEqual([r[0] for r in rows], [100599.0])

    def test_legacy_table_is_pod(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE bmp581 (ts_ns INTEGER, static_pressure_pa REAL)")
        conn.execute("INSERT INTO bmp581 VALUES (1, 101325)")
        self.assertTrue(has_location_rows(conn, "bmp581", "pod"))
        self.assertFalse(has_location_rows(conn, "bmp581", "hub"))
        self.assertEqual(present_locations(conn, "bmp581"), ["pod"])

    def test_stream_id(self):
        self.assertEqual(stream_id("bmp581", "pod"), "bmp581")
        self.assertEqual(stream_id("bmp581", "hub"), "bmp581@hub")

    def test_present_locations(self):
        conn = _conn()
        self.assertEqual(present_locations(conn, "bmp581"), ["pod", "hub"])


class MigrateCabinBaroTests(unittest.TestCase):
    def test_copies_hub_rows(self):
        conn = sqlite3.connect(":memory:")
        conn.execute(
            "CREATE TABLE cabin_baro (ts_ns INTEGER, pressure_pa REAL, temp_c REAL)"
        )
        conn.execute("INSERT INTO cabin_baro VALUES (10, 100599.0, 26.2)")
        msg = migrate_cabin_baro_table(conn)
        self.assertIn("copied 1 rows", msg)
        row = conn.execute(
            "SELECT static_pressure_pa, static_temp_c, location FROM bmp581"
        ).fetchone()
        self.assertEqual(row, (100599.0, 26.2, "hub"))
        # idempotent
        msg = migrate_cabin_baro_table(conn)
        self.assertIn("copied 0 rows", msg)
        n = conn.execute("SELECT COUNT(*) FROM bmp581").fetchone()[0]
        self.assertEqual(n, 1)


if __name__ == "__main__":
    unittest.main()
