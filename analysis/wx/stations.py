"""Nearby METAR / FD stations and great-circle distance.

A compact built-in list covers the usual N456T area and common destinations.
When IEM returns lat/lon/elev on a METAR row those values take precedence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# icao (or 3-letter) -> (lat, lon, elev_m, kind)
# kind: metar | fd. FD sites near Conroe are HOU then CLL, not IAH or CXO.
_STATIONS: dict[str, tuple[float, float, float, str]] = {
    "CXO": (30.3518, -95.4145, 74.7, "metar"),
    "KCXO": (30.3518, -95.4145, 74.7, "metar"),
    "IAH": (29.9844, -95.3414, 29.6, "metar"),
    "KIAH": (29.9844, -95.3414, 29.6, "metar"),
    "HOU": (29.6454, -95.2789, 14.0, "metar"),
    "KHOU": (29.6454, -95.2789, 14.0, "fd"),
    "DWH": (30.0619, -95.5528, 46.3, "metar"),
    "KDWH": (30.0619, -95.5528, 46.3, "metar"),
    "SGR": (29.6223, -95.6565, 24.1, "metar"),
    "KSGR": (29.6223, -95.6565, 24.1, "metar"),
    "CLL": (30.5886, -96.3638, 97.8, "fd"),
    "KCLL": (30.5886, -96.3638, 97.8, "fd"),
    "UTS": (30.7469, -95.5872, 73.5, "metar"),
    "KUTS": (30.7469, -95.5872, 73.5, "metar"),
    "GLS": (29.2653, -94.8604, 4.6, "metar"),
    "KGLS": (29.2653, -94.8604, 4.6, "metar"),
    "LBX": (29.1086, -95.4621, 7.6, "metar"),
    "KLBX": (29.1086, -95.4621, 7.6, "metar"),
    "ARM": (29.5061, -96.1714, 44.2, "metar"),
    "EFD": (29.6073, -95.1588, 9.8, "metar"),
    "KEFD": (29.6073, -95.1588, 9.8, "metar"),
    "AUS": (30.1945, -97.6699, 165.5, "metar"),
    "KAUS": (30.1945, -97.6699, 165.5, "metar"),
    "SAT": (29.5337, -98.4698, 246.6, "metar"),
    "KSAT": (29.5337, -98.4698, 246.6, "metar"),
    "ACT": (31.6113, -97.2305, 157.3, "metar"),
    "KACT": (31.6113, -97.2305, 157.3, "metar"),
    "DAL": (32.8471, -96.8518, 147.8, "metar"),
    "KDAL": (32.8471, -96.8518, 147.8, "metar"),
    "DFW": (32.8998, -97.0403, 185.3, "metar"),
    "KDFW": (32.8998, -97.0403, 185.3, "metar"),
    "MSY": (29.9934, -90.2580, 1.2, "metar"),
    "KMSY": (29.9934, -90.2580, 1.2, "metar"),
    "BPT": (29.9508, -94.0207, 4.6, "metar"),
    "KBPT": (29.9508, -94.0207, 4.6, "metar"),
    "LFT": (30.2053, -91.9876, 12.8, "metar"),
    "KLFT": (30.2053, -91.9876, 12.8, "metar"),
    "NEW": (30.0424, -90.0283, 1.5, "metar"),
    "KNEW": (30.0424, -90.0283, 1.5, "metar"),
}


@dataclass(frozen=True)
class Station:
    ident: str
    lat: float
    lon: float
    elev_m: float
    kind: str


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def lookup(ident: str) -> Station | None:
    row = _STATIONS.get(ident.upper())
    if row is None:
        bare = ident.lstrip("K")
        row = _STATIONS.get(bare) or _STATIONS.get("K" + bare)
    if row is None:
        return None
    lat, lon, elev, kind = row
    return Station(ident.upper(), lat, lon, elev, kind)


def nearest(
    lat: float,
    lon: float,
    *,
    kind: str | None = None,
    limit: int = 6,
    max_km: float | None = 250.0,
) -> list[tuple[Station, float]]:
    out: list[tuple[Station, float]] = []
    seen: set[str] = set()
    for ident, (slat, slon, elev, skind) in _STATIONS.items():
        if kind and skind != kind and not (kind == "metar" and skind == "metar"):
            if kind == "fd" and skind != "fd":
                continue
            if kind == "metar" and skind != "metar":
                continue
        key = ident.lstrip("K")
        if key in seen:
            continue
        seen.add(key)
        d = haversine_km(lat, lon, slat, slon)
        if max_km is not None and d > max_km:
            continue
        out.append((Station(ident, slat, slon, elev, skind), d))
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
