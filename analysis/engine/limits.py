"""AFMS-550 Rev K defaults for N456T's Whirlwind System III IO-550-B.

The numbers are the FAA-approved markings and normal procedures in
AFMS-550 Rev K (STC SA5223NM, FAA approved 2022-08-11), plus the
EDM-930-as-primary yellow/red MAP arcs on that same page. A few
review-only thresholds (how large a fuel-flow step counts as boost,
how fast a CHT fall is worth a note) are not printed in the AFMS.
Those are named as such and are the ones Eric is expected to edit.

Override by writing ``~/kingfisher/engine/limits.json`` with any subset
of these field names. Unknown keys are ignored.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path


# 2300 RPM: JPI flight 306, 08/30/26 (U260921.JPI), four slow mixture sweeps
# at 2300 RPM and 29.6 in Hg between 16:40 and 16:49 UTC (three pass
# the detector: lean 1536°F at 15.5 gph, enrich 1537 at 16.8, lean 1541 at
# 15.7). Derived with
# ``engine-peak --rpm 2300``. Eric confirmed it as his lean-find (11/28/26).
#
# 2500 RPM: measured peak TIT 1,580°F. F345 (U261220.JPI#345) peaked at
# 1,579°F at 15:53 CST 19 Dec 2026 near 8,600 ft; F344 peaked at 1,575°F
# at 4,400 ft. Lean of peak is peak TIT minus cruise TIT, the same way
# as 2300 RPM. ``engine-peak --rpm 2500 --write`` can replace the entry.
_REF_PEAKS: dict = {
    "2300": {
        "tit_f": 1541.0,
        "ff_gph": 16.2,
        "egt_f": 1530.0,
        "map_inhg": 29.6,
        "sweeps": 3,
        "source": "JPI flight 306 (U260921.JPI) peak at 2026-08-30T16:47:54Z",
    },
    "2500": {
        "tit_f": 1580.0,
        "ff_gph": 17.1,
        "map_inhg": 29.6,
        "source": "measured 2500 RPM peak TIT 1580°F (F345 1579°F at 8,600 ft, 2026-12-19T21:53:10Z; F344 1575°F at 4,400 ft)",
    },
}


@dataclass
class Limits:
    # --- phase detection (not AFMS limits; they only slice the flight) ---
    gs_airborne_kt: float = 40.0
    airborne_gap_s: float = 20.0
    airborne_agl_ft: float = 400.0
    engine_off_rpm: float = 400.0
    climb_vs_fpm: float = 300.0
    descent_vs_fpm: float = 250.0
    climb_rpm_min: float = 2500.0
    climb_map_min: float = 26.0
    climb_ff_min: float = 22.0
    takeoff_rpm_min: float = 2500.0
    takeoff_map_min: float = 27.0
    # A lean takeoff roll (F343 ~22.5 gph) is still a takeoff. 24 gph missed it.
    takeoff_ff_min: float = 20.0
    takeoff_min_s: float = 20.0
    takeoff_max_s: float = 75.0
    takeoff_agl_ft: float = 500.0
    level_off_lookback_s: float = 150.0
    landing_max_s: float = 240.0
    landing_pattern_ft: float = 1000.0
    phase_min_s: float = 15.0

    # --- taxi ---
    # Aggressive leaning is a low fuel flow at taxi RPM. Not an AFMS number.
    taxi_rpm_lo: float = 700.0
    taxi_rpm_hi: float = 1700.0
    taxi_lean_ff_gph: float = 6.0

    # --- mag check: AFMS before-takeoff says 1700 RPM; Eric's prop needs 1600 ---
    mag_rpm_target: float = 1600.0
    # Eric's both-mags RPM is often 1,500–1,600. 1550 missed F345 (~1,510).
    mag_rpm_lo: float = 1480.0
    mag_rpm_hi: float = 1900.0
    # Short 2–4 s drops of 20–30 RPM are real on this airplane (F349, F350).
    mag_drop_min_rpm: float = 18.0
    mag_drop_max_rpm: float = 150.0  # AFMS: maximum drop 150 rpm
    mag_asym_rpm: float = 50.0  # AFMS: L vs R variance 50 rpm
    mag_egt_fall_f: float = 5.0  # a cylinder whose EGT falls on one mag
    mag_egt_mismatch_f: float = 40.0
    mag_egt_rise_f: float = 8.0  # mean EGT rise that marks a mag drop vs a prop cycle
    mag_prop_map_rise_inhg: float = 0.6  # prop exercise: MAP rises as RPM falls

    # --- takeoff: AFMS p.21–22 and the hot-weather table on p.31 ---
    takeoff_ff_below_80f: float = 35.0
    takeoff_ff_81_to_90f: float = 34.0
    takeoff_ff_above_90f: float = 33.0
    # The OAT-table value is a minimum: under it by more than this fails.
    # A richer takeoff (the servo delivers 40+ gph cold) passes.
    takeoff_ff_tolerance_gph: float = 1.5
    # Seconds allowed for fuel flow to ramp as the throttle goes forward.
    # A lean start that stays low after this window is scored even if the
    # takeoff median later recovers (F350 ~25 gph for 16 s, F343 ~22.5 for 22 s).
    takeoff_ff_ramp_s: float = 8.0
    takeoff_ff_lean_hold_s: float = 10.0
    # Eric sometimes holds ~28 gph for 30–60 s on a short-field takeoff, then
    # goes full rich (F348 ~29 gph for ~48 s). Still flagged, with that note.
    takeoff_ff_short_field_gph: float = 28.0
    takeoff_ff_short_field_slack_gph: float = 3.0
    takeoff_ff_short_field_lo_s: float = 30.0
    takeoff_ff_short_field_hi_s: float = 60.0
    takeoff_tit_lo_f: float = 1250.0
    takeoff_tit_hi_f: float = 1320.0
    takeoff_map_normal_inhg: float = 29.6
    takeoff_map_yellow_inhg: float = 32.0  # EDM primary: yellow 29.6–32.0, red 32.0
    takeoff_map_red_inhg: float = 32.0
    # Brief overshoot of 32.0 that is quickly brought back: pass with a note
    # (F344 32.5 for ~6 s, F347 32.9 for ~6–8 s). Longer or uncorrected fails.
    takeoff_map_brief_s: float = 10.0
    # Overboost with oil this warm is unexpected; Eric expects it only cooler.
    takeoff_overboost_warm_oil_f: float = 160.0
    # Yellow-arc 29.6–32.0 caution and the cold-oil grace window below are
    # unchanged (Eric: do not change that rule). Both knobs stay in limits.json.
    takeoff_cold_oil_f: float = 170.0  # 30–32 in Hg acceptable briefly below this
    takeoff_cold_map_max_s: float = 90.0
    takeoff_oil_min_f: float = 75.0  # AFMS minimum recommended takeoff oil temp

    # --- climb: AFMS cruise-climb ---
    climb_rpm_target: float = 2700.0
    climb_rpm_lo: float = 2620.0  # 2650 is the noise-abatement setting
    climb_rpm_hi: float = 2720.0
    climb_ff_target_gph: float = 35.0
    climb_ff_lo_gph: float = 32.0
    climb_tit_lo_f: float = 1260.0
    climb_tit_hi_f: float = 1310.0  # do not exceed
    climb_ias_lo_kt: float = 115.0
    climb_ias_hi_kt: float = 120.0
    climb_ias_tolerance_kt: float = 8.0
    # Per-segment IAS quality. A climb whose IAS sits far from GPS
    # groundspeed, sits near zero, saturates, or jumps around is skipped.
    ias_gs_gap_kt: float = 40.0
    ias_jump_kt: float = 25.0
    ias_near_zero_kt: float = 40.0
    ias_sat_kt: float = 200.0
    cht_yellow_f: float = 380.0
    cht_high_f: float = 410.0
    cht_red_f: float = 460.0

    # --- boost inference (Eric's 11/11 ground test, not an AFMS table) ---
    boost_lo_ff_gph: float = 0.5
    boost_lo_ff_lo: float = 0.30
    boost_lo_ff_hi: float = 1.3
    boost_lo_egt_f: float = 20.0
    boost_lo_egt_min_f: float = 8.0
    # The "LO lowered fuel flow" anomaly needs a clearer EGT rise than a
    # smooth mixture pull, which also drops FF a few tenths at a time.
    boost_lo_drop_egt_min_f: float = 15.0
    boost_hi_ff_gph: float = 3.5
    boost_hi_ff_lo: float = 2.0
    # A fuel-flow step only counts as the pump when the EDM fuel pressure
    # steps up with it. 11/11/26: HI took FP 10.8 -> 11.8 psi; LO did not
    # move FP. With no FP channel the step is reported as unconfirmed.
    boost_fp_step_psi: float = 0.5
    boost_hi_ff_hi: float = 6.0
    boost_hi_egt_f: float = 60.0
    boost_hi_egt_min_f: float = 30.0
    boost_hi_map_inhg: float = 0.2
    boost_da_lo_ft: float = 5000.0  # AFMS: LO above 5,000 ft density altitude
    boost_da_hi_ft: float = 10000.0  # AFMS: HI above 10,000 ft DA

    # --- vapor: review thresholds, not printed in the AFMS ---
    vapor_ff_std_gph: float = 0.35
    vapor_window_s: float = 30.0
    vapor_sag_gph: float = 1.0
    vapor_tit_rise_f: float = 30.0

    # --- level-off / leaning: AFMS LOP procedure ---
    level_off_min_s: float = 60.0
    level_off_max_s: float = 150.0  # 1–2 minutes; allow a little slack
    # The level-off starts this far below the altitude flown level (10% of
    # a 1,000 fpm climb). The hold is counted from there to the lean.
    level_off_lead_ft: float = 100.0
    lean_min_s: float = 3.0
    lean_max_s: float = 8.0  # AFMS 4–6 seconds; slack for a 2 s sample
    cruise_rpm_floor: float = 2300.0
    cruise_rpm_floor_slack: float = 25.0  # 2 s samples sit a few rpm under the set
    cruise_ff_2300: tuple = (14.0, 16.0)
    cruise_ff_2500: tuple = (15.5, 17.5)
    cruise_wot_map_slack_inhg: float = 1.5
    lop_min_f: float = 60.0  # at least 60°F lean of peak
    lop_ideal_lo_f: float = 50.0
    lop_ideal_hi_f: float = 100.0
    peak_tit_typical_lo_f: float = 1580.0
    peak_tit_typical_hi_f: float = 1630.0
    lean_find_max_s: float = 120.0
    # A lean-find is a deliberate mixture sweep at steady MAP and RPM.
    # Descent or MAP changes that move TIT are not a lean-find.
    lean_find_map_ptp_inhg: float = 1.0
    lean_find_rpm_tol: float = 80.0
    lean_find_ff_span_gph: float = 1.5
    lean_find_min_sweep_s: float = 8.0
    # Reference TIT peak per cruise RPM, from a dedicated lean-find flight
    # (``analyze_flights.py engine-peak``). Lean of peak on every flight is
    # measured against the entry for its cruise RPM; with none, the mixture
    # and red-box checks are skipped ("no reference peak"), not failed.
    # limits.json ``ref_peaks`` entries are merged over these.
    ref_peaks: dict = field(default_factory=lambda: {k: dict(v) for k, v in _REF_PEAKS.items()})
    ref_peak_rpm_tol: float = 75.0
    # Lean-side TIT slope, kept so a limits.json entry that still has only
    # a peak fuel flow can be scored. The default 2500 RPM peak is a
    # measured TIT, so cruise mixture uses peak TIT minus cruise TIT.
    lop_f_per_gph: float = 32.0
    redbox_lop_f: float = 50.0
    redbox_rop_f: float = 125.0
    redbox_power_pct: float = 65.0
    rated_hp: float = 300.0
    lop_hp_per_gph: float = 14.9  # AFMS: HP = fuel flow × 14.9 when LOP
    rop_map_max_inhg: float = 25.0
    rop_rpm_max: float = 2500.0
    cruise_ff_stable_min: float = 30.0  # first 30 min; instability suggests LO boost
    tit_red_f: float = 1650.0

    # --- descent / landing / shutdown ---
    descent_cht_min_f: float = 240.0
    cht_cool_caution_f_per_min: float = 60.0
    descent_idle_rpm: float = 1200.0
    descent_idle_max_s: float = 60.0
    descent_map_step_inhg: float = 5.0
    descent_tit_near_peak_f: float = 80.0
    cooldown_idle_lo_rpm: float = 800.0
    cooldown_idle_hi_rpm: float = 1300.0
    cooldown_min_s: float = 10.0
    cooldown_max_s: float = 20.0
    high_power_ground_rpm: float = 1600.0

    # --- oil: AFMS instrument markings, EDM-as-primary ---
    oil_p_red_min: float = 10.0
    oil_p_yellow_hi: float = 30.0
    oil_p_green_hi: float = 60.0
    oil_p_red_max: float = 100.0
    oil_t_red_f: float = 240.0
    oil_t_green_lo_f: float = 100.0
    oil_t_caution_f: float = 220.0
    wastegate_oil_psi: float = 45.0  # about what the wastegate wants for rated MAP
    wastegate_alt_ft: float = 5000.0
    wastegate_map_min_inhg: float = 28.0

    # --- cylinders ---
    cht_spread_caution_f: float = 50.0
    egt_spread_caution_f: float = 150.0
    cht3_offset_caution_f: float = 30.0
    cht3_wiggle_caution_f: float = 12.0
    probe_wiggle_ratio: float = 3.0
    probe_wiggle_min_f: float = 8.0

    # --- duplicate / clock-jump flag (ingest, not an engine limit) ---
    duplicate_residual_note_m: float = 400.0


def default_limits_path() -> Path:
    return Path.home() / "kingfisher" / "engine" / "limits.json"


def load_limits(path: Path | None = None) -> Limits:
    """Load overrides. A missing file is the AFMS defaults, not an error."""
    lim = Limits()
    if path is None:
        candidate = default_limits_path()
        path = candidate if candidate.is_file() else None
    if path is None:
        return lim
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"limits: could not read {path}: {exc}", file=sys.stderr)
        return lim
    if not isinstance(data, dict):
        print(f"limits: {path} is not a JSON object", file=sys.stderr)
        return lim
    fields = asdict(lim)
    unknown = []
    for key, value in data.items():
        if key not in fields:
            unknown.append(key)
            continue
        current = getattr(lim, key)
        try:
            if isinstance(current, dict):
                if not isinstance(value, dict):
                    raise TypeError("expected an object")
                merged = {k: dict(v) for k, v in current.items()}
                merged.update({str(k): dict(v) for k, v in value.items()})
                setattr(lim, key, merged)
            elif isinstance(current, tuple):
                setattr(lim, key, tuple(float(v) for v in value))
            else:
                setattr(lim, key, type(current)(value))
        except (TypeError, ValueError) as exc:
            print(f"limits: ignored {key}: {exc}", file=sys.stderr)
    if unknown:
        print(f"limits: ignored unknown keys: {', '.join(unknown)}", file=sys.stderr)
    return lim


def limits_fingerprint(lim: Limits) -> str:
    return json.dumps(asdict(lim), sort_keys=True, default=list)


def takeoff_ff_target(oat_f: float | None, lim: Limits) -> float | None:
    """AFMS takeoff fuel flow for an OAT in °F. None when OAT is missing."""
    if oat_f is None:
        return None
    try:
        oat = float(oat_f)
    except (TypeError, ValueError):
        return None
    if oat != oat:  # NaN
        return None
    if oat <= 80.0:
        return lim.takeoff_ff_below_80f
    if oat <= 90.0:
        return lim.takeoff_ff_81_to_90f
    return lim.takeoff_ff_above_90f
