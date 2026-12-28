"""One flight of engine samples on a single time base.

A Kingfisher flight uses ``jpi_edm930`` for the engine and borrows altitude
from ``press_alt`` when that table exists, otherwise ``gps.alt_msl``. IAS
comes from ``airspeed.ias_kt``. A raw EDM-930 download has no IAS and, on
this airplane, no altitude. Groundspeed can still be derived from the
monitor's own lat/lon so taxi versus airborne still splits.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

import numpy as np

from analysis.clockalign import load_clock
from analysis.engine.stats import haversine_m
from analysis.jpi.clock import align_jpi_stamps
from analysis.jpi.parse import Flight

_M_TO_FT = 3.280839895
_MPS_TO_KT = 1.9438444924406
_SERIES_TABLE = "jpi_edm930"
# A gap longer than this is a separate engine run (fuel stop, EDM reset).
CAPTURE_GAP_S = 90.0


@dataclass
class Trace:
    session: str
    source: str  # "db" or "jpi"
    t: np.ndarray  # unix seconds
    t_ns: np.ndarray
    rpm: np.ndarray
    map_inhg: np.ndarray
    ff: np.ndarray
    tit: np.ndarray
    oil_temp_f: np.ndarray
    oil_press: np.ndarray
    oat_c: np.ndarray
    egt: np.ndarray  # (n, 6) °F
    cht: np.ndarray  # (n, 6) °F
    alt_ft: np.ndarray | None
    alt_source: str | None
    ias_kt: np.ndarray | None
    ias_note: str
    gs_kt: np.ndarray | None
    gs_source: str | None
    hp_pct: np.ndarray | None
    series_table: str = _SERIES_TABLE
    jpi_flight_id: int | None = None
    capture_id: np.ndarray | None = None
    segment: np.ndarray | None = None
    # EDM fuel pressure, psi. None when the download did not record it.
    fp: np.ndarray | None = None
    # True when ``t`` / ``t_ns`` are already on the final wall clock.
    clock_aligned: bool = False
    # Clock-corrected flight start, ISO-8601 UTC, used as the review key.
    flight_start: str | None = None
    # Kingfisher recordings that contributed series to this trace.
    sessions: tuple[str, ...] = ()

    def slice(self, idx: np.ndarray) -> "Trace":
        """Rows of one capture, for phase logic that must not cross a gap."""

        def cut(arr):
            if arr is None:
                return None
            return np.asarray(arr)[idx]

        cap = None if self.capture_id is None else self.capture_id[idx]
        return from_columns(
            session=self.session,
            source=self.source,
            t=self.t[idx],
            t_ns=self.t_ns[idx],
            rpm=self.rpm[idx],
            map_inhg=self.map_inhg[idx],
            ff=self.ff[idx],
            tit=self.tit[idx],
            oil_temp_f=self.oil_temp_f[idx],
            oil_press=self.oil_press[idx],
            oat_c=self.oat_c[idx],
            egt=self.egt[idx],
            cht=self.cht[idx],
            alt_ft=cut(self.alt_ft),
            alt_source=self.alt_source,
            ias_kt=cut(self.ias_kt),
            gs_kt=cut(self.gs_kt),
            gs_source=self.gs_source,
            hp_pct=cut(self.hp_pct),
            jpi_flight_id=self.jpi_flight_id,
            capture_id=cap,
            fp=cut(self.fp),
            clock_aligned=self.clock_aligned,
            flight_start=self.flight_start,
            sessions=self.sessions,
        )

    @property
    def n(self) -> int:
        return int(self.t.size)

    @property
    def dt_s(self) -> float:
        if self.n < 2:
            return 2.0
        d = np.diff(self.t)
        d = d[np.isfinite(d) & (d > 0) & (d < 30)]
        if d.size == 0:
            return 2.0
        return float(np.median(d))

    @property
    def ias_usable(self) -> bool:
        return self.ias_note == "ok"


def _col(rows: list, idx: int) -> np.ndarray:
    out = np.empty(len(rows), dtype=np.float64)
    for i, row in enumerate(rows):
        v = row[idx]
        out[i] = np.nan if v is None else float(v)
    return out


def _f_or_c(rows, names: list[str], idx_of: dict[str, int]) -> np.ndarray:
    """Prefer °F. Convert a °C column when that is all the download stored."""
    n = len(rows)
    if any(name.endswith("_f") and name in idx_of for name in names):
        for name in names:
            if name.endswith("_f") and name in idx_of:
                return _col(rows, idx_of[name])
    for name in names:
        if name.endswith("_c") and name in idx_of:
            c = _col(rows, idx_of[name])
            return c * 9.0 / 5.0 + 32.0
    return np.full(n, np.nan)


def _oat_c(rows, idx_of: dict[str, int]) -> np.ndarray:
    n = len(rows)
    if "oat_c" in idx_of:
        return _col(rows, idx_of["oat_c"])
    if "oat_f" in idx_of:
        f = _col(rows, idx_of["oat_f"])
        return (f - 32.0) * 5.0 / 9.0
    return np.full(n, np.nan)


def _bank(rows, idx_of: dict[str, int], stem: str) -> np.ndarray:
    n = len(rows)
    out = np.full((n, 6), np.nan)
    for cyl in range(1, 7):
        f_name = f"{stem}{cyl}_f"
        c_name = f"{stem}{cyl}_c"
        if f_name in idx_of:
            out[:, cyl - 1] = _col(rows, idx_of[f_name])
        elif c_name in idx_of:
            out[:, cyl - 1] = _col(rows, idx_of[c_name]) * 9.0 / 5.0 + 32.0
    return out


def _gs_from_track(t: np.ndarray, lat: np.ndarray, lon: np.ndarray) -> np.ndarray | None:
    finite = np.flatnonzero(np.isfinite(lat) & np.isfinite(lon))
    if finite.size < 2:
        return None
    gs = np.full(t.size, np.nan)
    prev = int(finite[0])
    moved = False
    for i in finite[1:]:
        i = int(i)
        if abs(lat[i] - lat[prev]) < 1e-7 and abs(lon[i] - lon[prev]) < 1e-7:
            continue
        dt = float(t[i] - t[prev])
        if dt <= 0 or dt > 90:
            prev = i
            continue
        dist = haversine_m(float(lat[prev]), float(lon[prev]), float(lat[i]), float(lon[i]))
        kt = (dist / dt) * _MPS_TO_KT
        if kt > 250:
            prev = i
            continue
        gs[prev : i + 1] = kt
        prev = i
        moved = True
    return gs if moved else None


def _ias_note(ias: np.ndarray | None, gs: np.ndarray | None) -> str:
    """Whole-trace IAS quality. Climb scoring still judges each segment."""
    if ias is None:
        return "missing"
    finite = ias[np.isfinite(ias)]
    if finite.size < 30:
        return "missing"
    if float(np.nanmedian(finite)) < 20.0 and float(np.nanpercentile(finite, 95)) < 40.0:
        return "missing"
    if float(np.percentile(ias[np.isfinite(ias) & (ias > 0)], 95)) >= 200.0:
        return "saturated"
    jumps = np.abs(np.diff(ias))
    jumps = jumps[np.isfinite(jumps)]
    if jumps.size >= 20 and float(np.percentile(jumps, 95)) >= 25.0:
        return "erratic"
    if gs is not None:
        both = np.isfinite(ias) & np.isfinite(gs) & (gs > 60.0)
        if int(both.sum()) > 30:
            gap = ias[both] - gs[both]
            med = float(np.median(gap))
            if med > 40.0 or med < -40.0:
                return "inconsistent with groundspeed"
    return "ok"


def ias_segment_usable(
    ias: np.ndarray | None,
    gs: np.ndarray | None,
    i0: int,
    i1: int,
    *,
    gs_gap_kt: float = 40.0,
    jump_kt: float = 25.0,
    near_zero_kt: float = 40.0,
    sat_kt: float = 200.0,
) -> tuple[bool, str]:
    """Whether IAS on ``[i0, i1)`` can score a climb. One bad stretch stays local."""
    if ias is None:
        return False, "no IAS column"
    sl = slice(i0, i1)
    ia = np.asarray(ias[sl], dtype=np.float64)
    finite = ia[np.isfinite(ia)]
    if finite.size < 5:
        return False, "no IAS"
    if float(np.median(finite)) < near_zero_kt:
        return False, "IAS near zero"
    if float(np.percentile(finite, 95)) >= sat_kt:
        return False, "saturated"
    jumps = np.abs(np.diff(ia))
    jumps = jumps[np.isfinite(jumps)]
    if jumps.size >= 4 and (float(np.max(jumps)) >= jump_kt * 2 or float(np.percentile(jumps, 90)) >= jump_kt):
        return False, "erratic IAS"
    if gs is not None:
        g = np.asarray(gs[sl], dtype=np.float64)
        both = np.isfinite(ia) & np.isfinite(g) & (g > 60.0) & (ia > 20.0)
        if int(both.sum()) >= 5:
            gap = float(np.median(ia[both] - g[both]))
            if abs(gap) > gs_gap_kt:
                return False, "inconsistent with groundspeed"
    return True, "ok"


def _empty_like(n: int) -> dict:
    return {
        "rpm": np.full(n, np.nan),
        "map": np.full(n, np.nan),
        "ff": np.full(n, np.nan),
        "tit": np.full(n, np.nan),
        "oil_t": np.full(n, np.nan),
        "oil_p": np.full(n, np.nan),
        "oat": np.full(n, np.nan),
        "egt": np.full((n, 6), np.nan),
        "cht": np.full((n, 6), np.nan),
        "hp": np.full(n, np.nan),
    }


def from_columns(
    *,
    session: str,
    source: str,
    t: np.ndarray,
    t_ns: np.ndarray,
    rpm,
    map_inhg,
    ff,
    tit,
    oil_temp_f,
    oil_press,
    oat_c,
    egt,
    cht,
    alt_ft,
    alt_source,
    ias_kt,
    gs_kt,
    gs_source,
    hp_pct,
    jpi_flight_id: int | None = None,
    capture_id: np.ndarray | None = None,
    fp=None,
    clock_aligned: bool = False,
    flight_start: str | None = None,
    sessions: tuple[str, ...] | list[str] = (),
) -> Trace:
    ias = None if ias_kt is None else np.asarray(ias_kt, dtype=np.float64)
    gs = None if gs_kt is None else np.asarray(gs_kt, dtype=np.float64)
    return Trace(
        session=session,
        source=source,
        t=np.asarray(t, dtype=np.float64),
        t_ns=np.asarray(t_ns, dtype=np.int64),
        rpm=np.asarray(rpm, dtype=np.float64),
        map_inhg=np.asarray(map_inhg, dtype=np.float64),
        ff=np.asarray(ff, dtype=np.float64),
        tit=np.asarray(tit, dtype=np.float64),
        oil_temp_f=np.asarray(oil_temp_f, dtype=np.float64),
        oil_press=np.asarray(oil_press, dtype=np.float64),
        oat_c=np.asarray(oat_c, dtype=np.float64),
        egt=np.asarray(egt, dtype=np.float64),
        cht=np.asarray(cht, dtype=np.float64),
        alt_ft=None if alt_ft is None else np.asarray(alt_ft, dtype=np.float64),
        alt_source=alt_source,
        ias_kt=ias,
        ias_note=_ias_note(ias, gs),
        gs_kt=gs,
        gs_source=gs_source,
        hp_pct=None if hp_pct is None else np.asarray(hp_pct, dtype=np.float64),
        jpi_flight_id=jpi_flight_id,
        capture_id=None if capture_id is None else np.asarray(capture_id, dtype=object),
        segment=segment_ids(np.asarray(t, dtype=np.float64), None if capture_id is None else np.asarray(capture_id, dtype=object)),
        fp=_usable(fp),
        clock_aligned=clock_aligned,
        flight_start=flight_start,
        sessions=tuple(sessions),
    )


def _usable(arr) -> np.ndarray | None:
    if arr is None:
        return None
    out = np.asarray(arr, dtype=np.float64)
    return out if np.isfinite(out).any() else None


def segment_parts(segment: np.ndarray | None) -> list[np.ndarray] | None:
    """Index arrays for each engine run, or None when the trace is one run."""
    if segment is None or int(segment.size) == 0 or int(np.max(segment)) == 0:
        return None
    return [np.flatnonzero(segment == seg_id) for seg_id in range(int(np.max(segment)) + 1)]


def segment_ids(t: np.ndarray, capture_id: np.ndarray | None) -> np.ndarray:
    """0, 1, 2, … splitting on a capture change or a gap longer than ``CAPTURE_GAP_S``."""
    n = int(t.size)
    seg = np.zeros(n, dtype=np.int32)
    for i in range(1, n):
        split = float(t[i] - t[i - 1]) > CAPTURE_GAP_S
        if capture_id is not None and capture_id[i] != capture_id[i - 1]:
            split = True
        seg[i] = seg[i - 1] + (1 if split else 0)
    return seg


def _interp(t_src: np.ndarray, y: np.ndarray, t_dst: np.ndarray) -> np.ndarray:
    ok = np.isfinite(t_src) & np.isfinite(y)
    if int(ok.sum()) < 2:
        return np.full(t_dst.size, np.nan)
    return np.interp(t_dst, t_src[ok], y[ok], left=np.nan, right=np.nan)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def _align_rows(model, rows: list) -> list:
    if model is None or not model.needs_align or not rows:
        return rows
    aligned = []
    for row in rows:
        aligned.append((int(model.align_ts_ns(int(row[0]))),) + tuple(row[1:]))
    aligned.sort(key=lambda r: r[0])
    return aligned


def _merge_series(parts: list[list]) -> list:
    rows = [row for part in parts for row in part]
    rows.sort(key=lambda r: r[0])
    return rows


def _iso_utc(ts_ns: int) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(ts_ns / 1e9, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def capture_ids(conn: sqlite3.Connection) -> list[str]:
    """Capture ids in this DB, from metadata when present, else the table."""
    if _table_exists(conn, "metadata"):
        row = conn.execute(
            "SELECT value FROM metadata WHERE key='jpi_edm930_capture_ids'"
        ).fetchone()
        if row and row[0]:
            ids = [part for part in str(row[0]).split(",") if part]
            if ids:
                return ids
    if not _table_exists(conn, _SERIES_TABLE):
        return []
    cols = _columns(conn, _SERIES_TABLE)
    if "capture_id" not in cols:
        n = conn.execute(f'SELECT COUNT(*) FROM "{_SERIES_TABLE}"').fetchone()[0]
        return ["jpi"] if n else []
    return [
        str(r[0])
        for r in conn.execute(
            f'SELECT DISTINCT capture_id FROM "{_SERIES_TABLE}" '
            "WHERE capture_id IS NOT NULL AND capture_id != '' ORDER BY 1"
        )
    ]


def from_connection(
    conn: sqlite3.Connection,
    session: str,
    *,
    capture_id: str | None = None,
    kingfisher: list[tuple[str, sqlite3.Connection]] | None = None,
) -> Trace | None:
    if not _table_exists(conn, _SERIES_TABLE):
        return None
    cols = _columns(conn, _SERIES_TABLE)
    if "ts_ns" not in cols:
        return None
    wanted = [
        "ts_ns",
        "jpi_time",
        "rpm",
        "map_inhg",
        "fuel_flow_gph",
        "tit1_f",
        "tit1_c",
        "oil_temp_f",
        "oil_temp_c",
        "oil_press_psi",
        "fuel_press_psi",
        "oat_c",
        "oat_f",
        "hp_pct",
        "lat_deg",
        "lon_deg",
    ]
    for cyl in range(1, 7):
        wanted.extend([f"egt{cyl}_f", f"egt{cyl}_c", f"cht{cyl}_f", f"cht{cyl}_c"])
    select = [c for c in wanted if c in cols]
    if "rpm" not in select:
        return None
    if "capture_id" in cols:
        select.append("capture_id")
    sql = f'SELECT {", ".join(select)} FROM "{_SERIES_TABLE}"'
    params: tuple = ()
    if capture_id is not None and "capture_id" in cols:
        sql += " WHERE capture_id = ?"
        params = (capture_id,)
    sql += " ORDER BY ts_ns"
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return None
    idx = {name: i for i, name in enumerate(select)}
    stored_ns = [int(row[idx["ts_ns"]]) for row in rows]
    jpi_times = (
        [None if row[idx["jpi_time"]] is None else str(row[idx["jpi_time"]]) for row in rows]
        if "jpi_time" in idx
        else None
    )
    cap_ids = (
        [None if row[idx["capture_id"]] is None else str(row[idx["capture_id"]]) for row in rows]
        if "capture_id" in idx
        else None
    )
    t_ns = np.asarray(
        align_jpi_stamps(conn, stored_ns, jpi_times, cap_ids), dtype=np.int64
    )
    t = t_ns.astype(np.float64) / 1e9
    n = len(rows)
    blank = _empty_like(n)
    rpm = _col(rows, idx["rpm"]) if "rpm" in idx else blank["rpm"]
    mp = _col(rows, idx["map_inhg"]) if "map_inhg" in idx else blank["map"]
    ff = _col(rows, idx["fuel_flow_gph"]) if "fuel_flow_gph" in idx else blank["ff"]
    tit = _f_or_c(rows, ["tit1_f", "tit1_c"], idx)
    oil_t = _f_or_c(rows, ["oil_temp_f", "oil_temp_c"], idx)
    oil_p = _col(rows, idx["oil_press_psi"]) if "oil_press_psi" in idx else blank["oil_p"]
    oat = _oat_c(rows, idx)
    egt = _bank(rows, idx, "egt")
    cht = _bank(rows, idx, "cht")
    hp = _col(rows, idx["hp_pct"]) if "hp_pct" in idx else None
    fp = _col(rows, idx["fuel_press_psi"]) if "fuel_press_psi" in idx else None

    kf_sources = kingfisher if kingfisher is not None else [(session, conn)]
    alt_ft, alt_source = _altitude_from(kf_sources, t)
    gs, gs_source = _groundspeed_from(kf_sources, t)
    if gs is None and "lat_deg" in idx and "lon_deg" in idx:
        gs = _gs_from_track(t, _col(rows, idx["lat_deg"]), _col(rows, idx["lon_deg"]))
        gs_source = "jpi lat/lon" if gs is not None else None
    ias = _ias_from(kf_sources, t)

    flight_id = _flight_id_of(capture_id)
    if flight_id is None and _table_exists(conn, "metadata"):
        row = conn.execute(
            "SELECT value FROM metadata WHERE key='jpi_edm930_flight_id'"
        ).fetchone()
        if row and row[0] not in (None, ""):
            try:
                flight_id = int(float(row[0]))
            except ValueError:
                flight_id = None

    start = _iso_utc(int(t_ns[0])) if n else None
    sessions = tuple(name for name, _c in kf_sources)
    return from_columns(
        session=session,
        source="db",
        t=t,
        t_ns=t_ns,
        rpm=rpm,
        map_inhg=mp,
        ff=ff,
        tit=tit,
        oil_temp_f=oil_t,
        oil_press=oil_p,
        oat_c=oat,
        egt=egt,
        cht=cht,
        alt_ft=alt_ft,
        alt_source=alt_source,
        ias_kt=ias,
        gs_kt=gs,
        gs_source=gs_source,
        hp_pct=hp,
        jpi_flight_id=flight_id,
        capture_id=(
            np.array([row[idx["capture_id"]] or "" for row in rows], dtype=object)
            if "capture_id" in idx
            else None
        ),
        fp=fp,
        clock_aligned=True,
        flight_start=start,
        sessions=sessions,
    )


def _flight_id_of(capture_id: str | None) -> int | None:
    if not capture_id or "#" not in capture_id:
        return None
    tail = capture_id.rsplit("#", 1)[-1]
    try:
        return int(tail)
    except ValueError:
        return None


def _series_rows(conn: sqlite3.Connection, table: str, column: str) -> list:
    if not _table_exists(conn, table) or column not in _columns(conn, table):
        return []
    rows = conn.execute(
        f'SELECT ts_ns, "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL ORDER BY ts_ns'
    ).fetchall()
    return _align_rows(load_clock(conn), rows)


def _altitude_from(sources: list[tuple[str, sqlite3.Connection]], t: np.ndarray):
    press_parts = []
    gps_parts = []
    press_name = None
    for _name, conn in sources:
        if _table_exists(conn, "press_alt"):
            pcols = _columns(conn, "press_alt")
            pcol = "pressure_alt_ft" if "pressure_alt_ft" in pcols else None
            if pcol is None and "indicated_alt_ft" in pcols:
                pcol = "indicated_alt_ft"
            if pcol is not None:
                rows = _series_rows(conn, "press_alt", pcol)
                if rows:
                    press_parts.append(rows)
                    press_name = f"press_alt.{pcol}"
        grows = _series_rows(conn, "gps", "alt_msl")
        if grows:
            gps_parts.append([(ts, float(alt) * _M_TO_FT) for ts, alt in grows])
    if press_parts:
        rows = _merge_series(press_parts)
        if len(rows) >= 2:
            pt = np.array([r[0] / 1e9 for r in rows])
            py = np.array([r[1] for r in rows], dtype=np.float64)
            return _interp(pt, py, t), press_name
    if gps_parts:
        rows = _merge_series(gps_parts)
        if len(rows) >= 2:
            gt = np.array([r[0] / 1e9 for r in rows])
            gy = np.array([r[1] for r in rows], dtype=np.float64)
            return _interp(gt, gy, t), "gps.alt_msl"
    return None, None


def _groundspeed_from(sources: list[tuple[str, sqlite3.Connection]], t: np.ndarray):
    parts = []
    for _name, conn in sources:
        rows = _series_rows(conn, "gps", "gs")
        if rows:
            parts.append([(ts, float(gs) * _MPS_TO_KT) for ts, gs in rows])
    if not parts:
        return None, None
    rows = _merge_series(parts)
    if len(rows) < 2:
        return None, None
    gt = np.array([r[0] / 1e9 for r in rows])
    gy = np.array([r[1] for r in rows], dtype=np.float64)
    return _interp(gt, gy, t), "gps.gs"


def _ias_from(sources: list[tuple[str, sqlite3.Connection]], t: np.ndarray):
    parts = []
    for _name, conn in sources:
        rows = _series_rows(conn, "airspeed", "ias_kt")
        if rows:
            parts.append(rows)
    if not parts:
        return None
    rows = _merge_series(parts)
    if len(rows) < 2:
        return None
    at = np.array([r[0] / 1e9 for r in rows])
    ay = np.array([r[1] for r in rows], dtype=np.float64)
    ay = np.where(ay > 1.0, ay, np.nan)
    return _interp(at, ay, t)


def from_flight(flight: Flight, session: str) -> Trace | None:
    if not flight.samples:
        return None
    n = len(flight.samples)
    t = np.empty(n, dtype=np.float64)
    from datetime import timezone

    for i, sample in enumerate(flight.samples):
        t[i] = sample.t.replace(tzinfo=timezone.utc).timestamp()
    t_ns = np.rint(t * 1e9).astype(np.int64)

    def series(name: str) -> np.ndarray:
        out = np.full(n, np.nan)
        for i, sample in enumerate(flight.samples):
            v = sample.values.get(name)
            if v is not None:
                out[i] = float(v)
        return out

    def f_or_c(stem: str) -> np.ndarray:
        f = series(f"{stem}_f")
        if np.isfinite(f).any():
            return f
        c = series(f"{stem}_c")
        if np.isfinite(c).any():
            return c * 9.0 / 5.0 + 32.0
        return f

    egt = np.column_stack([f_or_c(f"egt{c}") for c in range(1, 7)])
    cht = np.column_stack([f_or_c(f"cht{c}") for c in range(1, 7)])
    oat = series("oat_c")
    if not np.isfinite(oat).any():
        oat_f = series("oat_f")
        oat = (oat_f - 32.0) * 5.0 / 9.0
    alt = series("alt_ft")
    alt_ft = alt if np.isfinite(alt).any() else None
    lat = series("lat_deg")
    lon = series("lon_deg")
    gs = _gs_from_track(t, lat, lon)
    hp = series("hp_pct")
    return from_columns(
        session=session,
        source="jpi",
        t=t,
        t_ns=t_ns,
        rpm=series("rpm"),
        map_inhg=series("map_inhg"),
        ff=series("fuel_flow_gph"),
        tit=f_or_c("tit1"),
        oil_temp_f=f_or_c("oil_temp"),
        oil_press=series("oil_press_psi"),
        oat_c=oat,
        egt=egt,
        cht=cht,
        alt_ft=alt_ft,
        alt_source="jpi.alt_ft" if alt_ft is not None else None,
        ias_kt=None,
        gs_kt=gs,
        gs_source="jpi lat/lon" if gs is not None else None,
        hp_pct=hp if np.isfinite(hp).any() else None,
        jpi_flight_id=flight.flight_id,
        fp=series("fuel_press_psi"),
    )
