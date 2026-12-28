"""Put stored ``jpi_edm930`` timestamps on the final wall clock.

Live streams are written as the Pi clock runs, so ``clock_offsets`` can
tell a pre-step ``ts_ns`` from a post-step one by the step's wall time.
JPI rows are written after the flight. Two layouts exist:

* already on the final clock — ingest fitted against post-step GPS, or
  against clock-corrected GPS and then stored the fitted times as-is
* written back on the stored clock — ingest unaligned fitted times so
  the table still joins GPS

A final-clock sample can sit a few seconds before the step's recorded
``ts_ns`` (F348 starts at 20:43:38Z; chrony stepped at 20:43:54Z). The
generic wall-time fallback would add the step to those rows. ``jpi_time``
continuity and the capture fit (``offset_s``, ``t_ref_unix``) tell the
two layouts apart: a row already on the fit's final-clock time is left
alone, and a row that matches the fit only after alignment is shifted.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from analysis.clockalign import ClockModel, load_clock
from analysis.db import list_tables

# Fit residual is metres; 2 s is one EDM sample and well under a clock step.
_FIT_TOL_S = 2.0
# Continuity: stored Δt should follow jpi_time, not jump by the step.
_CONT_SLACK_S = 5.0
_LARGE_STEP_NS = 1_000_000_000


def align_jpi_ts_ns(
    conn: sqlite3.Connection,
    ts_ns: int,
    *,
    jpi_time: str | None = None,
    capture_id: str | None = None,
    neighbors: list[tuple[int, str | None]] | None = None,
) -> int:
    """Final-clock ``ts_ns`` for one stored JPI row."""
    clock = load_clock(conn)
    if not clock.needs_align:
        return int(ts_ns)
    fits = load_capture_fits(conn)
    return _align_one(
        clock,
        int(ts_ns),
        jpi_time,
        capture_id,
        fits,
        neighbors or [],
        _pre_step_windows(clock),
    )


def align_jpi_stamps(
    conn: sqlite3.Connection,
    stamps: list[int],
    jpi_times: list[str | None] | None = None,
    capture_ids: list[str | None] | None = None,
) -> list[int]:
    """Align a capture's stored stamps, using neighbours for continuity."""
    clock = load_clock(conn)
    n = len(stamps)
    if n == 0:
        return []
    if not clock.needs_align:
        return [int(t) for t in stamps]
    times = list(jpi_times) if jpi_times is not None else [None] * n
    caps = list(capture_ids) if capture_ids is not None else [None] * n
    fits = load_capture_fits(conn)
    windows = _pre_step_windows(clock)
    by_cap: dict[str, list[int]] = {}
    for i, cid in enumerate(caps):
        by_cap.setdefault(str(cid or ""), []).append(i)
    out = [0] * n
    for cid, idxs in by_cap.items():
        neighbors = [(int(stamps[i]), times[i]) for i in idxs]
        for i in idxs:
            out[i] = _align_one(
                clock,
                int(stamps[i]),
                times[i],
                cid or None,
                fits,
                neighbors,
                windows,
            )
    return out


def jpi_aligned_sql(conn: sqlite3.Connection, ts_expr: str = "ts_ns") -> str:
    """SQL ``ts_ns`` on the final clock for ``jpi_edm930``.

    Large steps use the pre-step stored window: a stamp outside that
    window is already on the final clock even when it is a few seconds
    before the step row. Small steps keep the generic mapping.
    """
    clock = load_clock(conn)
    if not clock.needs_align:
        return ts_expr
    windows = _pre_step_windows(clock)
    if not windows:
        return clock.aligned_sql(ts_expr)
    aligned = clock.aligned_sql(ts_expr)
    inside = " OR ".join(
        f"({ts_expr} BETWEEN {lo} AND {hi})" for lo, hi in windows
    )
    return f"(CASE WHEN {inside} THEN {aligned} ELSE {ts_expr} END)"


def load_capture_fits(conn: sqlite3.Connection) -> dict[str, dict]:
    """``capture_id`` → offset / drift / t_ref from JPI metadata."""
    if "metadata" not in list_tables(conn):
        return {}
    try:
        meta = {
            str(k): str(v) if v is not None else ""
            for k, v in conn.execute(
                "SELECT key, value FROM metadata WHERE key LIKE 'jpi_edm930_%'"
            )
        }
    except sqlite3.Error:
        return {}
    raw = meta.get("jpi_edm930_captures_json") or ""
    out: dict[str, dict] = {}
    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    fit = _fit_from_mapping(item)
                    if fit is not None:
                        out[str(item["id"])] = fit
            if out:
                return out
    source = meta.get("jpi_edm930_source") or ""
    fid = meta.get("jpi_edm930_flight_id") or ""
    cid = f"{source}#{fid}" if source and fid else (source or fid or "")
    fit = _fit_from_mapping(
        {
            "offset_s": meta.get("jpi_edm930_offset_s"),
            "drift_s_per_s": meta.get("jpi_edm930_drift_s_per_s"),
            "t_ref_unix": meta.get("jpi_edm930_t_ref_unix"),
        }
    )
    if cid and fit is not None:
        out[cid] = fit
        out[""] = fit
    elif fit is not None:
        out[""] = fit
    return out


def _fit_from_mapping(item: dict) -> dict | None:
    try:
        offset = float(item.get("offset_s"))
        t_ref = float(item.get("t_ref_unix"))
    except (TypeError, ValueError):
        return None
    if t_ref != t_ref or offset != offset:
        return None
    try:
        drift = float(item.get("drift_s_per_s") or 0.0)
    except (TypeError, ValueError):
        drift = 0.0
    if drift != drift:
        drift = 0.0
    return {"offset_s": offset, "drift_s_per_s": drift, "t_ref_unix": t_ref}


def _align_one(
    clock: ClockModel,
    ts_ns: int,
    jpi_time: str | None,
    capture_id: str | None,
    fits: dict[str, dict],
    neighbors: list[tuple[int, str | None]],
    windows: list[tuple[int, int]],
) -> int:
    generic = clock.align_ts_ns(ts_ns)
    if generic == ts_ns:
        return ts_ns
    if not windows:
        return generic
    fit = None
    if capture_id and capture_id in fits:
        fit = fits[capture_id]
    elif "" in fits:
        fit = fits[""]
    elif len(fits) == 1:
        fit = next(iter(fits.values()))
    expected_ns = _expected_fit_ns(jpi_time, fit) if fit is not None else None
    if expected_ns is not None and fit is not None:
        err_stored = abs(ts_ns - expected_ns) / 1e9
        err_aligned = abs(generic - expected_ns) / 1e9
        if err_stored <= _FIT_TOL_S and err_stored <= err_aligned:
            if _fit_on_pre_step_clock(fit, windows):
                return generic
            return ts_ns
        if err_aligned <= _FIT_TOL_S and err_aligned < err_stored:
            return generic
    in_pre = _in_windows(ts_ns, windows)
    if not in_pre and _continuous_on_final_clock(ts_ns, neighbors, clock, windows):
        return ts_ns
    if in_pre:
        return generic
    # Outside the pre-step stored window: post-flight write on the final clock.
    return ts_ns


def _expected_fit_ns(jpi_time: str | None, fit: dict | None) -> int | None:
    if not jpi_time or fit is None:
        return None
    t_j = _jpi_unix(jpi_time)
    if t_j is None:
        return None
    expected = (
        t_j
        + float(fit["offset_s"])
        + float(fit["drift_s_per_s"]) * (t_j - float(fit["t_ref_unix"]))
    )
    return int(round(expected * 1e9))


def _jpi_unix(jpi_time: str) -> float | None:
    raw = str(jpi_time).strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _fit_on_pre_step_clock(fit: dict, windows: list[tuple[int, int]]) -> bool:
    t_ref_ns = int(round(float(fit["t_ref_unix"]) * 1e9))
    # t_ref is a Kingfisher time from the fit. On the old stored clock it
    # sits in the pre-step window; on the final clock it does not, even
    # when that instant is a few seconds before the step was logged.
    return _in_windows(t_ref_ns, windows)


def _continuous_on_final_clock(
    ts_ns: int,
    neighbors: list[tuple[int, str | None]],
    clock: ClockModel,
    windows: list[tuple[int, int]],
) -> bool:
    if not neighbors:
        return not _in_windows(ts_ns, windows)
    ordered = sorted(neighbors, key=lambda r: r[0])
    idx = None
    for i, (stored, _jt) in enumerate(ordered):
        if stored == ts_ns:
            idx = i
            break
    if idx is None:
        return not _in_windows(ts_ns, windows)
    # Walk to a neighbour the generic mapper already treats as final.
    for j in range(len(ordered)):
        stored_j, _time_j = ordered[j]
        if clock.align_ts_ns(stored_j) != stored_j:
            continue
        if _in_windows(stored_j, windows):
            continue
        if _span_continuous(ordered, idx, j):
            return True
    return False


def _span_continuous(
    ordered: list[tuple[int, str | None]], i: int, j: int
) -> bool:
    lo, hi = (i, j) if i <= j else (j, i)
    for k in range(lo, hi):
        dt_stored = (ordered[k + 1][0] - ordered[k][0]) / 1e9
        t0 = _jpi_unix(ordered[k][1]) if ordered[k][1] else None
        t1 = _jpi_unix(ordered[k + 1][1]) if ordered[k + 1][1] else None
        if t0 is not None and t1 is not None:
            dt_jpi = t1 - t0
            if abs(dt_stored - dt_jpi) > _CONT_SLACK_S:
                return False
        elif dt_stored <= 0 or dt_stored > 30.0:
            return False
    return True


def _pre_step_windows(clock: ClockModel) -> list[tuple[int, int]]:
    """Stored-clock intervals that belong to a large step's old timeline."""
    if len(clock.maps) < 2:
        return []
    windows: list[tuple[int, int]] = []
    prev_ts = clock.maps[0].ts_ns
    slack = 2_000_000_000
    for m in clock.maps[1:]:
        if abs(m.delta_ns) >= _LARGE_STEP_NS:
            pre_end = m.ts_ns - m.delta_ns
            windows.append((prev_ts - slack, pre_end + slack))
        prev_ts = m.ts_ns
    return windows


def _in_windows(ts_ns: int, windows: list[tuple[int, int]]) -> bool:
    return any(lo <= ts_ns <= hi for lo, hi in windows)
