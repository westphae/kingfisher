"""Airport-preferred METAR/TAF selection: T74 over AUS, EDC if T74 missing."""

from __future__ import annotations

import unittest

from analysis.wx.stations import Station, prefer_station, use_catalog


# Flight 340 landing / 341 takeoff at Taylor Municipal.
T74_LAT, T74_LON = 30.5728, -97.4432


def _catalog(*, include_t74: bool = True) -> list[Station]:
    rows = [
        Station("AUS", 30.1945, -97.6699, 165.5, "metar,taf"),
        Station("EDC", 30.3975, -97.5664, 189.0, "metar"),
        Station("CXO", 30.3518, -95.4145, 74.7, "metar,taf"),
    ]
    if include_t74:
        rows.insert(0, Station("T74", T74_LAT, T74_LON, 174.4, "metar"))
    return rows


class PreferStationTest(unittest.TestCase):
    def tearDown(self) -> None:
        use_catalog(None)

    def test_t74_metar_beats_aus(self) -> None:
        use_catalog(_catalog(include_t74=True))
        ids = prefer_station("T74", T74_LAT, T74_LON, kind="metar")
        self.assertEqual(ids[0], "T74")
        self.assertIn("EDC", ids)
        self.assertLess(ids.index("EDC"), ids.index("AUS"))

    def test_missing_t74_uses_edc_not_aus(self) -> None:
        use_catalog(_catalog(include_t74=False))
        ids = prefer_station("T74", T74_LAT, T74_LON, kind="metar")
        self.assertEqual(ids[0], "EDC")
        self.assertIn("AUS", ids)
        self.assertLess(ids.index("EDC"), ids.index("AUS"))

    def test_taf_uses_aus_not_t74(self) -> None:
        use_catalog(_catalog(include_t74=True))
        ids = prefer_station("T74", T74_LAT, T74_LON, kind="taf")
        self.assertEqual(ids[0], "AUS")
        self.assertNotIn("T74", ids)


if __name__ == "__main__":
    unittest.main()
