#!/usr/bin/env python3
"""Kingfisher flight DB catalog + health analysis CLI.

Examples (from repo root; uses uv workspace — see docs/python.md):
  uv run --project analysis python scripts/analyze_flights.py catalog
  uv run --project analysis python scripts/analyze_flights.py health --flights-only
  uv run --project analysis python scripts/analyze_flights.py windows
  uv run --project analysis python scripts/analyze_flights.py report
  uv run --project analysis python scripts/analyze_flights.py cal-accel --json ~/kingfisher/calibration/cabin_imu_….json
  uv run --project analysis python scripts/analyze_flights.py all
  uv run --project analysis python scripts/analyze_flights.py jpi --jpi FILE.jpi --db FLIGHT.sqlite [--flight N] [--apply]
  uv run --project analysis python scripts/analyze_flights.py jpi-auto
  uv run --project analysis python scripts/analyze_flights.py engine --db FLIGHT.sqlite
  uv run --project analysis python scripts/analyze_flights.py engine --changed
  uv run --project analysis python scripts/analyze_flights.py engine --all
  uv run --project analysis python scripts/analyze_flights.py serve
  uv run --project analysis python scripts/analyze_flights.py wx-auto
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running without install: repo root on sys.path
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from analysis.cal_accel import run as run_cal_accel
from analysis.engine.cli import add_parser as add_engine_parser
from analysis.engine.cli import cmd_engine
from analysis.engine.peak import add_parser as add_engine_peak_parser
from analysis.engine.peak import cmd_engine_peak
from analysis.jpi.auto import add_parser as add_jpi_auto_parser
from analysis.jpi.auto import cmd_jpi_auto
from analysis.jpi.cli import add_parser as add_jpi_parser
from analysis.jpi.cli import cmd_jpi
from analysis.wx.auto import add_parser as add_wx_auto_parser
from analysis.wx.auto import cmd_wx_auto
from analysis.performance import summarize
from analysis.catalog import load_catalog, scan_flights_dir, update_catalog, write_catalog
from analysis.health import analyze_health, write_health_report
from analysis.report import write_ledger
from analysis.noise import run_noise_study, write_sensor_noise_md
from analysis.windows import WindowParams, process_dbs


def default_flights_dir() -> Path:
    import os
    override = os.environ.get("KINGFISHER_FLIGHTS_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / "kingfisher" / "flights"


def default_cache_dir() -> Path:
    return Path.home() / "kingfisher" / "analysis-cache"


def default_ledger() -> Path:
    return _ROOT / "docs" / "analysis" / "ledger.md"


def cmd_perf(args: argparse.Namespace) -> int:
    import sqlite3

    path = Path(args.file)
    if not path.is_file():
        print(f"flight db not found: {path}", file=sys.stderr)
        print(
            "Required for a full reduction: gps, bmp581 static pressure and "
            "temperature, ms4525 or airspeed ΔP, press_alt.vs_ms, "
            "compass.heading_true_deg. See docs/research-program.md.",
            file=sys.stderr,
        )
        return 2
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        print(summarize(conn, dp_zero_pa=args.dp_zero_pa).text(), end="")
    finally:
        conn.close()
    return 0


def cmd_catalog(args: argparse.Namespace) -> int:
    flights = Path(args.flights_dir)
    if not flights.is_dir():
        print(f"flights dir not found: {flights}", file=sys.stderr)
        return 1
    out = Path(args.catalog)
    if getattr(args, "changed", False):
        entries, st = update_catalog(flights, out)
        print(
            f"catalog: {st['n_dbs']} flight DB(s), {st['n_inspected']} inspected, "
            f"{st['n_reused']} reused, {st['n_live']} live skipped",
            file=sys.stderr,
        )
    else:
        print(f"Scanning {flights} …")
        entries = scan_flights_dir(flights)
    write_catalog(entries, out)
    by: dict[str, int] = {}
    for e in entries:
        by[e.class_] = by.get(e.class_, 0) + 1
    print(f"Wrote {out} ({len(entries)} sessions)")
    for k in sorted(by):
        print(f"  {k}: {by[k]}")
    return 0


def cmd_health(args: argparse.Namespace) -> int:
    catalog_path = Path(args.catalog)
    if not catalog_path.is_file():
        print(f"catalog missing; run catalog first: {catalog_path}", file=sys.stderr)
        return 1
    cat = load_catalog(catalog_path)
    sessions = cat.get("sessions", [])
    if args.file:
        want = {Path(args.file).name}
        sessions = [s for s in sessions if s["file"] in want]
    elif args.flights_only:
        sessions = [s for s in sessions if s.get("class") == "flight"]

    results = []
    for i, s in enumerate(sessions, 1):
        path = Path(s["path"])
        if not path.is_file():
            path = Path(args.flights_dir) / s["file"]
        print(f"[{i}/{len(sessions)}] health {path.name} …")
        results.append(analyze_health(path, max_rows=args.max_rows))

    out = Path(args.health)
    write_health_report(results, out)
    print(f"Wrote {out}")
    for r in results:
        print(f"  {r.file}: grade={r.grade} coverage={r.coverage} "
              f"airborne={r.airborne_min}m pod_gaps={r.aligned_pod_gaps_gt_1s}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    catalog_path = Path(args.catalog)
    if not catalog_path.is_file():
        print(f"catalog missing; run catalog first: {catalog_path}", file=sys.stderr)
        return 1
    cat = load_catalog(catalog_path)
    health = None
    hp = Path(args.health)
    if hp.is_file():
        health = json.loads(hp.read_text(encoding="utf-8"))
    ledger = Path(args.ledger)
    write_ledger(cat, ledger, health=health)
    print(f"Wrote {ledger}")
    return 0


def cmd_windows(args: argparse.Namespace) -> int:
    flights = Path(args.flights_dir)
    if not flights.is_dir():
        print(f"flights dir not found: {flights}", file=sys.stderr)
        return 1
    if args.file:
        paths = [Path(args.file)]
        if not paths[0].is_file():
            paths = [flights / Path(args.file).name]
        if not paths[0].is_file():
            print(f"DB not found: {args.file}", file=sys.stderr)
            return 1
    else:
        paths = sorted(flights.glob("*.db"))
    if not paths:
        print("no .db files to process", file=sys.stderr)
        return 1
    params = WindowParams(
        epoch_s=args.epoch_s,
        gs_flight_kt=args.gs_flight,
        gs_taxi_kt=args.gs_taxi,
        transient_max_s=args.transient_max_s,
    )
    out = Path(args.windows_dir)
    print(f"Labeling {len(paths)} sessions → {out}")
    results = process_dbs(
        paths,
        out,
        params=params,
        rebuild_all=not args.no_compact,
    )
    ok = sum(1 for r in results if not r.error)
    empty = sum(1 for r in results if r.error and "no timed samples" in (r.error or ""))
    hard = len(results) - ok - empty
    print(f"Done: {ok}/{len(results)} ok" + (f", {empty} empty/no IMU+GPS" if empty else ""))
    return 1 if hard else 0


def cmd_noise(args: argparse.Namespace) -> int:
    flights = Path(args.flights_dir)
    windows_dir = Path(args.windows_dir)
    out_dir = Path(args.noise_dir)
    if not (windows_dir / "segments_all.parquet").is_file():
        print(
            f"missing {windows_dir / 'segments_all.parquet'}; run `windows` first",
            file=sys.stderr,
        )
        return 1
    print(f"Noise study on stationary windows → {out_dir}")
    summary = run_noise_study(
        flights,
        windows_dir,
        out_dir,
        max_samples=args.max_samples,
        min_stationary_s=args.min_stationary_s,
    )
    md = Path(args.noise_md)
    write_sensor_noise_md(summary, md, out_dir)
    print(f"Wrote {out_dir / 'summary.json'}")
    print(f"Wrote {md}")
    print(
        f"sessions_ok={summary.get('n_sessions_ok')} "
        f"accel_|a|={summary.get('accel_mean_norm_median')} "
        f"scale_hint={summary.get('accel_scale_hint')}"
    )
    return 0


def cmd_cal_accel(args: argparse.Namespace) -> int:
    path = Path(args.json)
    if not path.is_file():
        print(f"cal JSON not found: {path}", file=sys.stderr)
        return 1
    plot_path = None
    if args.plot is not False:
        # --plot with optional path; default under analysis-cache
        plot_path = args.plot if args.plot is not None else (
            Path(args.noise_dir).parent / "cal_accel_norms.png"
        )
    run_cal_accel(path, plot_path=plot_path)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from analysis.web import serve

    flights = Path(args.flights_dir)
    if not flights.is_dir():
        print(f"flights dir not found: {flights}", file=sys.stderr)
        return 1
    serve(
        flights_dir=flights,
        catalog_path=Path(args.catalog),
        host=args.host,
        port=args.port,
    )
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    rc = cmd_catalog(args)
    if rc:
        return rc
    # Force flights-only health for all
    args.flights_only = True
    args.file = None
    rc = cmd_health(args)
    if rc:
        return rc
    return cmd_report(args)


def build_parser() -> argparse.ArgumentParser:
    cache = default_cache_dir()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--flights-dir",
        type=Path,
        default=default_flights_dir(),
        help="directory of *.db sessions",
    )
    p.add_argument(
        "--catalog",
        type=Path,
        default=cache / "catalog.json",
        help="catalog JSON output/input",
    )
    p.add_argument(
        "--health",
        type=Path,
        default=cache / "health.json",
        help="health JSON output/input",
    )
    p.add_argument(
        "--ledger",
        type=Path,
        default=default_ledger(),
        help="markdown ledger path",
    )
    p.add_argument(
        "--max-rows",
        type=int,
        default=400_000,
        help="max timestamp rows sampled per table for health",
    )
    p.add_argument(
        "--windows-dir",
        type=Path,
        default=cache / "windows",
        help="motion-window parquet dataset root",
    )
    p.add_argument(
        "--noise-dir",
        type=Path,
        default=cache / "noise",
        help="noise study plots + summary.json",
    )
    p.add_argument(
        "--noise-md",
        type=Path,
        default=_ROOT / "docs" / "analysis" / "sensor_noise.md",
        help="noise report markdown path",
    )

    sub = p.add_subparsers(dest="cmd", required=True)

    cg = sub.add_parser("catalog", help="classify all DBs → catalog.json")
    cg.add_argument(
        "--flights-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="directory of *.db sessions (also accepted before the subcommand)",
    )
    cg.add_argument(
        "--changed",
        action="store_true",
        help="only inspect new or changed DBs and keep the rest (the timer path)",
    )
    h = sub.add_parser("health", help="sampling/gap health for sessions")
    h.add_argument("--flights-only", action="store_true", help="only class=flight")
    h.add_argument("--file", type=str, default=None, help="single DB basename or path")
    w = sub.add_parser(
        "windows",
        help="label stationary/taxi/flight/transient epochs → parquet",
    )
    w.add_argument("--file", type=str, default=None, help="single DB basename or path")
    w.add_argument("--epoch-s", type=float, default=1.0, help="epoch length (seconds)")
    w.add_argument("--gs-flight", type=float, default=40.0, help="flight if gs ≥ this (kt)")
    w.add_argument("--gs-taxi", type=float, default=5.0, help="taxi if gs ≥ this (kt)")
    w.add_argument(
        "--transient-max-s",
        type=float,
        default=20.0,
        help="documented bump length hint (IMU-only motion stays transient)",
    )
    w.add_argument(
        "--no-compact",
        action="store_true",
        help="skip rebuilding segments_all.parquet",
    )
    n = sub.add_parser(
        "noise",
        help="Phase 1: noise on stationary windows → sensor_noise.md",
    )
    n.add_argument(
        "--max-samples",
        type=int,
        default=80_000,
        help="max samples per sensor per session",
    )
    n.add_argument(
        "--min-stationary-s",
        type=float,
        default=120.0,
        help="skip sessions with less stationary time",
    )
    sub.add_parser("report", help="regenerate docs/analysis/ledger.md")
    ca = sub.add_parser(
        "cal-accel",
        help="Phase 2: re-fit / plot six-position accel cal JSON",
    )
    ca.add_argument(
        "--json",
        type=Path,
        required=True,
        help="~/kingfisher/calibration/cabin_imu_….json",
    )
    ca.add_argument(
        "--plot",
        type=Path,
        nargs="?",
        const=None,
        default=False,
        help="write before/after ‖a‖ PNG (default: <cache>/cal_accel_norms.png)",
    )
    sv = sub.add_parser("serve", help="web UI to browse/plot flight DBs")
    sv.add_argument("--host", default="0.0.0.0")
    sv.add_argument("--port", type=int, default=8765)
    sub.add_parser("all", help="catalog + health(flights) + report")
    pf = sub.add_parser(
        "perf",
        help="CAS/TAS/density altitude/ROC/wind geometry for one flight DB",
    )
    pf.add_argument("--file", type=Path, required=True, help="one flight SQLite DB")
    pf.add_argument(
        "--dp-zero-pa",
        type=float,
        default=0.0,
        help="subtract from raw ms4525 ΔP when airspeed_dp_cal_pa is absent",
    )
    add_jpi_parser(sub)
    add_jpi_auto_parser(sub)
    add_engine_parser(sub)
    add_engine_peak_parser(sub)
    add_wx_auto_parser(sub)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "catalog":
        return cmd_catalog(args)
    if args.cmd == "health":
        return cmd_health(args)
    if args.cmd == "windows":
        return cmd_windows(args)
    if args.cmd == "noise":
        return cmd_noise(args)
    if args.cmd == "report":
        return cmd_report(args)
    if args.cmd == "cal-accel":
        return cmd_cal_accel(args)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "all":
        return cmd_all(args)
    if args.cmd == "perf":
        return cmd_perf(args)
    if args.cmd == "jpi":
        return cmd_jpi(args)
    if args.cmd == "jpi-auto":
        return cmd_jpi_auto(args)
    if args.cmd == "engine":
        return cmd_engine(args)
    if args.cmd == "engine-peak":
        return cmd_engine_peak(args)
    if args.cmd == "wx-auto":
        return cmd_wx_auto(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
