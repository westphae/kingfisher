"""Light weather summary for the analysis viewer. No heavy scans."""

from __future__ import annotations

import sqlite3
from typing import Any

from analysis.wx.const import FT_PER_M


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def _meta(conn: sqlite3.Connection, key: str) -> str | None:
    try:
        row = conn.execute(
            "SELECT value FROM metadata WHERE key = ?", (key,)
        ).fetchone()
    except sqlite3.DatabaseError:
        return None
    return None if row is None else str(row[0])


def _row_dict(conn: sqlite3.Connection, sql: str, args=()) -> dict[str, Any] | None:
    conn.row_factory = sqlite3.Row
    row = conn.execute(sql, args).fetchone()
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def session_weather(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """Return a compact weather summary, or None if this DB has no wx_*."""
    if "wx_sample" not in _tables(conn):
        return None
    n = conn.execute("SELECT COUNT(*) FROM wx_sample").fetchone()[0]
    if not n:
        return {
            "version": _meta(conn, "wx_version"),
            "n_samples": 0,
            "model": _meta(conn, "wx_model") or "none",
        }
    first = _row_dict(conn, "SELECT * FROM wx_sample ORDER BY ts_ns ASC LIMIT 1")
    last = _row_dict(conn, "SELECT * FROM wx_sample ORDER BY ts_ns DESC LIMIT 1")
    # Cruise = minute with the highest GPS altitude.
    cruise = _row_dict(conn, "SELECT * FROM wx_sample ORDER BY alt_msl_ft DESC LIMIT 1")
    return {
        "version": _meta(conn, "wx_version"),
        "updated": _meta(conn, "wx_updated"),
        "model": _meta(conn, "wx_model") or "none",
        "notes": _meta(conn, "wx_notes"),
        "n_samples": int(n),
        "takeoff": _surface_view(first),
        "landing": _surface_view(last),
        "cruise": _aloft_view(cruise),
    }


def _fmt_wind(dir_deg, kt, gust=None) -> str | None:
    if kt is None:
        return None
    if dir_deg is None:
        base = f"{kt:.0f} kt"
    else:
        base = f"{dir_deg:.0f}°/{kt:.0f} kt"
    if gust is not None and gust > kt:
        base += f" G{gust:.0f}"
    return base


def _surface_view(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "ts_ns": row.get("ts_ns"),
        "station": row.get("sfc_station") or row.get("altimeter_station"),
        "station_km": row.get("sfc_station_km") or row.get("altimeter_station_km"),
        "altimeter_inhg": row.get("altimeter_inhg"),
        "altimeter_source": row.get("altimeter_source"),
        "tmp_c": row.get("sfc_tmp_c"),
        "wind": _fmt_wind(row.get("sfc_wind_dir_deg"), row.get("sfc_wind_kt"), row.get("sfc_gust_kt")),
        "wind_dir_deg": row.get("sfc_wind_dir_deg"),
        "wind_kt": row.get("sfc_wind_kt"),
        "gust_kt": row.get("sfc_gust_kt"),
        "field_density_alt_ft": row.get("field_density_alt_ft"),
        "alt_msl_ft": row.get("alt_msl_ft"),
    }


def _aloft_view(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "ts_ns": row.get("ts_ns"),
        "alt_msl_ft": row.get("alt_msl_ft"),
        "altimeter_inhg": row.get("altimeter_inhg"),
        "altimeter_source": row.get("altimeter_source"),
        "altimeter_station": row.get("altimeter_station"),
        "altimeter_station_km": row.get("altimeter_station_km"),
        "jpi_oat_c": row.get("jpi_oat_c"),
        "jpi_isa_dev_c": row.get("jpi_isa_dev_c"),
        "model": row.get("model"),
        "model_tmp_c": row.get("model_tmp_c"),
        "model_isa_dev_c": row.get("model_isa_dev_c"),
        "model_wind": _fmt_wind(row.get("model_wind_dir_deg"), row.get("model_wind_kt")),
        "model_wind_dir_deg": row.get("model_wind_dir_deg"),
        "model_wind_kt": row.get("model_wind_kt"),
        "model_level_mb": row.get("model_level_mb"),
        "model_hgt_m": row.get("model_hgt_m"),
        "model_press_alt_ft": row.get("model_press_alt_ft"),
        "gps_minus_model_hgt_ft": row.get("gps_minus_model_hgt_ft"),
        "gps_minus_model_palt_ft": row.get("gps_minus_model_palt_ft"),
        "gps_minus_baro_ft": row.get("gps_minus_baro_ft"),
        "indicated_alt_wx_ft": row.get("indicated_alt_wx_ft"),
        "fd_station": row.get("fd_station"),
        "fd_level_ft": row.get("fd_level_ft"),
        "fd_tmp_c": row.get("fd_tmp_c"),
        "fd_wind": _fmt_wind(row.get("fd_wind_dir_deg"), row.get("fd_wind_kt")),
    }


# Silence unused import if a caller wants feet conversion later.
_ = FT_PER_M
