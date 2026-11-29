"""Write wx_* tables into a Kingfisher flight DB in one transaction.

Re-running drops every ``wx_*`` table and ``wx_*`` metadata key, then writes
the new set. The same rewrite pattern as ``jpi_edm930``.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable

from analysis.wx.const import (
    META_PREFIX,
    WX_VERSION,
)
from analysis.wx.iem import Asos1Min, FdLevel, MetarObs, TafPeriod
from analysis.wx.isa import (
    altimeter_inhg_from_station,
    density_alt_ft_from_pt,
    field_density_alt_ft,
    indicated_alt_ft,
    isa_dev_c,
    m_to_ft,
    pressure_alt_ft_from_hpa,
)
from analysis.wx.stations import Station, haversine_km, lookup
from analysis.wx.track import FlightTrack, MinuteSample

# 30 nm ≈ 55.56 km: 1-minute ASOS is only used inside this radius.
ASOS1MIN_MAX_KM = 55.56
# Do not interpolate or use a METAR altimeter farther than this from the sample time.
ALTIMETER_MAX_AGE_S = 90 * 60
# 1-minute ASOS must be within this of the minute mark.
ASOS1MIN_MAX_AGE_S = 90

WX_TABLES = (
    "wx_metar",
    "wx_asos1min",
    "wx_taf",
    "wx_fd",
    "wx_model",
    "wx_sample",
)


@dataclass
class ModelPoint:
    """HRRR/RAP values interpolated to one minute's lat/lon/altitude."""

    model: str
    cycle: str
    valid: datetime
    tmp_c: float | None = None
    wind_dir_deg: float | None = None
    wind_kt: float | None = None
    level_mb: float | None = None
    hgt_m: float | None = None
    press_mb: float | None = None
    isa_dev_c: float | None = None
    press_alt_ft: float | None = None


@dataclass
class SampleRow:
    minute: MinuteSample
    metar_id: int | None = None
    asos1min_id: int | None = None
    taf_id: int | None = None
    fd_id: int | None = None
    fd_station: str | None = None
    fd_level_ft: int | None = None
    fd_tmp_c: float | None = None
    fd_wind_dir_deg: float | None = None
    fd_wind_kt: float | None = None
    fd_station_km: float | None = None
    altimeter_inhg: float | None = None
    altimeter_source: str | None = None
    altimeter_station: str | None = None
    altimeter_station_km: float | None = None
    sfc_station: str | None = None
    sfc_station_km: float | None = None
    sfc_tmp_c: float | None = None
    sfc_dewpoint_c: float | None = None
    sfc_wind_dir_deg: float | None = None
    sfc_wind_kt: float | None = None
    sfc_gust_kt: float | None = None
    field_density_alt_ft: float | None = None
    indicated_alt_wx_ft: float | None = None
    gps_minus_baro_ft: float | None = None
    gps_minus_palt_ft: float | None = None
    jpi_isa_dev_c: float | None = None
    model: ModelPoint | None = None
    gps_minus_model_hgt_ft: float | None = None
    gps_minus_model_palt_ft: float | None = None
    density_alt_model_ft: float | None = None


@dataclass
class WxBundle:
    track: FlightTrack
    metars: list[MetarObs] = field(default_factory=list)
    asos1min: list[Asos1Min] = field(default_factory=list)
    tafs: list[TafPeriod] = field(default_factory=list)
    fds: list[FdLevel] = field(default_factory=list)
    samples: list[SampleRow] = field(default_factory=list)
    model_name: str = "none"
    notes: list[str] = field(default_factory=list)


def _unix(dt: datetime) -> float:
    return dt.astimezone(timezone.utc).timestamp()


def _ts_ns(dt: datetime) -> int:
    return int(round(_unix(dt) * 1e9))


def _station_elev_m(ident: str, metars: list[MetarObs]) -> float | None:
    known = lookup(ident)
    if known is not None:
        return known.elev_m
    for m in metars:
        if m.station.lstrip("K").upper() == ident.lstrip("K").upper() and m.elev_m:
            return m.elev_m
    return None


def _station_ll(ident: str, metars: list[MetarObs]) -> tuple[float, float] | None:
    known = lookup(ident)
    if known is not None:
        return known.lat, known.lon
    for m in metars:
        if m.station.lstrip("K").upper() == ident.lstrip("K").upper() and m.lat and m.lon:
            return m.lat, m.lon
    return None


def _nearest_obs(items: list, ident_attr: str, t: datetime, lat: float, lon: float, max_age_s: float):
    """Closest in time at the geographically nearest station with a usable time."""
    # Group by station, score by distance, then pick nearest-in-time within max_age.
    by_st: dict[str, list] = {}
    for it in items:
        by_st.setdefault(getattr(it, ident_attr), []).append(it)
    ranked: list[tuple[float, str, list]] = []
    for st, rows in by_st.items():
        ll = _station_ll(st, [])
        if ll is None and hasattr(rows[0], "lat"):
            lat0, lon0 = getattr(rows[0], "lat", None), getattr(rows[0], "lon", None)
            if lat0 is None or lon0 is None:
                continue
            ll = (lat0, lon0)
        if ll is None:
            # Fall back: still usable if we cannot geolocate? skip distance rank as large.
            d = 9999.0
        else:
            d = haversine_km(lat, lon, ll[0], ll[1])
        ranked.append((d, st, rows))
    ranked.sort()
    t_unix = _unix(t)
    for d, st, rows in ranked:
        best = None
        best_age = None
        for it in rows:
            valid = it.valid
            age = abs(_unix(valid) - t_unix)
            if best_age is None or age < best_age:
                best, best_age = it, age
        if best is not None and best_age is not None and best_age <= max_age_s:
            return best, d, best_age
    return None, None, None


def altimeter_for_minute(
    minute: MinuteSample,
    metars: list[MetarObs],
    asos: list[Asos1Min],
    *,
    asos_max_km: float = ASOS1MIN_MAX_KM,
    max_age_s: float = ALTIMETER_MAX_AGE_S,
) -> tuple[float | None, str | None, str | None, float | None]:
    """Return (altimeter_inhg, source, station, station_km).

    Preference: 1-min ASOS station pressure converted via field elevation,
    else linear interpolation of METAR altimeter in time (no long extrapolation).
    """
    t = minute.ts
    t_unix = _unix(t)

    by_st_a: dict[str, list[Asos1Min]] = {}
    for a in asos:
        if a.station_p_inhg is None:
            continue
        by_st_a.setdefault(a.station, []).append(a)
    by_st_m: dict[str, list[MetarObs]] = {}
    for m in metars:
        if m.altimeter_inhg is None:
            continue
        by_st_m.setdefault(m.station, []).append(m)

    # Rank every station with a usable product by distance. A field METAR
    # 0.2 km away (T74) must beat a 1-min ASOS 41 km away (ATT).
    ranked: list[tuple[float, str]] = []
    seen: set[str] = set()
    for st, rows in list(by_st_a.items()) + list(by_st_m.items()):
        key = st.lstrip("K")
        if key in seen:
            continue
        ll = _station_ll(st, by_st_m.get(st) or metars)
        if ll is None:
            continue
        seen.add(key)
        ranked.append((haversine_km(minute.lat, minute.lon, ll[0], ll[1]), st))
    ranked.sort()

    def _asos_alti(st: str, d: float):
        if d > asos_max_km or st not in by_st_a:
            return None
        best = min(by_st_a[st], key=lambda a: abs(_unix(a.valid) - t_unix))
        if abs(_unix(best.valid) - t_unix) > ASOS1MIN_MAX_AGE_S:
            return None
        elev = _station_elev_m(st, metars)
        if elev is None or best.station_p_inhg is None:
            return None
        alti = altimeter_inhg_from_station(best.station_p_inhg, elev)
        if alti is None:
            return None
        return alti, "asos1min", st, d

    def _metar_alti(st: str, d: float):
        if st not in by_st_m:
            return None
        rows = sorted(by_st_m[st], key=lambda m: m.valid)
        before = [m for m in rows if _unix(m.valid) <= t_unix]
        after = [m for m in rows if _unix(m.valid) > t_unix]
        prev = before[-1] if before else None
        nxt = after[0] if after else None
        if prev and nxt:
            t0, t1 = _unix(prev.valid), _unix(nxt.valid)
            if (t_unix - t0) <= max_age_s and (t1 - t_unix) <= max_age_s and t1 > t0:
                frac = (t_unix - t0) / (t1 - t0)
                alti = prev.altimeter_inhg + frac * (nxt.altimeter_inhg - prev.altimeter_inhg)
                return alti, "metar_interp", st, d
        cand = None
        if prev and nxt:
            cand = prev if (t_unix - _unix(prev.valid)) <= (_unix(nxt.valid) - t_unix) else nxt
        elif prev:
            cand = prev
        elif nxt:
            cand = nxt
        if cand is not None and abs(_unix(cand.valid) - t_unix) <= max_age_s:
            return cand.altimeter_inhg, "metar", st, d
        return None

    for d, st in ranked:
        got = _asos_alti(st, d) or _metar_alti(st, d)
        if got is not None:
            return got
    return None, None, None, None


def surface_for_minute(
    minute: MinuteSample,
    metars: list[MetarObs],
    asos: list[Asos1Min],
) -> tuple[Asos1Min | MetarObs | None, float | None, int | None, int | None]:
    """Nearest surface observation. Prefer 1-min ASOS within 30 nm and 90 s."""
    t_unix = _unix(minute.ts)
    by_st_a: dict[str, list[Asos1Min]] = {}
    for a in asos:
        by_st_a.setdefault(a.station, []).append(a)
    ranked: list[tuple[float, str]] = []
    seen: set[str] = set()
    for st in list(by_st_a) + [m.station for m in metars]:
        key = st.lstrip("K")
        if key in seen:
            continue
        ll = _station_ll(st, metars)
        if ll is None:
            continue
        seen.add(key)
        ranked.append((haversine_km(minute.lat, minute.lon, ll[0], ll[1]), st))
    ranked.sort()
    for d, st in ranked:
        if d <= ASOS1MIN_MAX_KM and st in by_st_a:
            best = min(by_st_a[st], key=lambda a: abs(_unix(a.valid) - t_unix))
            if abs(_unix(best.valid) - t_unix) <= ASOS1MIN_MAX_AGE_S:
                return best, d, None, None
        obs, od, _age = _nearest_obs(
            [m for m in metars if m.station.lstrip("K") == st.lstrip("K")],
            "station",
            minute.ts,
            minute.lat,
            minute.lon,
            ALTIMETER_MAX_AGE_S,
        )
        if obs is not None:
            return obs, od if od is not None else d, None, None
    return None, None, None, None


def taf_for_minute(minute: MinuteSample, tafs: list[TafPeriod]) -> TafPeriod | None:
    if not tafs:
        return None
    t_unix = _unix(minute.ts)
    # Latest issuance at or before the sample, then the period covering t.
    issued = sorted({_unix(t.issued) for t in tafs if _unix(t.issued) <= t_unix}, reverse=True)
    if not issued:
        issued = sorted({_unix(t.issued) for t in tafs})
        if not issued:
            return None
    want = issued[0]
    periods = [t for t in tafs if abs(_unix(t.issued) - want) < 1.0]
    # Prefer the geographically nearest station among this issuance if mixed.
    covering = []
    for p in periods:
        start = _unix(p.fx_valid)
        end = _unix(p.fx_end) if p.fx_end else start + 6 * 3600
        if start <= t_unix < end or (p.fx_end is None and start <= t_unix):
            covering.append(p)
    pool = covering or periods
    if not pool:
        return None

    def dist(p: TafPeriod) -> float:
        ll = _station_ll(p.station, [])
        if ll is None:
            return 9999.0
        return haversine_km(minute.lat, minute.lon, ll[0], ll[1])

    return min(pool, key=lambda p: (dist(p), _unix(p.fx_valid)))


def fd_for_minute(minute: MinuteSample, fds: list[FdLevel]) -> FdLevel | None:
    if not fds:
        return None
    t_unix = _unix(minute.ts)
    # Nearest station, then forecast valid closest to the sample, then
    # the level closest to GPS altitude.
    by_st: dict[str, list[FdLevel]] = {}
    for f in fds:
        by_st.setdefault(f.station, []).append(f)
    ranked = []
    for st, rows in by_st.items():
        ll = _station_ll(st, [])
        d = 9999.0 if ll is None else haversine_km(minute.lat, minute.lon, ll[0], ll[1])
        ranked.append((d, st, rows))
    ranked.sort()
    if not ranked:
        return None
    d, st, rows = ranked[0]
    valids = sorted({_unix(f.valid) for f in rows}, key=lambda v: abs(v - t_unix))
    target = valids[0]
    at_valid = [f for f in rows if abs(_unix(f.valid) - target) < 1.0]
    if not at_valid:
        return None
    alt_ft = minute.alt_msl_ft
    return min(at_valid, key=lambda f: abs(f.level_ft - alt_ft))


def build_samples(
    track: FlightTrack,
    metars: list[MetarObs],
    asos: list[Asos1Min],
    tafs: list[TafPeriod],
    fds: list[FdLevel],
    models: dict[int, ModelPoint] | None = None,
    metar_ids: dict[tuple[str, float], int] | None = None,
    asos_ids: dict[tuple[str, float], int] | None = None,
    taf_ids: dict[tuple[str, float, float], int] | None = None,
    fd_ids: dict[tuple[str, float, int], int] | None = None,
) -> list[SampleRow]:
    models = models or {}
    out: list[SampleRow] = []
    for minute in track.minutes:
        row = SampleRow(minute=minute)
        alti, src, st, dkm = altimeter_for_minute(minute, metars, asos)
        row.altimeter_inhg = alti
        row.altimeter_source = src
        row.altimeter_station = st
        row.altimeter_station_km = dkm

        obs, odkm, _, _ = surface_for_minute(minute, metars, asos)
        if isinstance(obs, Asos1Min):
            row.sfc_station = obs.station
            row.sfc_station_km = odkm
            row.sfc_tmp_c = obs.tmp_c
            row.sfc_dewpoint_c = obs.dewpoint_c
            row.sfc_wind_dir_deg = obs.wind_dir_deg
            row.sfc_wind_kt = obs.wind_kt
            row.sfc_gust_kt = obs.gust_kt
        elif isinstance(obs, MetarObs):
            row.sfc_station = obs.station
            row.sfc_station_km = odkm
            row.sfc_tmp_c = obs.tmp_c
            row.sfc_dewpoint_c = obs.dewpoint_c
            row.sfc_wind_dir_deg = obs.wind_dir_deg
            row.sfc_wind_kt = obs.wind_kt
            row.sfc_gust_kt = obs.gust_kt

        elev = _station_elev_m(row.sfc_station or row.altimeter_station or "", metars) if (
            row.sfc_station or row.altimeter_station
        ) else None
        if row.altimeter_inhg is not None and row.sfc_tmp_c is not None and elev is not None:
            row.field_density_alt_ft = field_density_alt_ft(row.altimeter_inhg, row.sfc_tmp_c, elev)

        if minute.pressure_alt_ft is not None and row.altimeter_inhg is not None:
            row.indicated_alt_wx_ft = indicated_alt_ft(minute.pressure_alt_ft, row.altimeter_inhg)
        baro = minute.indicated_alt_panel_ft
        if baro is None:
            baro = row.indicated_alt_wx_ft
        if baro is not None:
            row.gps_minus_baro_ft = minute.alt_msl_ft - baro
        if minute.pressure_alt_ft is not None:
            row.gps_minus_palt_ft = minute.alt_msl_ft - minute.pressure_alt_ft

        pa_for_isa = minute.pressure_alt_ft
        if pa_for_isa is None:
            # Approximate pressure altitude from GPS and weather altimeter:
            # invert indicated(PA, K) = GPS alt, i.e. treat GPS as true/indicated.
            # For ISA dev of JPI OAT, GPS MSL is a reasonable stand-in when
            # no static source was logged.
            pa_for_isa = minute.alt_msl_ft
        if minute.jpi_oat_c is not None:
            row.jpi_isa_dev_c = isa_dev_c(minute.jpi_oat_c, pa_for_isa)

        mp = models.get(minute.ts_ns)
        if mp is not None:
            row.model = mp
            if mp.press_alt_ft is not None:
                row.gps_minus_model_palt_ft = minute.alt_msl_ft - mp.press_alt_ft
            # GPS minus model geopotential height is only meaningful when we
            # have an independent pressure altitude (the pod). Otherwise the
            # model height was interpolated to the GPS height and the
            # difference is tautological.
            if minute.pressure_alt_ft is not None and mp.hgt_m is not None:
                row.gps_minus_model_hgt_ft = minute.alt_msl_ft - m_to_ft(mp.hgt_m)
            if mp.press_mb is not None and mp.tmp_c is not None:
                row.density_alt_model_ft = density_alt_ft_from_pt(mp.press_mb * 100.0, mp.tmp_c)
            elif mp.press_alt_ft is not None and mp.tmp_c is not None:
                row.density_alt_model_ft = density_alt_ft_from_pt(
                    _pa_from_palt(mp.press_alt_ft), mp.tmp_c
                )

        taf = taf_for_minute(minute, tafs)
        fd = fd_for_minute(minute, fds)
        if fd is not None:
            row.fd_station = fd.station
            row.fd_level_ft = fd.level_ft
            row.fd_tmp_c = fd.tmp_c
            row.fd_wind_dir_deg = fd.wind_dir_deg
            row.fd_wind_kt = fd.wind_kt
            ll = _station_ll(fd.station, [])
            row.fd_station_km = (
                None if ll is None else haversine_km(minute.lat, minute.lon, ll[0], ll[1])
            )

        if metar_ids and isinstance(obs, MetarObs):
            row.metar_id = metar_ids.get((obs.station, _unix(obs.valid)))
        if asos_ids and isinstance(obs, Asos1Min):
            row.asos1min_id = asos_ids.get((obs.station, _unix(obs.valid)))
        if taf_ids and taf is not None:
            row.taf_id = taf_ids.get((taf.station, _unix(taf.issued), _unix(taf.fx_valid)))
        if fd_ids and fd is not None:
            row.fd_id = fd_ids.get((fd.station, _unix(fd.valid), fd.level_ft))
        out.append(row)
    return out


def _pa_from_palt(pressure_alt_ft: float) -> float:
    from analysis.wx.isa import pressure_hpa_from_alt_ft

    hpa = pressure_hpa_from_alt_ft(pressure_alt_ft)
    return 0.0 if hpa is None else hpa * 100.0


def _drop_wx(conn: sqlite3.Connection) -> None:
    for name in WX_TABLES:
        conn.execute(f'DROP TABLE IF EXISTS "{name}"')
    keys = conn.execute(
        "SELECT key FROM metadata WHERE key LIKE ?", (META_PREFIX + "%",)
    ).fetchall()
    for (key,) in keys:
        conn.execute("DELETE FROM metadata WHERE key = ?", (key,))


def _ensure_metadata(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT)"
    )


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO metadata(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def write_bundle(conn: sqlite3.Connection, bundle: WxBundle) -> int:
    """Replace all wx_* tables and metadata in one transaction."""
    previous = conn.isolation_level
    conn.isolation_level = None
    conn.execute("BEGIN")
    try:
        _ensure_metadata(conn)
        _drop_wx(conn)
        metar_ids = _insert_metars(conn, bundle.metars)
        asos_ids = _insert_asos(conn, bundle.asos1min, bundle.metars)
        taf_ids = _insert_tafs(conn, bundle.tafs)
        fd_ids = _insert_fds(conn, bundle.fds)
        models = {
            s.minute.ts_ns: s.model
            for s in (bundle.samples or [])
            if s.model is not None
        }
        samples = build_samples(
            bundle.track,
            bundle.metars,
            bundle.asos1min,
            bundle.tafs,
            bundle.fds,
            models=models,
            metar_ids=metar_ids,
            asos_ids=asos_ids,
            taf_ids=taf_ids,
            fd_ids=fd_ids,
        )
        _insert_models_and_samples(conn, samples)
        n = len(samples)
        model_name = bundle.model_name
        if model_name == "none":
            used = {s.model.model for s in samples if s.model}
            if used:
                model_name = "+".join(sorted(used))
        _set_meta(conn, "wx_version", str(WX_VERSION))
        _set_meta(
            conn,
            "wx_updated",
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        _set_meta(conn, "wx_n_samples", str(n))
        _set_meta(conn, "wx_model", model_name)
        if bundle.notes:
            _set_meta(conn, "wx_notes", "; ".join(bundle.notes)[:2000])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.isolation_level = previous
    return n


def _insert_metars(conn: sqlite3.Connection, rows: list[MetarObs]) -> dict[tuple[str, float], int]:
    conn.execute(
        """
        CREATE TABLE wx_metar (
            id INTEGER PRIMARY KEY,
            station TEXT NOT NULL,
            ts_ns INTEGER NOT NULL,
            valid_unix REAL NOT NULL,
            lat REAL,
            lon REAL,
            elev_m REAL,
            tmp_c REAL,
            dewpoint_c REAL,
            wind_dir_deg REAL,
            wind_kt REAL,
            gust_kt REAL,
            altimeter_inhg REAL,
            slp_hpa REAL,
            vis_sm REAL,
            raw TEXT
        )
        """
    )
    conn.execute("CREATE INDEX wx_metar_valid ON wx_metar(station, valid_unix)")
    conn.execute("CREATE INDEX wx_metar_ts ON wx_metar(ts_ns)")
    ids: dict[tuple[str, float], int] = {}
    for m in rows:
        cur = conn.execute(
            """
            INSERT INTO wx_metar(
                station, ts_ns, valid_unix, lat, lon, elev_m, tmp_c, dewpoint_c,
                wind_dir_deg, wind_kt, gust_kt, altimeter_inhg, slp_hpa, vis_sm, raw
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                m.station,
                _ts_ns(m.valid),
                _unix(m.valid),
                m.lat,
                m.lon,
                m.elev_m,
                m.tmp_c,
                m.dewpoint_c,
                m.wind_dir_deg,
                m.wind_kt,
                m.gust_kt,
                m.altimeter_inhg,
                m.slp_hpa,
                m.vis_sm,
                m.raw,
            ),
        )
        ids[(m.station, _unix(m.valid))] = int(cur.lastrowid)
    return ids


def _insert_asos(
    conn: sqlite3.Connection, rows: list[Asos1Min], metars: list[MetarObs]
) -> dict[tuple[str, float], int]:
    conn.execute(
        """
        CREATE TABLE wx_asos1min (
            id INTEGER PRIMARY KEY,
            station TEXT NOT NULL,
            ts_ns INTEGER NOT NULL,
            valid_unix REAL NOT NULL,
            tmp_c REAL,
            dewpoint_c REAL,
            wind_dir_deg REAL,
            wind_kt REAL,
            gust_kt REAL,
            station_p_inhg REAL,
            altimeter_inhg REAL
        )
        """
    )
    conn.execute("CREATE INDEX wx_asos1min_valid ON wx_asos1min(station, valid_unix)")
    conn.execute("CREATE INDEX wx_asos1min_ts ON wx_asos1min(ts_ns)")
    ids: dict[tuple[str, float], int] = {}
    for a in rows:
        elev = _station_elev_m(a.station, metars)
        alti = None
        if a.station_p_inhg is not None and elev is not None:
            alti = altimeter_inhg_from_station(a.station_p_inhg, elev)
        cur = conn.execute(
            """
            INSERT INTO wx_asos1min(
                station, ts_ns, valid_unix, tmp_c, dewpoint_c, wind_dir_deg, wind_kt,
                gust_kt, station_p_inhg, altimeter_inhg
            ) VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                a.station,
                _ts_ns(a.valid),
                _unix(a.valid),
                a.tmp_c,
                a.dewpoint_c,
                a.wind_dir_deg,
                a.wind_kt,
                a.gust_kt,
                a.station_p_inhg,
                alti,
            ),
        )
        ids[(a.station, _unix(a.valid))] = int(cur.lastrowid)
    return ids


def _insert_tafs(conn: sqlite3.Connection, rows: list[TafPeriod]) -> dict[tuple[str, float, float], int]:
    conn.execute(
        """
        CREATE TABLE wx_taf (
            id INTEGER PRIMARY KEY,
            station TEXT NOT NULL,
            ts_ns INTEGER NOT NULL,
            issued_unix REAL NOT NULL,
            fx_valid_unix REAL NOT NULL,
            fx_end_unix REAL,
            ftype TEXT,
            is_amendment INTEGER,
            raw TEXT,
            wind_dir_deg REAL,
            wind_kt REAL,
            vis_sm REAL,
            product_id TEXT
        )
        """
    )
    conn.execute("CREATE INDEX wx_taf_issued ON wx_taf(station, issued_unix)")
    conn.execute("CREATE INDEX wx_taf_ts ON wx_taf(ts_ns)")
    ids: dict[tuple[str, float, float], int] = {}
    for t in rows:
        cur = conn.execute(
            """
            INSERT INTO wx_taf(
                station, ts_ns, issued_unix, fx_valid_unix, fx_end_unix, ftype,
                is_amendment, raw, wind_dir_deg, wind_kt, vis_sm, product_id
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                t.station,
                _ts_ns(t.fx_valid),
                _unix(t.issued),
                _unix(t.fx_valid),
                None if t.fx_end is None else _unix(t.fx_end),
                t.ftype,
                1 if t.is_amendment else 0,
                t.raw,
                t.wind_dir_deg,
                t.wind_kt,
                t.vis_sm,
                t.product_id,
            ),
        )
        ids[(t.station, _unix(t.issued), _unix(t.fx_valid))] = int(cur.lastrowid)
    return ids


def _insert_fds(conn: sqlite3.Connection, rows: list[FdLevel]) -> dict[tuple[str, float, int], int]:
    conn.execute(
        """
        CREATE TABLE wx_fd (
            id INTEGER PRIMARY KEY,
            station TEXT NOT NULL,
            ts_ns INTEGER NOT NULL,
            obtime_unix REAL NOT NULL,
            valid_unix REAL NOT NULL,
            level_ft INTEGER NOT NULL,
            tmp_c REAL,
            wind_dir_deg REAL,
            wind_kt REAL
        )
        """
    )
    conn.execute("CREATE INDEX wx_fd_valid ON wx_fd(station, valid_unix, level_ft)")
    conn.execute("CREATE INDEX wx_fd_ts ON wx_fd(ts_ns)")
    ids: dict[tuple[str, float, int], int] = {}
    for f in rows:
        cur = conn.execute(
            """
            INSERT INTO wx_fd(
                station, ts_ns, obtime_unix, valid_unix, level_ft, tmp_c, wind_dir_deg, wind_kt
            ) VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                f.station,
                _ts_ns(f.valid),
                _unix(f.obtime),
                _unix(f.valid),
                f.level_ft,
                f.tmp_c,
                f.wind_dir_deg,
                f.wind_kt,
            ),
        )
        ids[(f.station, _unix(f.valid), f.level_ft)] = int(cur.lastrowid)
    return ids


def _insert_models_and_samples(conn: sqlite3.Connection, samples: list[SampleRow]) -> None:
    conn.execute(
        """
        CREATE TABLE wx_model (
            id INTEGER PRIMARY KEY,
            ts_ns INTEGER NOT NULL,
            model TEXT NOT NULL,
            cycle TEXT,
            valid_unix REAL,
            tmp_c REAL,
            isa_dev_c REAL,
            wind_dir_deg REAL,
            wind_kt REAL,
            level_mb REAL,
            hgt_m REAL,
            press_mb REAL,
            press_alt_ft REAL
        )
        """
    )
    conn.execute("CREATE INDEX wx_model_ts ON wx_model(ts_ns)")
    conn.execute(
        """
        CREATE TABLE wx_sample (
            ts_ns INTEGER PRIMARY KEY,
            lat REAL,
            lon REAL,
            alt_msl_m REAL,
            alt_msl_ft REAL,
            gs_kt REAL,
            metar_id INTEGER,
            asos1min_id INTEGER,
            taf_id INTEGER,
            fd_id INTEGER,
            fd_station TEXT,
            fd_level_ft INTEGER,
            fd_tmp_c REAL,
            fd_wind_dir_deg REAL,
            fd_wind_kt REAL,
            fd_station_km REAL,
            altimeter_inhg REAL,
            altimeter_source TEXT,
            altimeter_station TEXT,
            altimeter_station_km REAL,
            sfc_station TEXT,
            sfc_station_km REAL,
            sfc_tmp_c REAL,
            sfc_dewpoint_c REAL,
            sfc_wind_dir_deg REAL,
            sfc_wind_kt REAL,
            sfc_gust_kt REAL,
            field_density_alt_ft REAL,
            pressure_alt_ft REAL,
            indicated_alt_panel_ft REAL,
            pressure_pa REAL,
            kollsman_panel_inhg REAL,
            density_alt_ft REAL,
            indicated_alt_wx_ft REAL,
            gps_minus_baro_ft REAL,
            gps_minus_palt_ft REAL,
            jpi_oat_c REAL,
            jpi_isa_dev_c REAL,
            model_id INTEGER,
            model TEXT,
            model_cycle TEXT,
            model_valid_unix REAL,
            model_tmp_c REAL,
            model_isa_dev_c REAL,
            model_wind_dir_deg REAL,
            model_wind_kt REAL,
            model_level_mb REAL,
            model_hgt_m REAL,
            model_press_mb REAL,
            model_press_alt_ft REAL,
            gps_minus_model_hgt_ft REAL,
            gps_minus_model_palt_ft REAL,
            density_alt_model_ft REAL
        )
        """
    )
    for s in samples:
        model_id = None
        mp = s.model
        if mp is not None:
            cur = conn.execute(
                """
                INSERT INTO wx_model(
                    ts_ns, model, cycle, valid_unix, tmp_c, isa_dev_c,
                    wind_dir_deg, wind_kt, level_mb, hgt_m, press_mb, press_alt_ft
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    s.minute.ts_ns,
                    mp.model,
                    mp.cycle,
                    _unix(mp.valid),
                    mp.tmp_c,
                    mp.isa_dev_c,
                    mp.wind_dir_deg,
                    mp.wind_kt,
                    mp.level_mb,
                    mp.hgt_m,
                    mp.press_mb,
                    mp.press_alt_ft,
                ),
            )
            model_id = int(cur.lastrowid)
        m = s.minute
        conn.execute(
            """
            INSERT INTO wx_sample(
                ts_ns, lat, lon, alt_msl_m, alt_msl_ft, gs_kt,
                metar_id, asos1min_id, taf_id, fd_id,
                fd_station, fd_level_ft, fd_tmp_c, fd_wind_dir_deg, fd_wind_kt, fd_station_km,
                altimeter_inhg, altimeter_source, altimeter_station, altimeter_station_km,
                sfc_station, sfc_station_km, sfc_tmp_c, sfc_dewpoint_c,
                sfc_wind_dir_deg, sfc_wind_kt, sfc_gust_kt, field_density_alt_ft,
                pressure_alt_ft, indicated_alt_panel_ft, pressure_pa, kollsman_panel_inhg,
                density_alt_ft, indicated_alt_wx_ft, gps_minus_baro_ft, gps_minus_palt_ft,
                jpi_oat_c, jpi_isa_dev_c,
                model_id, model, model_cycle, model_valid_unix, model_tmp_c, model_isa_dev_c,
                model_wind_dir_deg, model_wind_kt, model_level_mb, model_hgt_m,
                model_press_mb, model_press_alt_ft, gps_minus_model_hgt_ft, gps_minus_model_palt_ft, density_alt_model_ft
            ) VALUES (
                ?,?,?,?,?,?,
                ?,?,?,?,
                ?,?,?,?,?,?,
                ?,?,?,?,
                ?,?,?,?,
                ?,?,?,?,
                ?,?,?,?,
                ?,?,?,?,
                ?,?,
                ?,?,?,?,?,?,
                ?,?,?,?,
                ?,?,?,?,?
            )
            """,
            (
                m.ts_ns,
                m.lat,
                m.lon,
                m.alt_msl_m,
                m.alt_msl_ft,
                m.gs_kt,
                s.metar_id,
                s.asos1min_id,
                s.taf_id,
                s.fd_id,
                s.fd_station,
                s.fd_level_ft,
                s.fd_tmp_c,
                s.fd_wind_dir_deg,
                s.fd_wind_kt,
                s.fd_station_km,
                s.altimeter_inhg,
                s.altimeter_source,
                s.altimeter_station,
                s.altimeter_station_km,
                s.sfc_station,
                s.sfc_station_km,
                s.sfc_tmp_c,
                s.sfc_dewpoint_c,
                s.sfc_wind_dir_deg,
                s.sfc_wind_kt,
                s.sfc_gust_kt,
                s.field_density_alt_ft,
                m.pressure_alt_ft,
                m.indicated_alt_panel_ft,
                m.pressure_pa,
                m.kollsman_panel_inhg,
                m.density_alt_ft,
                s.indicated_alt_wx_ft,
                s.gps_minus_baro_ft,
                s.gps_minus_palt_ft,
                m.jpi_oat_c,
                s.jpi_isa_dev_c,
                model_id,
                None if mp is None else mp.model,
                None if mp is None else mp.cycle,
                None if mp is None else _unix(mp.valid),
                None if mp is None else mp.tmp_c,
                None if mp is None else mp.isa_dev_c,
                None if mp is None else mp.wind_dir_deg,
                None if mp is None else mp.wind_kt,
                None if mp is None else mp.level_mb,
                None if mp is None else mp.hgt_m,
                None if mp is None else mp.press_mb,
                None if mp is None else mp.press_alt_ft,
                s.gps_minus_model_hgt_ft,
                s.gps_minus_model_palt_ft,
                s.density_alt_model_ft,
            ),
        )


def read_version(conn: sqlite3.Connection) -> int | None:
    try:
        row = conn.execute(
            "SELECT value FROM metadata WHERE key = 'wx_version'"
        ).fetchone()
    except sqlite3.DatabaseError:
        return None
    if not row:
        return None
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return None
