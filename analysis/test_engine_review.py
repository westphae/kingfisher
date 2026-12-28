"""Synthetic flights for the engine review. No real JPI or flight DB."""

from __future__ import annotations

import unittest

import numpy as np

from analysis.engine.boost import find_boost_steps, find_vapor
from analysis.engine.limits import Limits
from analysis.engine.mag import detect_mag
from analysis.engine.review import review_trace
from analysis.engine.trace import Trace


def _seg(seconds, **vals):
    n = max(1, int(round(seconds / 2.0)))
    return n, vals


def _trace(segments, *, cht3_extra=16.0, hp=60.0) -> Trace:
    chunks = [(int(count), vals) for count, vals in segments]
    n = sum(c[0] for c in chunks)
    t0 = 1_700_000_000.0
    t = t0 + np.arange(n) * 2.0

    def column(key, default):
        out = np.empty(n, dtype=np.float64)
        i = 0
        for count, vals in chunks:
            v = vals.get(key, default)
            out[i : i + count] = v
            i += count
        return out

    egt = np.full((n, 6), 1400.0)
    cht = np.full((n, 6), 340.0)
    cht[:, 2] += cht3_extra
    # Small in-flight wiggle on CHT3, a couple of degrees.
    cht[:, 2] += 2.0 * np.sin(np.arange(n) / 5.0)
    i = 0
    for count, vals in chunks:
        if "egt" in vals:
            egt[i : i + count] = vals["egt"]
        if "cht" in vals:
            cht[i : i + count] = vals["cht"]
        if "egt_delta" in vals:
            egt[i : i + count] += vals["egt_delta"]
        i += count
    return Trace(
        session="synthetic",
        source="jpi",
        t=t,
        t_ns=(t * 1e9).astype(np.int64),
        rpm=column("rpm", 2300.0),
        map_inhg=column("map", 29.5),
        ff=column("ff", 16.0),
        tit=column("tit", 1500.0),
        oil_temp_f=column("oil_t", 180.0),
        oil_press=column("oil_p", 50.0),
        oat_c=column("oat", 20.0),
        egt=egt,
        cht=cht,
        alt_ft=column("alt", 3000.0),
        alt_source="gps.alt_msl",
        ias_kt=column("ias", 118.0),
        ias_note="ok",
        gs_kt=column("gs", 120.0),
        gs_source="gps.gs",
        hp_pct=np.full(n, hp),
    )


def _textbook() -> Trace:
    # OAT 20°C is 68°F, so the takeoff target is 35 gph.
    climb_alt = np.linspace(400, 3200, int(4 * 60 / 2))
    descent_alt = np.linspace(5200, 800, int(3 * 60 / 2))
    # Lean-find hump: shoulders more than 40°F under a 1600°F peak, under 2 min.
    lean_n = int(40 / 2)
    lean_tit = np.concatenate([
        np.linspace(1280, 1600, lean_n // 2),
        np.linspace(1600, 1530, lean_n - lean_n // 2),
    ])
    lean_ff = np.linspace(35, 16.5, lean_n)
    return _trace([
        _seg(180, rpm=1100, map=14, ff=4.0, tit=900, gs=6, alt=300, ias=0, oil_t=120),
        _seg(50, rpm=1700, map=16, ff=8.0, tit=1100, gs=0, alt=300, ias=0),
        _seg(40, rpm=2700, map=29.6, ff=35.0, tit=1280, gs=55, alt=450, ias=80, oil_t=160),
        (climb_alt.size, {"rpm": 2700, "map": 29.6, "ff": 35.0, "tit": 1280, "gs": 110, "alt": climb_alt, "ias": 118}),
        _seg(90, rpm=2700, map=29.6, ff=35.0, tit=1280, gs=140, alt=5200, ias=140),
        (lean_n, {"rpm": 2500, "map": 29.5, "ff": lean_ff, "tit": lean_tit, "gs": 150, "alt": 5200, "ias": 150}),
        _seg(600, rpm=2500, map=29.5, ff=16.5, tit=1530, gs=155, alt=5200, ias=155),
        (descent_alt.size, {"rpm": 2000, "map": 20.0, "ff": 12.0, "tit": 1560, "gs": 130, "alt": descent_alt, "ias": 130}),
        _seg(90, rpm=1400, map=15, ff=18.0, tit=1400, gs=70, alt=400, ias=70),
        _seg(60, rpm=1100, map=14, ff=4.0, tit=1000, gs=8, alt=300, ias=0),
        _seg(16, rpm=1000, map=12, ff=3.0, tit=900, gs=0, alt=300, ias=0),
        _seg(20, rpm=0, map=0, ff=0, tit=800, gs=0, alt=300, ias=0, oil_t=160),
    ])


def _status(review, id_):
    for check in review["checks"]:
        if check["id"] == id_:
            return check["status"]
    raise AssertionError(id_)


def _check(review, id_):
    for check in review["checks"]:
        if check["id"] == id_:
            return check
    raise AssertionError(id_)


class ReviewTests(unittest.TestCase):
    def test_textbook_phases_and_takeoff_ff(self):
        review = review_trace(_textbook(), Limits())
        names = [p["name"] for p in review["phases"]]
        for needed in ("taxi", "takeoff", "climb", "cruise", "descent"):
            self.assertIn(needed, names, names)
        self.assertEqual(_status(review, "takeoff_ff"), "pass")
        self.assertEqual(_status(review, "climb_ias"), "pass")
        self.assertIn("gps.alt_msl", review["notes"][0])
        self.assertGreater(review["metrics"]["cht3_offset_cruise_f"], 10)

    def test_takeoff_ff_follows_oat(self):
        hot = _trace([
            _seg(120, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0, oat=40),  # 104°F → 33 gph
            _seg(40, rpm=2700, map=29.6, ff=28, tit=1280, gs=60, alt=500, ias=80, oat=40, oil_t=180),
            _seg(180, rpm=2500, map=29.5, ff=16.5, tit=1500, gs=140, alt=4000, ias=140, oat=40),
        ])
        review = review_trace(hot, Limits())
        self.assertEqual(_status(review, "takeoff_ff"), "fail")
        self.assertIn("33", _check(review, "takeoff_ff")["limit"])

    def test_takeoff_map_over_32_is_a_hard_redline(self):
        def run(mp, oil):
            tr = _trace([
                _seg(120, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0),
                _seg(40, rpm=2690, map=mp, ff=36, tit=1260, gs=60, alt=500, ias=80, oil_t=oil),
                _seg(180, rpm=2500, map=29.5, ff=16.5, tit=1500, gs=140, alt=4000, ias=140),
            ])
            return _status(review_trace(tr, Limits()), "takeoff_map")

        # 40 s at 32.1 is sustained, so it still fails.
        self.assertEqual(run(32.1, 140), "fail")
        self.assertEqual(run(32.1, 200), "fail")
        # At or below 32.0 always passes, including warm oil in 29.6–32.0.
        self.assertEqual(run(32.0, 200), "pass")
        self.assertEqual(run(31.0, 140), "pass")
        self.assertEqual(run(30.6, 172), "pass")  # F352
        self.assertEqual(run(30.2, 177), "pass")  # F353
        self.assertEqual(run(29.6, 200), "pass")

    def test_takeoff_overboost_does_not_make_wot_cruise_a_caution(self):
        # Flight 340: 32.8 in Hg takeoff overboost, ~30 in Hg WOT cruise at 2500.
        climb_alt = np.linspace(500, 4500, 120)

        def run(takeoff_map, climb_map, cruise_map):
            tr = _trace([
                _seg(120, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0),
                _seg(40, rpm=2690, map=takeoff_map, ff=36, tit=1260, gs=60, alt=450, ias=80, oil_t=180),
                (climb_alt.size, {"rpm": 2700, "map": climb_map, "ff": 35.0, "tit": 1280, "gs": 110, "alt": climb_alt, "ias": 118}),
                _seg(600, rpm=2495, map=cruise_map, ff=15.7, tit=1500, gs=150, alt=4500, ias=150),
            ])
            return review_trace(tr, Limits())

        review = run(32.8, 30.0, 30.2)
        self.assertEqual(_status(review, "takeoff_map"), "fail")
        self.assertEqual(_status(review, "cruise_power"), "pass")
        self.assertEqual(_check(review, "cruise_power")["detail"], "")
        self.assertLessEqual(review["metrics"]["cruise_wot_ref_map"], 30.2)

        # An overboost that runs into the climb is capped at the 32.0 redline.
        review = run(34.7, 34.7, 30.1)
        self.assertEqual(_status(review, "cruise_power"), "pass")
        self.assertEqual(review["metrics"]["cruise_wot_ref_map"], 32.0)

        # Real part-throttle cruise still cautions, and says why.
        review = run(29.6, 30.0, 26.0)
        check = _check(review, "cruise_power")
        self.assertEqual(check["status"], "caution")
        self.assertIn("26.0", check["detail"])
        self.assertIn("30.0", check["detail"])
        self.assertIn("part throttle", check["detail"])

    def test_rich_cold_takeoff_passes(self):
        # Flight 341: 42 gph at a heat-soaked EDM OAT. The table is a floor.
        for oat_c, ff in ((-5, 42.0), (20, 42.0), (35, 36.0), (30, 33.6)):
            tr = _trace([
                _seg(120, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0, oat=oat_c),
                _seg(40, rpm=2690, map=29.6, ff=ff, tit=1260, gs=60, alt=500, ias=80, oat=oat_c, oil_t=150),
                _seg(180, rpm=2500, map=29.5, ff=16.5, tit=1500, gs=140, alt=4000, ias=140, oat=oat_c),
            ])
            review = review_trace(tr, Limits())
            self.assertEqual(_status(review, "takeoff_ff"), "pass", (oat_c, ff))
        tr = _trace([
            _seg(120, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0, oat=0),
            _seg(40, rpm=2690, map=29.6, ff=33.0, tit=1260, gs=60, alt=500, ias=80, oat=0, oil_t=150),
            _seg(180, rpm=2500, map=29.5, ff=16.5, tit=1500, gs=140, alt=4000, ias=140, oat=0),
        ])
        self.assertEqual(_status(review_trace(tr, Limits()), "takeoff_ff"), "fail")

    def test_ias_saturated_is_a_skip(self):
        tr = _textbook()
        tr.ias_kt = np.full(tr.n, 230.0)
        tr.ias_note = "saturated"
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "climb_ias"), "skip")

    def test_mag_asymmetry_and_egt_fall(self):
        n_base = 36
        rpm = np.full(n_base, 1700.0)
        rpm[8:12] = 1550.0  # L drop 150
        rpm[20:24] = 1620.0  # R drop 80
        egt = np.full((n_base, 6), 1400.0)
        egt[8:12, :] = 1430.0
        egt[8:12, 2] = 1380.0  # cylinder 3 falls
        egt[20:24, :] = 1430.0
        tr = _trace([
            (n_base, {"rpm": rpm, "map": 16, "ff": 8, "gs": 0, "alt": 300, "ias": 0, "egt": egt}),
            _seg(30, rpm=2700, map=29.6, ff=35, tit=1280, gs=60, alt=500, ias=80),
        ])
        mag = detect_mag(tr, Limits())
        self.assertIsNotNone(mag)
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "mag_check"), "fail")
        self.assertIn("fell", _check(review, "mag_check")["detail"])

    def test_short_mag_check_at_1600(self):
        # Flight 340 (11/27/26) at 2 s per sample: idle, runup to ~1610,
        # one low sample per mag with two both-mags samples between, a prop
        # cycle, then idle. EGT is still climbing from idle.
        rpm = np.array(
            [975, 970, 980, 985, 1314, 1642, 1616, 1610, 1563, 1601, 1609, 1555, 1605, 1612, 1602,
             1380, 1382, 1404, 1419, 1434, 1446, 1464, 1518, 1409, 1252, 1250, 1250, 1250], dtype=float)
        n = rpm.size
        egt = np.tile(np.linspace(1050, 1320, n)[:, None], (1, 6))
        egt[8, :] += 35.0
        egt[11, :] += 25.0
        tr = _trace([
            (n, {"rpm": rpm, "map": 15.5, "ff": 5.3, "gs": 0, "alt": 300, "ias": 0, "egt": egt}),
            _seg(30, rpm=1100, map=13, ff=3, gs=5, alt=300, ias=0),
            _seg(40, rpm=2690, map=29.6, ff=36, tit=1260, gs=60, alt=500, ias=80),
        ])
        mag = detect_mag(tr, Limits())
        self.assertIsNotNone(mag)
        # p90 of the both-mags samples, excluding the dips and the prop cycle.
        self.assertAlmostEqual(mag.baseline_rpm, 1615.0, delta=8)
        self.assertEqual(len(mag.drops), 2)
        self.assertEqual(mag.pattern, "B-L-B-R-B")
        self.assertGreaterEqual(mag.drops[0].drop_rpm, 40)
        self.assertGreaterEqual(mag.drops[1].drop_rpm, 40)
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "mag_check"), "pass")

    def test_runup_before_takeoff_is_not_cruise(self):
        from analysis.engine.phases import label_phases

        tr = _trace([
            _seg(120, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0),
            # Clock slop: GPS already says rolling fast while RPM is at runup.
            _seg(20, rpm=1440, map=14, ff=5.7, gs=60, alt=300, ias=0),
            _seg(40, rpm=2690, map=29.6, ff=36, tit=1260, gs=80, alt=600, ias=80),
            _seg(300, rpm=2500, map=29.5, ff=16, tit=1460, gs=150, alt=4000, ias=150),
        ])
        labels = list(label_phases(tr, Limits()))
        first_to = labels.index("takeoff")
        self.assertNotIn("cruise", labels[:first_to])
        self.assertNotIn("climb", labels[:first_to])

    def test_takeoff_power_up_is_not_a_high_power_taxi(self):
        # Flight 340 shape: the only ground sample over 1600 RPM is the
        # power-up at the start of the roll; taxi-in at 1000-1150 RPM.
        tr = _textbook()
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "cooldown"), "skip")
        self.assertIn("after landing", _check(review, "cooldown")["observed"])

    def test_high_power_taxi_after_landing_is_scored(self):
        tr = _trace([
            _seg(120, rpm=1100, map=14, ff=4.0, gs=5, alt=300, ias=0),
            _seg(40, rpm=2700, map=29.6, ff=35.0, tit=1280, gs=60, alt=450, ias=80, oil_t=160),
            _seg(300, rpm=2500, map=29.5, ff=16.0, tit=1460, gs=150, alt=4000, ias=150),
            _seg(90, rpm=1400, map=15, ff=10.0, tit=1300, gs=70, alt=400, ias=70),
            _seg(30, rpm=1800, map=16, ff=7.0, tit=1100, gs=10, alt=300, ias=0),
            _seg(16, rpm=1000, map=12, ff=3.0, tit=900, gs=0, alt=300, ias=0),
            _seg(20, rpm=0, map=0, ff=0, tit=800, gs=0, alt=300, ias=0),
        ])
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "cooldown"), "pass", _check(review, "cooldown"))

    def test_boost_steps_and_vapor(self):
        n = 40
        ff = np.full(n, 16.0)
        egt = np.full((n, 6), 1400.0)
        mp = np.full(n, 29.5)
        ff[20:] = 16.5
        egt[20:, :] = 1420.0
        tr = _trace([(n, {"rpm": 2500, "ff": ff, "map": 29.5, "gs": 140, "alt": 8000, "egt": egt})])
        tr.map_inhg = mp
        steps = find_boost_steps(tr, np.ones(n, dtype=bool), Limits())
        self.assertTrue(any(s.kind == "lo" for s in steps), steps)

        ff2 = np.full(n, 16.0)
        egt2 = np.full((n, 6), 1400.0)
        ff2[20:] = 15.3
        egt2[20:, :] = 1420.0
        tr2 = _trace([(n, {"rpm": 2500, "ff": ff2, "gs": 140, "alt": 8000, "egt": egt2})])
        drops = find_boost_steps(tr2, np.ones(n, dtype=bool), Limits())
        self.assertTrue(any(s.kind == "lo_ff_drop" for s in drops), drops)

        ff3 = np.full(n, 16.0)
        ff3[10:30] += np.array([0.6, -0.6] * 10)
        tr3 = _trace([(n, {"rpm": 2500, "ff": ff3, "gs": 140, "alt": 8000})])
        vapor = find_vapor(tr3, np.ones(n, dtype=bool), Limits())
        self.assertTrue(any(v.kind == "wiggle" for v in vapor), vapor)

    def test_boost_step_needs_a_fuel_pressure_step(self):
        n = 40

        def hi_step():
            ff = np.full(n, 14.1)
            egt = np.full((n, 6), 1400.0)
            ff[20:] = 17.6
            egt[20:, :] = 1460.0
            return _trace([(n, {"rpm": 2300, "ff": ff, "map": 29.8, "gs": 140, "alt": 8000, "egt": egt})])

        # 11/11/26 HI check: fuel pressure 10.8 -> 11.8 psi with the step.
        tr = hi_step()
        tr.fp = np.full(n, 10.8)
        tr.fp[20:] = 11.8
        steps = find_boost_steps(tr, np.ones(n, dtype=bool), Limits())
        self.assertEqual([s.kind for s in steps], ["hi"])
        self.assertTrue(steps[0].confirmed)
        self.assertAlmostEqual(steps[0].d_fp, 1.0)

        # Same fuel-flow step, flat fuel pressure: the mixture, not the pump.
        tr = hi_step()
        tr.fp = np.full(n, 10.8)
        self.assertEqual(find_boost_steps(tr, np.ones(n, dtype=bool), Limits()), [])

        # No fuel-pressure channel: kept, unconfirmed.
        tr = hi_step()
        steps = find_boost_steps(tr, np.ones(n, dtype=bool), Limits())
        self.assertEqual([(s.kind, s.confirmed) for s in steps], [("hi", None)])

    def test_rich_takeoff_is_not_hi_boost(self):
        # Flight 340/341: 41-42 gph all through the roll, fuel pressure
        # rising with it from the start. No step, so no boost.
        tr = _trace([
            _seg(120, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0, oat=20),
            _seg(40, rpm=2690, map=29.6, ff=41.0, tit=1260, gs=60, alt=500, ias=80, oat=20, oil_t=150),
            _seg(180, rpm=2500, map=29.5, ff=16.5, tit=1500, gs=140, alt=4000, ias=140, oat=20),
        ])
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "takeoff_boost"), "pass")
        tr.fp = np.where(tr.ff > 30, 23.4, 10.0)
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "takeoff_boost"), "pass")

    def test_takeoff_step_without_fuel_pressure_is_unknown(self):
        ff = np.full(30, 35.0)
        ff[15:] = 38.5
        egt = np.full((30, 6), 1300.0)
        egt[15:, :] = 1360.0
        tr = _trace([
            _seg(120, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0, oat=20),
            (30, {"rpm": 2690, "map": 29.6, "ff": ff, "egt": egt, "tit": 1260, "gs": 60, "alt": 500, "ias": 80, "oat": 20, "oil_t": 150}),
            _seg(180, rpm=2500, map=29.5, ff=16.5, tit=1500, gs=140, alt=4000, ias=140, oat=20),
        ])
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "takeoff_boost"), "skip")
        self.assertIn("unknown", _check(review, "takeoff_boost")["observed"])
        tr.fp = np.where(tr.ff > 36, 26.0, np.where(tr.ff > 30, 24.0, 4.0))
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "takeoff_boost"), "fail")

    def test_red_box_and_cht3(self):
        # 20°F LOP at 75% power is inside the red box.
        n = int(8 * 60 / 2)
        tit = np.full(n, 1580.0)
        tit[10:18] = 1600.0
        tit[8:10] = 1540.0
        tit[18:20] = 1540.0
        ff = np.full(n, 16.0)
        ff[10:18] = 18.0
        tr = _trace([(n, {"rpm": 2500, "map": 29.5, "ff": ff, "tit": tit, "gs": 150, "alt": 8000, "ias": 150})], hp=75.0)
        lim = Limits(ref_peaks={"2500": {"tit_f": 1600.0, "ff_gph": 18.0}})
        review = review_trace(tr, lim)
        self.assertEqual(_status(review, "cruise_redbox"), "fail")
        self.assertGreater(review["metrics"].get("cht3_offset_cruise_f") or 0, 10)

    def test_lop_is_measured_from_the_stored_reference_peak(self):
        def cruise(rpm, tit, ff):
            n = int(8 * 60 / 2)
            return _trace([(n, {"rpm": rpm, "map": 30.0, "ff": ff, "tit": tit, "gs": 150, "alt": 8000, "ias": 150})], hp=70.0)

        # 2300 RPM: default reference from flight 306 (1541°F at 16.2 gph).
        review = review_trace(cruise(2300, 1460.0, 14.0), Limits())
        self.assertEqual(_status(review, "cruise_mixture"), "pass")
        self.assertIn("81°F LOP", _check(review, "cruise_mixture")["observed"])
        self.assertEqual(review["metrics"]["cruise_ref_rpm"], 2300)
        # No lean-find this flight is not held against it.
        self.assertEqual(_status(review, "lean_find"), "skip")

        # No reference for the RPM: skipped. The maximum TIT is not used as the peak.
        only_2300 = Limits(ref_peaks={"2300": dict(Limits().ref_peaks["2300"])})
        review = review_trace(cruise(2500, 1506.0, 16.1), only_2300)
        self.assertEqual(_status(review, "cruise_mixture"), "skip")
        self.assertIn("no reference peak for 2500 RPM", _check(review, "cruise_mixture")["observed"])
        self.assertEqual(_status(review, "cruise_redbox"), "skip")

        # Default 2500 peak is the measured 1580°F TIT.
        review = review_trace(cruise(2500, 1506.0, 16.1), Limits())
        self.assertEqual(_status(review, "cruise_mixture"), "pass")
        self.assertIn("74°F LOP", _check(review, "cruise_mixture")["observed"])
        self.assertEqual(review["metrics"]["cruise_ref_rpm"], 2500)

    def test_2500_peak_is_measured_tit_not_provisional_fuel_flow(self):
        def cruise(ff, tit=1503.0, hp=70.0):
            n = int(8 * 60 / 2)
            return _trace([(n, {"rpm": 2500, "map": 30.0, "ff": ff, "tit": tit, "gs": 150, "alt": 8000, "ias": 150})], hp=hp)

        ref = Limits().ref_peaks["2500"]
        self.assertNotIn("provisional", ref)
        self.assertEqual(ref["tit_f"], 1580.0)

        # 1580 − 1503 = 77°F LOP, same scoring as 2300 RPM.
        review = review_trace(cruise(16.5, tit=1503.0), Limits())
        mix = _check(review, "cruise_mixture")
        self.assertEqual(mix["status"], "pass")
        self.assertIn("77°F LOP", mix["observed"])
        self.assertIn("1580", mix["observed"])
        self.assertNotIn("provisional", mix["observed"])
        self.assertEqual(_status(review, "cruise_redbox"), "pass")
        self.assertEqual(review["metrics"]["peak_tit_kind"], "reference")
        self.assertAlmostEqual(review["metrics"]["lop_depth_f"], 77.0, delta=1.0)

        # A limits.json entry that still has only a peak fuel flow can use
        # the old estimate path.
        lim = Limits(ref_peaks={"2500": {"ff_gph": 17.6, "provisional": True}})
        review = review_trace(cruise(15.6, tit=1500.0), lim)
        self.assertIn("provisional", _check(review, "cruise_mixture")["observed"])

    def test_limits_json_ref_peaks_merge_over_defaults(self):
        import json
        import tempfile
        from pathlib import Path

        from analysis.engine.limits import load_limits

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "limits.json"
            path.write_text(json.dumps({"ref_peaks": {"2500": {"tit_f": 1580, "ff_gph": 18.5}}}))
            lim = load_limits(path)
        self.assertEqual(sorted(lim.ref_peaks), ["2300", "2500"])
        self.assertEqual(lim.ref_peaks["2300"]["tit_f"], 1541.0)
        # A recorded 2500 peak merges over the measured default.
        self.assertEqual(lim.ref_peaks["2500"]["tit_f"], 1580)
        self.assertNotIn("provisional", lim.ref_peaks["2500"])

    def test_derive_reference_from_slow_sweeps(self):
        from analysis.engine.peak import derive_reference

        # Cruise at 2300, then lean 19 -> 13 gph over 3 minutes with TIT
        # peaking at 15.5 gph, the way flight 306 (08/30/26) did it.
        ff = np.concatenate([np.full(60, 19.0), np.linspace(19.0, 13.0, 90), np.full(60, 13.0)])
        tit = 1540.0 - 9.0 * (ff - 15.5) ** 2
        tr = _trace([(ff.size, {"rpm": 2300, "map": 29.6, "ff": ff, "tit": tit, "gs": 150, "alt": 6000, "ias": 150})])
        ref = derive_reference(tr, 2300)
        self.assertIsNotNone(ref)
        self.assertAlmostEqual(ref["tit_f"], 1540.0, delta=2)
        self.assertAlmostEqual(ref["ff_gph"], 15.5, delta=0.3)
        self.assertEqual(ref["detail"][0]["dir"], "lean")
        # Steady lean-of-peak cruise is not a sweep.
        flat = _trace([(200, {"rpm": 2300, "map": 29.6, "ff": 14.0, "tit": 1460.0, "gs": 150, "alt": 6000})])
        self.assertIsNone(derive_reference(flat, 2300))

    def test_level_off_hold_counts_from_the_level_off(self):
        # Climb at 1,000 fpm for 4 min, 60 s level at climb power and full
        # rich, then the pull. The climb is not part of the hold.
        climb_n = 120
        climb_alt = np.linspace(1000, 5000, climb_n)
        tr = _trace([
            _seg(120, rpm=1100, map=14, ff=4.0, gs=5, alt=1000, ias=0),
            _seg(30, rpm=2700, map=29.6, ff=35.0, tit=1280, gs=60, alt=1000, ias=80, oil_t=160),
            (climb_n, {"rpm": 2700, "map": 29.6, "ff": 35.0, "tit": 1280, "gs": 110, "alt": climb_alt, "ias": 118}),
            _seg(60, rpm=2700, map=29.6, ff=35.0, tit=1280, gs=140, alt=5000, ias=140),
            _seg(8, rpm=2500, map=29.5, ff=16.0, tit=1450, gs=150, alt=5000, ias=150),
            _seg(600, rpm=2500, map=29.5, ff=16.0, tit=1460, gs=155, alt=5000, ias=155),
        ])
        review = review_trace(tr, Limits())
        hold = review["metrics"]["level_off_s"][0]
        self.assertGreaterEqual(hold, 56)
        self.assertLessEqual(hold, 70)
        self.assertEqual(_status(review, "level_off"), "pass")

    def test_lean_approach_is_not_flagged(self):
        tr = _textbook()
        land = tr.ff == 18.0  # the textbook approach segment
        tr.ff[land] = 10.8  # flight 341: cruise LOP mixture kept on the approach
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "landing_ff"), "pass")
        self.assertFalse(any(e["code"] == "landing_ff" for e in review["events"]))

    def test_raw_jpi_without_ias_skips_the_speed_check(self):
        tr = _textbook()
        tr.ias_kt = None
        tr.ias_note = "missing"
        tr.source = "jpi"
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "climb_ias"), "skip")

    def test_second_start_does_not_cross_the_gap(self):
        from analysis.engine.phases import label_phases, spans_from_labels
        from analysis.engine.trace import from_columns

        tr = _two_starts()
        self.assertEqual(int(np.max(tr.segment)), 1)
        labels = label_phases(tr, Limits())
        spans = spans_from_labels(tr, labels)
        takeoffs = [span for span in spans if span.name == "takeoff"]
        self.assertEqual(len(takeoffs), 2, [span.name for span in spans])
        self.assertGreater(takeoffs[1].t0 - takeoffs[0].t1, 90.0)
        for span in spans:
            self.assertLess(span.duration_s, 100.0, span)
        review = review_trace(tr, Limits())
        self.assertTrue(any("engine captures" in note for note in review["notes"]), review["notes"])

    def test_level_off_measures_a_long_full_rich_hold(self):
        # F353 held full rich about 12.6 min. The old lookback cap read 178 s.
        climb_n = 60
        climb_alt = np.linspace(400, 2300, climb_n)
        hold_s = 758
        tr = _trace([
            _seg(60, rpm=1100, map=14, ff=4.0, gs=5, alt=400, ias=0),
            _seg(30, rpm=2700, map=29.6, ff=35.0, tit=1280, gs=60, alt=450, ias=80, oil_t=160),
            (climb_n, {"rpm": 2700, "map": 29.6, "ff": 33.5, "tit": 1280, "gs": 110, "alt": climb_alt, "ias": 118}),
            _seg(hold_s, rpm=2500, map=30.2, ff=31.3, tit=1280, gs=140, alt=2300, ias=140),
            _seg(8, rpm=2500, map=29.8, ff=16.0, tit=1450, gs=150, alt=2300, ias=150),
            _seg(300, rpm=2500, map=30.0, ff=16.0, tit=1503, gs=155, alt=2300, ias=155),
        ])
        review = review_trace(tr, Limits())
        hold = review["metrics"]["level_off_s"][0]
        self.assertGreaterEqual(hold, 740)
        self.assertLessEqual(hold, 780)
        self.assertEqual(_status(review, "level_off"), "caution")

    def test_short_mag_drops_at_1550_and_1510(self):
        def runup(both, drop_l, drop_r, egt0=1200.0):
            rpm = np.array(
                [1100, 1400, both, both, both, drop_l, both, both, drop_r, both, both,
                 both - 180, both - 200, 1200, 1100],
                dtype=float,
            )
            n = rpm.size
            egt = np.full((n, 6), egt0)
            egt[5, :] = egt0 + 30
            egt[8, :] = egt0 + 28
            mp = np.full(n, 15.4)
            mp[11:13] = 17.2  # prop exercise
            return _trace([
                (n, {"rpm": rpm, "map": mp, "ff": 5.4, "gs": 0, "alt": 300, "ias": 0, "egt": egt}),
                _seg(30, rpm=1100, map=13, ff=3, gs=5, alt=300, ias=0),
                _seg(40, rpm=2690, map=29.6, ff=36, tit=1260, gs=60, alt=500, ias=80),
            ])

        # F349: both ~1574, drops ~25 and ~20 RPM.
        mag = detect_mag(runup(1574, 1549, 1554), Limits())
        self.assertIsNotNone(mag)
        self.assertEqual(len(mag.drops), 2)
        self.assertEqual(mag.pattern, "B-L-B-R-B")
        self.assertGreaterEqual(mag.drops[0].drop_rpm, 18)
        review = review_trace(runup(1574, 1549, 1554), Limits())
        self.assertEqual(_status(review, "mag_check"), "pass")

        # F345: both ~1510, drops 30–44 RPM, second drop one sample.
        mag = detect_mag(runup(1510, 1475, 1470), Limits())
        self.assertIsNotNone(mag)
        self.assertEqual(len(mag.drops), 2)
        review = review_trace(runup(1510, 1475, 1470), Limits())
        self.assertEqual(_status(review, "mag_check"), "pass")

    def test_second_mag_before_prop_onset_is_detected(self):
        # F347: first mag 1547, back to both 1581, second mag 1569 with EGT
        # rising and MAP flat, then 1486 with EGT falling into the prop pull.
        rpm = np.array(
            [1100, 1411, 1579, 1591, 1590, 1547, 1581, 1569, 1486, 1298, 1200],
            dtype=float,
        )
        n = rpm.size
        egt = np.array(
            [1130, 1169, 1197, 1214, 1228, 1265, 1267, 1287, 1273, 1270, 1220],
            dtype=float,
        )[:, None] * np.ones((1, 6))
        mp = np.array([14.4, 14.6, 14.9, 14.9, 14.9, 15.3, 15.3, 15.3, 15.4, 17.5, 14.0])
        tr = _trace([
            (n, {"rpm": rpm, "map": mp, "ff": 5.2, "gs": 0, "alt": 300, "ias": 0, "egt": egt}),
            _seg(40, rpm=2690, map=29.6, ff=36, tit=1260, gs=60, alt=500, ias=80),
        ])
        mag = detect_mag(tr, Limits())
        self.assertIsNotNone(mag)
        self.assertEqual(len(mag.drops), 2)
        self.assertEqual(mag.pattern, "B-L-B-R-B")
        self.assertEqual(mag.drops[0].i0, 5)
        self.assertEqual(mag.drops[1].i0, 7)
        self.assertLess(mag.drops[1].drop_rpm, 40)
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "mag_check"), "pass")

    def test_one_mag_drop_is_reported(self):
        # F352: one mag, then the prop onset. The onset is not a second mag.
        rpm = np.array(
            [1100, 1411, 1583, 1586, 1586, 1560, 1558, 1439, 1361, 1200],
            dtype=float,
        )
        n = rpm.size
        egt = np.array(
            [1130, 1169, 1180, 1199, 1199, 1232, 1251, 1243, 1245, 1220],
            dtype=float,
        )[:, None] * np.ones((1, 6))
        mp = np.array([14.4, 14.6, 15.4, 15.4, 15.4, 15.4, 15.6, 16.0, 17.4, 14.0])
        tr = _trace([
            (n, {"rpm": rpm, "map": mp, "ff": 5.2, "gs": 0, "alt": 300, "ias": 0, "egt": egt}),
            _seg(40, rpm=2690, map=29.6, ff=36, tit=1260, gs=60, alt=500, ias=80),
        ])
        mag = detect_mag(tr, Limits())
        self.assertIsNotNone(mag)
        self.assertEqual(len(mag.drops), 1)
        review = review_trace(tr, Limits())
        check = _check(review, "mag_check")
        self.assertEqual(check["status"], "caution")
        self.assertIn("drop", check["observed"])
        self.assertNotEqual(check["observed"], "not detected")

    def test_second_mag_into_prop_stays_a_drop(self):
        # F350: second mag is the 1514 RPM sample. The 1572 sample before it
        # is only 8 RPM down, so 1514 is not discarded as prop onset.
        rpm = np.array(
            [1100, 1499, 1584, 1567, 1559, 1557, 1580, 1572, 1514, 1397, 1200],
            dtype=float,
        )
        n = rpm.size
        egt = np.array(
            [1130, 1135, 1159, 1169, 1183, 1209, 1204, 1220, 1211, 1210, 1190],
            dtype=float,
        )[:, None] * np.ones((1, 6))
        mp = np.array([14.4, 14.8, 14.9, 14.9, 14.9, 14.9, 14.6, 14.6, 14.9, 16.1, 14.0])
        tr = _trace([
            (n, {"rpm": rpm, "map": mp, "ff": 5.2, "gs": 0, "alt": 300, "ias": 0, "egt": egt}),
            _seg(40, rpm=2690, map=29.6, ff=36, tit=1260, gs=60, alt=500, ias=80),
        ])
        mag = detect_mag(tr, Limits())
        self.assertIsNotNone(mag)
        self.assertEqual(len(mag.drops), 2)
        self.assertEqual(mag.pattern, "B-L-B-R-B")
        self.assertEqual(mag.drops[1].i0, 8)
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "mag_check"), "pass")

    def test_ias_erratic_or_near_zero_is_skipped_per_climb(self):
        tr = _textbook()
        # Climb IAS stuck near zero while groundspeed is high.
        climb = (tr.rpm > 2600) & (tr.gs_kt > 80) & (tr.gs_kt < 130)
        tr.ias_kt = tr.ias_kt.copy()
        tr.ias_kt[climb] = 7.0
        tr.ias_note = "ok"
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "climb_ias"), "skip")
        self.assertIn("unusable", _check(review, "climb_ias")["observed"])

        tr = _textbook()
        climb = np.flatnonzero((tr.rpm > 2600) & (tr.gs_kt > 80) & (tr.gs_kt < 130))
        tr.ias_kt = tr.ias_kt.copy()
        tr.ias_kt[climb] = 70.0 + 40.0 * ((np.arange(climb.size) % 2) * 2 - 1)
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "climb_ias"), "skip")

        # Plausible climb IAS still scores.
        review = review_trace(_textbook(), Limits())
        self.assertEqual(_status(review, "climb_ias"), "pass")

    def test_lean_find_ignores_descent_map_change_and_single_step(self):
        # Steady LOP cruise, then a descent MAP cut that lifts TIT: not a lean-find.
        n = int(8 * 60 / 2)
        tit = np.full(n, 1509.0)
        ff = np.full(n, 16.0)
        mp = np.full(n, 30.0)
        alt = np.full(n, 2300.0)
        tit[80:100] = np.linspace(1509, 1409, 20)
        ff[80:100] = 12.5
        mp[80:100] = 18.0
        alt[80:100] = np.linspace(2300, 1700, 20)
        tit[100:120] = np.linspace(1409, 1543, 20)
        ff[100:120] = np.linspace(12.5, 16.0, 20)
        mp[100:120] = np.linspace(18.0, 30.0, 20)
        alt[100:120] = np.linspace(1700, 1400, 20)
        tr = _trace([(n, {"rpm": 2500, "map": mp, "ff": ff, "tit": tit, "gs": 160, "alt": alt, "ias": 150})])
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "lean_find"), "skip")

        # Real lean-find: TIT hump while FF sweeps at steady MAP.
        ff2 = np.concatenate([np.full(40, 16.0), np.linspace(16.0, 20.0, 20), np.linspace(20.0, 14.5, 30), np.full(40, 14.5)])
        tit2 = 1575.0 - 8.0 * (ff2 - 18.5) ** 2
        tr = _trace([(ff2.size, {"rpm": 2500, "map": 30.2, "ff": ff2, "tit": tit2, "gs": 150, "alt": 4400, "ias": 150})])
        review = review_trace(tr, Limits())
        self.assertEqual(_status(review, "lean_find"), "pass")

        # Single-step pull from full rich to cruise is the level-off lean, not a find.
        ff3 = np.concatenate([np.full(40, 35.0), np.full(4, 16.0), np.full(80, 16.0)])
        tit3 = np.concatenate([np.full(40, 1280.0), np.array([1400, 1520, 1500, 1480]), np.full(80, 1503.0)])
        tr = _trace([
            _seg(40, rpm=2700, map=29.6, ff=35.0, tit=1280, gs=140, alt=5000, ias=140),
            (ff3.size - 40, {"rpm": 2500, "map": 29.6, "ff": ff3[40:], "tit": tit3[40:], "gs": 150, "alt": 5000, "ias": 150}),
        ])
        from analysis.engine.review import _peak_tit
        sweep = _peak_tit(tr, Limits())
        self.assertTrue(sweep is None or sweep.get("kind") != "lean_find")

    def test_lean_takeoff_start_and_short_field(self):
        def roll(ff_series, oat=20):
            n = len(ff_series)
            return _trace([
                _seg(60, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0, oat=oat),
                (n, {"rpm": 2690, "map": 30.5, "ff": np.asarray(ff_series, dtype=float), "tit": 1260, "gs": 60, "alt": 500, "ias": 80, "oat": oat, "oil_t": 150}),
                _seg(180, rpm=2500, map=29.5, ff=16.5, tit=1500, gs=140, alt=4000, ias=140, oat=oat),
            ])

        # F350: ~25 gph for 16 s, then full rich. Median would pass.
        ff = [24.6] * 8 + [38.6] * 20
        review = review_trace(roll(ff), Limits())
        self.assertEqual(_status(review, "takeoff_ff"), "fail")
        self.assertIn("lean start", _check(review, "takeoff_ff")["observed"])

        # Normal ramp: FF climbs with the throttle in a few seconds.
        ff = [26.0, 32.0, 35.5, 37.5] + [38.5] * 16
        review = review_trace(roll(ff), Limits())
        self.assertEqual(_status(review, "takeoff_ff"), "pass")

        # Short-field: ~29 gph for ~48 s, then full rich.
        ff = [29.0] * 24 + [38.0] * 12
        review = review_trace(roll(ff), Limits())
        check = _check(review, "takeoff_ff")
        self.assertEqual(check["status"], "fail")
        self.assertIn("short-field", check["observed"])

    def test_brief_map_overshoot_passes_when_corrected(self):
        def run(mp_series, oil):
            n = len(mp_series)
            tr = _trace([
                _seg(60, rpm=1100, map=14, ff=4, gs=5, alt=300, ias=0),
                (n, {"rpm": 2690, "map": np.asarray(mp_series, dtype=float), "ff": 38.0, "tit": 1260, "gs": 60, "alt": 500, "ias": 80, "oil_t": oil}),
                _seg(180, rpm=2500, map=29.5, ff=16.5, tit=1500, gs=140, alt=4000, ias=140),
            ])
            return review_trace(tr, Limits())

        # F344: 32.5 for ~6 s, then back under 32.0. Oil cool.
        review = run([30.5, 31.5, 32.0, 32.5, 32.3, 32.1] + [31.8] * 20, 125)
        check = _check(review, "takeoff_map")
        self.assertEqual(check["status"], "pass")
        self.assertIn("caught and corrected", check["observed"])
        self.assertIn("oil", check["observed"])

        # Same overshoot with warm oil is flagged.
        review = run([30.5, 31.5, 32.0, 32.5, 32.3, 32.1] + [31.8] * 20, 175)
        self.assertEqual(_status(review, "takeoff_map"), "caution")
        self.assertIn("160", _check(review, "takeoff_map")["observed"] + _check(review, "takeoff_map")["detail"])

        # Sustained over 32.0 fails.
        review = run([32.4] * 16 + [31.5] * 8, 140)
        self.assertEqual(_status(review, "takeoff_map"), "fail")

    def test_boost_step_does_not_cross_a_capture_gap(self):
        tr = _two_starts()
        # Flat fuel flow on each side, with a step that exists only if the
        # window is allowed to jump the gap.
        tr.ff[:] = 12.0
        tr.ff[tr.segment == 1] = 16.0
        tr.egt[:] = 1400.0
        tr.egt[tr.segment == 1] = 1460.0
        tr.rpm[:] = 2400.0
        tr.map_inhg[:] = 28.0
        steps = find_boost_steps(tr, np.ones(tr.n, dtype=bool), Limits())
        self.assertEqual(steps, [])


def _two_starts() -> Trace:
    from analysis.engine.trace import from_columns

    dt = 2.0
    gap = 120.0
    specs = [
        (20, {"rpm": 1100, "map": 14, "ff": 4, "gs": 6, "alt": 300}),
        (20, {"rpm": 2700, "map": 29.6, "ff": 35, "gs": 60, "alt": 450}),
        (8, {"rpm": 0, "map": 0, "ff": 0, "gs": 0, "alt": 300}),
        (20, {"rpm": 1100, "map": 14, "ff": 4, "gs": 6, "alt": 300}),
        (20, {"rpm": 2700, "map": 29.6, "ff": 35, "gs": 70, "alt": 500}),
    ]
    rows = []
    t = 1_700_000_000.0
    for block, (count, vals) in enumerate(specs):
        if block == 3:
            t += gap
        cap = "U1.JPI#1" if block < 3 else "U1.JPI#2"
        for _ in range(count):
            rows.append((t, vals, cap))
            t += dt
    n = len(rows)
    t_arr = np.array([row[0] for row in rows])

    def col(key, default):
        return np.array([row[1].get(key, default) for row in rows], dtype=np.float64)

    return from_columns(
        session="two-starts",
        source="jpi",
        t=t_arr,
        t_ns=(t_arr * 1e9).astype(np.int64),
        rpm=col("rpm", 2300),
        map_inhg=col("map", 29),
        ff=col("ff", 16),
        tit=np.full(n, 1500.0),
        oil_temp_f=np.full(n, 180.0),
        oil_press=np.full(n, 50.0),
        oat_c=np.full(n, 20.0),
        egt=np.full((n, 6), 1400.0),
        cht=np.full((n, 6), 340.0),
        alt_ft=col("alt", 3000),
        alt_source="gps.alt_msl",
        ias_kt=None,
        gs_kt=col("gs", 0),
        gs_source="gps.gs",
        hp_pct=np.full(n, 60.0),
        capture_id=np.array([row[2] for row in rows], dtype=object),
    )


if __name__ == "__main__":
    unittest.main()
