"""One-minute flight track plus any onboard pressure / JPI OAT samples."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from analysis.wx.const import FT_PER_M, KT_PER_MPS


@dataclass
class MinuteSample:
    ts_ns: int
    ts: datetime
    lat: float
    lon: float
    alt_msl_m: float
    alt_msl_ft: float
    gs_kt: float | None = None
    # Onboard baro (press_alt table, when the pod was logged)
    pressure_alt_ft: float | None = None
    indicated_alt_panel_ft: float | None = None
    pressure_pa: float | None = None
    kollsman_panel_inhg: float | None = None
    density_alt_ft: float | None = None
    # JPI (jpi_edm930.oat_c)
    jpi_oat_c: float | None = None


@dataclass
class FlightTrack:
    start_ns: int
    end_ns: int
    start: datetime
    end: datetime
    minutes: list[MinuteSample] = field(default_factory=list)
    has_press_alt: bool = False
    has_jpi: bool = False
    tables: tuple[str, ...] = ()


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def _meta(conn: sqlite3.Connection, key: str) -> str | None:
    try:
        row = conn.execute(
            "SELECT value FROM metadata WHERE key = ?", (key,)
        ).fetchone()
    except sqlite3.DatabaseError:
        return None
    return None if row is None else str(row[0])


def flight_bounds(conn: sqlite3.Connection) -> tuple[int, int] | None:
    tables = _tables(conn)
    if "gps" in tables:
        row = conn.execute(
            "SELECT MIN(ts_ns), MAX(ts_ns) FROM gps WHERE lat IS NOT NULL"
        ).fetchone()
        if row and row[0] is not None:
            return int(row[0]), int(row[1])
    start = _meta(conn, "start_time")
    if start:
        try:
            t0 = int(float(start) * 1e9)
            return t0, t0
        except ValueError:
            pass
    return None


def _gps_speed_col(cols: list[str]) -> str | None:
    for c in ("gs", "ground_speed", "speed_mps", "speed_kt", "speed"):
        if c in cols:
            return c
    return None


def _speed_kt(col: str | None, raw: float | None) -> float | None:
    if col is None or raw is None:
        return None
    value = float(raw)
    if col in {"speed_kt"}:
        return value
    return value * KT_PER_MPS


def _nearest_by_ts(
    conn: sqlite3.Connection,
    table: str,
    ts_ns: int,
    columns: str,
    *,
    window_ns: int = 90_000_000_000,
) -> sqlite3.Row | None:
    row = conn.execute(
        f"""
        SELECT {columns}, ts_ns FROM "{table}"
        WHERE ts_ns BETWEEN ? AND ?
        ORDER BY ABS(ts_ns - ?) ASC
        LIMIT 1
        """,
        (ts_ns - window_ns, ts_ns + window_ns, ts_ns),
    ).fetchone()
    return row


def _pick_minutes(rows: list[sqlite3.Row], speed_col: str | None) -> list[sqlite3.Row]:
    """One GPS fix per UTC minute, closest to the mid-minute mark."""
    best: dict[int, tuple[int, sqlite3.Row]] = {}
    for r in rows:
        ts_ns = int(r["ts_ns"])
        bucket = ts_ns // 60_000_000_000
        mid = bucket * 60_000_000_000 + 30_000_000_000
        err = abs(ts_ns - mid)
        prev = best.get(bucket)
        if prev is None or err < prev[0]:
            best[bucket] = (err, r)
    return [best[k][1] for k in sorted(best)]


def load_track(conn: sqlite3.Connection) -> FlightTrack | None:
    bounds = flight_bounds(conn)
    if bounds is None:
        return None
    start_ns, end_ns = bounds
    tables = _tables(conn)
    if "gps" not in tables:
        return None
    prev_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        cols = _columns(conn, "gps")
        if "lat" not in cols or "lon" not in cols:
            return None
        speed_col = _gps_speed_col(cols)
        alt_col = "alt_msl" if "alt_msl" in cols else None
        select = ["ts_ns", "lat", "lon"]
        if alt_col:
            select.append(alt_col)
        if speed_col:
            select.append(speed_col)
        where = [
            "lat IS NOT NULL",
            "lon IS NOT NULL",
            "ABS(lat) > 0.01",
            "ABS(lon) > 0.01",
        ]
        if "fix" in cols:
            where.append("fix >= 2")
        rows = conn.execute(
            f"""
            SELECT {", ".join(select)}
            FROM gps
            WHERE {" AND ".join(where)}
            ORDER BY ts_ns
            """
        ).fetchall()
        if not rows:
            return None
        minutes_rows = _pick_minutes(rows, speed_col)

        has_press = "press_alt" in tables
        has_jpi = "jpi_edm930" in tables
        jpi_cols = _columns(conn, "jpi_edm930") if has_jpi else []
        oat_col = "oat_c" if "oat_c" in jpi_cols else ("oat" if "oat" in jpi_cols else None)
        press_cols = _columns(conn, "press_alt") if has_press else []

        minutes: list[MinuteSample] = []
        for r in minutes_rows:
            ts_ns = int(r["ts_ns"])
            alt_m = float(r[alt_col] or 0.0) if alt_col else 0.0
            gs_kt = _speed_kt(speed_col, r[speed_col] if speed_col else None)
            sample = MinuteSample(
                ts_ns=ts_ns,
                ts=datetime.fromtimestamp(ts_ns / 1e9, tz=timezone.utc),
                lat=float(r["lat"]),
                lon=float(r["lon"]),
                alt_msl_m=alt_m,
                alt_msl_ft=alt_m * FT_PER_M,
                gs_kt=gs_kt,
            )
            if has_press:
                wanted = [
                    c
                    for c in (
                        "pressure_alt_ft",
                        "indicated_alt_ft",
                        "pressure_pa",
                        "kollsman_inhg",
                        "density_alt_ft",
                    )
                    if c in press_cols
                ]
                if wanted:
                    pr = _nearest_by_ts(conn, "press_alt", ts_ns, ", ".join(wanted))
                    if pr is not None:
                        sample.pressure_alt_ft = _optf(pr, "pressure_alt_ft")
                        sample.indicated_alt_panel_ft = _optf(pr, "indicated_alt_ft")
                        sample.pressure_pa = _optf(pr, "pressure_pa")
                        sample.kollsman_panel_inhg = _optf(pr, "kollsman_inhg")
                        sample.density_alt_ft = _optf(pr, "density_alt_ft")
            if has_jpi and oat_col:
                jr = _nearest_by_ts(conn, "jpi_edm930", ts_ns, oat_col)
                if jr is not None:
                    sample.jpi_oat_c = _optf(jr, oat_col)
            minutes.append(sample)

        return FlightTrack(
            start_ns=start_ns,
            end_ns=end_ns,
            start=datetime.fromtimestamp(start_ns / 1e9, tz=timezone.utc),
            end=datetime.fromtimestamp(end_ns / 1e9, tz=timezone.utc),
            minutes=minutes,
            has_press_alt=has_press,
            has_jpi=has_jpi,
            tables=tuple(sorted(tables)),
        )
    finally:
        conn.row_factory = prev_factory


def _optf(row: sqlite3.Row, key: str) -> float | None:
    try:
        v = row[key]
    except (IndexError, KeyError):
        return None
    if v is None:
        return None
    return float(v)
