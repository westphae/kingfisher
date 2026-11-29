"""Host-agnostic weather enrichment for Kingfisher flight databases.

The same entry point runs on kf-pi, artoo, or any other machine. Paths come
from flags or ``KINGFISHER_FLIGHTS_DIR`` / ``KINGFISHER_WX_CACHE`` /
``KINGFISHER_WX_LEDGER``. Remote copy/sync is a deployment choice layered on
this core, not a separate code path.

Incremental by default: a database whose size, mtime, and ``wx_version``
match the ledger is left alone. ``--resync`` rebuilds every selected DB.
Live recorder sessions (same 120 s WAL heuristic as JPI ingest) are skipped.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from analysis.jpi.auto import _live_names
from analysis.wx.const import (
    FD_RETIRED_UTC,
    WX_VERSION,
    default_cache_dir,
    default_flights_dir,
    default_ledger_path,
)
from analysis.wx.iem import fetch_asos1min, fetch_fd, fetch_metars, fetch_tafs
from analysis.airports import detect_airports
from analysis.wx.stations import load_catalog, nearest, prefer_station
from analysis.wx.store import WxBundle, build_samples, read_version, write_bundle
from analysis.wx.track import load_track


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _connect(db: Path, *, write: bool) -> sqlite3.Connection:
    if write:
        conn = sqlite3.connect(db, timeout=5.0)
    else:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5.0)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA mmap_size=0")
    conn.execute("PRAGMA cache_size=-2048")
    return conn


def _load_ledger(path: Path) -> dict:
    if not path.is_file():
        return {"version": 1, "wx_version": WX_VERSION, "dbs": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ledger unreadable, starting a new one: {exc}", file=sys.stderr)
        return {"version": 1, "wx_version": WX_VERSION, "dbs": []}
    if not isinstance(data, dict):
        return {"version": 1, "wx_version": WX_VERSION, "dbs": []}
    data.setdefault("dbs", [])
    return data


def _write_ledger(path: Path, ledger: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(ledger, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def _db_stamp(path: Path) -> tuple[int, int]:
    st = path.stat()
    return int(st.st_size), int(st.st_mtime)


def _ledger_row(ledger: dict, name: str) -> dict | None:
    for row in ledger.get("dbs") or []:
        if row.get("name") == name:
            return row
    return None


def _upsert_ledger(ledger: dict, row: dict) -> None:
    rows = ledger.setdefault("dbs", [])
    for i, prev in enumerate(rows):
        if prev.get("name") == row["name"]:
            rows[i] = row
            return
    rows.append(row)


def _unchanged(path: Path, prev: dict | None, *, resync: bool) -> bool:
    if resync or prev is None:
        return False
    try:
        size, mtime = _db_stamp(path)
    except OSError:
        return False
    if int(prev.get("size") or 0) != size:
        return False
    if int(prev.get("mtime") or 0) != mtime:
        return False
    try:
        ver = int(prev.get("wx_version"))
    except (TypeError, ValueError):
        return False
    return ver == WX_VERSION and prev.get("status") == "ok"


MAX_METAR_STATIONS = 16
MAX_TAF_STATIONS = 4


def _track_waypoints(track):
    """First, mid, last, highest, and ~15 min samples — skip invalid fixes."""
    minutes = [
        m
        for m in track.minutes
        if abs(m.lat) > 0.01 and abs(m.lon) > 0.01
    ]
    if not minutes:
        return []
    picks = [minutes[0], minutes[len(minutes) // 2], minutes[-1], max(minutes, key=lambda m: m.alt_msl_ft)]
    step = max(1, 15)
    picks.extend(minutes[::step])
    # unique by ts
    seen: set[int] = set()
    out = []
    for m in picks:
        if m.ts_ns in seen:
            continue
        seen.add(m.ts_ns)
        out.append(m)
    return out


def _ends_and_catalog(db: Path, cache_dir: Path, conn=None):
    """Airport ends plus the IEM/builtin station catalog."""
    catalog = load_catalog(cache_dir)
    close = False
    if conn is None:
        conn = _connect(db, write=False)
        close = True
    try:
        ends = detect_airports(conn)
    finally:
        if close:
            conn.close()
    return ends, catalog


def _metar_ids_for(track, ends=None, catalog=None) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()

    def add(more: list[str]) -> None:
        for key in more:
            if key and key not in seen:
                seen.add(key)
                ids.append(key)

    # Prefer the takeoff and landing field's own ASOS/AWOS when it exists.
    if ends and ends.takeoff:
        add(prefer_station(ends.takeoff.lid, ends.takeoff.lat, ends.takeoff.lon,
                           kind="metar", catalog=catalog, limit=4))
    if ends and ends.landing:
        add(prefer_station(ends.landing.lid, ends.landing.lat, ends.landing.lon,
                           kind="metar", catalog=catalog, limit=4))
    for sample in _track_waypoints(track):
        add(prefer_station(None, sample.lat, sample.lon, kind="metar",
                           catalog=catalog, limit=4, max_km=250))
    return ids[:MAX_METAR_STATIONS]


def _taf_ids_for(track, ends=None, catalog=None) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()

    def add(more: list[str]) -> None:
        for key in more:
            if key and key not in seen:
                seen.add(key)
                ids.append(key)

    points = []
    if ends and ends.takeoff:
        points.append((ends.takeoff.lid, ends.takeoff.lat, ends.takeoff.lon))
    if ends and ends.landing:
        points.append((ends.landing.lid, ends.landing.lat, ends.landing.lon))
    for sample in _track_waypoints(track)[:3]:
        points.append((None, sample.lat, sample.lon))
    for ident, lat, lon in points:
        add(prefer_station(ident, lat, lon, kind="taf", catalog=catalog, limit=2, max_km=400))
    return ids[:MAX_TAF_STATIONS]


def _fd_ids_for(track) -> list[str]:
    if not track.minutes:
        return []
    pts = _track_waypoints(track) or track.minutes
    mid = pts[len(pts) // 2]
    # FD sites carry kind=fd; also accept metar stations that are known FD points.
    pairs = nearest(mid.lat, mid.lon, kind="fd", limit=3, max_km=400)
    ids = []
    for st, _d in pairs:
        ident = st.ident if st.ident.startswith("K") else "K" + st.ident.lstrip("K")
        if ident not in ids:
            ids.append(ident)
    return ids


def enrich_one(
    db: Path,
    cache_dir: Path,
    *,
    apply: bool = True,
    want_model: bool = True,
    force: bool = False,
    progress=None,
) -> dict:
    """Fetch products and (optionally) write wx_* tables for one flight DB."""
    t0 = time.monotonic()
    conn = _connect(db, write=False)
    try:
        track = load_track(conn)
    finally:
        conn.close()
    if track is None or not track.minutes:
        return {
            "name": db.name,
            "status": "skip",
            "reason": "no gps track",
            "n_samples": 0,
            "elapsed_s": round(time.monotonic() - t0, 2),
        }

    ends, catalog = _ends_and_catalog(db, cache_dir)
    metar_stations = _metar_ids_for(track, ends, catalog)
    taf_stations = _taf_ids_for(track, ends, catalog)
    fd_stations = _fd_ids_for(track)
    if progress:
        progress(f"{db.name}: METAR/ASOS {','.join(metar_stations)} TAF {','.join(taf_stations)}")
    metars = fetch_metars(metar_stations, track.start, track.end, cache_dir, force=force)
    asos = fetch_asos1min(metar_stations, track.start, track.end, cache_dir, force=force)
    tafs = fetch_tafs(taf_stations or metar_stations, track.start, track.end, cache_dir, force=force)
    fds = []
    notes: list[str] = []
    if track.start < FD_RETIRED_UTC and fd_stations:
        if progress:
            progress(f"{db.name}: FD {','.join(fd_stations)}")
        try:
            fds = fetch_fd(fd_stations, track.start, track.end, cache_dir, force=force)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"FD fetch failed: {exc}")
    elif track.start >= FD_RETIRED_UTC:
        notes.append("FD retired 2026-11-03; model analyses used for winds aloft")

    models = {}
    model_name = "none"
    if want_model:
        from analysis.wx.model import interpolate_track, model_deps_available

        ok, reason = model_deps_available()
        if not ok:
            notes.append(f"model skipped: {reason}")
        else:
            if progress:
                progress(f"{db.name}: HRRR/RAP")
            try:
                models, model_name, model_notes = interpolate_track(
                    track, cache_dir, force=force, progress=progress
                )
                notes.extend(model_notes)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"model failed: {exc}")
                model_name = "none"

    samples = build_samples(track, metars, asos, tafs, fds, models=models)
    # Attach FKs after write_bundle inserts products; write_bundle rebuilds
    # if samples is empty, but we pass samples so model points are kept.
    bundle = WxBundle(
        track=track,
        metars=metars,
        asos1min=asos,
        tafs=tafs,
        fds=fds,
        samples=samples,
        model_name=model_name,
        notes=notes,
    )
    n = 0
    if apply:
        wconn = _connect(db, write=True)
        try:
            n = write_bundle(wconn, bundle)
        finally:
            wconn.close()
    else:
        n = len(samples)
    return {
        "name": db.name,
        "status": "ok",
        "reason": "",
        "n_samples": n,
        "n_metar": len(metars),
        "n_asos1min": len(asos),
        "n_taf": len(tafs),
        "n_fd": len(fds),
        "model": model_name,
        "notes": notes,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "wx_version": WX_VERSION,
    }


def run_auto(
    flights_dir: Path,
    cache_dir: Path,
    ledger_path: Path,
    *,
    apply: bool = True,
    resync: bool = False,
    want_model: bool = True,
    only: list[Path] | None = None,
    force: bool = False,
) -> dict:
    flights_dir = flights_dir.expanduser()
    cache_dir = cache_dir.expanduser()
    ledger_path = ledger_path.expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    ledger = _load_ledger(ledger_path)
    if int(ledger.get("wx_version") or 0) != WX_VERSION:
        # A version bump means every previously-ok row is stale, even if
        # size/mtime match. resync is not required; mismatch is enough.
        ledger["wx_version"] = WX_VERSION

    if only:
        dbs = []
        for raw in only:
            path = raw.expanduser()
            if path.is_file():
                dbs.append(path)
            elif (flights_dir / path.name).is_file():
                dbs.append(flights_dir / path.name)
            else:
                print(f"DB not found: {path}", file=sys.stderr)
    else:
        dbs = sorted(flights_dir.glob("*.db"))

    live = _live_names(dbs)
    if live:
        print(
            f"wx-auto: skipping live session(s): {', '.join(sorted(live))}",
            file=sys.stderr,
        )

    stats = {"ok": 0, "skip": 0, "live": 0, "error": 0, "n_dbs": len(dbs)}
    for db in dbs:
        if db.name in live:
            stats["live"] += 1
            continue
        prev = _ledger_row(ledger, db.name)
        if _unchanged(db, prev, resync=resync):
            stats["skip"] += 1
            print(f"wx-auto: skip {db.name} (unchanged)", file=sys.stderr)
            continue
        print(f"wx-auto: {db.name} …", file=sys.stderr)

        def progress(msg: str, _name=db.name) -> None:
            print(f"  {msg}", file=sys.stderr)

        try:
            result = enrich_one(
                db,
                cache_dir,
                apply=apply,
                want_model=want_model,
                force=force,
                progress=progress,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"wx-auto: {db.name} failed: {exc}", file=sys.stderr)
            stats["error"] += 1
            _upsert_ledger(
                ledger,
                {
                    "name": db.name,
                    "status": "error",
                    "reason": str(exc)[:500],
                    "wx_version": WX_VERSION,
                    "updated": _now(),
                },
            )
            _write_ledger(ledger_path, ledger)
            time.sleep(20)
            continue

        size, mtime = (0, 0)
        try:
            size, mtime = _db_stamp(db)
        except OSError:
            pass
        row = {
            "name": db.name,
            "status": result["status"],
            "reason": result.get("reason") or "",
            "n_samples": result.get("n_samples") or 0,
            "model": result.get("model") or "none",
            "notes": result.get("notes") or [],
            "wx_version": WX_VERSION,
            "size": size,
            "mtime": mtime,
            "updated": _now(),
            "elapsed_s": result.get("elapsed_s"),
        }
        _upsert_ledger(ledger, row)
        ledger["updated"] = _now()
        ledger["flights_dir"] = str(flights_dir)
        ledger["cache_dir"] = str(cache_dir)
        ledger["wx_version"] = WX_VERSION
        _write_ledger(ledger_path, ledger)
        if result["status"] == "ok":
            stats["ok"] += 1
            print(
                f"  {db.name}: {result['n_samples']} samples, "
                f"model={result.get('model')} ({result.get('elapsed_s')}s)",
                file=sys.stderr,
            )
        else:
            stats["skip"] += 1
            print(f"  {db.name}: {result['status']} {result.get('reason')}", file=sys.stderr)
    print(
        f"wx-auto: {stats['ok']} written, {stats['skip']} skipped, "
        f"{stats['live']} live, {stats['error']} error",
        file=sys.stderr,
    )
    return stats


def add_parser(sub) -> None:
    p = sub.add_parser(
        "wx-auto",
        help="attach METAR/TAF/ASOS/FD/HRRR weather to flight DBs (host-agnostic)",
    )
    p.add_argument(
        "--flights-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="directory of *.db sessions (also accepted before the subcommand); "
        "env KINGFISHER_FLIGHTS_DIR",
    )
    p.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="GRIB/IEM cache directory (default ~/kingfisher/weather/cache or KINGFISHER_WX_CACHE)",
    )
    p.add_argument(
        "--ledger",
        type=Path,
        default=None,
        help="attempt ledger (default ~/kingfisher/weather/ledger.json or KINGFISHER_WX_LEDGER)",
    )
    p.add_argument(
        "--db",
        type=Path,
        action="append",
        default=None,
        help="only this database (repeatable); path or basename in --flights-dir",
    )
    p.add_argument(
        "--resync",
        action="store_true",
        help="rebuild wx_* on every selected DB, even if the ledger says it is current",
    )
    p.add_argument(
        "--no-model",
        action="store_true",
        help="skip HRRR/RAP (airport products only)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="fetch and interpolate, but do not write wx_* tables",
    )
    p.add_argument(
        "--force-fetch",
        action="store_true",
        help="re-download cached IEM/GRIB files",
    )


def cmd_wx_auto(args) -> int:
    flights = Path(getattr(args, "flights_dir", default_flights_dir()))
    cache = Path(args.cache) if args.cache else default_cache_dir()
    ledger = Path(args.ledger) if args.ledger else default_ledger_path()
    if not flights.is_dir() and not args.db:
        print(f"flights dir not found: {flights}", file=sys.stderr)
        return 2
    run_auto(
        flights_dir=flights,
        cache_dir=cache,
        ledger_path=ledger,
        apply=not args.dry_run,
        resync=args.resync,
        want_model=not args.no_model,
        only=args.db,
        force=args.force_fetch,
    )
    return 0
