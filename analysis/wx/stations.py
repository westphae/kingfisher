"""METAR, TAF, and FD station selection.

A compact built-in list covers common N456T destinations so tests and
offline runs work without IEM. When a cache directory is available, a
national IEM ASOS/AWOS catalog (and a TAF-issuer list) is loaded and
preferred. Path and cache location are host-agnostic.
"""

from __future__ import annotations

import csv
import io
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from analysis.airports import display_ident

# icao/lid -> (lat, lon, elev_m, kinds) where kinds is a comma string:
# metar, taf, and/or fd.
_STATIONS: dict[str, tuple[float, float, float, str]] = {
    "CXO": (30.3518, -95.4145, 74.7, "metar,taf"),
    "KCXO": (30.3518, -95.4145, 74.7, "metar,taf"),
    "IAH": (29.9844, -95.3414, 29.6, "metar,taf"),
    "KIAH": (29.9844, -95.3414, 29.6, "metar,taf"),
    "HOU": (29.6454, -95.2789, 14.0, "metar,fd,taf"),
    "KHOU": (29.6454, -95.2789, 14.0, "metar,fd,taf"),
    "DWH": (30.0619, -95.5528, 46.3, "metar,taf"),
    "KDWH": (30.0619, -95.5528, 46.3, "metar,taf"),
    "SGR": (29.6223, -95.6565, 24.1, "metar"),
    "KSGR": (29.6223, -95.6565, 24.1, "metar"),
    "CLL": (30.5886, -96.3638, 97.8, "fd,metar,taf"),
    "KCLL": (30.5886, -96.3638, 97.8, "fd,metar,taf"),
    "UTS": (30.7469, -95.5872, 73.5, "metar"),
    "KUTS": (30.7469, -95.5872, 73.5, "metar"),
    "GLS": (29.2653, -94.8604, 4.6, "metar,taf"),
    "KGLS": (29.2653, -94.8604, 4.6, "metar,taf"),
    "LBX": (29.1086, -95.4621, 7.6, "metar"),
    "KLBX": (29.1086, -95.4621, 7.6, "metar"),
    "ARM": (29.5061, -96.1714, 44.2, "metar"),
    "EFD": (29.6073, -95.1588, 9.8, "metar,taf"),
    "KEFD": (29.6073, -95.1588, 9.8, "metar,taf"),
    "AUS": (30.1945, -97.6699, 165.5, "metar,taf"),
    "KAUS": (30.1945, -97.6699, 165.5, "metar,taf"),
    "T74": (30.5728, -97.4432, 174.4, "metar"),
    "KT74": (30.5728, -97.4432, 174.4, "metar"),
    "EDC": (30.3975, -97.5664, 189.0, "metar"),
    "KEDC": (30.3975, -97.5664, 189.0, "metar"),
    "SAT": (29.5337, -98.4698, 246.6, "metar,taf"),
    "KSAT": (29.5337, -98.4698, 246.6, "metar,taf"),
    "ACT": (31.6113, -97.2305, 157.3, "metar,taf"),
    "KACT": (31.6113, -97.2305, 157.3, "metar,taf"),
    "DAL": (32.8471, -96.8518, 147.8, "metar,taf"),
    "KDAL": (32.8471, -96.8518, 147.8, "metar,taf"),
    "DFW": (32.8998, -97.0403, 185.3, "metar,taf"),
    "KDFW": (32.8998, -97.0403, 185.3, "metar,taf"),
    "MSY": (29.9934, -90.2580, 1.2, "metar,taf"),
    "KMSY": (29.9934, -90.2580, 1.2, "metar,taf"),
    "BPT": (29.9508, -94.0207, 4.6, "metar,taf"),
    "KBPT": (29.9508, -94.0207, 4.6, "metar,taf"),
    "LFT": (30.2053, -91.9876, 12.8, "metar,taf"),
    "KLFT": (30.2053, -91.9876, 12.8, "metar,taf"),
    "NEW": (30.0424, -90.0283, 1.5, "metar,taf"),
    "KNEW": (30.0424, -90.0283, 1.5, "metar,taf"),
}

# IEM's all-ASOS dump; TAF issuers are a separate (smaller) network.
IEM_ASOS_URL = (
    "https://mesonet.agron.iastate.edu/sites/networks.php"
    "?special=allasos&format=csv&nohtml=on"
)
IEM_TAF_URL = (
    "https://mesonet.agron.iastate.edu/sites/networks.php"
    "?network=NWS_TAF&format=csv&nohtml=on"
)


@dataclass(frozen=True)
class Station:
    ident: str
    lat: float
    lon: float
    elev_m: float
    kind: str  # comma-separated: metar, taf, fd

    def has(self, kind: str) -> bool:
        return kind in self.kind.split(",")

    @property
    def lid(self) -> str:
        return display_ident(self.ident) if len(self.ident) == 4 else self.ident.lstrip("K")


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return haversine_km(lat1, lon1, lat2, lon2) / 1.852


def _from_builtin() -> list[Station]:
    seen: set[str] = set()
    out: list[Station] = []
    for ident, (lat, lon, elev, kind) in _STATIONS.items():
        key = ident.lstrip("K")
        if key in seen:
            continue
        seen.add(key)
        out.append(Station(ident, lat, lon, elev, kind))
    return out


_catalog_override: list[Station] | None = None
_loaded: list[Station] | None = None


def use_catalog(rows: list[Station] | None) -> None:
    """Tests inject a catalog (or None to restore)."""
    global _catalog_override, _loaded
    _catalog_override = rows
    _loaded = None


def lookup(ident: str, catalog: list[Station] | None = None) -> Station | None:
    if not ident:
        return None
    raw = ident.strip().upper()
    key = raw.lstrip("K")
    alts = {raw, key, "K" + key}
    for st in catalog if catalog is not None else _active_catalog():
        if st.ident.upper() in alts or st.lid.upper() in alts:
            return st
    # Fall back to the built-in list even when a catalog is active, so a
    # missing IEM row does not hide T74 etc. during tests that inject a
    # partial catalog? If catalog is explicitly passed, honor it only.
    if catalog is not None:
        return None
    for ident_b, (lat, lon, elev, kind) in _STATIONS.items():
        if ident_b.upper() in alts or ident_b.lstrip("K") in alts:
            return Station(ident_b, lat, lon, elev, kind)
    return None


def _active_catalog() -> list[Station]:
    if _catalog_override is not None:
        return _catalog_override
    if _loaded is not None:
        return _loaded
    return _from_builtin()


def _parse_iem_csv(body: bytes, default_kind: str) -> list[Station]:
    text = body.decode("utf-8", errors="replace")
    # Skip HTML if the URL was wrong.
    if "<html" in text[:200].lower():
        return []
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []
    fields = {name.lower(): name for name in reader.fieldnames}

    def col(*names: str) -> str | None:
        for n in names:
            if n in fields:
                return fields[n]
        return None

    id_col = col("stid", "id", "station", "icao", "ident", "synop")
    lat_col = col("lat", "latitude")
    lon_col = col("lon", "longitude")
    elev_col = col("elev", "elevation", "elev_m", "elevation_m")
    if not id_col or not lat_col or not lon_col:
        return []
    out: list[Station] = []
    for row in reader:
        ident = (row.get(id_col) or "").strip().upper()
        if not ident or ident in {"STID", "ID"}:
            continue
        try:
            lat = float(row[lat_col])
            lon = float(row[lon_col])
        except (TypeError, ValueError, KeyError):
            continue
        elev = 0.0
        if elev_col:
            try:
                elev = float(row[elev_col] or 0)
            except (TypeError, ValueError):
                elev = 0.0
        out.append(Station(ident, lat, lon, elev, default_kind))
    return out


def _merge(base: list[Station], extra: list[Station]) -> list[Station]:
    by: dict[str, Station] = {}
    for st in base + extra:
        key = st.ident.lstrip("K")
        prev = by.get(key)
        if prev is None:
            by[key] = st
            continue
        kinds = sorted(set(prev.kind.split(",")) | set(st.kind.split(",")))
        elev = st.elev_m if st.elev_m else prev.elev_m
        by[key] = Station(prev.ident if len(prev.ident) <= len(st.ident) else st.ident,
                          st.lat or prev.lat, st.lon or prev.lon, elev, ",".join(kinds))
    return list(by.values())


def load_catalog(cache_dir: Path | None = None, *, force: bool = False) -> list[Station]:
    """Builtin list plus a cached national IEM ASOS/TAF catalog when present."""
    global _loaded
    if _catalog_override is not None:
        return _catalog_override
    if _loaded is not None and not force:
        return _loaded
    stations = _from_builtin()
    if cache_dir is not None:
        stations = _merge(stations, _load_iem(cache_dir, force=force))
    _loaded = stations
    return stations


def _load_iem(cache_dir: Path, *, force: bool = False) -> list[Station]:
    from analysis.wx.iem import cached_get

    json_path = cache_dir / "iem" / "networks.json"
    if json_path.is_file() and json_path.stat().st_size > 0 and not force:
        try:
            raw = json.loads(json_path.read_text())
            return [
                Station(r["ident"], r["lat"], r["lon"], r.get("elev_m") or 0.0, r.get("kind") or "metar")
                for r in raw
            ]
        except (OSError, json.JSONDecodeError, KeyError, TypeError):
            pass
    asos, taf = [], []
    try:
        body = cached_get(IEM_ASOS_URL, cache_dir / "iem" / "allasos.csv", force=force)
        asos = _parse_iem_csv(body, "metar")
    except Exception:
        asos = []
    try:
        body = cached_get(IEM_TAF_URL, cache_dir / "iem" / "nws_taf.csv", force=force)
        taf = _parse_iem_csv(body, "taf")
    except Exception:
        taf = []
    merged = _merge(asos, taf)
    if merged:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [
            {"ident": s.ident, "lat": s.lat, "lon": s.lon, "elev_m": s.elev_m, "kind": s.kind}
            for s in merged
        ]
        tmp = json_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload))
        tmp.replace(json_path)
    return merged


def nearest(
    lat: float,
    lon: float,
    *,
    kind: str | None = None,
    limit: int = 6,
    max_km: float | None = 250.0,
    catalog: list[Station] | None = None,
) -> list[tuple[Station, float]]:
    src = catalog if catalog is not None else _active_catalog()
    out: list[tuple[Station, float]] = []
    seen: set[str] = set()
    for st in src:
        if kind and not st.has(kind):
            continue
        key = st.ident.lstrip("K")
        if key in seen:
            continue
        seen.add(key)
        d = haversine_km(lat, lon, st.lat, st.lon)
        if max_km is not None and d > max_km:
            continue
        out.append((st, d))
    out.sort(key=lambda x: x[1])
    return out[:limit]


def station_ids(pairs: list[tuple[Station, float]]) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()
    for st, _ in pairs:
        key = st.ident.lstrip("K")
        if key in seen:
            continue
        seen.add(key)
        ids.append(key)
    return ids


def iem_id(ident: str) -> str:
    """IEM ASOS ids are typically the FAA lid (T74, CXO), not ICAO."""
    return display_ident(ident) if ident else ident


def prefer_station(
    ident: str | None,
    lat: float,
    lon: float,
    *,
    kind: str = "metar",
    catalog: list[Station] | None = None,
    limit: int = 6,
    max_km: float = 250.0,
) -> list[str]:
    """Prefer the field's own station if it issues this product, else nearest.

    Example: T74 has ASOS, so METAR uses T74; T74 has no TAF, so TAF uses
    the nearest TAF site (AUS). If T74 were missing from the network, the
    nearest METAR would be EDC, not AUS.
    """
    src = catalog if catalog is not None else _active_catalog()
    ids: list[str] = []
    seen: set[str] = set()

    def add(st: Station) -> None:
        key = iem_id(st.ident)
        if key and key not in seen:
            seen.add(key)
            ids.append(key)

    if ident:
        st = lookup(ident, src)
        if st is not None and st.has(kind):
            add(st)
    for st, _d in nearest(lat, lon, kind=kind, limit=limit, max_km=max_km, catalog=src):
        add(st)
    return ids
