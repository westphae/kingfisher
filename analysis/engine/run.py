"""Run a review from a flight DB or a raw EDM-930 download."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from analysis.engine.cache import (
    REVIEWER_VERSION,
    _jsonable,
    db_stamp,
    file_stamp,
    flight_cache_path,
    load_cached,
    load_stale,
    load_review_state,
    store_cached,
    store_review_state,
)
from analysis.engine.limits import Limits, limits_fingerprint
from analysis.engine.review import review_trace
from analysis.engine.trace import from_connection, from_flight
from analysis.jpi.parse import Flight, ParseError, parse_file

_OVERLAP_S = 900.0


def review_db(path: Path, limits: Limits, cache_dir: Path | None = None, *, force: bool = False) -> dict:
    path = Path(path)
    stamp = db_stamp(path)
    cached = None
    cache_path = None
    if cache_dir is not None:
        cache_path = flight_cache_path(cache_dir, path.name)
        if not force:
            cached = load_cached(cache_path, stamp=stamp, limits=limits)
    if cached is not None:
        return cached
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tr = from_connection(conn, path.name)
    finally:
        conn.close()
    if tr is None:
        review = {
            "session": path.name,
            "source": "db",
            "overall": "skip",
            "counts": {"pass": 0, "caution": 0, "fail": 0, "skip": 1},
            "phases": [],
            "checks": [
                {
                    "id": "data",
                    "phase": "flight",
                    "title": "Engine data",
                    "status": "skip",
                    "observed": "no jpi_edm930 rows",
                    "limit": "merge a JPI flight first",
                    "detail": "",
                }
            ],
            "events": [],
            "metrics": {},
            "notes": ["This DB has no jpi_edm930 table."],
            "alt_source": None,
            "ias": "missing",
            "n_samples": 0,
            "t0_unix": None,
            "t1_unix": None,
        }
    else:
        review = review_trace(tr, limits)
    if cache_path is not None and review.get("overall") != "skip":
        store_cached(cache_path, review, stamp=stamp, limits=limits)
    elif cache_path is not None and review.get("n_samples", 0) >= 5:
        store_cached(cache_path, review, stamp=stamp, limits=limits)
    return review


def review_jpi_flight(flight: Flight, session: str, limits: Limits) -> dict:
    tr = from_flight(flight, session)
    if tr is None:
        return review_trace_empty(session)
    return review_trace(tr, limits)


def review_trace_empty(session: str) -> dict:
    return {
        "session": session,
        "source": "jpi",
        "overall": "skip",
        "counts": {"pass": 0, "caution": 0, "fail": 0, "skip": 1},
        "phases": [],
        "checks": [],
        "events": [],
        "metrics": {},
        "notes": ["empty flight"],
        "t0_unix": None,
        "t1_unix": None,
    }


def review_all(
    flights_dir: Path,
    limits: Limits,
    *,
    cache_dir: Path | None = None,
    jpi_dir: Path | None = None,
    force: bool = False,
    previous_summary: dict | None = None,
    resync_jpi: bool = False,
    refresh: set[str] | frozenset[str] | None = None,
) -> tuple[list[dict], dict]:
    """Merged flight DBs, plus raw JPI flights that were never merged.

    Incremental mode (the default) only opens a DB when its mtime/size
    changed. A DB whose bytes are unchanged but whose cached review came
    from an older ``REVIEWER_VERSION`` or limits keeps that review and is
    counted in ``n_db_stale``; it is re-reviewed only when named in
    ``refresh`` (``engine --refresh-db NAME``) or with ``force``
    (``engine --all``). A reviewer bump therefore never re-reads every
    flight DB on the timer. The second return value is
    a short stats dict for the log line.

    Raw JPI downloads are cached one file at a time under ``<cache>/jpi/``.
    Only a new or changed file (mtime/size) is parsed and reviewed. A file
    whose cached review came from an older ``REVIEWER_VERSION`` or limits is
    reused as-is and counted in ``n_jpi_stale``; ``resync_jpi`` (``engine
    --resync-jpi``) or ``force`` re-reviews every raw file. Nothing in the
    automatic path re-reads every download.
    """
    flights_dir = Path(flights_dir)
    cache_dir = Path(cache_dir) if cache_dir is not None else None
    state = load_review_state(cache_dir) if cache_dir is not None else {}
    prev_dbs = dict(state.get("dbs") or {})
    prev_jpi = dict(state.get("jpi") or {})
    prev_summary = previous_summary or {}
    if not prev_summary and cache_dir is not None:
        prev_summary = _load_summary(cache_dir)
    prev_rows = {row.get("session"): row for row in prev_summary.get("flights") or [] if row.get("session")}
    summary_mtime = _summary_mtime(cache_dir)
    fp = limits_fingerprint(limits)
    state_ok = (
        not force
        and state.get("reviewer_version", "1") == REVIEWER_VERSION
        and state.get("limits_fingerprint") == fp
    )

    db_paths = sorted(flights_dir.glob("*.db")) if flights_dir.is_dir() else []
    jpi_paths = []
    if jpi_dir is not None and Path(jpi_dir).is_dir():
        for path in sorted(Path(jpi_dir).glob("U*")):
            if path.suffix.lower() in {".jpi", ".dat", ".csv", ".txt"}:
                jpi_paths.append(path)

    cur_jpi_stamps = {path.name: file_stamp(path) for path in jpi_paths}
    jpi_changed = force or (not state_ok) or (cur_jpi_stamps != prev_jpi)
    # Bootstrap: no state yet, but files are not newer than the last summary.
    if not force and not prev_jpi and summary_mtime is not None:
        jpi_changed = any(path.stat().st_mtime > summary_mtime + 2 for path in jpi_paths)

    refresh = frozenset(Path(n).name for n in (refresh or ()))
    reviews: list[dict] = []
    n_reviewed = 0
    n_reused = 0
    n_db_stale = 0
    new_db_stamps: dict[str, str] = {}
    for path in db_paths:
        stamp = db_stamp(path)
        new_db_stamps[path.name] = stamp
        cached = None
        stale = None
        wanted = force or path.name in refresh
        if cache_dir is not None and not wanted:
            cpath = flight_cache_path(cache_dir, path.name)
            cached = load_cached(cpath, stamp=stamp, limits=limits)
            if cached is None:
                stale = load_stale(cpath, stamp=stamp)
        unchanged = (not wanted) and (cached is not None or stale is not None or (
            prev_dbs.get(path.name) == stamp
        ) or (
            not prev_dbs and summary_mtime is not None and path.stat().st_mtime <= summary_mtime + 2
        ))
        if unchanged and cached is not None:
            reviews.append(cached)
            n_reused += 1
            continue
        if unchanged and stale is not None:
            reviews.append(stale)
            n_reused += 1
            n_db_stale += 1
            continue
        if unchanged and path.name in prev_rows:
            reviews.append(_review_from_summary_row(prev_rows[path.name]))
            n_reused += 1
            if not state_ok:
                n_db_stale += 1
            continue
        if unchanged:
            # No cached review and no summary row: nothing to emit (likely no JPI).
            n_reused += 1
            continue
        review = review_db(path, limits, cache_dir, force=wanted)
        n_reviewed += 1
        if review.get("n_samples", 0) or review.get("overall") != "skip" or _has_jpi(path):
            reviews.append(review)

    n_jpi_parsed = 0
    n_jpi_stale = 0
    if jpi_dir is not None and Path(jpi_dir).is_dir():
        covered = [(r.get("t0_unix"), r.get("t1_unix")) for r in reviews if r.get("t0_unix")]
        raw, jstats = _raw_jpi_reviews(
            jpi_paths,
            limits,
            cache_dir,
            prev_jpi=prev_jpi,
            prev_rows=prev_rows,
            prev_state=state,
            force=force or resync_jpi,
        )
        n_jpi_parsed = jstats["parsed"]
        n_jpi_stale = jstats["stale"]
        n_reviewed += jstats["reviewed"]
        for review in raw:
            t0 = review.get("t0_unix")
            t1 = review.get("t1_unix") or t0
            if t0 and _overlaps_any(float(t0), float(t1 or t0), covered):
                continue
            reviews.append(review)
            if t0:
                covered.append((t0, t1 or t0))
            if jstats["reused_sessions"].get(review.get("session")):
                n_reused += 1

    if cache_dir is not None:
        store_review_state(
            cache_dir,
            {
                "reviewer_version": REVIEWER_VERSION,
                "limits_fingerprint": fp,
                "dbs": new_db_stamps,
                "jpi": cur_jpi_stamps,
            },
        )
    stats = {
        "n_dbs": len(db_paths),
        "n_reviewed": n_reviewed,
        "n_reused": n_reused,
        "force": force,
        "jpi_changed": bool(jpi_changed),
        "n_jpi_parsed": n_jpi_parsed,
        "n_jpi_stale": n_jpi_stale,
        "n_db_stale": n_db_stale,
    }
    return reviews, stats


def jpi_cache_path(cache_dir: Path, name: str) -> Path:
    return cache_dir / "jpi" / f"{Path(name).name}.json"


def _load_jpi_entry(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _store_jpi_entry(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(_jsonable(entry), allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def _raw_jpi_reviews(
    jpi_paths: list[Path],
    limits: Limits,
    cache_dir: Path | None,
    *,
    prev_jpi: dict,
    prev_rows: dict,
    prev_state: dict,
    force: bool,
) -> tuple[list[dict], dict]:
    """Reviews for every flight in the raw downloads, parsing only new or changed files.

    Per-file cache entry: ``stamp`` (mtime:size), ``reviewer_version``,
    ``limits_fingerprint``, and the flight reviews. A ledger from before this
    cache existed is seeded from the previous summary rows when the file stamp
    still matches ``state.json``, so the first run after upgrading does not
    parse every download.
    """
    fp = limits_fingerprint(limits)
    out: list[dict] = []
    stats = {"parsed": 0, "reviewed": 0, "stale": 0, "reused_sessions": {}}
    for path in jpi_paths:
        stamp = file_stamp(path)
        entry_path = jpi_cache_path(cache_dir, path.name) if cache_dir is not None else None
        entry = None if (force or entry_path is None) else _load_jpi_entry(entry_path)
        if entry is not None and entry.get("stamp") != stamp:
            entry = None
        if entry is None and not force and entry_path is not None and prev_jpi.get(path.name) == stamp:
            prefix = f"{path.name}#"
            rows = [
                _review_from_summary_row(row)
                for session, row in sorted(prev_rows.items())
                if str(session).startswith(prefix)
            ]
            entry = {
                "stamp": stamp,
                "reviewer_version": str(prev_state.get("reviewer_version") or "1"),
                "limits_fingerprint": prev_state.get("limits_fingerprint"),
                "seeded": True,
                "flights": rows,
            }
            _store_jpi_entry(entry_path, entry)
        if entry is not None:
            if entry.get("reviewer_version") != REVIEWER_VERSION or entry.get("limits_fingerprint") != fp:
                stats["stale"] += 1
            for review in entry.get("flights") or []:
                out.append(review)
                stats["reused_sessions"][review.get("session")] = True
            continue
        stats["parsed"] += 1
        flights_out: list[dict] = []
        error = ""
        try:
            download = parse_file(path)
        except (ParseError, OSError) as exc:
            download = None
            error = str(exc)
        if download is not None:
            for flight in download.flights:
                if not flight.samples:
                    continue
                session = f"{path.name}#flight{flight.flight_id}"
                flights_out.append(review_jpi_flight(flight, session, limits))
                stats["reviewed"] += 1
        del download
        if entry_path is not None:
            _store_jpi_entry(
                entry_path,
                {
                    "stamp": stamp,
                    "reviewer_version": REVIEWER_VERSION,
                    "limits_fingerprint": fp,
                    "error": error,
                    "flights": flights_out,
                },
            )
        out.extend(flights_out)
    return out, stats


def _load_summary(cache_dir: Path) -> dict:
    path = cache_dir / "summary.json"
    if not path.is_file():
        return {}
    try:
        import json
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _summary_mtime(cache_dir: Path | None) -> float | None:
    if cache_dir is None:
        return None
    path = cache_dir / "summary.json"
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _review_from_summary_row(row: dict) -> dict:
    """Enough of a review that summarize() reproduces the same summary row."""
    return {
        "session": row.get("session"),
        "source": row.get("source"),
        "overall": row.get("overall"),
        "counts": row.get("counts") or {"pass": 0, "caution": 0, "fail": 0, "skip": 0},
        "phases": [{"name": "cruise"}] if row.get("overall") == "skip" else [{"name": "flight"}],
        "checks": [
            {
                "id": "mag_check",
                "status": row.get("mag_status"),
                "observed": row.get("mag_observed"),
            }
        ] if row.get("mag_status") is not None or row.get("mag_observed") is not None else [],
        "events": [],
        "metrics": {
            "cht3_offset_climb_f": row.get("cht3_offset_climb_f"),
            "cht3_offset_cruise_f": row.get("cht3_offset_cruise_f"),
            "cht3_wiggle_f": row.get("cht3_wiggle_f"),
            "peak_cht_f": row.get("peak_cht_f"),
            "time_above_380_s": row.get("time_above_380_s"),
            "cruise_ff_gph": row.get("cruise_ff_gph"),
            "cruise_rpm": row.get("cruise_rpm"),
            "cruise_tit_f": row.get("cruise_tit_f"),
            "lop_depth_f": row.get("lop_depth_f"),
            "peak_tit_f": row.get("peak_tit_f"),
            "mixture_side": row.get("mixture_side"),
            "hp_est": row.get("hp_est"),
            "vapor_events": row.get("vapor_events") or 0,
            "boost_lo": row.get("boost_lo") or 0,
            "boost_hi": row.get("boost_hi") or 0,
            "boost_lo_ff_drop": row.get("boost_lo_ff_drop") or 0,
            "oil_press_min": row.get("oil_press_min"),
            "oil_temp_max_f": row.get("oil_temp_max_f"),
        },
        "notes": [],
        "alt_source": row.get("alt_source"),
        "t0_unix": row.get("t0_unix"),
        "t1_unix": None,
        "n_samples": 1,
    }



def _has_jpi(path: Path) -> bool:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='jpi_edm930'"
        ).fetchone()
        if not row:
            return False
        n = conn.execute("SELECT COUNT(*) FROM jpi_edm930").fetchone()[0]
        return bool(n)
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def _overlaps_any(t0: float, t1: float, covered: list[tuple]) -> bool:
    for a, b in covered:
        if a is None or b is None:
            continue
        if min(t1, b) - max(t0, a) > -_OVERLAP_S:
            return True
    return False
