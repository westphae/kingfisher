"""HTTP API payloads for the flight-analysis browser."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from analysis.catalog import SessionEntry, inspect_db, load_catalog
from analysis.clockalign import corrected_start_ns, inspect_clock
from analysis.wx.summary import session_weather
from analysis.db import (
    plottable_columns,
    CORE_CABIN,
    CORE_POD,
    OPTIONAL_POD,
    connect_ro,
    howgozit_tables,
    weather_tables,
    list_tables,
    sensor_tables,
    table_columns,
)
from analysis.jpi.status import chip as jpi_chip
from analysis.jpi.status import load_attempts
from analysis.sidecar import load_sidecar, sidecar_path_for


SKIP_PLOT = frozenset({"ts_ns"})
# Columns that are categorical / ids — hide from the plot picker.
SKIP_PLOT_PREFIX = ("schema_",)


def _ns_to_utc(ts_ns: int | None) -> str | None:
    if ts_ns is None:
        return None
    return datetime.fromtimestamp(ts_ns / 1e9, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def resolve_db(flights_dir: Path, name: str) -> Path:
    base = Path(name).name
    if base != name or not base.endswith(".db"):
        raise ValueError("bad file name")
    path = (flights_dir / base).resolve()
    if path.parent.resolve() != flights_dir.resolve() or not path.is_file():
        raise FileNotFoundError(base)
    return path


def _integer_pk(conn, table: str) -> str | None:
    """Name of a single INTEGER PRIMARY KEY, which SQLite aliases to rowid."""
    pks = [
        (name, typ)
        for _cid, name, typ, _notnull, _dflt, pk in conn.execute(f'PRAGMA table_info("{table}")')
        if pk
    ]
    if len(pks) == 1 and (pks[0][1] or "").upper() in {"INTEGER", "INT", ""}:
        return pks[0][0]
    return None


def _table_span_fast(conn, table: str) -> tuple[int | None, int | None, int]:
    """Return (min_ts_ns, max_ts_ns, row_count) without a full IMU scan.

    ``MAX(rowid)`` is O(1) and equals the row count when rowid is the
    usual autoincrement id. It is *not* a count when ``ts_ns`` is the
    INTEGER PRIMARY KEY (``wx_sample``): then rowid is a nanosecond
    timestamp and must not be shown as the table size.
    """
    try:
        if _integer_pk(conn, table) == "ts_ns":
            row = conn.execute(
                f'SELECT MIN(ts_ns), MAX(ts_ns), COUNT(*) FROM "{table}"'
            ).fetchone()
            if not row or not row[2]:
                return None, None, 0
            a = int(row[0]) if row[0] is not None else None
            b = int(row[1]) if row[1] is not None else None
            return a, b, int(row[2])
        n = conn.execute(f'SELECT MAX(rowid) FROM "{table}"').fetchone()[0] or 0
        if not n:
            return None, None, 0
        first = conn.execute(
            f'SELECT ts_ns FROM "{table}" ORDER BY rowid ASC LIMIT 1'
        ).fetchone()
        last = conn.execute(
            f'SELECT ts_ns FROM "{table}" ORDER BY rowid DESC LIMIT 1'
        ).fetchone()
        a = int(first[0]) if first and first[0] is not None else None
        b = int(last[0]) if last and last[0] is not None else None
        return a, b, int(n)
    except Exception:  # noqa: BLE001
        return None, None, 0


def _catalog_index(catalog_path: Path) -> dict[str, dict[str, Any]]:
    if not catalog_path.is_file():
        return {}
    try:
        cat = load_catalog(catalog_path)
    except (OSError, json.JSONDecodeError):
        return {}
    return {s["file"]: s for s in cat.get("sessions", [])}


# Per-process cache of _quick_header() results. The viewer runs as a
# long-lived service on kf-pi; reloading the session list must not reopen
# every flight DB. Keyed on the DB and sidecar stamps plus the JPI attempts
# that feed the chip, so a changed file is re-read and nothing else is.
_HEADER_CACHE: dict[str, tuple[tuple, dict[str, Any]]] = {}


def _stamp(path: Path) -> str | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return f"{st.st_mtime_ns}:{st.st_size}"


def _cached_header(path: Path, jpi_attempts: list | None) -> dict[str, Any]:
    key = (
        _stamp(path),
        _stamp(sidecar_path_for(path)),
        json.dumps(jpi_attempts or [], sort_keys=True, default=str),
    )
    hit = _HEADER_CACHE.get(path.name)
    if hit is not None and hit[0] == key and key[0] is not None:
        return dict(hit[1])
    extra = _quick_header(path, jpi_attempts)
    if key[0] is not None and "error" not in extra:
        _HEADER_CACHE[path.name] = (key, dict(extra))
    return extra


def list_sessions(flights_dir: Path, catalog_path: Path) -> list[dict[str, Any]]:
    """Merge on-disk DBs with catalog.json. New files get a cheap header.

    Headers are cached per process by file stamp, so only new or changed
    DBs are opened when the list is reloaded.
    """
    idx = _catalog_index(catalog_path)
    attempts = load_attempts(catalog_path, flights_dir)
    out: list[dict[str, Any]] = []
    for path in sorted(flights_dir.glob("*.db")):
        cached = idx.get(path.name)
        rec: dict[str, Any] = {
            "file": path.name,
            "size_mb": round(path.stat().st_size / 1e6, 2),
            "class": (cached or {}).get("class") or "unknown",
            "from_catalog": cached is not None,
        }
        if cached:
            rec.update(
                {
                    "duration_h": cached.get("duration_h"),
                    "start_utc": cached.get("start_utc"),
                    "end_utc": cached.get("end_utc"),
                    "max_gs": cached.get("max_gs"),
                    "sensors": cached.get("sensors") or [],
                    "has_pitot": cached.get("has_pitot"),
                    "notes_preview": cached.get("notes_preview") or "",
                    "tags": cached.get("tags") or [],
                    "missing_core_cabin": cached.get("missing_core_cabin") or [],
                    "missing_core_pod": cached.get("missing_core_pod") or [],
                    "takeoff_ident": cached.get("takeoff_ident"),
                    "landing_ident": cached.get("landing_ident"),
                    "takeoff_name": cached.get("takeoff_name"),
                    "landing_name": cached.get("landing_name"),
                    "route": cached.get("route"),
                }
            )
        rec.update(_cached_header(path, attempts.get(path.name, [])))
        # Prefer true session start / sidecar notes over stale catalog span.
        if rec.get("true_start_utc"):
            rec["start_utc"] = rec["true_start_utc"][:19] + "Z" if rec["true_start_utc"] else rec.get("start_utc")
        out.append(rec)
    out.sort(key=lambda r: r.get("true_start_utc") or r.get("start_utc") or r["file"], reverse=True)
    return out


def _quick_header(path: Path, jpi_attempts: list | None = None) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    sc = load_sidecar(path)
    if sc:
        extra["sidecar"] = sc.path.name
        extra["notes_preview"] = extra.get("notes_preview") or " ".join(sc.notes.split())[:200]
        if sc.overrides.get("class"):
            extra["class"] = sc.overrides["class"].strip().lower()
        if "tags" in sc.overrides:
            extra["tags"] = [t.strip() for t in sc.overrides["tags"].split(",") if t.strip()]
    try:
        conn = connect_ro(path)
    except Exception as e:  # noqa: BLE001
        extra["error"] = str(e)
        extra["jpi"] = jpi_chip(False, {}, jpi_attempts)
        return extra
    try:
        tables = list_tables(conn)
        extra["sensors"] = sensor_tables(tables)
        extra["has_pitot"] = "ms4525" in extra["sensors"] or "airspeed" in extra["sensors"]
        extra["missing_core_cabin"] = [t for t in CORE_CABIN if t not in extra["sensors"]]
        extra["missing_core_pod"] = [t for t in CORE_POD if t not in extra["sensors"]]
        if "_session" in tables:
            cols = [c[1] for c in conn.execute('PRAGMA table_info("_session")')]
            row = conn.execute("SELECT * FROM _session LIMIT 1").fetchone()
            if row:
                m = dict(zip(cols, row))
                extra["session_start"] = m.get("start_time")
                start_ns = corrected_start_ns(conn)
                if start_ns is not None:
                    extra["session_start"] = _ns_to_utc(start_ns)
                extra["aircraft"] = m.get("aircraft")
                extra["notes"] = (m.get("notes") or "")[:400]
                if extra["notes"] and not extra.get("notes_preview"):
                    extra["notes_preview"] = extra["notes"][:200]
        jpi_meta: dict[str, str] = {}
        if "metadata" in tables:
            keys = (
                "clock_true_start_utc",
                "clock_synced_at_utc",
                "clock_startup_state",
                "clock_startup_fallback",
                "jpi_edm930_captures",
                "jpi_edm930_capture_ids",
                "jpi_edm930_source",
                "jpi_edm930_flight_id",
            )
            q = ",".join("?" * len(keys))
            for k, v in conn.execute(
                f"SELECT key, value FROM metadata WHERE key IN ({q})", keys
            ):
                if k == "clock_true_start_utc":
                    extra["true_start_utc"] = v
                elif k == "clock_synced_at_utc":
                    extra["synced_at_utc"] = v
                elif k == "clock_startup_state":
                    extra["clock_state"] = v
                elif k == "clock_startup_fallback":
                    extra["clock_fallback"] = str(v).lower() == "true"
                elif str(k).startswith("jpi_edm930_"):
                    jpi_meta[k] = "" if v is None else str(v)
        extra["jpi"] = jpi_chip("jpi_edm930" in tables, jpi_meta, jpi_attempts)
        fid = str(jpi_meta.get("jpi_edm930_flight_id") or "").strip()
        if fid:
            extra["flight_id"] = fid
    except Exception as e:  # noqa: BLE001
        extra["error"] = str(e)
        extra.setdefault("jpi", jpi_chip(False, {}, jpi_attempts))
    finally:
        conn.close()
    return extra


def session_detail(path: Path) -> dict[str, Any]:
    entry: SessionEntry = inspect_db(path)
    payload = entry.to_json()
    conn = connect_ro(path)
    try:
        clock = inspect_clock(conn)
        tables = list_tables(conn)
        sensors = sensor_tables(tables)
        aligned_span = _aligned_span(conn, sensors, clock.model)
        payload["clock"] = clock.to_json()
        payload["true_start_utc"] = clock.true_start_utc
        payload["plot_t0_ns"] = aligned_span[0]
        payload["plot_t1_ns"] = aligned_span[1]
        payload["plot_t0_utc"] = _ns_to_utc(aligned_span[0])
        payload["plot_t1_utc"] = _ns_to_utc(aligned_span[1])
        if aligned_span[0] is not None and aligned_span[1] is not None:
            payload["duration_h"] = round(
                (aligned_span[1] - aligned_span[0]) / 1e9 / 3600.0, 3
            )
        payload["tables"] = []
        for t in sensors + howgozit_tables(tables) + weather_tables(tables):
            cols = table_columns(conn, t)
            if "ts_ns" not in cols:
                try:
                    n = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] or 0
                except Exception:  # noqa: BLE001
                    n = 0
                payload["tables"].append(
                    {"name": t, "rows": int(n), "columns": cols, "plot": []}
                )
                continue
            a, b, n = _table_span_fast(conn, t)
            plot_cols = plottable_columns(conn, t)
            if not plot_cols:
                plot_cols = [
                    c
                    for c in cols
                    if c not in SKIP_PLOT and not any(c.startswith(p) for p in SKIP_PLOT_PREFIX)
                ]
            payload["tables"].append(
                {
                    "name": t,
                    "rows": n,
                    "t0_utc": _ns_to_utc(a),
                    "t1_utc": _ns_to_utc(b),
                    "columns": cols,
                    "plot": plot_cols,
                    "core_cabin": t in CORE_CABIN,
                    "core_pod": t in CORE_POD,
                    "optional_pod": t in OPTIONAL_POD,
                }
            )
        if "sensor_attrs" in tables:
            payload["sensor_attrs"] = [
                {"device": d, "channel": ch, "attr": a, "value": v}
                for d, ch, a, v in conn.execute(
                    """
                    SELECT device, channel, attr, value FROM sensor_attrs
                    WHERE attr IN ('sampling_frequency', 'default_hz')
                    ORDER BY device, attr
                    """
                )
            ]
        else:
            payload["sensor_attrs"] = []
        payload["weather"] = session_weather(conn)
        if "metadata" in tables:
            row = conn.execute(
                "SELECT value FROM metadata WHERE key = 'jpi_edm930_flight_id'"
            ).fetchone()
            if row and str(row[0] or "").strip():
                payload["flight_id"] = str(row[0]).strip()
    finally:
        conn.close()
    return payload


def _aligned_span(
    conn, sensors: list[str], model
) -> tuple[int | None, int | None]:
    texpr = model.aligned_sql("ts_ns") if model is not None else "ts_ns"
    tmin = tmax = None
    prefer = [t for t in ("gps", "ahrs", "icm45686_accel", "system") if t in sensors]
    use = prefer or [t for t in sensors]
    for t in use:
        try:
            row = conn.execute(
                f'SELECT MIN({texpr}), MAX({texpr}) FROM "{t}"'
            ).fetchone()
        except Exception:  # noqa: BLE001
            continue
        if not row or row[0] is None:
            continue
        a, b = int(row[0]), int(row[1])
        tmin = a if tmin is None else min(tmin, a)
        tmax = b if tmax is None else max(tmax, b)
    return tmin, tmax
