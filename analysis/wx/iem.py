"""IEM CGI download and on-disk cache. Host-agnostic; honors the 1 req/s cap."""

from __future__ import annotations

import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis.wx.const import IEM_MIN_INTERVAL_S, USER_AGENT

IEM = "https://mesonet.agron.iastate.edu"
_last_request_mono = 0.0


def _throttle() -> None:
    global _last_request_mono
    now = time.monotonic()
    wait = IEM_MIN_INTERVAL_S - (now - _last_request_mono)
    if wait > 0:
        time.sleep(wait)
    _last_request_mono = time.monotonic()


def http_get(url: str, timeout: float = 60.0, *, max_attempts: int = 5) -> bytes:
    """GET with the IEM 1 req/s cap and retries on transient network errors."""
    last: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        _throttle()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last = exc
            # Don't retry a hard HTTP 4xx (except 429).
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in {429, 500, 502, 503, 504}:
                raise
            if attempt == max_attempts:
                break
            delay = min(60.0, 2.0 ** attempt)
            time.sleep(delay)
    assert last is not None
    raise last


def _cache_write(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(body)
    tmp.replace(path)


def cached_get(url: str, dest: Path, *, force: bool = False) -> bytes:
    if dest.is_file() and dest.stat().st_size > 0 and not force:
        return dest.read_bytes()
    body = http_get(url)
    _cache_write(dest, body)
    return body


def _parse_iem_time(text: str) -> datetime | None:
    text = (text or "").strip()
    if not text or text == "M":
        return None
    for fmt in (
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S%z",
    ):
        try:
            dt = datetime.strptime(text, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def _f(row: dict, *keys: str) -> float | None:
    for k in keys:
        v = row.get(k)
        if v is None:
            continue
        s = str(v).strip()
        if not s or s.upper() == "M":
            continue
        try:
            return float(s)
        except ValueError:
            continue
    return None


def _s(row: dict, *keys: str) -> str:
    for k in keys:
        v = row.get(k)
        if v is None:
            continue
        s = str(v).strip()
        if s and s.upper() != "M":
            return s
    return ""


@dataclass
class MetarObs:
    station: str
    valid: datetime
    lat: float | None
    lon: float | None
    elev_m: float | None
    tmp_c: float | None
    dewpoint_c: float | None
    wind_dir_deg: float | None
    wind_kt: float | None
    gust_kt: float | None
    altimeter_inhg: float | None
    slp_hpa: float | None
    vis_sm: float | None
    raw: str


@dataclass
class Asos1Min:
    station: str
    valid: datetime
    tmp_c: float | None
    dewpoint_c: float | None
    wind_dir_deg: float | None
    wind_kt: float | None
    gust_kt: float | None
    station_p_inhg: float | None


@dataclass
class TafPeriod:
    station: str
    issued: datetime
    fx_valid: datetime
    fx_end: datetime | None
    ftype: str
    is_amendment: bool
    raw: str
    wind_dir_deg: float | None
    wind_kt: float | None
    vis_sm: float | None
    product_id: str


@dataclass
class FdLevel:
    station: str
    obtime: datetime
    valid: datetime
    level_ft: int
    tmp_c: float | None
    wind_dir_deg: float | None
    wind_kt: float | None


def _csv_rows(body: bytes) -> list[dict[str, str]]:
    text = body.decode("utf-8", errors="replace")
    # IEM sometimes returns an error string instead of CSV.
    if not text.strip() or text.startswith("ERROR") or text.startswith("Unknown"):
        return []
    reader = csv.DictReader(io.StringIO(text))
    return [dict(r) for r in reader]


def fetch_metars(
    stations: list[str],
    start: datetime,
    end: datetime,
    cache_dir: Path,
    *,
    force: bool = False,
) -> list[MetarObs]:
    """Routine + special METARs. ``stations`` are 3- or 4-letter IEM ids (CXO)."""
    out: list[MetarObs] = []
    for st in stations:
        sid = st.lstrip("K")
        day = start.astimezone(timezone.utc).strftime("%Y%m%d")
        # Pad a day on each side so interpolation has neighbors.
        sts = (start - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ets = (end + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
        dest = cache_dir / "iem" / "asos" / sid / f"{day}.csv"
        q = urllib.parse.urlencode(
            [
                ("station", sid),
                ("data", "all"),
                ("sts", sts),
                ("ets", ets),
                ("format", "onlycomma"),
                ("latlon", "yes"),
                ("elev", "yes"),
                ("tz", "UTC"),
                ("report_type", "3"),
                ("report_type", "4"),
            ]
        )
        url = f"{IEM}/cgi-bin/request/asos.py?{q}"
        try:
            body = cached_get(url, dest, force=force)
        except urllib.error.HTTPError:
            continue
        for row in _csv_rows(body):
            valid = _parse_iem_time(_s(row, "valid"))
            if valid is None:
                continue
            tmpf = _f(row, "tmpf")
            dwpf = _f(row, "dwpf")
            out.append(
                MetarObs(
                    station=_s(row, "station") or sid,
                    valid=valid,
                    lat=_f(row, "lat"),
                    lon=_f(row, "lon"),
                    elev_m=_f(row, "elevation", "elev"),
                    tmp_c=(None if tmpf is None else (tmpf - 32.0) * 5.0 / 9.0),
                    dewpoint_c=(None if dwpf is None else (dwpf - 32.0) * 5.0 / 9.0),
                    wind_dir_deg=_f(row, "drct"),
                    wind_kt=_f(row, "sknt"),
                    gust_kt=_f(row, "gust"),
                    altimeter_inhg=_f(row, "alti"),
                    slp_hpa=_f(row, "mslp"),
                    vis_sm=_f(row, "vsby"),
                    raw=_s(row, "metar"),
                )
            )
    out.sort(key=lambda m: (m.station, m.valid))
    return out


def fetch_asos1min(
    stations: list[str],
    start: datetime,
    end: datetime,
    cache_dir: Path,
    *,
    force: bool = False,
) -> list[Asos1Min]:
    out: list[Asos1Min] = []
    sts = start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    ets = end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    day = start.astimezone(timezone.utc).strftime("%Y%m%d")
    for st in stations:
        sid = st.lstrip("K")
        dest = cache_dir / "iem" / "asos1min" / sid / f"{day}.csv"
        q = urllib.parse.urlencode(
            [
                ("station", sid),
                ("sts", sts),
                ("ets", ets),
                ("sample", "1min"),
                ("what", "download"),
                ("tz", "UTC"),
                ("vars", "tmpf"),
                ("vars", "dwpf"),
                ("vars", "sknt"),
                ("vars", "drct"),
                ("vars", "gust_sknt"),
                ("vars", "pres1"),
            ],
            doseq=True,
        )
        # urlencode with doseq and list of tuples - I passed duplicates as multiple tuples in a list
        url = f"{IEM}/cgi-bin/request/asos1min.py?{q}"
        try:
            body = cached_get(url, dest, force=force)
        except urllib.error.HTTPError:
            continue
        text = body.decode("utf-8", errors="replace")
        if "Unknown variable" in text or "No vars" in text or text.startswith("ERROR"):
            continue
        for row in _csv_rows(body):
            valid = _parse_iem_time(_s(row, "valid(UTC)", "valid"))
            if valid is None:
                continue
            tmpf = _f(row, "tmpf")
            dwpf = _f(row, "dwpf")
            out.append(
                Asos1Min(
                    station=_s(row, "station") or sid,
                    valid=valid,
                    tmp_c=(None if tmpf is None else (tmpf - 32.0) * 5.0 / 9.0),
                    dewpoint_c=(None if dwpf is None else (dwpf - 32.0) * 5.0 / 9.0),
                    wind_dir_deg=_f(row, "drct"),
                    wind_kt=_f(row, "sknt"),
                    gust_kt=_f(row, "gust_sknt"),
                    station_p_inhg=_f(row, "pres1"),
                )
            )
    out.sort(key=lambda m: (m.station, m.valid))
    return out


def fetch_tafs(
    stations: list[str],
    start: datetime,
    end: datetime,
    cache_dir: Path,
    *,
    force: bool = False,
) -> list[TafPeriod]:
    out: list[TafPeriod] = []
    # Filter is issuance time; pad a day before departure.
    sts = (start - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%MZ")
    ets = (end + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%MZ")
    day = start.astimezone(timezone.utc).strftime("%Y%m%d")
    for st in stations:
        sid = st.lstrip("K")
        dest = cache_dir / "iem" / "taf" / sid / f"{day}.csv"
        q = urllib.parse.urlencode(
            {"station": sid, "sts": sts, "ets": ets, "fmt": "csv"}
        )
        url = f"{IEM}/cgi-bin/request/taf.py?{q}"
        try:
            body = cached_get(url, dest, force=force)
        except urllib.error.HTTPError:
            continue
        for row in _csv_rows(body):
            issued = _parse_iem_time(_s(row, "valid"))
            fx = _parse_iem_time(_s(row, "fx_valid"))
            if issued is None or fx is None:
                continue
            fx_end = _parse_iem_time(_s(row, "fx_valid_end", "fx_end_valid"))
            amd = _s(row, "is_amendment").lower() in {"true", "1", "yes"}
            out.append(
                TafPeriod(
                    station=_s(row, "station") or ("K" + sid if len(sid) == 3 else sid),
                    issued=issued,
                    fx_valid=fx,
                    fx_end=fx_end,
                    ftype=_s(row, "ftype") or "Forecast",
                    is_amendment=amd,
                    raw=_s(row, "raw"),
                    wind_dir_deg=_f(row, "drct"),
                    wind_kt=_f(row, "sknt"),
                    vis_sm=_f(row, "visibility"),
                    product_id=_s(row, "product_id"),
                )
            )
    out.sort(key=lambda m: (m.station, m.issued, m.fx_valid))
    return out


def fetch_fd(
    stations: list[str],
    start: datetime,
    end: datetime,
    cache_dir: Path,
    *,
    force: bool = False,
) -> list[FdLevel]:
    """Processed FD/FB winds aloft. Station ids take a leading K (KHOU)."""
    out: list[FdLevel] = []
    sts = start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    ets = (end + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%MZ")
    day = start.astimezone(timezone.utc).strftime("%Y%m%d")
    levels = (3000, 6000, 9000, 12000, 18000, 24000, 30000, 34000, 39000, 45000, 53000)
    for st in stations:
        sid = st if st.startswith("K") or len(st) != 3 else "K" + st
        dest = cache_dir / "iem" / "fd" / sid / f"{day}.csv"
        q = urllib.parse.urlencode(
            {"station": sid, "sts": sts, "ets": ets, "format": "csv"}
        )
        url = f"{IEM}/cgi-bin/request/tempwind_aloft.py?{q}"
        try:
            body = cached_get(url, dest, force=force)
        except urllib.error.HTTPError:
            continue
        for row in _csv_rows(body):
            ob = _parse_iem_time(_s(row, "obtime"))
            ft = _parse_iem_time(_s(row, "ftime"))
            if ob is None or ft is None:
                continue
            for lvl in levels:
                tmp = _f(row, f"tmpc{lvl}")
                drct = _f(row, f"drct{lvl}")
                sknt = _f(row, f"sknt{lvl}")
                if tmp is None and drct is None and sknt is None:
                    continue
                out.append(
                    FdLevel(
                        station=_s(row, "station") or sid,
                        obtime=ob,
                        valid=ft,
                        level_ft=lvl,
                        tmp_c=tmp,
                        wind_dir_deg=drct,
                        wind_kt=sknt,
                    )
                )
    out.sort(key=lambda m: (m.station, m.valid, m.level_ft))
    return out
