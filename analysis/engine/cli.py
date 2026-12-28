"""``analyze_flights.py engine`` — one flight, or every flight."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from analysis.engine.format import format_review, format_summary
from analysis.engine.limits import load_limits
from analysis.engine.run import review_all, review_jpi_flight, review_session
from analysis.engine.summary import summarize
from analysis.jpi.duplicates import flag_sessions
from analysis.jpi.parse import ParseError, parse_file


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "engine",
        help="AFMS engine review for one flight DB or every flight",
    )
    p.add_argument(
        "--flights-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="directory of *.db sessions (also accepted before the subcommand)",
    )
    p.add_argument("--db", type=Path, default=None, help="one Kingfisher flight SQLite")
    p.add_argument(
        "--all",
        action="store_true",
        help="force a full re-review of every flight DB and unmerged raw JPI (ignores cache)",
    )
    p.add_argument(
        "--changed",
        action="store_true",
        help="only review new or changed flights (default when --db/--jpi/--all are omitted)",
    )
    p.add_argument(
        "--resync-jpi",
        action="store_true",
        help="re-parse and re-review every raw U*.JPI download (manual; the timer only reviews new or changed files)",
    )
    p.add_argument(
        "--refresh-db",
        action="append",
        default=[],
        metavar="NAME",
        help="with --changed: re-review this flight DB (file name) even if unchanged, "
        "e.g. after a reviewer change; repeatable. Other stale reviews are kept.",
    )
    p.add_argument(
        "--refresh-jpi",
        action="append",
        default=[],
        metavar="NAME",
        help="with --changed: re-parse this raw U*.JPI download even if unchanged, "
        "e.g. after a seeded cache omitted a flight that is no longer DB-backed; "
        "repeatable. Other raw files are left cached.",
    )
    p.add_argument("--jpi", type=Path, default=None, help="review a raw EDM-930 download (no Kingfisher DB)")
    p.add_argument(
        "--jpi-flight",
        type=int,
        default=None,
        help="which flight in --jpi (default: every flight in the file)",
    )
    p.add_argument("--jpi-dir", type=Path, default=None, help="with --all, raw U*.JPI not already merged")
    p.add_argument("--limits", type=Path, default=None, help="JSON overrides (default ~/kingfisher/engine/limits.json)")
    p.add_argument("--cache-dir", type=Path, default=None, help="default <analysis-cache>/engine")
    p.add_argument("--json", action="store_true", help="print the review JSON instead of the scorecard")


def cmd_engine(args: argparse.Namespace) -> int:
    limits = load_limits(args.limits)
    cache = args.cache_dir
    if cache is None and getattr(args, "catalog", None):
        cache = Path(args.catalog).parent / "engine"
    if (
        args.db is None
        and not args.all
        and not getattr(args, "changed", False)
        and not getattr(args, "resync_jpi", False)
        and not getattr(args, "refresh_db", None)
        and not getattr(args, "refresh_jpi", None)
        and args.jpi is None
    ):
        # Incremental over --flights-dir is the default timer path.
        if not getattr(args, "flights_dir", None):
            print("pass --db, --all, --changed, or --jpi", file=sys.stderr)
            return 2
    if args.db is not None:
        path = Path(args.db)
        if not path.is_file():
            print(f"flight db not found: {path}", file=sys.stderr)
            return 2
        reviews = review_session(path, limits, cache, flights_dir=path.parent)
        if args.json and len(reviews) != 1:
            print(json.dumps(reviews, indent=2, allow_nan=False))
        else:
            for review in reviews:
                _emit(review, args.json)
        return 0
    if args.jpi is not None:
        path = Path(args.jpi)
        if not path.is_file():
            print(f"JPI file not found: {path}", file=sys.stderr)
            return 2
        try:
            download = parse_file(path)
        except ParseError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        flights = [f for f in download.flights if f.samples]
        if args.jpi_flight is not None:
            flights = [f for f in flights if f.flight_id == args.jpi_flight]
            if not flights:
                print(f"no flight {args.jpi_flight} in {path.name}", file=sys.stderr)
                return 2
        for flight in flights:
            review = review_jpi_flight(flight, f"{path.name}#flight{flight.flight_id}", limits)
            _emit(review, args.json)
        return 0
    flights_dir = Path(args.flights_dir)
    jpi_dir = args.jpi_dir
    if jpi_dir is None:
        default_raw = Path.home() / "kingfisher" / "engine" / "raw"
        jpi_dir = default_raw if default_raw.is_dir() else None
    force = bool(args.all)
    resync = bool(getattr(args, "resync_jpi", False))
    reviews, stats = review_all(
        flights_dir,
        limits,
        cache_dir=cache,
        jpi_dir=jpi_dir,
        force=force,
        resync_jpi=resync,
        refresh=set(getattr(args, "refresh_db", None) or []),
        refresh_jpi=set(getattr(args, "refresh_jpi", None) or []),
    )
    print(
        f"engine: {stats['n_dbs']} flight DB(s), {stats['n_reviewed']} reviewed, "
        f"{stats['n_reused']} reused, {stats.get('n_jpi_parsed', 0)} raw JPI parsed, "
        f"force={int(force)} resync_jpi={int(resync)}",
        file=sys.stderr,
    )
    if stats.get("n_db_stale"):
        print(
            f"engine: {stats['n_db_stale']} flight DB(s) keep a review from an older reviewer "
            "or limits; run `engine --refresh-db NAME` for one or `engine --all` for every flight",
            file=sys.stderr,
        )
    if stats.get("n_jpi_stale"):
        print(
            f"engine: {stats['n_jpi_stale']} raw JPI file(s) keep a review from an older reviewer "
            "or limits; run `engine --resync-jpi` to refresh them",
            file=sys.stderr,
        )
    previous = {}
    if cache is not None and (cache / "summary.json").is_file():
        try:
            previous = json.loads((cache / "summary.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = {}
    if flights_dir.is_dir():
        flags = flag_sessions(
            flights_dir,
            cache_dir=cache,
            force=force,
            previous_flags=previous.get("flags") or [],
        )
    else:
        flags = previous.get("flags") or []
    if not reviews and previous:
        summary = dict(previous)
        summary["flags"] = flags
    else:
        summary = summarize(reviews, flags)
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "summary.json").write_text(
            json.dumps(summary, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        print(f"wrote {cache / 'summary.json'}", file=sys.stderr)
    if args.json:
        print(json.dumps(summary, indent=2, allow_nan=False))
    else:
        print(format_summary(summary), end="")
    return 0


def _emit(review: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(review, indent=2, allow_nan=False))
    else:
        print(format_review(review), end="")
