"""Post-flight weather: METAR, TAF, ASOS-1min, FD, and HRRR/RAP analyses.

The same code runs on any host (kf-pi, artoo, or another machine). Paths come
from flags or environment variables, never from the hostname. See
``docs/analysis/weather.md``.
"""

from __future__ import annotations

from analysis.wx.const import WX_VERSION

__all__ = ["WX_VERSION"]
