"""Group JPI captures into actual flights across Kingfisher recordings.

A recording can hold several EDM flights when Kingfisher is left running,
and one EDM flight can land in two recordings when the Pi stops mid-flight
and the same capture is merged into both databases. Scoring is one review
per capture, using Kingfisher series from every recording that holds it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from analysis.engine.cache import db_stamp
from analysis.engine.trace import capture_ids, from_connection


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def index_captures(paths: list[Path]) -> dict[str, list[Path]]:
    """``capture_id`` → DB paths that hold it. Metadata only."""
    groups: dict[str, list[Path]] = {}
    for path in paths:
        try:
            conn = _connect(path)
        except sqlite3.Error:
            continue
        try:
            ids = capture_ids(conn)
        except sqlite3.Error:
            ids = []
        finally:
            conn.close()
        for cid in ids:
            groups.setdefault(cid, []).append(path)
    for cid, members in groups.items():
        members.sort(key=lambda p: p.name)
        groups[cid] = members
    return groups


def group_stamp(paths: list[Path]) -> str:
    return "|".join(f"{p.name}:{db_stamp(p)}" for p in sorted(paths, key=lambda p: p.name))


def load_flight_trace(paths: list[Path], capture_id: str):
    """Engine trace for one capture, Kingfisher series from every covering DB.

    The JPI rows come from the recording whose clock-corrected capture
    starts first, so a 1 s alignment difference between two copies does
    not stretch the timeline. Altitude, groundspeed, and IAS are merged
    from every recording after each one's ``clock_offsets`` correction.
    """
    opened: list[tuple[Path, sqlite3.Connection]] = []
    try:
        for path in paths:
            opened.append((path, _connect(path)))
        holders = []
        for path, conn in opened:
            tr = from_connection(conn, path.name, capture_id=capture_id)
            if tr is not None and tr.n:
                holders.append((path, conn, tr))
        if not holders:
            return None
        holders.sort(key=lambda item: float(item[2].t[0]))
        primary_path, primary_conn, _primary = holders[0]
        kingfisher = [(path.name, conn) for path, conn, _tr in holders]
        return from_connection(
            primary_conn,
            primary_path.name,
            capture_id=capture_id,
            kingfisher=kingfisher,
        )
    finally:
        for _path, conn in opened:
            conn.close()


def flights_for_db(path: Path, siblings: list[Path] | None = None) -> list[tuple[str, list[Path]]]:
    """Captures in ``path``, each with every sibling DB that also holds it."""
    path = Path(path)
    pool = [path]
    if siblings:
        for other in siblings:
            other = Path(other)
            if other != path and other not in pool:
                pool.append(other)
    groups = index_captures(pool)
    try:
        conn = _connect(path)
        try:
            mine = capture_ids(conn)
        finally:
            conn.close()
    except sqlite3.Error:
        mine = []
    out = []
    for cid in mine:
        members = groups.get(cid) or [path]
        out.append((cid, members))
    return out
