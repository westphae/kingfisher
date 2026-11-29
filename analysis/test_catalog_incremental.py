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


class SampledMaxTest(unittest.TestCase):
    def test_sampled_max_sees_a_sustained_flight_in_a_long_table(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE gps (ts_ns INTEGER, speed_mps REAL)")
        n = 200_000  # 10 Hz for 5.5 h
        # One minute at 60 m/s in the middle; a single-sample spike is not required to show.
        fast = range(n // 2, n // 2 + 600)
        conn.executemany(
            "INSERT INTO gps VALUES (?, ?)",
            ((i, 60.0 if i in fast else 0.3) for i in range(n)),
        )
        self.assertEqual(catalog._sampled_max(conn, "gps", "speed_mps", n), 60.0)


if __name__ == "__main__":
    unittest.main()
