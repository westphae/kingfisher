"""ISA / Kollsman helpers match the recorder's altitude.go constants."""

from __future__ import annotations

import math
import unittest

from analysis.wx.isa import (
    altimeter_inhg_from_station,
    indicated_alt_ft,
    interp_logp,
    isa_temp_c_at_pa_ft,
    pressure_alt_ft_from_hpa,
    pressure_hpa_from_alt_ft,
    pressure_mb_at_height,
    wind_from_uv,
)


class IsaTest(unittest.TestCase):
    def test_sea_level(self) -> None:
        self.assertAlmostEqual(pressure_hpa_from_alt_ft(0.0), 1013.25, places=6)
        self.assertAlmostEqual(pressure_alt_ft_from_hpa(1013.25) or 0.0, 0.0, places=6)

    def test_850_hpa(self) -> None:
        # 145366.45 * (1 - (850/1013.25)^0.190284) ≈ 4781 ft
        alt = pressure_alt_ft_from_hpa(850.0)
        self.assertIsNotNone(alt)
        self.assertAlmostEqual(alt, 4781, delta=5)
        self.assertAlmostEqual(pressure_hpa_from_alt_ft(alt), 850.0, places=3)

    def test_indicated_round_trip_standard(self) -> None:
        # With 29.92 in the window, indicated equals pressure altitude.
        for pa in (0.0, 1000.0, 5500.0, 10000.0):
            self.assertAlmostEqual(indicated_alt_ft(pa, 29.92), pa, places=4)

    def test_indicated_not_the_1000_ft_rule(self) -> None:
        # 1.00 inHg above standard is close to, but not exactly, +1000 ft.
        indicated = indicated_alt_ft(0.0, 30.92)
        # Exact ISA inversion is closer to 900 ft than the 1000 ft/inHg rule.
        self.assertAlmostEqual(indicated, 907.0, delta=15)
        self.assertNotAlmostEqual(indicated, 1000.0, places=0)

    def test_altimeter_from_station_at_cxo(self) -> None:
        # At field elevation, station pressure slightly below sea-level should
        # recover an altimeter setting near the METAR.
        elev_m = 74.7  # KCXO
        # Pick a station pressure and require inversion: indicated(PA, K) = elev.
        alti = altimeter_inhg_from_station(29.981, elev_m)
        self.assertIsNotNone(alti)
        # Should be a little above station pressure.
        self.assertGreater(alti, 29.981)
        self.assertLess(alti, 30.4)

    def test_isa_temp(self) -> None:
        self.assertAlmostEqual(isa_temp_c_at_pa_ft(0.0), 15.0, places=3)
        # 2 °C/1000 ft in the troposphere
        self.assertAlmostEqual(isa_temp_c_at_pa_ft(5000.0), 15.0 - 9.811, delta=0.2)

    def test_wind_from_uv(self) -> None:
        # Wind from the west at 10 m/s → 270° / ~19.4 kt
        deg, kt = wind_from_uv(10.0, 0.0)
        self.assertAlmostEqual(deg, 270.0, places=3)
        self.assertAlmostEqual(kt, 19.438, places=2)
        # Wind from the north at 10 m/s is v = -10 (air moving south).
        deg, kt = wind_from_uv(0.0, -10.0)
        self.assertTrue(deg == 0.0 or abs(deg - 360) < 1e-6)
        self.assertAlmostEqual(kt, 19.438, places=2)

    def test_interp_logp(self) -> None:
        levels = [1000.0, 850.0, 700.0]
        values = [10.0, 0.0, -10.0]
        mid = interp_logp(levels, values, 850.0)
        self.assertAlmostEqual(mid, 0.0, places=6)
        # Unsorted input is ok
        mid = interp_logp([700.0, 1000.0, 850.0], [-10.0, 10.0, 0.0], 850.0)
        self.assertAlmostEqual(mid, 0.0, places=6)

    def test_pressure_at_height(self) -> None:
        # Two levels around 300 m
        p = pressure_mb_at_height([1000.0, 975.0], [100.0, 400.0], 250.0)
        self.assertIsNotNone(p)
        self.assertTrue(975.0 < p < 1000.0)


if __name__ == "__main__":
    unittest.main()
