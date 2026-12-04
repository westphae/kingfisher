"""Scan flight DBs and build a catalog JSON."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from analysis.airports import AIRPORTS_VERSION, detect_airports, route_label
from analysis.classify import SessionClass, classify
from analysis.db import (
    CORE_CABIN,
    CORE_POD,
    connect_ro,
    gps_speed_col,
    gps_speed_to_kt,
    has_location_rows,
    howgozit_tables,
    list_tables,
    sensor_tables,
    table_columns,
)
from analysis.sidecar import load_sidecar


@dataclass
class SessionEntry:
    file: str
    path: str
    size_mb: float
    class_: str
    duration_h: float = 0.0
    start_utc: str | None = None
    end_utc: str | None = None
    session_start: str | None = None
    aircraft: str | None = None
    gps_rows: int = 0
    max_gs: float | None = None
    max_gs_unit: str | None = None
    sensors: list[str] = field(default_factory=list)
    missing_core_cabin: list[str] = field(default_factory=list)
    missing_core_pod: list[str] = field(default_factory=list)
    has_pitot: bool = False
    has_system: bool = False
    has_ups: bool = False
    has_clock_offsets: bool = False
    howgozit: list[str] = field(default_factory=list)
    howgozit_rows: int = 0
    sidecar: str | None = None
    notes_preview: str = ""
    tags: list[str] = field(default_factory=list)
    takeoff_ident: str | None = None
    landing_ident: str | None = None
    takeoff_name: str | None = None
    landing_name: str | None = None
    route: str | None = None
    airports_version: int | None = None
    error: str | None = None
    stamp: str | None = None

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["class"] = d.pop("class_")
        return d


def _ns_to_utc(ts_ns: int | None) -> str | None:
    if ts_ns is None:
        return None
    return datetime.fromtimestamp(ts_ns / 1e9, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _stamp(path: Path) -> str:
    st = path.stat()
    return f"{st.st_mtime_ns}:{st.st_size}"


def _span_fast(conn: sqlite3.Connection, table: str) -> tuple[int | None, int | None, int]:
    """(first ts_ns, last ts_ns, rows) by rowid: O(1) even on a multi-GB table.

    MIN/MAX/COUNT(*) scan the whole table, which on the big soak DBs is
    gigabytes of reads; rows are inserted in time order.
    """
    try:
        n = conn.execute(f'SELECT MAX(rowid) FROM "{table}"').fetchone()[0] or 0
        if not n:
            return None, None, 0
        a = conn.execute(f'SELECT ts_ns FROM "{table}" ORDER BY rowid ASC LIMIT 1').fetchone()
        b = conn.execute(f'SELECT ts_ns FROM "{table}" ORDER BY rowid DESC LIMIT 1').fetchone()
    except sqlite3.Error:
        return None, None, 0
    first = int(a[0]) if a and a[0] is not None else None
    last = int(b[0]) if b and b[0] is not None else None
    return first, last, int(n)


def inspect_db(db_path: Path) -> SessionEntry:
    size_mb = db_path.stat().st_size / 1e6
    entry = SessionEntry(
        file=db_path.name,
        path=str(db_path.resolve()),
        size_mb=round(size_mb, 2),
        class_=SessionClass.UNKNOWN.value,
        stamp=_stamp(db_path),
    )
    sc = load_sidecar(db_path)
    if sc:
        entry.sidecar = sc.path.name
        entry.notes_preview = " ".join(sc.notes.split())[:200]
        if "tags" in sc.overrides:
            entry.tags = [t.strip() for t in sc.overrides["tags"].split(",") if t.strip()]
        for key in ("engine_dump", "weather", "flightaware"):
            if key in sc.overrides:
                entry.tags.append(f"{key}:{sc.overrides[key]}")

    try:
        conn = connect_ro(db_path)
    except sqlite3.Error as e:
        entry.error = str(e)
        entry.class_ = classify(
            size_mb=size_mb,
            duration_h=0,
            max_gs=None,
            sidecar_class=sc.overrides.get("class") if sc else None,
            tags=entry.tags,
        ).value
        return entry

    try:
        tables = list_tables(conn)
        sensors = sensor_tables(tables)
        entry.sensors = sensors
        entry.howgozit = howgozit_tables(tables)
        entry.has_pitot = "ms4525" in sensors or "airspeed" in sensors
        entry.has_system = "system" in sensors
        entry.has_ups = "ups" in sensors
        entry.has_clock_offsets = "clock_offsets" in sensors
        entry.missing_core_cabin = [t for t in CORE_CABIN if t not in sensors]
        def _core_pod_missing(name: str) -> bool:
            if name == "bmp581":
                return not has_location_rows(conn, "bmp581", "pod")
            return name not in sensors
        entry.missing_core_pod = [t for t in CORE_POD if _core_pod_missing(t)]

        if "_session" in tables:
            try:
                row = conn.execute("SELECT * FROM _session LIMIT 1").fetchone()
                cols = [c[1] for c in conn.execute('PRAGMA table_info("_session")')]
                if row and cols:
                    m = dict(zip(cols, row))
                    entry.session_start = m.get("start_time") or m.get("StartTime")
                    entry.aircraft = m.get("aircraft") or m.get("tail") or m.get("n_number")
            except sqlite3.Error:
                pass

        # Span from richest stream
        tmin = tmax = None
        for t in ("gps", "ahrs", "icm45686_accel", "bmp581", "system"):
            if t not in sensors:
                continue
            a, b, n = _span_fast(conn, t)
            if a is None:
                continue
            tmin = a if tmin is None else min(tmin, a)
            tmax = b if tmax is None else max(tmax, b)
            if t == "gps":
                entry.gps_rows = n
                cols = table_columns(conn, "gps")
                scol = gps_speed_col(cols)
                if scol and n:
                    mx = conn.execute(f'SELECT MAX("{scol}") FROM gps').fetchone()[0]
                    if mx is not None:
                        entry.max_gs = round(gps_speed_to_kt(scol, float(mx)), 2)
                        entry.max_gs_unit = "kt"

        if tmin is not None and tmax is not None:
            entry.duration_h = round((tmax - tmin) / 1e9 / 3600.0, 3)
            entry.start_utc = _ns_to_utc(tmin)
            entry.end_utc = _ns_to_utc(tmax)

        # howgozit row counts
        hgz_n = 0
        for t in entry.howgozit:
            if t == "howgozit_log":
                continue
            try:
                hgz_n += conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            except sqlite3.Error:
                pass
        entry.howgozit_rows = hgz_n

        sidecar_class = sc.overrides.get("class") if sc else None
        entry.class_ = classify(
            size_mb=size_mb,
            duration_h=entry.duration_h,
            max_gs=entry.max_gs,
            sidecar_class=sidecar_class,
            tags=entry.tags,
        ).value
        _apply_airports(entry, conn)
    except Exception as e:  # noqa: BLE001
        entry.error = str(e)
        entry.class_ = SessionClass.UNKNOWN.value
    finally:
        conn.close()
    return entry



def _apply_airports(entry: SessionEntry, conn: sqlite3.Connection) -> None:
    ends = detect_airports(conn)
    entry.takeoff_ident = ends.takeoff.lid if ends.takeoff else None
    entry.landing_ident = ends.landing.lid if ends.landing else None
    entry.takeoff_name = ends.takeoff.name if ends.takeoff else None
    entry.landing_name = ends.landing.name if ends.landing else None
    entry.route = route_label(ends)
    entry.airports_version = AIRPORTS_VERSION



def _refresh_airports_and_gs(entry: SessionEntry, conn: sqlite3.Connection) -> None:
    """Fill takeoff/landing labels without re-opening IMU tables or reclassifying.

    Class changes belong in inspect_db (new or changed DBs). A one-time
    max_gs unit correction is a separate, targeted pass so a trusted
    catalog class is not overwritten.
    """
    tables = list_tables(conn)
    if "gps" not in tables:
        entry.airports_version = AIRPORTS_VERSION
        return
    cols = table_columns(conn, "gps")
    scol = gps_speed_col(cols)
    if scol:
        mx = conn.execute(f'SELECT MAX("{scol}") FROM gps').fetchone()[0]
        if mx is not None:
            entry.max_gs = round(gps_speed_to_kt(scol, float(mx)), 2)
            entry.max_gs_unit = "kt"
    _apply_airports(entry, conn)


def needs_airport_refresh(prev: dict) -> bool:
    """Reused catalog rows from before airport labels or the max_gs unit fix."""
    if int(prev.get("airports_version") or 0) != AIRPORTS_VERSION:
        return True
    if "route" not in prev and "takeoff_ident" not in prev:
        return True
    if prev.get("max_gs") is not None and prev.get("max_gs_unit") != "kt":
        return True
    return False


def refresh_motion_classes(entries: list[SessionEntry]) -> int:
    """Reclassify from corrected knot speeds, honoring sidecar class overrides.

    Used once after the max_gs unit fix to catch flights previously stored
    as taxi_only because m/s values were compared to a 40 kt threshold.
    """
    n = 0
    for entry in entries:
        sidecar_class = None
        if entry.path:
            sc = load_sidecar(Path(entry.path))
            if sc:
                sidecar_class = sc.overrides.get("class")
        if sidecar_class:
            continue
        new = classify(
            size_mb=entry.size_mb,
            duration_h=entry.duration_h,
            max_gs=entry.max_gs,
            sidecar_class=None,
            tags=entry.tags,
        ).value
        if new != entry.class_:
            entry.class_ = new
            n += 1
    return n

def scan_flights_dir(flights_dir: Path) -> list[SessionEntry]:
    dbs = sorted(flights_dir.glob("*.db"))
    return [inspect_db(p) for p in dbs]


def update_catalog(flights_dir: Path, out_path: Path) -> tuple[list[SessionEntry], dict[str, int]]:
    """Incremental catalog: inspect only DBs that are new or changed.

    An entry is reused when its stored ``stamp`` (mtime:size) still matches
    the file. Entries from a catalog written before stamps existed are
    reused when the file is not newer than that catalog. Entries for
    deleted DBs are dropped. A session the recorder still has open is not
    inspected (its gps table grows all day and MAX(speed) scans it); it
    keeps any previous entry and is classified once it goes quiet.
    Returns the entries and a small stats dict.
    """
    from analysis.jpi.auto import _live_names

    flights_dir = Path(flights_dir)
    out_path = Path(out_path)
    old: dict[str, dict[str, Any]] = {}
    generated = None
    if out_path.is_file():
        try:
            cat = load_catalog(out_path)
            old = {s["file"]: s for s in cat.get("sessions", []) if s.get("file")}
            generated = cat.get("generated_utc")
        except (OSError, json.JSONDecodeError, KeyError, TypeError):
            old = {}
    gen_ts = None
    if generated:
        try:
            gen_ts = datetime.strptime(generated, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            gen_ts = None
    entries: list[SessionEntry] = []
    stats = {"n_dbs": 0, "n_inspected": 0, "n_reused": 0, "n_airports": 0, "n_live": 0}
    paths = sorted(flights_dir.glob("*.db"))
    live = _live_names(paths)
    for path in paths:
        stats["n_dbs"] += 1
        try:
            st = path.stat()
        except OSError:
            continue
        stamp = f"{st.st_mtime_ns}:{st.st_size}"
        prev = old.get(path.name)
        reuse = prev is not None and (
            prev.get("stamp") == stamp
            or (not prev.get("stamp") and gen_ts is not None and st.st_mtime <= gen_ts)
        )
        if reuse and not (needs_airport_refresh(prev) and path.name not in live):
            entries.append(_entry_from_json(prev, stamp))
            stats["n_reused"] += 1
            continue
        if reuse and needs_airport_refresh(prev) and path.name not in live:
            # Stamp matches, but airport labels / kt conversion need a cheap
            # GPS pass. Avoid a full IMU inspect.
            entry = _entry_from_json(prev, stamp)
            try:
                conn = connect_ro(path)
                try:
                    _refresh_airports_and_gs(entry, conn)
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
            entries.append(entry)
            stats["n_airports"] += 1
            continue
        if path.name in live:
            stats["n_live"] += 1
            if prev is not None:
                # Keep the old stamp so it is inspected once it is finished.
                entries.append(_entry_from_json(prev, prev.get("stamp") or "live"))
            continue
        entries.append(inspect_db(path))
        stats["n_inspected"] += 1
    return entries, stats


def _entry_from_json(d: dict[str, Any], stamp: str) -> SessionEntry:
    names = {f for f in SessionEntry.__dataclass_fields__}
    kw = {k: v for k, v in d.items() if k in names}
    kw["class_"] = d.get("class") or SessionClass.UNKNOWN.value
    kw["stamp"] = stamp
    return SessionEntry(**kw)


def write_catalog(entries: list[SessionEntry], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(entries),
        "by_class": {},
        "sessions": [e.to_json() for e in entries],
    }
    for e in entries:
        payload["by_class"][e.class_] = payload["by_class"].get(e.class_, 0) + 1
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(out_path)


def load_catalog(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
