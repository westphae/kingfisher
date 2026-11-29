"""ISA, Kollsman, density altitude, and wind helpers.

Formulas match the recorder in ``internal/derive/altitude.go``.
"""

from __future__ import annotations

import math

from analysis.wx.const import (
    FT_PER_M,
    INHG_TO_HPA,
    ISA_P0_HPA,
    KT_PER_MPS,
    M_PER_FT,
    PRESS_ALT_EXP,
    PRESS_ALT_SCALE_FT,
    STD_INHG,
)

# ISA troposphere.
_T0_K = 288.15
_LAPSE_K_PER_M = 0.0065
_TROPO_M = 11000.0
_G = 9.80665
_R = 287.05287  # J/(kg K), dry air, consistent with goflying-style DA


def pressure_hpa_from_alt_ft(alt_ft: float) -> float | None:
    ratio = 1.0 - alt_ft / PRESS_ALT_SCALE_FT
    if ratio <= 0 or math.isnan(ratio):
        return None
    return ISA_P0_HPA * ratio ** (1.0 / PRESS_ALT_EXP)


def pressure_alt_ft_from_hpa(p_hpa: float) -> float | None:
    if p_hpa <= 0 or math.isnan(p_hpa):
        return None
    return PRESS_ALT_SCALE_FT * (1.0 - (p_hpa / ISA_P0_HPA) ** PRESS_ALT_EXP)


def indicated_alt_ft(pressure_alt_ft: float, kollsman_inhg: float) -> float:
    """Indicated altitude from pressure altitude and an altimeter setting."""
    if (
        math.isnan(pressure_alt_ft)
        or math.isnan(kollsman_inhg)
        or kollsman_inhg <= 0
    ):
        return pressure_alt_ft
    p_hpa = pressure_hpa_from_alt_ft(pressure_alt_ft)
    if p_hpa is None:
        return pressure_alt_ft
    p_set = kollsman_inhg * INHG_TO_HPA
    return PRESS_ALT_SCALE_FT * (1.0 - (p_hpa / p_set) ** PRESS_ALT_EXP)


def altimeter_inhg_from_station(pres_inhg: float, elev_m: float) -> float | None:
    """Altimeter setting from station pressure and field elevation.

    This is the Kollsman value that makes indicated altitude equal the
    field elevation, using the same standard atmosphere as the recorder.
    """
    if pres_inhg <= 0 or math.isnan(pres_inhg) or math.isnan(elev_m):
        return None
    p_hpa = pres_inhg * INHG_TO_HPA
    elev_ft = elev_m * FT_PER_M
    ratio = 1.0 - elev_ft / PRESS_ALT_SCALE_FT
    if ratio <= 0:
        return None
    p_set = p_hpa / (ratio ** (1.0 / PRESS_ALT_EXP))
    return p_set / INHG_TO_HPA


def isa_temp_c_at_pa_ft(pressure_alt_ft: float) -> float:
    alt_m = pressure_alt_ft * M_PER_FT
    if alt_m <= _TROPO_M:
        return (_T0_K - _LAPSE_K_PER_M * alt_m) - 273.15
    return (_T0_K - _LAPSE_K_PER_M * _TROPO_M) - 273.15


def isa_dev_c(oat_c: float, pressure_alt_ft: float) -> float:
    return oat_c - isa_temp_c_at_pa_ft(pressure_alt_ft)


def density_alt_ft_rule(pressure_alt_ft: float, oat_c: float) -> float:
    """Pilot rule of thumb: 120 ft per °C from ISA."""
    return pressure_alt_ft + 120.0 * isa_dev_c(oat_c, pressure_alt_ft)


def density_alt_ft_from_pt(press_pa: float, oat_c: float) -> float | None:
    """Density altitude: ISA height whose density equals P/(R T)."""
    if press_pa <= 0 or math.isnan(press_pa) or math.isnan(oat_c):
        return None
    t_k = oat_c + 273.15
    if t_k <= 0:
        return None
    rho = press_pa / (_R * t_k)
    # Troposphere: rho = rho0 * (T/T0)^(g/(L R) - 1)
    rho0 = ISA_P0_HPA * 100.0 / (_R * _T0_K)
    expo = _G / (_LAPSE_K_PER_M * _R) - 1.0
    t_over_t0 = (rho / rho0) ** (1.0 / expo) if rho > 0 else 0.0
    t = t_over_t0 * _T0_K
    alt_m = (_T0_K - t) / _LAPSE_K_PER_M
    if 0 <= alt_m <= _TROPO_M + 500:
        return alt_m * FT_PER_M
    # Fall back to the 120 ft/°C rule via pressure altitude.
    pa = pressure_alt_ft_from_hpa(press_pa / 100.0)
    if pa is None:
        return None
    return density_alt_ft_rule(pa, oat_c)


def field_density_alt_ft(altimeter_inhg: float, tmp_c: float, elev_m: float) -> float | None:
    """Density altitude at a field from altimeter setting, temperature, and elevation."""
    if altimeter_inhg is None or tmp_c is None or elev_m is None:
        return None
    if altimeter_inhg <= 0 or math.isnan(altimeter_inhg) or math.isnan(tmp_c):
        return None
    elev_ft = elev_m * FT_PER_M
    # Pressure altitude at the field: invert indicated_alt(PA, K) = elev.
    # indicated = scale * (1 - (p/pSet)^exp) = elev
    # Station pressure from altimeter and elevation:
    ratio = 1.0 - elev_ft / PRESS_ALT_SCALE_FT
    if ratio <= 0:
        return None
    p_set = altimeter_inhg * INHG_TO_HPA
    p_hpa = p_set * (ratio ** (1.0 / PRESS_ALT_EXP))
    pa_ft = pressure_alt_ft_from_hpa(p_hpa)
    if pa_ft is None:
        return None
    return density_alt_ft_rule(pa_ft, tmp_c)


def inhg_to_hpa(inhg: float) -> float:
    return inhg * INHG_TO_HPA


def hpa_to_inhg(hpa: float) -> float:
    return hpa / INHG_TO_HPA


def m_to_ft(m: float) -> float:
    return m * FT_PER_M


def wind_from_uv(u_mps: float, v_mps: float) -> tuple[float, float]:
    """Meteorological wind direction (from, deg true) and speed (kt)."""
    speed = math.hypot(u_mps, v_mps) * KT_PER_MPS
    # Wind from = atan2(-u, -v)
    deg = (math.degrees(math.atan2(-u_mps, -v_mps)) + 360.0) % 360.0
    return deg, speed


def interp_logp(levels_mb: list[float], values: list[float], p_mb: float) -> float | None:
    """Linear interpolate ``values`` in ln(p). ``levels_mb`` need not be sorted."""
    pairs = [(float(p), float(v)) for p, v in zip(levels_mb, values) if v == v and p > 0]
    if len(pairs) < 2:
        return None if not pairs else pairs[0][1]
    pairs.sort(key=lambda x: x[0])  # ascending pressure (higher altitude first is descending p)
    if p_mb <= pairs[0][0]:
        return pairs[0][1]
    if p_mb >= pairs[-1][0]:
        return pairs[-1][1]
    for i in range(1, len(pairs)):
        p0, v0 = pairs[i - 1]
        p1, v1 = pairs[i]
        if p0 <= p_mb <= p1:
            t = (math.log(p_mb) - math.log(p0)) / (math.log(p1) - math.log(p0))
            return v0 + t * (v1 - v0)
    return None


def pressure_mb_at_height(levels_mb: list[float], hgt_m: list[float], z_m: float) -> float | None:
    """Model pressure (mb) whose geopotential height matches ``z_m``."""
    pairs = [(float(z), float(p)) for z, p in zip(hgt_m, levels_mb) if z == z and p > 0]
    if len(pairs) < 2:
        return None
    pairs.sort(key=lambda x: x[0])
    if z_m <= pairs[0][0]:
        return pairs[0][1]
    if z_m >= pairs[-1][0]:
        return pairs[-1][1]
    for i in range(1, len(pairs)):
        z0, p0 = pairs[i - 1]
        z1, p1 = pairs[i]
        if z0 <= z_m <= z1:
            t = (z_m - z0) / (z1 - z0) if z1 != z0 else 0.0
            # interpolate in ln(p)
            lp = math.log(p0) + t * (math.log(p1) - math.log(p0))
            return math.exp(lp)
    return None
