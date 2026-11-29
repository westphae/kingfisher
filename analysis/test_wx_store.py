"""Altimeter interpolation, 1-min ASOS conversion, and wx_* rewrite."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis.db import META_PREFIXES, sensor_tables
from analysis.wx.iem import Asos1Min, MetarObs, TafPeriod
from analysis.wx.isa import altimeter_inhg_from_station
from analysis.wx.store import (
    WxBundle,
    altimeter_for_minute,
    build_samples,
    read_version,
    write_bundle,
)
from analysis.wx.track import FlightTrack, MinuteSample, load_track
from analysis.wx.const import WX_VERSION


def _ts(h=16, m=18, s=0) -> datetime:
    return datetime(2026, 11, 27, h, m, s, tzinfo=timezone.utc)


def _minute(ts: datetime, lat=30.3518, lon=-95.4145, alt_m=75.0, **kw) -> MinuteSample:
    ns = int(ts.timestamp() * 1e9)
    return MinuteSample(
        ts_ns=ns,
        ts=ts,
        lat=lat,
        lon=lon,
        alt_msl_m=alt_m,
        alt_msl_ft=alt_m / 0.3048,
        **kw,
    )


def _metar(ts, alti, station="CXO", **kw) -> MetarObs:
    defaults = dict(
        station=station,
        valid=ts,
        lat=30.3518,
        lon=-95.4145,
        elev_m=74.7,
        tmp_c=11.0,
        dewpoint_c=5.0,
        wind_dir_deg=180.0,
        wind_kt=4.0,
        gust_kt=None,
        altimeter_inhg=alti,
        slp_hpa=1015.0,
        vis_sm=10.0,
        raw="METAR",
    )
    defaults.update(kw)
    return MetarObs(**defaults)


class AltimeterTest(unittest.TestCase):
    def test_asos1min_preferred_within_30nm(self) -> None:
        t = _ts()
        asos = [
            Asos1Min(
                station="CXO",
                valid=t,
                tmp_c=10.6,
                dewpoint_c=5.0,
                wind_dir_deg=188.0,
                wind_kt=2.0,
                gust_kt=4.0,
                station_p_inhg=29.981,
            )
        ]
        # A conflicting METAR should lose to 1-min ASOS.
        metars = [_metar(t, 29.50)]
        alti, src, st, d = altimeter_for_minute(_minute(t), metars, asos)
        self.assertEqual(src, "asos1min")
        self.assertEqual(st, "CXO")
        self.assertIsNotNone(alti)
        self.assertAlmostEqual(alti, altimeter_inhg_from_station(29.981, 74.7), places=4)
        self.assertGreater(alti, 29.981)
        self.assertLess(d, 2.0)

    def test_nearby_metar_beats_far_asos1min(self) -> None:
        """T74 METAR at the field beats a 1-min ASOS 41 km away (ATT)."""
        t = _ts()
        asos = [
            Asos1Min(
                station="ATT",
                valid=t,
                tmp_c=10.0,
                dewpoint_c=5.0,
                wind_dir_deg=220.0,
                wind_kt=4.0,
                gust_kt=None,
                station_p_inhg=29.90,
            )
        ]
        metars = [
            _metar(t, 30.22, station="T74", lat=30.5728, lon=-97.4432, elev_m=174.4),
            _metar(t, 30.10, station="ATT", lat=30.3166, lon=-97.7604, elev_m=166.0),
        ]
        alti, src, st, d = altimeter_for_minute(
            _minute(t, lat=30.5728, lon=-97.4432, alt_m=174.0), metars, asos
        )
        self.assertEqual(st, "T74")
        self.assertIn(src, {"metar", "metar_interp"})
        self.assertAlmostEqual(alti, 30.22, places=4)
        self.assertLess(d, 2.0)

    def test_metar_interpolated_in_time(self) -> None:
        t0 = _ts(16, 0)
        t1 = _ts(17, 0)
        mid = _ts(16, 30)
        metars = [_metar(t0, 30.00), _metar(t1, 30.20)]
        alti, src, st, d = altimeter_for_minute(_minute(mid), metars, [])
        self.assertEqual(src, "metar_interp")
        self.assertAlmostEqual(alti, 30.10, places=4)

    def test_no_long_extrapolation(self) -> None:
        # METAR two hours before the sample, nothing after: refuse.
        t = _ts(16, 18)
        metars = [_metar(t - timedelta(hours=3), 30.00)]
        alti, src, st, d = altimeter_for_minute(_minute(t), metars, [])
        self.assertIsNone(alti)
        self.assertIsNone(src)


class StoreWriteTest(unittest.TestCase):
    def test_write_and_sensor_tables_skip_wx(self) -> None:
        self.assertIn("wx_", META_PREFIXES)
        t0 = _ts(16, 18)
        minutes = [_minute(t0 + timedelta(minutes=i), alt_m=75 + i * 10) for i in range(5)]
        track = FlightTrack(
            start_ns=minutes[0].ts_ns,
            end_ns=minutes[-1].ts_ns,
            start=minutes[0].ts,
            end=minutes[-1].ts,
            minutes=minutes,
        )
        metars = [_metar(t0, 30.05), _metar(t0 + timedelta(hours=1), 30.07)]
        tafs = [
            TafPeriod(
                station="KCXO",
                issued=t0 - timedelta(hours=2),
                fx_valid=t0 - timedelta(hours=1),
                fx_end=t0 + timedelta(hours=5),
                ftype="Forecast",
                is_amendment=False,
                raw="TAF KCXO...",
                wind_dir_deg=180,
                wind_kt=6,
                vis_sm=6,
                product_id="TEST",
            )
        ]
        samples = build_samples(track, metars, [], tafs, [])
        self.assertEqual(len(samples), 5)
        self.assertEqual(samples[0].altimeter_source, "metar_interp")

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "flight.db"
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("CREATE TABLE gps (ts_ns INTEGER, lat REAL, lon REAL, alt_msl REAL, gs REAL)")
            write_bundle(conn, WxBundle(track=track, metars=metars, tafs=tafs, samples=samples))
            self.assertEqual(read_version(conn), WX_VERSION)
            n = conn.execute("SELECT COUNT(*) FROM wx_sample").fetchone()[0]
            self.assertEqual(n, 5)
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            self.assertTrue(any(t.startswith("wx_") for t in tables))
            self.assertNotIn("wx_sample", sensor_tables(tables))
            # Rewrite is transactional and drops previous rows.
            write_bundle(conn, WxBundle(track=track, metars=metars, tafs=tafs, samples=samples))
            n2 = conn.execute("SELECT COUNT(*) FROM wx_sample").fetchone()[0]
            self.assertEqual(n2, 5)
            keys = [r[0] for r in conn.execute("SELECT key FROM metadata WHERE key LIKE 'wx_%'")]
            self.assertIn("wx_version", keys)
            conn.close()

    def test_load_track_uses_gs_and_jpi_edm930(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "20261127T161850Z_n456t.db"
            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE gps (ts_ns INTEGER, lat REAL, lon REAL, alt_msl REAL, gs REAL)"
            )
            t0 = int(_ts().timestamp() * 1e9)
            # 2 minutes of 1 Hz GPS
            rows = [
                (t0 + i * 1_000_000_000, 30.35, -95.41, 80.0 + i, 50.0)
                for i in range(120)
            ]
            conn.executemany("INSERT INTO gps VALUES (?,?,?,?,?)", rows)
            conn.execute("CREATE TABLE jpi_edm930 (ts_ns INTEGER, oat_c REAL)")
            conn.execute("INSERT INTO jpi_edm930 VALUES (?, ?)", (t0 + 30_000_000_000, 12.5))
            conn.commit()
            track = load_track(conn)
            conn.close()
            self.assertIsNotNone(track)
            self.assertGreaterEqual(len(track.minutes), 2)
            self.assertTrue(track.has_jpi)
            # gs is m/s → kt
            self.assertAlmostEqual(track.minutes[0].gs_kt or 0, 50.0 * 1.943844, places=2)
            oats = [m.jpi_oat_c for m in track.minutes if m.jpi_oat_c is not None]
            self.assertTrue(oats)
            self.assertAlmostEqual(oats[0], 12.5, places=4)


    def test_load_track_skips_invalid_fix(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "20261127T161850Z_n456t.db"
            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE gps (ts_ns INTEGER, lat REAL, lon REAL, alt_msl REAL, gs REAL, fix REAL)"
            )
            t0 = int(_ts().timestamp() * 1e9)
            rows = []
            # first minute: no fix (lat=0, fix=1)
            for i in range(60):
                rows.append((t0 + i * 1_000_000_000, 0.0, 0.0, 0.0, 0.0, 1.0))
            # second minute: valid CXO fix
            t1 = t0 + 60_000_000_000
            for i in range(60):
                rows.append((t1 + i * 1_000_000_000, 30.3518, -95.4145, 80.0, 5.0, 3.0))
            conn.executemany("INSERT INTO gps VALUES (?,?,?,?,?,?)", rows)
            conn.commit()
            track = load_track(conn)
            conn.close()
            self.assertIsNotNone(track)
            self.assertEqual(len(track.minutes), 1)
            self.assertAlmostEqual(track.minutes[0].lat, 30.3518, places=3)


if __name__ == "__main__":
    unittest.main()
