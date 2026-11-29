"""HRRR / RAP analysis fetch and interpolation.

The reliable core is an ``.idx`` byte-range subset plus cfgrib. Herbie is
used as a downloader when it imports, but is not required. The same code
runs on any host; only ``cache_dir`` changes where GRIBs are stored.

HRRR wrfprs f00 is preferred. RAP awp130pgrb f00 is the fallback.
"""

from __future__ import annotations

import os
import re
import time
import warnings
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis.wx.const import MODEL_LEVELS_MB, USER_AGENT
from analysis.wx.isa import (
    interp_logp,
    isa_dev_c,
    pressure_alt_ft_from_hpa,
    pressure_mb_at_height,
    wind_from_uv,
)
from analysis.wx.store import ModelPoint
from analysis.wx.track import FlightTrack, MinuteSample

HRRR_BASES = (
    "https://noaa-hrrr-bdp-pds.s3.amazonaws.com",
    "https://storage.googleapis.com/high-resolution-rapid-refresh",
)
RAP_BASES = (
    "https://noaa-rap-pds.s3.amazonaws.com",
    "https://storage.googleapis.com/rapid-refresh",
)

# Variables pulled from the analysis (isobaric TMP/U/V/HGT plus surface PRES).
_ISO_PARAMS = {"TMP", "UGRD", "VGRD", "HGT"}
_LEVEL_RE = re.compile(r"^(\d{3,4})\s*mb$", re.I)


@dataclass
class IdxRow:
    n: int
    start: int
    end: int | None  # inclusive; None = EOF
    param: str
    level: str
    date: str
    rest: str
    raw: str

    @property
    def level_mb(self) -> int | None:
        m = _LEVEL_RE.match(self.level.strip())
        return None if m is None else int(m.group(1))


@dataclass
class ModelGrid:
    model: str
    cycle: datetime
    path: Path
    # level_mb -> dict of param -> (lats, lons, values) all 2D or values 2D with 2D lats
    fields: dict[int, dict[str, object]] = field(default_factory=dict)
    lats: object = None
    lons: object = None


def prepare_eccodes() -> None:
    """Make bundled eccodeslib visible to the eccodes Python bindings."""
    try:
        import eccodeslib
    except ImportError:
        return
    # eccodeslib wheels expose the prefix via several names across versions.
    prefix = getattr(eccodeslib, "prefix", None)
    if callable(prefix):
        prefix = prefix()
    if not prefix:
        getter = getattr(eccodeslib, "get_prefix", None)
        prefix = getter() if callable(getter) else None
    if not prefix:
        # Fall back to the package location.
        prefix = Path(eccodeslib.__file__).resolve().parent
        for cand in (prefix, prefix / "data", prefix.parent):
            if (Path(cand) / "share" / "eccodes").is_dir() or (
                Path(cand) / "lib"
            ).is_dir():
                prefix = cand
                break
    prefix = Path(str(prefix))
    lib = prefix / "lib"
    defs = prefix / "share" / "eccodes" / "definitions"
    if defs.is_dir():
        os.environ.setdefault("ECCODES_DEFINITION_PATH", str(defs))
    if lib.is_dir():
        os.environ.setdefault("ECCODES_LIB", str(lib))
        current = os.environ.get("LD_LIBRARY_PATH", "")
        lib_s = str(lib)
        if lib_s not in current.split(":"):
            os.environ["LD_LIBRARY_PATH"] = (
                lib_s if not current else lib_s + ":" + current
            )


def model_deps_available() -> tuple[bool, str]:
    prepare_eccodes()
    missing = []
    for name in ("cfgrib", "xarray", "eccodes"):
        try:
            __import__(name)
        except ImportError:
            missing.append(name)
    if missing:
        return False, "missing packages: " + ", ".join(missing)
    return True, "ok"


def parse_idx(text: str, size: int | None = None) -> list[IdxRow]:
    """Parse a wgrib2-style ``.idx``. Ends use the next *distinct* start byte.

    RAP often packs U and V in one GRIB message (same start byte). Using the
    next line's start blindly would give a zero-length range.
    """
    raw_rows: list[tuple[int, int, str, str, str, str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(":")
        if len(parts) < 5:
            continue
        try:
            n = int(parts[0])
            start = int(parts[1])
        except ValueError:
            continue
        raw_rows.append((n, start, parts[2], parts[3], parts[4], ":".join(parts[5:]), line))
    starts: list[int] = []
    for _, start, *_ in raw_rows:
        if not starts or start != starts[-1]:
            starts.append(start)
    end_of = {}
    for i, s in enumerate(starts):
        if i + 1 < len(starts):
            end_of[s] = starts[i + 1] - 1
        else:
            end_of[s] = None if size is None else size - 1
    out: list[IdxRow] = []
    for n, start, date, param, level, rest, raw in raw_rows:
        out.append(
            IdxRow(
                n=n,
                start=start,
                end=end_of[start],
                param=param,
                level=level,
                date=date,
                rest=rest,
                raw=raw,
            )
        )
    return out


def select_ranges(
    rows: list[IdxRow],
    *,
    levels_mb: tuple[int, ...] = MODEL_LEVELS_MB,
    params: set[str] = _ISO_PARAMS,
    extra_levels: tuple[str, ...] = ("surface",),
    extra_params: set[str] = {"PRES", "MSLMA", "PRMSL", "MSLET"},
) -> list[tuple[int, int | None]]:
    wanted: list[tuple[int, int | None]] = []
    seen: set[tuple[int, int | None]] = set()
    level_set = set(levels_mb)
    for r in rows:
        keep = False
        mb = r.level_mb
        if mb is not None and mb in level_set and r.param in params:
            keep = True
        elif r.level.strip().lower() in {x.lower() for x in extra_levels} and r.param in extra_params:
            keep = True
        if not keep:
            continue
        key = (r.start, r.end)
        if key in seen:
            continue
        seen.add(key)
        wanted.append(key)
    wanted.sort()
    return _merge_ranges(wanted)


def _merge_ranges(
    ranges: list[tuple[int, int | None]], gap: int = 128_000
) -> list[tuple[int, int | None]]:
    if not ranges:
        return []
    out: list[tuple[int, int | None]] = [ranges[0]]
    for start, end in ranges[1:]:
        ps, pe = out[-1]
        if pe is None or end is None:
            # Open-ended: keep separate unless already last.
            if pe is None:
                continue
            out.append((start, end))
            continue
        if start <= pe + 1 + gap:
            out[-1] = (ps, max(pe, end))
        else:
            out.append((start, end))
    return out


def _http_get(url: str, *, headers: dict[str, str] | None = None, timeout: float = 120.0) -> bytes:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _cycle_urls(model: str, cycle: datetime) -> list[tuple[str, str]]:
    """Return (grib_url, idx_url) candidates, preferred first."""
    day = cycle.strftime("%Y%m%d")
    hh = cycle.strftime("%H")
    out: list[tuple[str, str]] = []
    if model == "hrrr":
        rel = f"hrrr.{day}/conus/hrrr.t{hh}z.wrfprsf00.grib2"
        for base in HRRR_BASES:
            out.append((f"{base}/{rel}", f"{base}/{rel}.idx"))
    elif model == "rap":
        rel = f"rap.{day}/rap.t{hh}z.awp130pgrbf00.grib2"
        for base in RAP_BASES:
            out.append((f"{base}/{rel}", f"{base}/{rel}.idx"))
    else:
        raise ValueError(model)
    return out


def _cache_path(cache_dir: Path, model: str, cycle: datetime, kind: str) -> Path:
    day = cycle.strftime("%Y%m%d")
    hh = cycle.strftime("%H")
    name = f"{model}_{day}_t{hh}z_f00.{kind}"
    return cache_dir / "model" / model / day / name


def fetch_analysis(
    cycle: datetime,
    cache_dir: Path,
    *,
    model: str = "hrrr",
    force: bool = False,
) -> Path:
    """Download a subset GRIB for one analysis cycle. Cached under cache_dir."""
    dest = _cache_path(cache_dir, model, cycle, "subset.grib2")
    if dest.is_file() and dest.stat().st_size > 1000 and not force:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for grib_url, idx_url in _cycle_urls(model, cycle):
        try:
            idx_path = _cache_path(cache_dir, model, cycle, "idx")
            if force or not idx_path.is_file():
                body = _http_get(idx_url)
                idx_path.parent.mkdir(parents=True, exist_ok=True)
                idx_path.write_bytes(body)
            else:
                body = idx_path.read_bytes()
            rows = parse_idx(body.decode("utf-8", errors="replace"))
            ranges = select_ranges(rows)
            if not ranges:
                raise RuntimeError(f"no matching messages in {idx_url}")
            chunks: list[bytes] = []
            for start, end in ranges:
                if end is None:
                    hdr = {"Range": f"bytes={start}-"}
                else:
                    hdr = {"Range": f"bytes={start}-{end}"}
                chunks.append(_http_get(grib_url, headers=hdr))
            blob = b"".join(chunks)
            if not blob.startswith(b"GRIB") and b"GRIB" not in blob[:64]:
                raise RuntimeError(f"subset from {grib_url} did not start with GRIB")
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(blob)
            tmp.replace(dest)
            return dest
        except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError, TimeoutError) as exc:
            last_err = exc
            continue
    raise RuntimeError(f"failed to fetch {model} {cycle:%Y-%m-%dT%HZ}: {last_err}")


def try_fetch_cycle(cycle: datetime, cache_dir: Path, *, force: bool = False) -> tuple[str, Path]:
    """HRRR first, then RAP. Returns (model, path)."""
    errors = []
    for model in ("hrrr", "rap"):
        try:
            return model, fetch_analysis(cycle, cache_dir, model=model, force=force)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{model}: {exc}")
    raise RuntimeError("no analysis available: " + "; ".join(errors))


def load_grid(path: Path, model: str, cycle: datetime) -> ModelGrid:
    ok, reason = model_deps_available()
    if not ok:
        raise RuntimeError(reason)
    prepare_eccodes()
    import numpy as np
    import xarray as xr

    try:
        import cfgrib
    except ImportError as exc:
        raise RuntimeError("cfgrib is required to decode GRIB") from exc

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*compat will change.*")
        datasets = cfgrib.open_datasets(str(path), indexpath="")
    grid = ModelGrid(model=model, cycle=cycle, path=path)
    lats = lons = None
    for ds in datasets:
        lat = _first_present(ds, ("latitude", "lat"))
        lon = _first_present(ds, ("longitude", "lon"))
        if lat is not None and lon is not None:
            lats, lons = np.asarray(lat.values), np.asarray(lon.values)
        # isobaric
        for name, standard in (
            ("t", "TMP"),
            ("tmp", "TMP"),
            ("temperature", "TMP"),
            ("u", "UGRD"),
            ("u10", "UGRD"),
            ("v", "VGRD"),
            ("v10", "VGRD"),
            ("gh", "HGT"),
            ("hgt", "HGT"),
            ("z", "HGT"),
        ):
            if name not in ds:
                continue
            var = ds[name]
            level_coord = None
            for cand in ("isobaricInhPa", "isobaricInPa", "level", "isobaric"):
                if cand in var.dims or cand in var.coords:
                    level_coord = cand
                    break
            values = var.values
            if level_coord is None:
                # surface / single level: store under 0
                grid.fields.setdefault(0, {})[standard] = values
                continue
            levels = np.asarray(ds[level_coord].values).reshape(-1)
            # Pa -> hPa if needed
            if level_coord == "isobaricInPa" or (levels.max() > 2000):
                levels = levels / 100.0
            # values shape: (level, y, x) or similar
            if values.ndim == 2:
                grid.fields.setdefault(int(round(float(levels.flat[0]))), {})[standard] = values
                continue
            # Find the level axis
            level_axis = list(var.dims).index(level_coord)
            for i, lev in enumerate(levels):
                slc = [slice(None)] * values.ndim
                slc[level_axis] = i
                grid.fields.setdefault(int(round(float(lev))), {})[standard] = values[tuple(slc)]
        # surface pressure
        for name in ("sp", "pres", "surface_pressure"):
            if name in ds:
                grid.fields.setdefault(0, {})["PRES"] = ds[name].values
    if lats is None or lons is None:
        raise RuntimeError(f"no lat/lon in {path}")
    # Normalize longitudes to [-180, 180)
    lons = np.where(lons > 180, lons - 360, lons)
    grid.lats = lats
    grid.lons = lons
    for ds in datasets:
        ds.close()
    return grid


def _first_present(ds, names):
    for n in names:
        if n in ds:
            return ds[n]
        if n in ds.coords:
            return ds.coords[n]
    return None


def _local_indices(lats, lons, lat: float, lon: float):
    """Indices of a small window around ``(lat, lon)`` on a lat/lon grid."""
    import numpy as np

    window = 0.15  # several HRRR 3 km cells, or a couple of RAP 13 km cells
    mask = (
        (lats >= lat - window)
        & (lats <= lat + window)
        & (lons >= lon - window)
        & (lons <= lon + window)
    )
    idx = np.flatnonzero(mask)
    if idx.size:
        return idx
    # Off-grid or at the edge: coarse stride, then a tight window.
    if lats.ndim == 2:
        step = 20
        coarse = (lats[::step, ::step] - lat) ** 2 + (lons[::step, ::step] - lon) ** 2
        cy, cx = np.unravel_index(int(np.argmin(coarse)), coarse.shape)
        slat = lats[cy * step, cx * step]
        slon = lons[cy * step, cx * step]
    else:
        step = 20
        coarse = (lats[::step] - lat) ** 2 + (lons[::step] - lon) ** 2
        i = int(np.argmin(coarse)) * step
        slat, slon = lats[i], lons[i]
    mask = (
        (lats >= slat - window)
        & (lats <= slat + window)
        & (lons >= slon - window)
        & (lons <= slon + window)
    )
    idx = np.flatnonzero(mask)
    if idx.size:
        return idx
    dist2 = (lats - lat) ** 2 + (lons - lon) ** 2
    return np.array([int(np.argmin(dist2))])


def _sample_xy(lats, lons, values, lat: float, lon: float, idx=None) -> float | None:
    """Inverse-distance weight of the 4 nearest grid points in a local window."""
    import numpy as np

    if values is None:
        return None
    if idx is None:
        idx = _local_indices(lats, lons, lat, lon)
    dist2 = (lats.ravel()[idx] - lat) ** 2 + (lons.ravel()[idx] - lon) ** 2
    k = 4 if dist2.size >= 4 else dist2.size
    local = np.argpartition(dist2, kth=k - 1)[:k]
    chosen = idx[local]
    w = 1.0 / np.maximum(dist2[local], 1e-12)
    vals = np.asarray(values).ravel()[chosen].astype(float)
    if np.any(~np.isfinite(vals)):
        ok = np.isfinite(vals)
        if not np.any(ok):
            return None
        w, vals = w[ok], vals[ok]
    return float(np.sum(w * vals) / np.sum(w))


def interpolate_point(grid: ModelGrid, minute: MinuteSample) -> ModelPoint:
    levels = []
    tmps, us, vs, hgts = [], [], [], []
    idx = _local_indices(grid.lats, grid.lons, minute.lat, minute.lon)
    for mb, fields in sorted(grid.fields.items(), reverse=True):
        if mb <= 0:
            continue
        t = fields.get("TMP")
        u = fields.get("UGRD")
        v = fields.get("VGRD")
        z = fields.get("HGT")
        # TMP in GRIB is Kelvin
        t_val = _sample_xy(grid.lats, grid.lons, t, minute.lat, minute.lon, idx=idx) if t is not None else None
        u_val = _sample_xy(grid.lats, grid.lons, u, minute.lat, minute.lon, idx=idx) if u is not None else None
        v_val = _sample_xy(grid.lats, grid.lons, v, minute.lat, minute.lon, idx=idx) if v is not None else None
        z_val = _sample_xy(grid.lats, grid.lons, z, minute.lat, minute.lon, idx=idx) if z is not None else None
        if t_val is None and u_val is None and z_val is None:
            continue
        levels.append(float(mb))
        tmps.append(None if t_val is None else t_val - 273.15)
        us.append(u_val)
        vs.append(v_val)
        hgts.append(z_val)

    z_m = minute.alt_msl_m
    p_mb = None
    if any(h is not None for h in hgts):
        p_mb = pressure_mb_at_height(
            [lv for lv, h in zip(levels, hgts) if h is not None],
            [h for h in hgts if h is not None],
            z_m,
        )
    tmp = interp_logp(levels, [t if t is not None else float("nan") for t in tmps], p_mb) if p_mb else None
    u = interp_logp(levels, [x if x is not None else float("nan") for x in us], p_mb) if p_mb else None
    v = interp_logp(levels, [x if x is not None else float("nan") for x in vs], p_mb) if p_mb else None
    hgt = interp_logp(levels, [x if x is not None else float("nan") for x in hgts], p_mb) if p_mb else None
    # If log-p interp failed because of NaNs, interp_logp already drops them via `v == v`.

    wind_dir = wind_kt = None
    if u is not None and v is not None:
        wind_dir, wind_kt = wind_from_uv(u, v)
    press_alt = pressure_alt_ft_from_hpa(p_mb) if p_mb else None
    isa = isa_dev_c(tmp, press_alt if press_alt is not None else minute.alt_msl_ft) if tmp is not None else None
    return ModelPoint(
        model=grid.model,
        cycle=grid.cycle.strftime("%Y%m%dT%HZ"),
        valid=grid.cycle,
        tmp_c=tmp,
        wind_dir_deg=wind_dir,
        wind_kt=wind_kt,
        level_mb=p_mb,
        hgt_m=hgt,
        press_mb=p_mb,
        isa_dev_c=isa,
        press_alt_ft=press_alt,
    )


def _lerp_points(a: ModelPoint, b: ModelPoint, frac: float) -> ModelPoint:
    def lerp(x, y):
        if x is None:
            return y
        if y is None:
            return x
        return x + frac * (y - x)

    # Wind: lerp u/v would be better; we only stored dir/spd. Lerp speed and
    # interpolate direction via unit vectors.
    import math

    dir_d = spd = None
    if a.wind_dir_deg is not None and a.wind_kt is not None and b.wind_dir_deg is not None and b.wind_kt is not None:
        ra, rb = math.radians(a.wind_dir_deg), math.radians(b.wind_dir_deg)
        # meteorological "from" unit vector
        xa, ya = -a.wind_kt * math.sin(ra), -a.wind_kt * math.cos(ra)
        xb, yb = -b.wind_kt * math.sin(rb), -b.wind_kt * math.cos(rb)
        u = xa + frac * (xb - xa)
        v = ya + frac * (yb - ya)
        dir_d, spd = wind_from_uv(u / 1.943844, v / 1.943844)
    elif a.wind_dir_deg is not None:
        dir_d, spd = a.wind_dir_deg, a.wind_kt
    else:
        dir_d, spd = b.wind_dir_deg, b.wind_kt
    # Prefer the closer cycle's name when frac is extreme.
    src = a if frac <= 0.5 else b
    valid = a.valid + (b.valid - a.valid) * frac
    return ModelPoint(
        model=src.model if a.model == b.model else f"{a.model}+{b.model}",
        cycle=f"{a.cycle}+{b.cycle}",
        valid=valid,
        tmp_c=lerp(a.tmp_c, b.tmp_c),
        wind_dir_deg=dir_d,
        wind_kt=spd,
        level_mb=lerp(a.level_mb, b.level_mb),
        hgt_m=lerp(a.hgt_m, b.hgt_m),
        press_mb=lerp(a.press_mb, b.press_mb),
        isa_dev_c=lerp(a.isa_dev_c, b.isa_dev_c),
        press_alt_ft=lerp(a.press_alt_ft, b.press_alt_ft),
    )


def cycles_for_track(track: FlightTrack) -> list[datetime]:
    """Hourly analysis cycles covering the flight, plus one on each side."""
    t0 = track.start.replace(minute=0, second=0, microsecond=0)
    t1 = track.end.replace(minute=0, second=0, microsecond=0)
    if track.end > t1:
        t1 = t1 + timedelta(hours=1)
    hours = []
    t = t0 - timedelta(hours=1)
    end = t1 + timedelta(hours=1)
    while t <= end:
        hours.append(t)
        t += timedelta(hours=1)
    return hours


def interpolate_track(
    track: FlightTrack,
    cache_dir: Path,
    *,
    force: bool = False,
    progress=None,
) -> tuple[dict[int, ModelPoint], str, list[str]]:
    """Return {ts_ns: ModelPoint}, a model name, and notes."""
    notes: list[str] = []
    hours = cycles_for_track(track)
    grids: dict[datetime, tuple[str, ModelGrid]] = {}
    for cycle in hours:
        if progress:
            progress(f"model {cycle:%Y-%m-%dT%HZ}")
        try:
            model, path = try_fetch_cycle(cycle, cache_dir, force=force)
            grids[cycle] = (model, load_grid(path, model, cycle))
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{cycle:%Y-%m-%dT%HZ} skipped: {exc}")
    if not grids:
        return {}, "none", notes or ["no HRRR/RAP cycle could be fetched"]

    models_used = sorted({m for m, _ in grids.values()})
    model_name = models_used[0] if len(models_used) == 1 else "+".join(models_used)
    cycles = sorted(grids)
    out: dict[int, ModelPoint] = {}
    for minute in track.minutes:
        t = minute.ts.replace(tzinfo=timezone.utc) if minute.ts.tzinfo else minute.ts.replace(tzinfo=timezone.utc)
        # bracketing cycles
        before = [c for c in cycles if c <= t]
        after = [c for c in cycles if c >= t]
        if before and after and before[-1] != after[0]:
            c0, c1 = before[-1], after[0]
            p0 = interpolate_point(grids[c0][1], minute)
            p1 = interpolate_point(grids[c1][1], minute)
            span = (c1 - c0).total_seconds()
            frac = 0.0 if span <= 0 else (t - c0).total_seconds() / span
            out[minute.ts_ns] = _lerp_points(p0, p1, frac)
        elif before:
            out[minute.ts_ns] = interpolate_point(grids[before[-1]][1], minute)
        elif after:
            out[minute.ts_ns] = interpolate_point(grids[after[0]][1], minute)
    return out, model_name, notes


# Optional Herbie-backed downloader. The idx+range path above is the default
# and does not depend on Herbie importing.
def herbie_available() -> bool:
    try:
        import herbie  # noqa: F401
    except ImportError:
        return False
    return True
