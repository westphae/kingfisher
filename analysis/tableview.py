"""Paginated table reads and nearest-row lookups for the analysis viewer."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from analysis.db import list_tables, table_columns
from analysis.series import _ident

# Default / cap for one page. IMU tables can have hundreds of thousands of rows.
DEFAULT_LIMIT = 100
MAX_LIMIT = 500

# Text and time fields to highlight in the plot cursor readout.
CURSOR_TEXT_COLS = (
    "station",
    "sfc_station",
    "altimeter_station",
    "fd_station",
    "raw",
    "ftype",
    "model",
    "cycle",
    "altimeter_source",
    "product_id",
)
CURSOR_UNIX_COLS = (
    "valid_unix",
    "issued_unix",
    "fx_valid_unix",
    "fx_end_unix",
    "obtime_unix",
    "model_valid_unix",
)


def _utc(ts: float | int | None, *, ns: bool = False) -> str | None:
    if ts is None:
        return None
    try:
        sec = float(ts) / 1e9 if ns else float(ts)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def query_rows(
    conn: sqlite3.Connection,
    table: str,
    *,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    seek_ns: int | None = None,
    order: str = "asc",
) -> dict[str, Any]:
    """Return one page of rows, ordered by ts_ns when that column exists.

    ``seek_ns`` jumps to the page that contains that timestamp (still a
    LIMIT/OFFSET query on the ts_ns index). Total is ``COUNT(*)``.
    """
    table = _ident(table)
    have = list_tables(conn)
    if table not in have:
        raise ValueError(f"no table {table}")
    cols = table_columns(conn, table)
    if not cols:
        raise ValueError(f"no table {table}")
    limit = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))
    desc = str(order).lower() in {"desc", "descending", "-"}
    has_ts = "ts_ns" in cols
    total = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    if seek_ns is not None and has_ts and total:
        n_before = int(
            conn.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE ts_ns < ?', (int(seek_ns),)
            ).fetchone()[0]
        )
        if desc:
            n_before = max(total - n_before - 1, 0)
        offset = (n_before // limit) * limit
    order_sql = ""
    if has_ts:
        order_sql = f'ORDER BY ts_ns {"DESC" if desc else "ASC"}'
    elif "id" in cols:
        order_sql = f'ORDER BY id {"DESC" if desc else "ASC"}'
    col_sql = ", ".join(f'"{c}"' for c in cols)
    rows = conn.execute(
        f'SELECT {col_sql} FROM "{table}" {order_sql} LIMIT ? OFFSET ?',
        (limit, offset),
    ).fetchall()
    out_rows = []
    for raw in rows:
        rec = {c: _jsonish(v) for c, v in zip(cols, raw)}
        if "ts_ns" in rec and rec["ts_ns"] is not None:
            rec["ts_utc"] = _utc(rec["ts_ns"], ns=True)
        for ucol in CURSOR_UNIX_COLS:
            if ucol in rec and rec[ucol] is not None:
                rec[f"{ucol}_utc"] = _utc(rec[ucol])
        out_rows.append(rec)
    return {
        "table": table,
        "columns": cols,
        "rows": out_rows,
        "offset": offset,
        "limit": limit,
        "total": total,
        "order": "desc" if desc else "asc",
        "has_ts_ns": has_ts,
    }


def nearest_rows(
    conn: sqlite3.Connection,
    tables: list[str],
    t_ns: int,
) -> dict[str, Any]:
    """Nearest row by ts_ns for each table, plus formatted text/time fields."""
    have = set(list_tables(conn))
    items: list[dict[str, Any]] = []
    for raw_name in tables:
        try:
            table = _ident(raw_name)
        except ValueError:
            continue
        if table not in have:
            continue
        cols = table_columns(conn, table)
        if "ts_ns" not in cols:
            continue
        col_sql = ", ".join(f'"{c}"' for c in cols)
        before = conn.execute(
            f'SELECT {col_sql} FROM "{table}" WHERE ts_ns <= ? ORDER BY ts_ns DESC LIMIT 1',
            (t_ns,),
        ).fetchone()
        after = conn.execute(
            f'SELECT {col_sql} FROM "{table}" WHERE ts_ns >= ? ORDER BY ts_ns ASC LIMIT 1',
            (t_ns,),
        ).fetchone()
        pick = None
        if before and after:
            pick = before if abs(before[cols.index("ts_ns")] - t_ns) <= abs(after[cols.index("ts_ns")] - t_ns) else after
        else:
            pick = before or after
        if pick is None:
            items.append({"table": table, "row": None})
            continue
        rec = {c: _jsonish(v) for c, v in zip(cols, pick)}
        display: list[tuple[str, str]] = []
        if rec.get("ts_ns") is not None:
            rec["ts_utc"] = _utc(rec["ts_ns"], ns=True)
        for ucol in CURSOR_UNIX_COLS:
            if rec.get(ucol) is not None:
                rec[f"{ucol}_utc"] = _utc(rec[ucol])
        # Observation / issue time, distinct from the row's ts_ns (flight or
        # already-valid wall clock). Prefer the product's own valid/issued time.
        obs_label, obs_utc = _observation_time(table, rec)
        if obs_utc:
            display.append((obs_label, obs_utc))
        for col in CURSOR_TEXT_COLS:
            val = rec.get(col)
            if val is not None and str(val).strip() != "":
                display.append((col, str(val)))
        items.append({"table": table, "row": rec, "display": display})
    return {"t_ns": t_ns, "t_utc": _utc(t_ns, ns=True), "tables": items}


def _observation_time(table: str, rec: dict[str, Any]) -> tuple[str, str | None]:
    if table == "wx_taf":
        if rec.get("issued_unix_utc"):
            return "issued", rec["issued_unix_utc"]
        if rec.get("fx_valid_unix_utc"):
            return "forecast valid", rec["fx_valid_unix_utc"]
    if table == "wx_fd":
        if rec.get("obtime_unix_utc"):
            return "observation", rec["obtime_unix_utc"]
        if rec.get("valid_unix_utc"):
            return "valid", rec["valid_unix_utc"]
    if table in {"wx_metar", "wx_asos1min"}:
        if rec.get("valid_unix_utc"):
            return "observation", rec["valid_unix_utc"]
    if rec.get("valid_unix_utc"):
        return "valid", rec["valid_unix_utc"]
    if rec.get("ts_utc"):
        return "time", rec["ts_utc"]
    return "time", None


def _jsonish(v: Any) -> Any:
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return v
