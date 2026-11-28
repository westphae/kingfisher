"""Reference TIT peak per cruise RPM, from a dedicated lean-find flight.

The peak is a property of the engine at a given RPM and wide-open throttle,
not of each flight. Eric finds it once per RPM by sweeping the mixture
slowly through peak at cruise (2300 RPM on 08/30/26, JPI flight 306) and
every later flight measures lean of peak against that stored number.
The maximum TIT of an ordinary flight is not the peak: a flight flown
lean of peak never reaches it.

``derive_reference`` finds the slow sweeps in one flight: at steady RPM and
MAP, fuel flow passes through a TIT maximum with TIT at least 20°F lower
on both sides. The TIT probe lags, so a leaning sweep reports the peak at
a lower fuel flow than an enriching one; when both directions are present
the peak fuel flow is their mean. The peak TIT is the highest leaning
sweep (the AFMS lean-find direction), else the highest sweep.

``analyze_flights.py engine-peak`` prints the entry, or with ``--write``
merges it into ``ref_peaks`` in ``~/kingfisher/engine/limits.json``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from analysis.engine.limits import Limits, default_limits_path, load_limits
from analysis.engine.stats import rolling_median
from analysis.engine.trace import Trace, from_connection, from_flight


@dataclass
class Sweep:
    i: int
    tit_f: float
    ff_gph: float
    direction: str  # lean or enrich
    rpm: float
    map_inhg: float
    egt_f: float


def reference_for(lim: Limits, rpm: float) -> tuple[int, dict] | None:
    """The stored reference whose RPM is nearest ``rpm`` within the tolerance.

    An entry needs a peak TIT or, for a provisional estimate, a peak fuel flow.
    """
    if rpm is None or not np.isfinite(rpm):
        return None
    best = None
    for key, entry in (lim.ref_peaks or {}).items():
        try:
            ref_rpm = int(float(key))
            tit = _num(entry.get("tit_f"))
            ff = _num(entry.get("ff_gph"))
        except (AttributeError, TypeError, ValueError):
            continue
        if tit is None and ff is None:
            continue
        gap = abs(float(rpm) - ref_rpm)
        if gap <= lim.ref_peak_rpm_tol and (best is None or gap < best[0]):
            best = (gap, ref_rpm, entry)
    if best is None:
        return None
    return best[1], best[2]


def _num(v) -> float | None:
    if v is None:
        return None
    x = float(v)
    return x if np.isfinite(x) else None


def is_provisional(entry: dict) -> bool:
    """An estimate (``provisional``) or an entry with no measured peak TIT."""
    return bool(entry.get("provisional")) or _num(entry.get("tit_f")) is None


def find_sweeps(tr: Trace, rpm: float, *, rpm_tol: float = 60.0, window_s: float = 90.0, drop_f: float = 20.0) -> list[Sweep]:
    tit = rolling_median(tr.tit, 3)
    ff = rolling_median(tr.ff, 3)
    w = max(3, int(round(window_s / max(tr.dt_s, 0.5))))
    n = tr.n
    hottest = np.full(n, np.nan)
    if tr.egt is not None:
        with np.errstate(all="ignore"):
            ok = np.isfinite(tr.egt).any(axis=1)
            hottest[ok] = np.nanmax(tr.egt[ok], axis=1)
    out: list[Sweep] = []
    i = w
    while i < n - w:
        lo, hi = i - w, i + w + 1
        win = tit[lo:hi]
        if (
            not np.isfinite(tit[i])
            or tit[i] < np.nanmax(win)
            or np.any(np.abs(tr.rpm[lo:hi] - rpm) > rpm_tol)
            or not np.isfinite(tr.map_inhg[lo:hi]).all()
            or np.ptp(tr.map_inhg[lo:hi]) > 1.0
            or (tr.segment is not None and np.ptp(tr.segment[lo:hi]) != 0)
        ):
            i += 1
            continue
        left = tit[lo:i]
        right = tit[i + 1 : hi]
        if not (np.isfinite(left).any() and np.isfinite(right).any()):
            i += 1
            continue
        li = lo + int(np.nanargmin(left))
        ri = i + 1 + int(np.nanargmin(right))
        peak = float(tit[i])
        if peak - tit[li] < drop_f or peak - tit[ri] < drop_f:
            i += 1
            continue
        # Fuel flow at the TIT plateau (the EDM holds TIT between updates).
        top = np.flatnonzero(np.isfinite(tit[lo:hi]) & (tit[lo:hi] >= peak - 2.0)) + lo
        ff_peak = float(np.nanmean(ff[top]))
        ff_l, ff_r = float(ff[li]), float(ff[ri])
        if not ((ff_l - ff_peak) * (ff_r - ff_peak) < 0 and abs(ff_l - ff_r) >= 1.5):
            i += 1
            continue
        out.append(
            Sweep(
                i=i,
                tit_f=peak,
                ff_gph=ff_peak,
                direction="lean" if ff_r < ff_l else "enrich",
                rpm=float(np.nanmedian(tr.rpm[lo:hi])),
                map_inhg=float(np.nanmedian(tr.map_inhg[lo:hi])),
                egt_f=float(np.nanmax(hottest[top])) if np.isfinite(hottest[top]).any() else float("nan"),
            )
        )
        i = ri + 1
    return out


def derive_reference(tr: Trace, rpm: float, *, source: str = "", rpm_tol: float = 60.0) -> dict | None:
    sweeps = find_sweeps(tr, rpm, rpm_tol=rpm_tol)
    if not sweeps:
        return None
    lean = [s for s in sweeps if s.direction == "lean"]
    enrich = [s for s in sweeps if s.direction == "enrich"]
    top = max(lean or sweeps, key=lambda s: s.tit_f)
    if lean and enrich:
        ff_peak = 0.5 * (float(np.median([s.ff_gph for s in lean])) + float(np.median([s.ff_gph for s in enrich])))
    else:
        ff_peak = float(np.median([s.ff_gph for s in sweeps]))
    when = datetime.fromtimestamp(float(tr.t[top.i]), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    egts = [s.egt_f for s in sweeps if np.isfinite(s.egt_f)]
    return {
        "tit_f": round(top.tit_f, 0),
        "ff_gph": round(ff_peak, 1),
        "egt_f": round(max(egts), 0) if egts else None,
        "map_inhg": round(float(np.median([s.map_inhg for s in sweeps])), 1),
        "sweeps": len(sweeps),
        "source": (source + " " if source else "") + f"peak at {when}",
        "detail": [
            {"t": datetime.fromtimestamp(float(tr.t[s.i]), tz=timezone.utc).strftime("%H:%M:%SZ"), "dir": s.direction, "tit_f": round(s.tit_f), "ff_gph": round(s.ff_gph, 1)}
            for s in sweeps
        ],
    }


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "engine-peak",
        help="derive the reference TIT peak for one RPM from a lean-find flight",
    )
    p.add_argument("--rpm", type=int, required=True, help="cruise RPM of the lean find (2300, 2500)")
    p.add_argument("--db", type=Path, default=None, help="Kingfisher flight SQLite with merged JPI rows")
    p.add_argument("--jpi", type=Path, default=None, help="raw EDM-930 download")
    p.add_argument("--jpi-flight", type=int, default=None, help="flight number in --jpi")
    p.add_argument("--rpm-tol", type=float, default=60.0)
    p.add_argument(
        "--write",
        nargs="?",
        const=str(default_limits_path()),
        default=None,
        help="merge into ref_peaks in this limits.json (default ~/kingfisher/engine/limits.json)",
    )


def cmd_engine_peak(args: argparse.Namespace) -> int:
    if (args.db is None) == (args.jpi is None):
        print("pass exactly one of --db or --jpi", file=sys.stderr)
        return 2
    if args.db is not None:
        conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
        try:
            tr = from_connection(conn, Path(args.db).name)
        finally:
            conn.close()
        source = Path(args.db).name
    else:
        from analysis.jpi.parse import parse_file

        flights = [f for f in parse_file(args.jpi).flights if f.samples]
        if args.jpi_flight is not None:
            flights = [f for f in flights if f.flight_id == args.jpi_flight]
        if len(flights) != 1:
            print("pick one flight with --jpi-flight", file=sys.stderr)
            return 2
        tr = from_flight(flights[0], args.jpi.name)
        source = f"JPI flight {flights[0].flight_id} ({args.jpi.name})"
    if tr is None:
        print("no engine data", file=sys.stderr)
        return 2
    ref = derive_reference(tr, args.rpm, source=source, rpm_tol=args.rpm_tol)
    if ref is None:
        print(f"no slow mixture sweep through a TIT peak at {args.rpm} RPM", file=sys.stderr)
        return 1
    print(json.dumps({str(args.rpm): ref}, indent=2))
    if args.write:
        path = Path(args.write)
        data = {}
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
        peaks = dict(data.get("ref_peaks") or {})
        peaks[str(args.rpm)] = {k: v for k, v in ref.items() if k != "detail"}
        data["ref_peaks"] = peaks
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"wrote ref_peaks[{args.rpm}] to {path}", file=sys.stderr)
        load_limits(path)
    return 0
