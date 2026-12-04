"""Per-session sampling health: rates, gaps, coverage, missing sensors.

Gap / rate stats use only samples with ``ts_ns >= _session.start_time``.
Typical workflow: power the wing pod first, then enter the cabin and start
the hub — aged pod backlog before session open is expected, not link loss.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from analysis.clockalign import inspect_clock
from analysis.db import (
    CORE_CABIN,
    CORE_POD,
    connect_ro,
    gps_speed_col,
    gps_speed_to_kt,
    latest_expected_hz,
    has_location_rows,
    list_tables,
    location_predicate,
    present_locations,
    sensor_tables,
    session_start_ns,
    stream_id,
    table_columns,
    table_span,
    weather_tables,
)

# Pod (and derived) tables that commonly carry pre-session backlog.
PODISH = frozenset(
    {
        "bmp581",
        "mmc5983",
        "ms4525",
        "bq27441",
        "airspeed",
        "press_alt",
        "compass",  # may use pod mag
    }
)


@dataclass
class TableHealth:
    table: str
    rows: int = 0
    rows_pre_session: int = 0
    rows_analyzed: int = 0
    duration_h: float = 0.0
    expected_hz: float | None = None
    median_dt_ms: float | None = None
    mean_hz: float | None = None
    p99_dt_ms: float | None = None
    max_gap_s: float | None = None
    gaps_gt_1s: int = 0
    gaps_gt_thr: int = 0
    gap_threshold_ms: float = 250.0
    gap_pct: float = 0.0
    grade: str = "n/a"  # ok | warn | bad | empty


@dataclass
class SessionHealth:
    file: str
    path: str
    session_start_utc: str | None = None
    grade: str = "unknown"  # ok | warn | bad
    coverage: str = "unknown"  # full | late_start | early_end | partial | stationary
    max_gs: float | None = None
    airborne_min: float = 0.0  # minutes with gs >= 40
    pre_taxi_min: float = 0.0  # minutes before first gs >= 5
    post_land_min: float = 0.0  # minutes after last gs >= 5
    missing_core_cabin: list[str] = field(default_factory=list)
    missing_core_pod: list[str] = field(default_factory=list)
    aligned_pod_gaps_gt_1s: int = 0
    pre_session_pod_rows: int = 0
    pre_airborne_min: float = 0.0  # minutes of GPS before first gs >= 40
    post_airborne_min: float = 0.0  # minutes of GPS after last gs >= 40
    tables: list[TableHealth] = field(default_factory=list)
    weather: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def _load_ts(
    conn: sqlite3.Connection,
    table: str,
    *,
    min_ts_ns: int | None,
    max_rows: int,
    location: str | None = None,
) -> np.ndarray:
    """Load timestamps, optionally only at/after min_ts_ns."""
    pred, params = location_predicate(conn, table, location)
    if min_ts_ns is not None:
        # Count after cutoff for sampling step
        n = conn.execute(
            f'SELECT COUNT(*) FROM "{table}" WHERE ts_ns >= ?{pred}',
            (min_ts_ns, *params),
        ).fetchone()[0]
        if n == 0:
            return np.array([], dtype=np.int64)
        if n > max_rows:
            step = max(1, n // max_rows)
            # rowid % step is imperfect with WHERE; pull in chunks instead
            ts = np.array(
                [
                    r[0]
                    for r in conn.execute(
                        f'SELECT ts_ns FROM "{table}" WHERE ts_ns >= ?{pred} ORDER BY ts_ns',
                        (min_ts_ns, *params),
                    )
                ],
                dtype=np.int64,
            )
            idx = np.linspace(0, len(ts) - 1, num=min(max_rows, len(ts)), dtype=int)
            return ts[idx]
        return np.array(
            [
                r[0]
                for r in conn.execute(
                    f'SELECT ts_ns FROM "{table}" WHERE ts_ns >= ? ORDER BY ts_ns',
                    (min_ts_ns,),
                )
            ],
            dtype=np.int64,
        )

    tmin, tmax, n = table_span(conn, table)
    del tmin, tmax
    if n > max_rows:
        step = max(1, n // max_rows)
        return np.array(
            [
                r[0]
                for r in conn.execute(
                    f'SELECT ts_ns FROM "{table}" WHERE (rowid % ?) = 0{pred} ORDER BY ts_ns',
                    (step, *params),
                )
            ],
            dtype=np.int64,
        )
    return np.array(
        [r[0] for r in conn.execute(f'SELECT ts_ns FROM "{table}" WHERE 1=1{pred} ORDER BY ts_ns', params)],
        dtype=np.int64,
    )


def _table_health(
    conn: sqlite3.Connection,
    table: str,
    *,
    session_ns: int | None,
    max_rows: int = 400_000,
    location: str | None = None,
) -> TableHealth:
    th = TableHealth(table=stream_id(table, location))
    pred, params = location_predicate(conn, table, location)
    if location is None:
        tmin, tmax, n = table_span(conn, table)
    else:
        row = conn.execute(
            f'SELECT MIN(ts_ns), MAX(ts_ns), COUNT(*) FROM "{table}" WHERE 1=1{pred}',
            params,
        ).fetchone()
        if not row or not row[2]:
            tmin, tmax, n = None, None, 0
        else:
            tmin, tmax, n = row[0], row[1], int(row[2])
    th.rows = n
    weather = table.startswith("wx_")
    if n == 0 or tmin is None or tmax is None:
        # A single weather observation is still coverage; IMU tables need a span.
        if weather and n >= 1:
            th.grade = "ok"
            return th
        th.grade = "empty"
        return th
    if n < 2:
        th.grade = "ok" if weather else "empty"
        return th

    # Pre-session backlog (common for pod when powered before hub).
    if session_ns is not None:
        th.rows_pre_session = int(
            conn.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE ts_ns < ?{pred}',
                (session_ns, *params),
            ).fetchone()[0]
        )

    # Gap/rate window: from session open (hub on). Falls back to full table
    # only if _session is missing.
    analyze_from = session_ns
    ts = _load_ts(conn, table, min_ts_ns=analyze_from, max_rows=max_rows, location=location)
    th.rows_analyzed = int(len(ts)) if analyze_from is not None else n

    if len(ts) < 2:
        # All samples were pre-session (or nearly so)
        if th.rows_pre_session > 0 and th.rows_analyzed < 2:
            th.grade = "empty"
            th.duration_h = 0.0
            return th
        th.grade = "empty"
        return th

    th.duration_h = float((ts[-1] - ts[0]) / 1e9 / 3600.0)
    th.expected_hz = latest_expected_hz(conn, table)

    d = np.diff(ts) / 1e9
    th.median_dt_ms = float(np.median(d) * 1e3)
    mean_d = float(np.mean(d))
    th.mean_hz = (1.0 / mean_d) if mean_d > 0 else None
    th.p99_dt_ms = float(np.percentile(d, 99) * 1e3)
    th.max_gap_s = float(np.max(d))
    th.gaps_gt_1s = int(np.sum(d > 1.0))

    if th.expected_hz and th.expected_hz > 0:
        nominal_ms = 1000.0 / th.expected_hz
        th.gap_threshold_ms = max(3.0 * nominal_ms, 250.0)
    elif th.median_dt_ms:
        th.gap_threshold_ms = max(3.0 * th.median_dt_ms, 250.0)

    thr_s = th.gap_threshold_ms / 1000.0
    th.gaps_gt_thr = int(np.sum(d > thr_s))
    th.gap_pct = 100.0 * th.gaps_gt_thr / len(d) if len(d) else 0.0

    # Grade (1 Hz battery tolerates longer holes than IMU/baro).
    # wx_sample / wx_model are one-per-minute flight rows; METAR, TAF and FD
    # are irregular observation tables and must not be judged on IMU gaps.
    weather = table.startswith("wx_")
    periodic_wx = table in {"wx_sample", "wx_model"}
    if weather and not periodic_wx:
        th.grade = "ok"
        return th
    if periodic_wx and not th.expected_hz:
        th.expected_hz = 1.0 / 60.0
        nominal_ms = 1000.0 / th.expected_hz
        th.gap_threshold_ms = max(3.0 * nominal_ms, 250.0)
        thr_s = th.gap_threshold_ms / 1000.0
        th.gaps_gt_thr = int(np.sum(d > thr_s))
        th.gap_pct = 100.0 * th.gaps_gt_thr / len(d) if len(d) else 0.0
    slow = table in ("bq27441", "geo", "ups", "system", "clock_offsets") or periodic_wx
    bad_gap = 300.0 if slow else 60.0
    warn_gap = 30.0 if slow else 5.0
    if periodic_wx:
        # A 3-minute hole in the 1-minute series is a warn; 10 minutes is bad.
        warn_gap = 180.0
        bad_gap = 600.0
    if th.max_gap_s is not None and th.max_gap_s > bad_gap:
        th.grade = "bad"
    elif th.gap_pct > 1.0 or (th.max_gap_s is not None and th.max_gap_s > warn_gap):
        th.grade = "warn"
    else:
        th.grade = "ok"

    return th


def _gps_coverage(conn: sqlite3.Connection) -> tuple[float | None, float, float, float, str]:
    """Return max_gs, airborne_min, pre_taxi_min, post_land_min, coverage label."""
    if "gps" not in list_tables(conn):
        return None, 0.0, 0.0, 0.0, "unknown", 0.0, 0.0
    cols = table_columns(conn, "gps")
    scol = gps_speed_col(cols)
    if not scol:
        return None, 0.0, 0.0, 0.0, "unknown", 0.0, 0.0
    rows = conn.execute(
        f'SELECT ts_ns, "{scol}" FROM gps WHERE "{scol}" IS NOT NULL ORDER BY ts_ns'
    ).fetchall()
    if len(rows) < 10:
        return None, 0.0, 0.0, 0.0, "unknown", 0.0, 0.0

    ts = np.array([r[0] for r in rows], dtype=np.int64)
    gs = np.array([gps_speed_to_kt(scol, float(r[1])) for r in rows], dtype=np.float64)

    max_gs = float(np.max(gs))
    moving = gs >= 5.0
    airborne = gs >= 40.0

    def span_min(mask: np.ndarray) -> float:
        if not mask.any():
            return 0.0
        d = np.diff(ts) / 1e9
        both = mask[:-1] & mask[1:]
        return float(np.sum(d[both]) / 60.0)

    airborne_min = span_min(airborne)
    if not moving.any():
        return max_gs, 0.0, 0.0, 0.0, "stationary", 0.0, 0.0

    first_mv = int(np.argmax(moving))
    last_mv = int(len(moving) - 1 - np.argmax(moving[::-1]))
    pre = (ts[first_mv] - ts[0]) / 1e9 / 60.0
    post = (ts[-1] - ts[last_mv]) / 1e9 / 60.0

    # Coverage uses time before first / after last *airborne* sample, not the
    # last gs >= 5 kt. Taxi-in followed by a short parked shutdown used to
    # be labelled early_end even when rollout and taxi were fully recorded.
    if airborne.any():
        first_air = int(np.argmax(airborne))
        last_air = int(len(airborne) - 1 - np.argmax(airborne[::-1]))
        pre_air = (ts[first_air] - ts[0]) / 1e9 / 60.0
        post_air = (ts[-1] - ts[last_air]) / 1e9 / 60.0
    else:
        pre_air = 0.0
        post_air = 0.0

    if airborne_min >= 5:
        late = pre_air < 2
        early = post_air < 2
        if not late and not early:
            cov = "full"
        elif late and early:
            cov = "partial"
        elif late:
            cov = "late_start"
        else:
            cov = "early_end"
    elif max_gs >= 40:
        cov = "partial"
    else:
        cov = "stationary"

    return max_gs, airborne_min, pre, post, cov, pre_air, post_air


def _weather_health(conn: sqlite3.Connection) -> dict[str, Any]:
    """Cheap weather coverage summary. Not a sampling-rate grade."""
    tables = list_tables(conn)
    names = weather_tables(tables)
    if not names:
        return {
            "present": False,
            "grade": "empty",
            "coverage": "none",
            "products": {},
            "notes": ["no weather tables"],
        }
    products = {
        t: int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
        for t in names
    }
    version = None
    model = None
    try:
        if "metadata" in tables:
            for key in ("wx_version", "wx_model"):
                row = conn.execute(
                    "SELECT value FROM metadata WHERE key = ?", (key,)
                ).fetchone()
                if row and row[0] is not None:
                    if key == "wx_version":
                        version = str(row[0])
                    else:
                        model = str(row[0])
    except sqlite3.Error:
        pass

    n = int(products.get("wx_sample") or 0)
    notes: list[str] = []
    out: dict[str, Any] = {
        "present": True,
        "version": version,
        "model": model or "none",
        "n_samples": n,
        "products": products,
        "notes": notes,
        "has_altimeter": False,
        "has_surface": False,
        "has_model": int(products.get("wx_model") or 0) > 0,
        "flight_span_min": None,
        "sample_span_min": None,
        "coverage_pct": None,
        "coverage": "none",
        "grade": "empty",
    }
    if n == 0:
        notes.append("wx tables present but wx_sample is empty")
        return out

    tmin, tmax, _n = table_span(conn, "wx_sample")
    if tmin is not None and tmax is not None and tmax > tmin:
        out["sample_span_min"] = round((tmax - tmin) / 1e9 / 60.0, 1)

    if "gps" in tables:
        grow = conn.execute("SELECT MIN(ts_ns), MAX(ts_ns) FROM gps").fetchone()
        if grow and grow[0] is not None and grow[1] is not None and grow[1] > grow[0]:
            out["flight_span_min"] = round((grow[1] - grow[0]) / 1e9 / 60.0, 1)
            covered = min(tmax, grow[1]) - max(tmin, grow[0]) if tmin and tmax else 0
            out["coverage_pct"] = round(100.0 * max(covered, 0) / (grow[1] - grow[0]), 1)

    try:
        row = conn.execute(
            "SELECT "
            "SUM(CASE WHEN altimeter_inhg IS NOT NULL THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN sfc_station IS NOT NULL OR sfc_tmp_c IS NOT NULL THEN 1 ELSE 0 END) "
            "FROM wx_sample"
        ).fetchone()
        if row:
            out["has_altimeter"] = int(row[0] or 0) > 0
            out["has_surface"] = int(row[1] or 0) > 0
    except sqlite3.Error:
        pass

    if not products.get("wx_fd"):
        notes.append("no FD / winds-aloft rows")
    if not products.get("wx_metar") and not products.get("wx_asos1min"):
        notes.append("no METAR or 1-minute ASOS rows")
        out["grade"] = "warn"
        out["coverage"] = "partial"
    elif out["coverage_pct"] is not None and out["coverage_pct"] < 80:
        notes.append(f"wx_sample covers {out['coverage_pct']}% of the GPS span")
        out["grade"] = "warn"
        out["coverage"] = "partial"
    elif not out["has_altimeter"]:
        notes.append("no altimeter in wx_sample")
        out["grade"] = "warn"
        out["coverage"] = "partial"
    else:
        out["grade"] = "ok"
        out["coverage"] = "full"
    return out


def _aligned_pod_gaps(
    conn: sqlite3.Connection,
    *,
    session_ns: int | None,
    thr_s: float = 1.0,
) -> int:
    pod = [t for t in ("bmp581", "mmc5983", "ms4525") if t in list_tables(conn)]
    if len(pod) < 2:
        return 0

    def gap_centers(table: str) -> list[int]:
        loc = "pod" if table == "bmp581" else None
        pred, params = location_predicate(conn, table, loc)
        if session_ns is not None:
            ts = [
                r[0]
                for r in conn.execute(
                    f'SELECT ts_ns FROM "{table}" WHERE ts_ns >= ?{pred} ORDER BY ts_ns',
                    (session_ns, *params),
                )
            ]
        else:
            ts = [
                r[0]
                for r in conn.execute(
                    f'SELECT ts_ns FROM "{table}" WHERE 1=1{pred} ORDER BY ts_ns',
                    params,
                )
            ]
        out = []
        for i in range(1, len(ts)):
            dt = (ts[i] - ts[i - 1]) / 1e9
            if dt > thr_s:
                out.append((ts[i - 1] + ts[i]) // 2)
        return out

    primary = gap_centers(pod[0])
    if not primary:
        return 0
    others = [gap_centers(t) for t in pod[1:]]
    aligned = 0
    for c in primary:
        if all(any(abs(o - c) < 50_000_000 for o in ots) for ots in others):
            aligned += 1
    return aligned


def analyze_health(db_path: Path, *, max_rows: int = 400_000) -> SessionHealth:
    sh = SessionHealth(file=db_path.name, path=str(db_path.resolve()))
    try:
        conn = connect_ro(db_path)
    except sqlite3.Error as e:
        sh.error = str(e)
        sh.grade = "bad"
        return sh

    try:
        sess_ns = session_start_ns(conn)
        if sess_ns is not None:
            sh.session_start_utc = datetime.fromtimestamp(
                sess_ns / 1e9, tz=timezone.utc
            ).strftime("%Y-%m-%dT%H:%M:%SZ")

        all_tables = list_tables(conn)
        sensors = sensor_tables(all_tables)
        sh.missing_core_cabin = [t for t in CORE_CABIN if t not in sensors]
        def _core_pod_missing(name: str) -> bool:
            if name == "bmp581":
                return not has_location_rows(conn, "bmp581", "pod")
            return name not in sensors

        sh.missing_core_pod = [t for t in CORE_POD if _core_pod_missing(t)]

        # wx_* are excluded from sensor_tables (META_PREFIXES) so the catalog
        # does not treat them as IMU streams. They still belong in the health
        # table list, after the sensors, with 1-minute-appropriate grading.
        for t in sensors + weather_tables(all_tables):
            # Weather is a post-hoc product: grade its own timeline, not the
            # hub session-start cutoff used for pod backlog.
            window = None if t.startswith("wx_") else sess_ns
            if t == "bmp581":
                locs = present_locations(conn, t) or ["pod"]
                for loc in locs:
                    th = _table_health(
                        conn, t, session_ns=window, max_rows=max_rows, location=loc
                    )
                    sh.tables.append(th)
                    if loc == "pod":
                        sh.pre_session_pod_rows += th.rows_pre_session
                continue
            th = _table_health(conn, t, session_ns=window, max_rows=max_rows)
            sh.tables.append(th)
            if t in PODISH:
                sh.pre_session_pod_rows += th.rows_pre_session

        max_gs, air_m, pre, post, cov, pre_air, post_air = _gps_coverage(conn)
        sh.max_gs = max_gs
        sh.airborne_min = round(air_m, 1)
        sh.pre_taxi_min = round(pre, 1)
        sh.post_land_min = round(post, 1)
        sh.pre_airborne_min = round(pre_air, 1)
        sh.post_airborne_min = round(post_air, 1)
        sh.coverage = cov
        sh.weather = _weather_health(conn)

        try:
            sh.aligned_pod_gaps_gt_1s = _aligned_pod_gaps(conn, session_ns=sess_ns)
        except Exception:  # noqa: BLE001
            sh.aligned_pod_gaps_gt_1s = 0

        try:
            clock = inspect_clock(conn)
            sh.notes.extend(clock.issues)
        except Exception:  # noqa: BLE001
            pass

        # Session grade
        bad_tables = [t for t in sh.tables if t.grade == "bad"]
        warn_tables = [t for t in sh.tables if t.grade == "warn"]
        if sh.missing_core_cabin:
            sh.notes.append("missing cabin: " + ", ".join(sh.missing_core_cabin))
        if sh.missing_core_pod:
            sh.notes.append("missing pod: " + ", ".join(sh.missing_core_pod))
        if sh.aligned_pod_gaps_gt_1s:
            sh.notes.append(
                f"{sh.aligned_pod_gaps_gt_1s} aligned pod gaps >1s after session start"
            )
        if sh.pre_session_pod_rows:
            sh.notes.append(
                f"{sh.pre_session_pod_rows} pre-session pod rows (ignored for gaps)"
            )
        if cov in ("late_start", "early_end", "partial"):
            sh.notes.append(f"coverage={cov}")

        if bad_tables or len(sh.missing_core_cabin) >= 3:
            sh.grade = "bad"
        elif warn_tables or sh.missing_core_pod or cov != "full":
            sh.grade = "warn"
        else:
            sh.grade = "ok"
    except Exception as e:  # noqa: BLE001
        sh.error = str(e)
        sh.grade = "bad"
    finally:
        conn.close()
    return sh


def write_health_report(results: list[SessionHealth], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(results),
        "sessions": [r.to_json() for r in results],
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
