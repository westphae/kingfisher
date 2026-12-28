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
    load_review_state,
    load_stale,
    store_cached,
    store_review_state,
)
from analysis.engine.flights import flights_for_db, group_stamp, index_captures, load_flight_trace
from analysis.engine.limits import Limits, limits_fingerprint
from analysis.engine.review import review_trace
from analysis.engine.trace import from_flight
from analysis.jpi.parse import Flight, ParseError, parse_file

_OVERLAP_S = 900.0


def review_db(
    path: Path,
    limits: Limits,
    cache_dir: Path | None = None,
    *,
    force: bool = False,
    flights_dir: Path | None = None,
) -> dict:
    """One review for a single-flight recording.

    A recording that holds several flights, or a flight split across
    recordings, is scored by :func:`review_session`. This wrapper keeps
    the old single-review return for callers that open one DB.
    """
    reviews = review_session(path, limits, cache_dir, force=force, flights_dir=flights_dir)
    if not reviews:
        return _skip_review(Path(path).name)
    if len(reviews) == 1:
        return reviews[0]
    return {
        "session": Path(path).name,
        "source": "db",
        "overall": _worst(reviews),
        "counts": _sum_counts(reviews),
        "phases": [],
        "checks": [],
        "events": [],
        "metrics": {},
        "notes": [f"{len(reviews)} flights in this recording, scored separately."],
        "flights": reviews,
        "n_samples": sum(int(r.get("n_samples") or 0) for r in reviews),
        "t0_unix": min((r.get("t0_unix") for r in reviews if r.get("t0_unix")), default=None),
        "t1_unix": max((r.get("t1_unix") for r in reviews if r.get("t1_unix")), default=None),
        "flight_start": reviews[0].get("flight_start"),
        "clock_aligned": True,
    }


def review_session(
    path: Path,
    limits: Limits,
    cache_dir: Path | None = None,
    *,
    force: bool = False,
    flights_dir: Path | None = None,
) -> list[dict]:
    """Every actual flight that this recording holds, stitched if split."""
    path = Path(path)
    flights_dir = Path(flights_dir) if flights_dir is not None else path.parent
    siblings = _siblings_for(path, flights_dir, cache_dir)
    groups = flights_for_db(path, siblings)
    if not groups:
        return [_skip_review(path.name)]
    n_here = len(groups)
    out = []
    for capture_id, members in groups:
        review = _review_capture(
            capture_id,
            members,
            limits,
            cache_dir,
            force=force,
            n_captures_here=n_here,
        )
        if review is not None:
            out.append(review)
    out.sort(key=lambda r: r.get("t0_unix") or 0)
    return out or [_skip_review(path.name)]


def _review_capture(
    capture_id: str,
    members: list[Path],
    limits: Limits,
    cache_dir: Path | None,
    *,
    force: bool,
    n_captures_here: int,
) -> dict | None:
    stamp = group_stamp(members)
    cache_path = flight_cache_path(cache_dir, capture_id) if cache_dir is not None else None
    if cache_path is not None and not force:
        cached = load_cached(cache_path, stamp=stamp, limits=limits)
        if cached is not None:
            return cached
    tr = load_flight_trace(members, capture_id)
    if tr is None:
        return None
    review = review_trace(tr, limits)
    _label_flight(review, capture_id, members, n_captures_here)
    if cache_path is not None and (review.get("overall") != "skip" or review.get("n_samples", 0) >= 5):
        store_cached(cache_path, review, stamp=stamp, limits=limits)
    return review


def _label_flight(review: dict, capture_id: str, members: list[Path], n_captures_here: int) -> None:
    start = review.get("flight_start")
    review["capture_id"] = capture_id
    review["sessions"] = [p.name for p in members]
    review["clock_aligned"] = True
    # Single-flight recordings keep the DB filename. Anything that shares a
    # recording or spans recordings is keyed by the clock-corrected start.
    if start and (len(members) > 1 or n_captures_here > 1):
        review["session"] = start
    elif members:
        review["session"] = members[0].name
    if start:
        review["flight_start"] = start


def _siblings_for(path: Path, flights_dir: Path, cache_dir: Path | None) -> list[Path]:
    """Other recordings that share a capture with ``path``.

    Prefer the capture index written by the last engine run so opening one
    session in the viewer does not scan every flight DB. Fall back to a
    metadata scan of ``flights_dir`` when there is no index yet.
    """
    path = Path(path)
    if cache_dir is not None:
        state = load_review_state(cache_dir)
        captures = state.get("captures") or {}
        names = {path.name}
        mine = None
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                from analysis.engine.trace import capture_ids

                mine = set(capture_ids(conn))
            finally:
                conn.close()
        except sqlite3.Error:
            mine = None
        if mine is not None and captures and mine <= set(captures):
            for cid in mine:
                names.update(str(n) for n in captures.get(cid) or [])
            return [flights_dir / n for n in sorted(names) if (flights_dir / n).is_file()]
    if flights_dir.is_dir():
        return sorted(flights_dir.glob("*.db"))
    return [path]


def _skip_review(session: str) -> dict:
    return {
        "session": session,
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


def _worst(reviews: list[dict]) -> str:
    rank = {"skip": 0, "pass": 1, "caution": 2, "fail": 3}
    worst = "skip"
    for review in reviews:
        status = review.get("overall") or "skip"
        if rank.get(status, 0) > rank.get(worst, 0):
            worst = status
    return worst


def _sum_counts(reviews: list[dict]) -> dict:
    out = {"pass": 0, "caution": 0, "fail": 0, "skip": 0}
    for review in reviews:
        for key in out:
            out[key] += int((review.get("counts") or {}).get(key) or 0)
    return out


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
        new_db_stamps[path.name] = db_stamp(path)

    prev_captures = {
        str(cid): [str(n) for n in names]
        for cid, names in (state.get("captures") or {}).items()
    }
    by_name = {path.name: path for path in db_paths}
    changed_names = {
        path.name
        for path in db_paths
        if force
        or path.name in refresh
        or prev_dbs.get(path.name) != new_db_stamps[path.name]
    }
    # A reviewer or limits bump must not re-read every flight DB on the timer.
    keep_stale = (not force) and (not refresh) and (not state_ok) and bool(prev_rows)
    new_captures: dict[str, list[str]] = dict(prev_captures)

    if keep_stale:
        for path in db_paths:
            stamp = new_db_stamps[path.name]
            cpath = flight_cache_path(cache_dir, path.name) if cache_dir is not None else None
            stale = load_stale(cpath, stamp=stamp) if cpath is not None else None
            if stale is not None:
                reviews.append(stale)
                n_reused += 1
                n_db_stale += 1
            elif path.name in prev_rows:
                reviews.append(
                    _hydrate_review_times(
                        _review_from_summary_row(prev_rows[path.name]),
                        cache_dir,
                        [path.name],
                    )
                )
                n_reused += 1
                n_db_stale += 1
            else:
                n_reused += 1
    else:
        if force or not prev_captures or not prev_dbs:
            indexed = index_captures(db_paths)
            new_captures = {cid: [p.name for p in members] for cid, members in indexed.items()}
        elif changed_names:
            # Refresh capture ids only for DBs whose bytes changed.
            for cid, names in list(new_captures.items()):
                kept = [n for n in names if n not in changed_names and n in by_name]
                if kept:
                    new_captures[cid] = kept
                else:
                    new_captures.pop(cid, None)
            opened = index_captures([by_name[n] for n in sorted(changed_names) if n in by_name])
            for cid, members in opened.items():
                names = set(new_captures.get(cid) or [])
                names.update(p.name for p in members)
                new_captures[cid] = sorted(n for n in names if n in by_name)

        captures_here: dict[str, int] = {}
        for cid, names in new_captures.items():
            for name in names:
                captures_here[name] = captures_here.get(name, 0) + 1

        review_cids = {
            cid
            for cid, names in new_captures.items()
            if force or any(n in changed_names or n in refresh for n in names)
        }
        conflict_dbs = _legacy_conflict_dbs(prev_rows, new_captures, captures_here, by_name)
        _expand_legacy_refresh(review_cids, new_captures, conflict_dbs)

        seen: set[str] = set()
        emitted_legacy: set[str] = set()
        replaced_dbs: set[str] = set()
        for cid, names in sorted(new_captures.items(), key=lambda kv: kv[0]):
            members = [by_name[n] for n in names if n in by_name]
            if not members:
                continue
            stamp = group_stamp(members)
            cache_path = flight_cache_path(cache_dir, cid) if cache_dir is not None else None
            touched = force or cid in review_cids
            cached = None
            stale = None
            if cache_path is not None and not touched:
                cached = load_cached(cache_path, stamp=stamp, limits=limits)
                if cached is None:
                    stale = load_stale(cache_path, stamp=stamp)
            if cached is not None:
                reviews.append(cached)
                n_reused += 1
                seen.add(cid)
                continue
            if stale is not None and not touched:
                reviews.append(stale)
                n_reused += 1
                n_db_stale += 1
                seen.add(cid)
                continue
            if not touched:
                prev = _prev_review_for(
                    prev_rows, cid, members, captures_here=captures_here
                )
                if prev is not None:
                    reviews.append(
                        _hydrate_review_times(
                            prev, cache_dir, [cid, prev.get("session"), *names]
                        )
                    )
                    n_reused += 1
                    seen.add(cid)
                    continue
                legacy = _legacy_group_row(
                    prev_rows, names, captures_here, conflict_dbs
                )
                if legacy is not None:
                    key = str(legacy.get("session") or "")
                    if key and key not in emitted_legacy:
                        reviews.append(
                            _hydrate_review_times(
                                _review_from_summary_row(legacy),
                                cache_dir,
                                [key, *names],
                            )
                        )
                        emitted_legacy.add(key)
                        n_db_stale += 1
                    n_reused += 1
                    seen.add(cid)
                    continue
            n_here = max((captures_here.get(p.name, 1) for p in members), default=1)
            review = _review_capture(
                cid,
                members,
                limits,
                cache_dir,
                force=True,
                n_captures_here=n_here,
            )
            n_reviewed += 1
            replaced_dbs.update(p.name for p in members)
            if review is not None and (
                review.get("n_samples", 0) or review.get("overall") != "skip"
            ):
                reviews.append(review)
            seen.add(cid)
        if cache_dir is not None:
            _drop_replaced_db_caches(cache_dir, replaced_dbs)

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
                "captures": new_captures,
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


def _legacy_conflict_dbs(
    prev_rows: dict,
    new_captures: dict[str, list[str]],
    captures_here: dict[str, int],
    by_name: dict[str, Path],
) -> set[str]:
    """Per-DB summary rows that cannot stand in for one capture."""
    conflict: set[str] = set()
    for name, row in prev_rows.items():
        if name not in by_name or row.get("capture_id"):
            continue
        cids = [cid for cid, names in new_captures.items() if name in names]
        if len(cids) != 1 or captures_here.get(name, 0) != 1:
            conflict.add(name)
            continue
        if len(new_captures.get(cids[0]) or []) != 1:
            conflict.add(name)
    return conflict


def _expand_legacy_refresh(
    review_cids: set[str],
    new_captures: dict[str, list[str]],
    conflict_dbs: set[str],
) -> None:
    """Refresh every capture an old combined or split row covered.

    A v3 review of ``172557Z`` scores several flights as one row, and the
    later half of 353 lives in ``191825Z``. Once any of those captures is
    refreshed, the leftover combined row would overlap the new reviews, so
    the rest of that group is scored too.
    """
    if not conflict_dbs:
        return
    changed = True
    while changed:
        changed = False
        group_dbs: set[str] = set()
        for cid in review_cids:
            names = new_captures.get(cid) or []
            if any(n in conflict_dbs for n in names):
                group_dbs.update(names)
        for cid, names in new_captures.items():
            if cid not in review_cids and any(n in group_dbs for n in names):
                review_cids.add(cid)
                changed = True


def _legacy_group_row(
    prev_rows: dict,
    names: list[str],
    captures_here: dict[str, int],
    conflict_dbs: set[str],
) -> dict | None:
    rows = []
    for name in names:
        if name not in conflict_dbs:
            continue
        row = prev_rows.get(name)
        if row is not None and not row.get("capture_id"):
            rows.append(row)
    if not rows:
        return None
    rows.sort(
        key=lambda r: (
            0 if captures_here.get(str(r.get("session") or ""), 0) > 1 else 1,
            str(r.get("session") or ""),
        )
    )
    return rows[0]


def _prev_review_for(
    prev_rows: dict,
    capture_id: str,
    members: list[Path],
    *,
    captures_here: dict[str, int] | None = None,
) -> dict | None:
    if capture_id in prev_rows:
        return _review_from_summary_row(prev_rows[capture_id])
    for row in prev_rows.values():
        if row.get("capture_id") == capture_id:
            return _review_from_summary_row(row)
    # A v3 row is keyed by the DB filename. Reuse it only when that
    # recording holds exactly this one capture.
    if len(members) != 1:
        return None
    path = members[0]
    row = prev_rows.get(path.name)
    if row is None:
        return None
    if row.get("capture_id") and row.get("capture_id") != capture_id:
        return None
    if (captures_here or {}).get(path.name, 1) != 1:
        return None
    return _review_from_summary_row(row)


def _read_cached_review(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    review = data.get("review")
    return review if isinstance(review, dict) else None


def _hydrate_review_times(review: dict, cache_dir: Path | None, names: list) -> dict:
    """Fill ``t1_unix`` so raw-JPI overlap can see a reused summary row."""
    out = dict(review)
    if out.get("t1_unix") is None and cache_dir is not None:
        for name in names:
            if not name:
                continue
            cached = _read_cached_review(flight_cache_path(cache_dir, str(name)))
            if cached is None:
                continue
            if cached.get("t1_unix") is not None:
                out["t1_unix"] = cached["t1_unix"]
            if out.get("t0_unix") is None and cached.get("t0_unix") is not None:
                out["t0_unix"] = cached["t0_unix"]
            if out.get("t1_unix") is not None:
                break
    if out.get("t1_unix") is None:
        out["t1_unix"] = out.get("t0_unix")
    return out


def _drop_replaced_db_caches(cache_dir: Path, db_names: set[str]) -> None:
    """Remove v3 ``<session>.db.json`` files after those flights were rescored."""
    for name in db_names:
        if not str(name).endswith(".db"):
            continue
        path = flight_cache_path(cache_dir, name)
        try:
            path.unlink()
        except FileNotFoundError:
            pass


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
        "t1_unix": row.get("t1_unix"),
        "n_samples": 1,
        "capture_id": row.get("capture_id"),
        "flight_start": row.get("flight_start"),
        "sessions": row.get("sessions"),
    }



def _overlaps_any(t0: float, t1: float, covered: list[tuple]) -> bool:
    for a, b in covered:
        if a is None:
            continue
        end = a if b is None else b
        if min(t1, end) - max(t0, a) > -_OVERLAP_S:
            return True
    return False
