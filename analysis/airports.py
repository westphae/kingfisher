"""Takeoff and landing airports from a GPS track.

Uses the same public-domain OurAirports snapshot the cockpit Flights page
embeds (``internal/airports/data/airports.csv.gz``), including small and
private fields such as T74. Paths are host-agnostic: override with
``KINGFISHER_AIRPORTS``. A ground position is labeled only when the nearest
airport is within 4 nm; desk and home sessions stay unlabeled.
"""

from __future__ import annotations

import csv
import gzip
import math
import os
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

# Eric's rule: nearest airport within 4 nm when groundspeed is under 15 kt.
AIRPORT_MAX_NM = 4.0
AIRPORT_MAX_KM = AIRPORT_MAX_NM * 1.852
GROUND_GS_KT = 15.0
GROUND_GS_MPS = GROUND_GS_KT / 1.943844
NM_PER_KM = 1.0 / 1.852
EARTH_KM = 6371.0

# Bump so catalog --changed re-fills airport fields and re-classifies
# sessions whose max_gs was stored in m/s but compared to a knot threshold.
AIRPORTS_VERSION = 1


@dataclass(frozen=True)
class Airport:
    ident: str  # OurAirports ident, e.g. KT74, KCXO
    name: str
    lat: float
    lon: float

    @property
    def lid(self) -> str:
        """FAA-style code for US fields (T74, CXO); otherwise the ident."""
        return display_ident(self.ident)


@dataclass
class AirportRef:
    ident: str
    lid: str
    name: str
    dist_nm: float
    lat: float
    lon: float


@dataclass
class AirportEnds:
    takeoff: AirportRef | None = None
    landing: AirportRef | None = None
    starts_airborne: bool = False
    ends_airborne: bool = False
    ground: bool = False

    @property
    def route(self) -> str | None:
        return route_label(self)


def display_ident(ident: str) -> str:
    """US ident ``K`` + 3-character lid → lid (KT74 → T74, KCXO → CXO)."""
    ident = (ident or "").strip().upper()
    if len(ident) == 4 and ident[0] == "K" and ident[1:].isalnum():
        return ident[1:]
    return ident


def route_label(ends: AirportEnds) -> str | None:
    a = ends.takeoff.lid if ends.takeoff else None
    b = ends.landing.lid if ends.landing else None
    if a and b:
        return a if a == b else f"{a} to {b}"
    return a or b


def default_airports_path() -> Path:
    override = os.environ.get("KINGFISHER_AIRPORTS")
    if override:
        return Path(override).expanduser()
    bundled = (
        Path(__file__).resolve().parents[1]
        / "internal"
        / "airports"
        / "data"
        / "airports.csv.gz"
    )
    if bundled.is_file():
        return bundled
    return Path.home() / "kingfisher" / "airports" / "airports.csv.gz"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    )
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(a)))


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return haversine_km(lat1, lon1, lat2, lon2) * NM_PER_KM


@lru_cache(maxsize=4)
def _load(path_str: str) -> tuple[Airport, ...]:
    path = Path(path_str)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        rows = []
        for rec in csv.reader(handle):
            if len(rec) < 4:
                continue
            # Skip a header if someone drops a raw OurAirports extract here.
            if rec[0].lower() in {"ident", "icao", "id"}:
                continue
            try:
                lat, lon = float(rec[2]), float(rec[3])
            except ValueError:
                continue
            rows.append(Airport(rec[0].strip(), rec[1].strip(), lat, lon))
    return tuple(rows)


def load_airports(path: Path | None = None) -> tuple[Airport, ...]:
    p = path or default_airports_path()
    if not p.is_file():
        raise FileNotFoundError(f"airport database not found: {p}")
    return _load(str(p.resolve()))


def nearest(
    lat: float,
    lon: float,
    *,
    max_nm: float = AIRPORT_MAX_NM,
    path: Path | None = None,
) -> AirportRef | None:
    if abs(lat) < 0.01 and abs(lon) < 0.01:
        return None
    max_km = max_nm * 1.852
    lat_band = max_km / 111.0 + 0.01
    best: Airport | None = None
    best_km = math.inf
    for ap in load_airports(path):
        if abs(ap.lat - lat) > lat_band:
            continue
        d = haversine_km(lat, lon, ap.lat, ap.lon)
        if d < best_km:
            best_km = d
            best = ap
    if best is None or best_km > max_km:
        return None
    return AirportRef(
        ident=best.ident,
        lid=best.lid,
        name=best.name,
        dist_nm=best_km * NM_PER_KM,
        lat=best.lat,
        lon=best.lon,
    )


def lookup(ident: str, path: Path | None = None) -> Airport | None:
    raw = (ident or "").strip().upper()
    if not raw:
        return None
    alts = {raw, "K" + raw if len(raw) == 3 else raw, raw[1:] if raw.startswith("K") and len(raw) == 4 else raw}
    for ap in load_airports(path):
        if ap.ident.upper() in alts or display_ident(ap.ident) in alts:
            return ap
    return None


def _gps_speed_col(conn: sqlite3.Connection) -> str | None:
    cols = [r[1] for r in conn.execute('PRAGMA table_info("gps")')]
    for c in ("gs", "ground_speed", "speed_mps", "speed_kt", "speed"):
        if c in cols:
            return c
    return None


def speed_to_kt(col: str, value: float) -> float:
    if col == "speed_kt":
        return float(value)
    return float(value) * 1.943844


def _has_fix(cols: list[str]) -> bool:
    return "fix" in cols


def detect_airports(conn: sqlite3.Connection, *, max_nm: float = AIRPORT_MAX_NM) -> AirportEnds:
    """Resolve takeoff and landing airports from the GPS stream.

    Uses the last ``gs < 15 kt`` fix before becoming airborne, and the first
    after landing. A session that never goes airborne is labeled only if that
    parked position is within ``max_nm``.
    """
    tables = {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "gps" not in tables:
        return AirportEnds(ground=True)
    cols = [r[1] for r in conn.execute('PRAGMA table_info("gps")')]
    if "lat" not in cols or "lon" not in cols:
        return AirportEnds(ground=True)
    scol = _gps_speed_col(conn)
    if scol is None:
        return AirportEnds(ground=True)

    where = [
        "lat IS NOT NULL",
        "lon IS NOT NULL",
        "ABS(lat) > 0.01",
        "ABS(lon) > 0.01",
        f'"{scol}" IS NOT NULL',
    ]
    if "fix" in cols:
        where.append("fix >= 2")
    clause = " AND ".join(where)
    ground = GROUND_GS_MPS if scol != "speed_kt" else GROUND_GS_KT

    first_air = conn.execute(
        f'SELECT MIN(ts_ns) FROM gps WHERE {clause} AND "{scol}" >= ?',
        (ground,),
    ).fetchone()[0]
    last_air = conn.execute(
        f'SELECT MAX(ts_ns) FROM gps WHERE {clause} AND "{scol}" >= ?',
        (ground,),
    ).fetchone()[0]

    ends = AirportEnds()
    if first_air is None:
        ends.ground = True
        row = conn.execute(
            f"SELECT lat, lon FROM gps WHERE {clause} ORDER BY ts_ns LIMIT 1"
        ).fetchone()
        if row is not None:
            ref = nearest(float(row[0]), float(row[1]), max_nm=max_nm)
            ends.takeoff = ref
            ends.landing = ref
        return ends

    pre = conn.execute(
        f"""
        SELECT lat, lon FROM gps
        WHERE {clause} AND "{scol}" < ? AND ts_ns < ?
        ORDER BY ts_ns DESC LIMIT 1
        """,
        (ground, int(first_air)),
    ).fetchone()
    if pre is None:
        ends.starts_airborne = True
    else:
        ends.takeoff = nearest(float(pre[0]), float(pre[1]), max_nm=max_nm)

    post = conn.execute(
        f"""
        SELECT lat, lon FROM gps
        WHERE {clause} AND "{scol}" < ? AND ts_ns > ?
        ORDER BY ts_ns ASC LIMIT 1
        """,
        (ground, int(last_air)),
    ).fetchone()
    if post is None:
        ends.ends_airborne = True
    else:
        ends.landing = nearest(float(post[0]), float(post[1]), max_nm=max_nm)
    return ends
