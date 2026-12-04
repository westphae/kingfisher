"""SQLite helpers for kingfisher flight databases."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SKIP_TABLES = frozenset(
    {
        "metadata",
        "_session",
        "sensor_attrs",
        "sqlite_sequence",
        "howgozit_log",
    }
)

# Meta / non-sample tables that are not sensor streams.
META_PREFIXES = ("hgz_", "wx_")

TABLE_DEVICE_ALIASES = {
    "icm45686_accel": "icm45686-accel",
    "icm45686_gyro": "icm45686-gyro",
}

# Canonical sensors we expect on a "full" modern session (era-dependent).
CORE_CABIN = ("gps", "icm45686_accel", "icm45686_gyro", "ahrs", "geo", "compass")
CORE_POD = ("bmp581", "mmc5983", "bq27441")
OPTIONAL_POD = ("ms4525", "airspeed")
OPTIONAL_SYS = ("system", "ups", "clock_offsets", "press_alt")


def connect_ro(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10.0)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA query_only=ON")
    return conn


def session_start_ns(conn: sqlite3.Connection) -> int | None:
    """Hub session open time from `_session.start_time` (UTC), as ns since epoch.

    Pod sensors are often powered before the cabin hub; aged UDP backlog can
    land with `ts_ns` earlier than this. Gap analysis should ignore that window.
    """
    if "_session" not in list_tables(conn):
        return None
    try:
        cols = [r[1] for r in conn.execute('PRAGMA table_info("_session")')]
        row = conn.execute("SELECT * FROM _session LIMIT 1").fetchone()
    except sqlite3.Error:
        return None
    if not row or not cols:
        return None
    m = dict(zip(cols, row))
    raw = m.get("start_time") or m.get("StartTime")
    if not raw or not isinstance(raw, str):
        return None
    try:
        # Accept ...Z or +00:00
        s = raw.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1e9)
    except ValueError:
        return None


def list_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows]


def sensor_tables(tables: list[str]) -> list[str]:
    out = []
    for t in tables:
        if t in SKIP_TABLES:
            continue
        if any(t.startswith(p) for p in META_PREFIXES):
            continue
        out.append(t)
    return out


def howgozit_tables(tables: list[str]) -> list[str]:
    return [t for t in tables if t == "howgozit_log" or t.startswith("hgz_")]


def weather_tables(tables: list[str]) -> list[str]:
    """wx_* product tables, in a stable viewer order."""
    order = (
        "wx_sample",
        "wx_model",
        "wx_metar",
        "wx_asos1min",
        "wx_taf",
        "wx_fd",
    )
    have = set(tables)
    return [t for t in order if t in have] + [t for t in tables if t.startswith("wx_") and t not in order]


def table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


# Time keys and text/id columns that are not y-axis series.
_SKIP_PLOT = frozenset({
    "ts_ns", "id", "raw", "station", "ftype", "product_id", "model", "cycle",
    "altimeter_source", "sfc_station", "fd_station", "altimeter_station",
})
_SKIP_PLOT_TYPES = frozenset({"TEXT", "BLOB", "CLOB"})


def plottable_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """Numeric columns suitable as plot series (excludes ts_ns and text)."""
    out = []
    for _cid, name, typ, *_rest in conn.execute(f'PRAGMA table_info("{table}")'):
        if name in _SKIP_PLOT or name.endswith("_unix") or name.endswith("_id"):
            continue
        if (typ or "").upper() in _SKIP_PLOT_TYPES:
            continue
        out.append(name)
    return out


def table_span(
    conn: sqlite3.Connection, table: str
) -> tuple[int | None, int | None, int]:
    """Return (min_ts_ns, max_ts_ns, count)."""
    try:
        row = conn.execute(
            f'SELECT MIN(ts_ns), MAX(ts_ns), COUNT(*) FROM "{table}"'
        ).fetchone()
    except sqlite3.Error:
        return None, None, 0
    if not row:
        return None, None, 0
    return row[0], row[1], int(row[2] or 0)


def latest_expected_hz(conn: sqlite3.Connection, table: str) -> float | None:
    if "sensor_attrs" not in list_tables(conn):
        return None
    device = TABLE_DEVICE_ALIASES.get(table, table)
    for attr in ("sampling_frequency", "default_hz"):
        row = conn.execute(
            """
            SELECT value FROM sensor_attrs
            WHERE device=? AND attr=? AND (channel='' OR channel IS NULL)
            ORDER BY ts_ns DESC LIMIT 1
            """,
            (device, attr),
        ).fetchone()
        if row:
            try:
                return float(row[0])
            except (TypeError, ValueError):
                pass
    return None


def gps_speed_col(cols: list[str]) -> str | None:
    for c in ("gs", "speed_kt", "speed", "speed_mps"):
        if c in cols:
            return c
    return None


def gps_speed_to_kt(col: str, value: float) -> float:
    """Convert a GPS speed column to knots.

    ``gs``, ``speed``, and ``speed_mps`` are metres/second. Comparing those
    raw values to a 40 kt flight threshold treats 40 m/s (78 kt) as the
    cutoff and can classify real flights as taxi-only.
    """
    if col == "speed_kt":
        return float(value)
    return float(value) * 1.943844

# --- location on shared chip tables (bmp581 at hub and pod) ---

POD_LIKE_LOCATIONS = ("pod", "", None)


def table_has_location(conn: sqlite3.Connection, table: str) -> bool:
    try:
        return "location" in table_columns(conn, table)
    except sqlite3.Error:
        return False


def location_predicate(
    conn: sqlite3.Connection, table: str, loc: str | None
) -> tuple[str, tuple]:
    """SQL fragment and params that restrict rows to ``loc``.

    Legacy tables with no location column are treated as pod. Empty or NULL
    location values are also treated as pod. ``loc=None`` means every row.
    """
    if loc is None:
        return "", ()
    loc = loc.strip().lower()
    if not table_has_location(conn, table):
        if loc in ("pod", ""):
            return "", ()
        return " AND 0", ()
    if loc in ("pod", ""):
        return " AND (location = 'pod' OR location = '' OR location IS NULL)", ()
    return " AND location = ?", (loc,)


def has_location_rows(conn: sqlite3.Connection, table: str, loc: str) -> bool:
    if table not in list_tables(conn):
        return False
    pred, params = location_predicate(conn, table, loc)
    q = f'SELECT 1 FROM "{table}" WHERE 1=1{pred} LIMIT 1'
    try:
        return conn.execute(q, params).fetchone() is not None
    except sqlite3.Error:
        return False


def stream_id(table: str, loc: str | None) -> str:
    if loc and loc not in ("", "pod"):
        return f"{table}@{loc}"
    return table


def present_locations(conn: sqlite3.Connection, table: str) -> list[str]:
    """Locations that have at least one row, as 'pod' / 'hub' / ...."""
    if table not in list_tables(conn):
        return []
    if not table_has_location(conn, table):
        return ["pod"]
    out: list[str] = []
    try:
        rows = conn.execute(f'SELECT DISTINCT location FROM "{table}"').fetchall()
    except sqlite3.Error:
        return ["pod"]
    for (raw,) in rows:
        loc = (raw or "").strip().lower()
        if loc in ("", "pod"):
            if "pod" not in out:
                out.append("pod")
        elif loc and loc not in out:
            out.append(loc)
    return out


def migrate_cabin_baro_table(conn: sqlite3.Connection) -> str:
    """Copy cabin_baro or bmp580 IIO rows into bmp581 with location=hub.

    Source tables are left in place. Intended for the 2026-12-03 polled
    session that was recorded as cabin_baro before the stream was renamed.
    """
    tables = set(list_tables(conn))
    source = None
    for name in ("cabin_baro", "bmp580"):
        if name in tables:
            source = name
            break
    if source is None:
        return "no cabin_baro or bmp580 table"
    cols = set(table_columns(conn, source))
    press = "pressure_pa" if "pressure_pa" in cols else None
    temp = "temp_c" if "temp_c" in cols else None
    if press is None:
        return f"{source}: no pressure_pa column"
    conn.execute(
        "CREATE TABLE IF NOT EXISTS bmp581 ("
        "ts_ns INTEGER NOT NULL, "
        "static_pressure_pa REAL, "
        "static_temp_c REAL, "
        "location TEXT NOT NULL DEFAULT ''"
        ")"
    )
    have = set(table_columns(conn, "bmp581"))
    for col, decl in (
        ("static_pressure_pa", "REAL"),
        ("static_temp_c", "REAL"),
        ("location", "TEXT NOT NULL DEFAULT ''"),
    ):
        if col not in have:
            conn.execute(f'ALTER TABLE bmp581 ADD COLUMN {col} {decl}')
    temp_sel = f'"{temp}"' if temp else "NULL"
    sql = (
        "INSERT INTO bmp581 (ts_ns, static_pressure_pa, static_temp_c, location) "
        f'SELECT ts_ns, "{press}", {temp_sel}, \'hub\' FROM "{source}" '
        "WHERE ts_ns IS NOT NULL "
        f'AND "{press}" IS NOT NULL '
        "AND NOT EXISTS ("
        "SELECT 1 FROM bmp581 b "
        f"WHERE b.ts_ns = \"{source}\".ts_ns AND b.location = 'hub'"
        ")"
    )
    conn.execute(sql)
    n = conn.execute("SELECT changes()").fetchone()[0]
    conn.commit()
    return f"copied {n} rows from {source} to bmp581 location=hub"
