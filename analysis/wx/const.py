"""Versions, ISA constants, and default paths.

ISA / Kollsman constants match ``internal/derive/altitude.go`` and
``config.DefaultKollsmanInHg``.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

# Bump to force one re-enrichment of every flight DB that already has wx_*.
WX_VERSION = 2

# NWS retired the text FB/FD tables at 12:00 UTC on 3 November 2026 (SCN 26-47).
FD_RETIRED_UTC = datetime(2026, 11, 3, 12, 0, 0, tzinfo=timezone.utc)
FD_RETIRED_UNIX = FD_RETIRED_UTC.timestamp()

USER_AGENT = "KingfisherWx/1.0 (https://github.com/westphae/kingfisher)"

# Standard atmosphere (US feet form used by the recorder).
PRESS_ALT_SCALE_FT = 145366.45
PRESS_ALT_EXP = 0.190284
ISA_P0_HPA = 1013.25
STD_INHG = 29.92
INHG_TO_HPA = ISA_P0_HPA / STD_INHG
FT_PER_M = 1 / 0.3048
M_PER_FT = 0.3048
KT_PER_MPS = 1.943844

# 1 IEM request per second is required for asos.py (throttle since 2026-04-21).
IEM_MIN_INTERVAL_S = 1.2

META_PREFIX = "wx_"
SAMPLE_TABLE = "wx_sample"
METAR_TABLE = "wx_metar"
ASOS1MIN_TABLE = "wx_asos1min"
TAF_TABLE = "wx_taf"
FD_TABLE = "wx_fd"
MODEL_TABLE = "wx_model"

# Pressure levels requested from HRRR/RAP analyses (mb), surface to ~FL180.
MODEL_LEVELS_MB = tuple(range(1000, 475, -25))


def default_flights_dir() -> Path:
    override = os.environ.get("KINGFISHER_FLIGHTS_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / "kingfisher" / "flights"


def default_cache_dir() -> Path:
    override = os.environ.get("KINGFISHER_WX_CACHE")
    if override:
        return Path(override).expanduser()
    return Path.home() / "kingfisher" / "weather" / "cache"


def default_ledger_path() -> Path:
    override = os.environ.get("KINGFISHER_WX_LEDGER")
    if override:
        return Path(override).expanduser()
    return Path.home() / "kingfisher" / "weather" / "ledger.json"
