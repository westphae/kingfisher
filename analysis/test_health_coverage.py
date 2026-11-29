"""GPS coverage labels and weather health."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from analysis.health import _gps_coverage, analyze_health


def _gps_db(path: Path, samples: list[tuple[int, float]]) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE gps (ts_ns INTEGER, gs REAL)")
    conn.executemany("INSERT INTO gps(ts_ns, gs) VALUES (?, ?)", samples)
    conn.commit()
    conn.close()


def _track(*, t0: int, pre_s: int, air_s: int, taxi_in_s: int, parked_s: int, hz: int = 1):
    """Build a gs track in m/s (health converts gs/speed to knots: * 1.943844).

    3 m/s ≈ 5.8 kt (taxi), 25 m/s ≈ 48.6 kt (airborne), 0.1 m/s parked.
    """
    rows = []
    t = t0
    step = 1_000_000_000 // hz
    for i in range(pre_s * hz):
        rows.append((t, 0.1 if i < (pre_s * hz) // 2 else 3.0))
        t += step
    for _ in range(air_s * hz):
        rows.append((t, 25.0))
        t += step
    for _ in range(taxi_in_s * hz):
        rows.append((t, 3.0))
        t += step
    for _ in range(parked_s * hz):
        rows.append((t, 0.1))
        t += step
    return rows


class GpsCoverageTest(unittest.TestCase):
    def test_taxi_in_with_short_parked_is_full_not_early_end(self):
        """341-like: 5 min taxi-in, 84 s parked after last gs>=5 — used to warn."""
        t0 = 1_795_838_670_000_000_000
        rows = _track(t0=t0, pre_s=180, air_s=600, taxi_in_s=300, parked_s=84)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.db"
            _gps_db(path, rows)
            conn = sqlite3.connect(path)
            _max, air, pre, post, cov, pre_air, post_air = _gps_coverage(conn)
            conn.close()
        self.assertGreaterEqual(air, 5)
        self.assertLess(post, 2)
        self.assertGreaterEqual(post_air, 2)
        self.assertEqual(cov, "full")

    def test_ends_while_airborne_is_early_end(self):
        t0 = 1_795_838_670_000_000_000
        rows = _track(t0=t0, pre_s=180, air_s=600, taxi_in_s=0, parked_s=0)
        # last samples still airborne: drop the taxi/parked
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.db"
            _gps_db(path, rows)
            conn = sqlite3.connect(path)
            _max, air, pre, post, cov, pre_air, post_air = _gps_coverage(conn)
            conn.close()
        self.assertGreaterEqual(air, 5)
        self.assertLess(post_air, 2)
        self.assertEqual(cov, "early_end")


class WeatherHealthTest(unittest.TestCase):
    def test_weather_section_on_analyze_health(self):
        t0 = 1_795_838_670_000_000_000
        rows = _track(t0=t0, pre_s=180, air_s=600, taxi_in_s=300, parked_s=84)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.db"
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE gps (ts_ns INTEGER, gs REAL)")
            conn.executemany("INSERT INTO gps(ts_ns, gs) VALUES (?, ?)", rows)
            conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO metadata VALUES ('wx_version','3'),('wx_model','hrrr')")
            conn.execute(
                "CREATE TABLE wx_sample (ts_ns INTEGER PRIMARY KEY, altimeter_inhg REAL, sfc_station TEXT, sfc_tmp_c REAL)"
            )
            conn.execute(
                "CREATE TABLE wx_metar (id INTEGER PRIMARY KEY, station TEXT, ts_ns INTEGER, valid_unix REAL)"
            )
            # one wx_sample per minute across the gps span
            end = rows[-1][0]
            t = t0
            while t <= end:
                conn.execute(
                    "INSERT INTO wx_sample VALUES (?,?,?,?)",
                    (t, 30.13, "T74", 18.0),
                )
                t += 60_000_000_000
            conn.execute("INSERT INTO wx_metar(station, ts_ns, valid_unix) VALUES ('T74', ?, ?)", (t0, t0 / 1e9))
            conn.commit()
            conn.close()
            h = analyze_health(path)
        self.assertEqual(h.coverage, "full")
        self.assertTrue(h.weather.get("present"))
        self.assertEqual(h.weather.get("grade"), "ok")
        self.assertEqual(h.weather.get("model"), "hrrr")
        self.assertGreater(h.weather.get("n_samples", 0), 0)
        self.assertIn("wx_metar", h.weather.get("products") or {})
        self.assertNotIn("coverage=early_end", h.notes)
        by = {th.table: th for th in h.tables}
        self.assertIn("wx_sample", by)
        self.assertIn("wx_metar", by)
        self.assertGreater(by["wx_sample"].rows, 0)
        self.assertEqual(by["wx_sample"].grade, "ok")
        self.assertEqual(by["wx_metar"].grade, "ok")
        self.assertEqual(by["wx_metar"].rows, 1)


if __name__ == "__main__":
    unittest.main()
