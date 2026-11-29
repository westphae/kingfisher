"""The catalog classifies new and merged DBs without re-inspecting the rest."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from analysis import catalog
from analysis.browse import list_sessions


def _flight_db(path: Path, gs_mps: float, minutes: float = 60.0) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE gps (ts_ns INTEGER, speed_mps REAL)")
    t0 = 1_764_000_000 * 10**9
    n = int(minutes * 6)
    conn.executemany(
        "INSERT INTO gps VALUES (?, ?)",
        [(t0 + i * 10 * 10**9, gs_mps if i == n // 2 else 0.5) for i in range(n)],
    )
    conn.execute("CREATE TABLE pad (x BLOB)")
    conn.execute("INSERT INTO pad VALUES (?)", (b"\0" * 2_500_000,))
    conn.commit()
    conn.close()


class CatalogIncrementalTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.flights = root / "flights"
        self.flights.mkdir()
        self.out = root / "cache" / "catalog.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_new_db_is_classified_and_old_ones_are_not_reopened(self) -> None:
        _flight_db(self.flights / "a.db", 60.0)
        entries, st = catalog.update_catalog(self.flights, self.out)
        catalog.write_catalog(entries, self.out)
        self.assertEqual(st["n_inspected"], 1)

        # A flight recorded after the catalog was written (340/341 case).
        _flight_db(self.flights / "b.db", 60.0)
        real = catalog.inspect_db
        with mock.patch.object(catalog, "inspect_db", side_effect=real) as insp:
            entries, st = catalog.update_catalog(self.flights, self.out)
        catalog.write_catalog(entries, self.out)
        self.assertEqual([c.args[0].name for c in insp.call_args_list], ["b.db"])
        self.assertEqual(st["n_reused"], 1)
        classes = {s["file"]: s["class"] for s in list_sessions(self.flights, self.out)}
        self.assertEqual(classes, {"a.db": "flight", "b.db": "flight"})

        # A JPI merge rewrites the DB: it is re-inspected, and only it.
        conn = sqlite3.connect(self.flights / "a.db")
        conn.execute("CREATE TABLE jpi_edm930 (ts_ns INTEGER, rpm REAL)")
        conn.commit()
        conn.close()
        with mock.patch.object(catalog, "inspect_db", side_effect=real) as insp:
            entries, _ = catalog.update_catalog(self.flights, self.out)
        self.assertEqual([c.args[0].name for c in insp.call_args_list], ["a.db"])
        self.assertEqual({e.file: e.class_ for e in entries}["a.db"], "flight")

    def test_catalog_without_stamps_is_trusted_for_older_files(self) -> None:
        _flight_db(self.flights / "a.db", 60.0)
        _flight_db(self.flights / "b.db", 60.0)
        old = {"generated_utc": "2030-01-01T00:00:00Z", "sessions": [
            {"file": "a.db", "path": "x", "size_mb": 1.0, "class": "soak"},
        ]}
        self.out.parent.mkdir(parents=True)
        self.out.write_text(json.dumps(old))
        entries, st = catalog.update_catalog(self.flights, self.out)
        got = {e.file: e.class_ for e in entries}
        self.assertEqual(got, {"a.db": "soak", "b.db": "flight"})
        self.assertEqual(st["n_inspected"], 1)

        # Touched after that catalog was written: re-inspected.
        later = 1_900_000_000 + 10  # 2030-03
        os.utime(self.flights / "a.db", (later, later))
        entries, st = catalog.update_catalog(self.flights, self.out)
        self.assertEqual({e.file: e.class_ for e in entries}["a.db"], "flight")
        self.assertEqual(st["n_inspected"], 2)

    def test_live_session_is_not_inspected(self) -> None:
        _flight_db(self.flights / "a.db", 60.0)
        _flight_db(self.flights / "b.db", 60.0)
        (self.flights / "b.db-wal").write_bytes(b"x")  # recorder has it open
        with mock.patch.object(catalog, "inspect_db", side_effect=catalog.inspect_db) as insp:
            entries, st = catalog.update_catalog(self.flights, self.out)
        self.assertEqual([c.args[0].name for c in insp.call_args_list], ["a.db"])
        self.assertEqual([e.file for e in entries], ["a.db"])
        self.assertEqual(st["n_live"], 1)


    def test_gs_mps_stored_as_knots(self) -> None:
        path = self.flights / "c.db"
        conn = __import__("sqlite3").connect(path)
        conn.execute("CREATE TABLE gps (ts_ns INTEGER, gs REAL, lat REAL, lon REAL, fix INTEGER)")
        t0 = 1_764_000_000 * 10**9
        # 60 m/s = 116.63 kt, well above the 40 kt flight threshold.
        conn.execute("INSERT INTO gps VALUES (?,?,?,?,?)", (t0, 60.0, 30.3518, -95.4145, 2))
        conn.commit()
        conn.close()
        entry = catalog.inspect_db(path)
        self.assertAlmostEqual(entry.max_gs, 60.0 * 1.943844, places=2)
        self.assertEqual(entry.max_gs_unit, "kt")
        self.assertEqual(entry.class_, "flight")


if __name__ == "__main__":
    unittest.main()
