"""Runup mag check: B-L-B-R-B at about 1500–1600 RPM.

AFMS-550 Rev K checks the magnetos at 1700 RPM; Eric's prop requires 1600
(``mag_rpm_target``). His usual both-mags RPM is 1,500–1,600, held a few
seconds per mag. Drops of 20–30 RPM lasting 2–4 s count. The maximum drop
is 150 RPM and the two sides should agree within 50 RPM. Per-cylinder EGT
should rise on the live mag. A prop exercise is a deeper RPM drop with MAP
rising; EGT rise tells a mag drop from that cycle when the second mag runs
into the prop pull.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from analysis.engine.limits import Limits
from analysis.engine.stats import nan_median
from analysis.engine.trace import Trace


@dataclass
class MagDrop:
    side: str  # "L" or "R" in time order; the first dip is called L
    i0: int
    i1: int
    drop_rpm: float
    egt_rise: np.ndarray  # length 6, °F vs the both-mags baseline


@dataclass
class MagCheck:
    i0: int
    i1: int
    baseline_rpm: float
    drops: list[MagDrop] = field(default_factory=list)
    pattern: str = ""
    note: str = ""


def detect_mag(tr: Trace, lim: Limits, before: int | None = None) -> MagCheck | None:
    """Find one runup before ``before`` (a sample index). None if it is not there."""
    n = tr.n
    if n < 8:
        return None
    end = n if before is None else max(0, min(n, before))
    if end < 8:
        return None
    rpm = tr.rpm
    # Runup, dips, and the prop cycle sit below takeoff RPM and on the ground.
    # mag_rpm_hi is 1900 so the spool up to takeoff is not part of the check.
    in_band = (rpm >= lim.mag_rpm_lo - 140.0) & (rpm <= lim.mag_rpm_hi)
    if tr.gs_kt is not None:
        slow = ~np.isfinite(tr.gs_kt) | (tr.gs_kt < 25.0)
        in_band = in_band & slow
    runs: list[tuple[int, int]] = []
    i = 0
    while i < end:
        if not bool(in_band[i]):
            i += 1
            continue
        j = i + 1
        while j < end and bool(in_band[j]):
            j += 1
        if 8.0 <= tr.t[j - 1] - tr.t[i] <= 120.0:
            runs.append((i, j))
        i = j
    best: MagCheck | None = None
    for run_a, run_b in runs:
        pad = max(2, int(round(8.0 / max(tr.dt_s, 0.5))))
        i0 = max(0, run_a - pad)
        i1 = min(end, run_b + pad)
        found = _score_window(tr, lim, i0, i1)
        if found is None:
            continue
        if best is None or _better(found, best, lim):
            best = found
    return best


def _better(found: MagCheck, best: MagCheck, lim: Limits) -> bool:
    if len(found.drops) != len(best.drops):
        return len(found.drops) > len(best.drops)
    return abs(found.baseline_rpm - lim.mag_rpm_target) < abs(best.baseline_rpm - lim.mag_rpm_target)


def _score_window(tr: Trace, lim: Limits, i0: int, i1: int) -> MagCheck | None:
    rpm = tr.rpm
    baseline = _baseline_rpm(tr, lim, i0, i1)
    if not np.isfinite(baseline) or not (lim.mag_rpm_lo <= baseline <= lim.mag_rpm_hi + 30):
        return None
    dips = _dips(tr, i0, i1, baseline, lim)
    mag_dips = []
    for a, b, depth in dips:
        if not (lim.mag_drop_min_rpm <= depth <= lim.mag_drop_max_rpm + 40):
            continue
        if _is_prop(tr, a, b, lim) or _prop_entry(tr, a, b, baseline, lim):
            continue
        mag_dips.append((a, b, depth))
    # A dip after two recovered mag drops that runs into the prop cycle is
    # the prop exercise, not a third mag (F349, F343).
    if len(mag_dips) > 2:
        mag_dips = mag_dips[:2]
    if not mag_dips:
        return None
    if not _both_held(tr, mag_dips[0][0], baseline, i0):
        return None
    # Both-mags EGT before the first drop. A 2 s second drop can sit on EGT
    # that is still settling, so the rise is judged against this baseline.
    egt_mean_base = _egt_baseline(tr, i0, mag_dips[0][0])
    confirmed: list[tuple[int, int, float, np.ndarray]] = []
    for a, b, depth in mag_dips:
        rise = _egt_rise(tr, a, b, egt_mean_base)
        good = rise[np.isfinite(rise)]
        map_flat = not _map_rose(tr, a, b, lim)
        # EGT rise marks a mag drop. A short drop with flat MAP still counts
        # when EGT is not falling against the both-mags baseline (F350).
        if good.size and (
            float(np.mean(good)) >= lim.mag_egt_rise_f
            or (map_flat and float(np.mean(good)) >= -lim.mag_egt_fall_f)
        ):
            confirmed.append((a, b, depth, rise))
    if not confirmed:
        return None
    # Keep every confirmed drop in time order. Two is the usual B-L-B-R-B;
    # one is reported as a partial check rather than "not detected".
    confirmed = sorted(confirmed, key=lambda d: d[0])
    drops: list[MagDrop] = []
    for k, (a, b, depth, rise) in enumerate(confirmed):
        side = "L" if k == 0 else ("R" if k == 1 else f"M{k + 1}")
        drops.append(MagDrop(side=side, i0=a, i1=b, drop_rpm=depth, egt_rise=rise))
    if len(drops) >= 2:
        pattern = "B-L-B-R-B"
        note = ""
    else:
        pattern = "partial"
        note = "one mag drop detected"
    return MagCheck(
        i0=i0,
        i1=i1,
        baseline_rpm=baseline,
        drops=drops,
        pattern=pattern,
        note=note,
    )


def _baseline_rpm(tr: Trace, lim: Limits, i0: int, i1: int) -> float:
    """Both-mags RPM: the upper part of the runup, excluding dips and the prop cycle."""
    rpm = tr.rpm[i0:i1]
    mp = tr.map_inhg[i0:i1]
    # Both-mags is often 1,500–1,600; the AFMS check is 1,700. A spike above
    # 1,750 (F348 hit 1,769) and the takeoff spool are not the both-mags hold.
    ok = np.isfinite(rpm) & (rpm >= lim.mag_rpm_lo - 30.0) & (rpm <= min(lim.mag_rpm_hi, lim.mag_rpm_target + 150.0))
    if not ok.any():
        return float("nan")
    # Prop samples: RPM well down while MAP is up. Drop them before the percentile.
    if np.isfinite(mp).any():
        map_hi = float(np.nanmedian(mp[ok])) + lim.mag_prop_map_rise_inhg
        prop = np.isfinite(mp) & (mp >= map_hi) & (rpm < lim.mag_rpm_target - 40.0)
        ok = ok & ~prop
    runup = rpm[ok]
    if runup.size < 3:
        return float("nan")
    # Median of the upper half sits on both-mags, not on a 2 s drop.
    hi = runup[runup >= np.percentile(runup, 60)]
    if hi.size == 0:
        hi = runup
    return float(np.median(hi))


def _dips(tr: Trace, i0: int, i1: int, baseline: float, lim: Limits) -> list[tuple[int, int, float]]:
    """Return (i_start, i_end, depth_rpm) for each recovery. Do not merge L and R.

    A dip ends when RPM returns toward the both-mags baseline, so the usual
    B-L-B-R-B check is two separate drops with both-mags between them.
    """
    rpm = tr.rpm
    t = tr.t
    out = []
    i = i0
    while i < i1:
        if not np.isfinite(rpm[i]) or baseline - rpm[i] < lim.mag_drop_min_rpm:
            i += 1
            continue
        j = i
        deepest = baseline - rpm[i]
        while j + 1 < i1 and np.isfinite(rpm[j + 1]) and baseline - rpm[j + 1] >= lim.mag_drop_min_rpm * 0.6:
            # A mag drop that runs into the prop exercise ends where MAP rises.
            if _prop_step(tr, j + 1, lim):
                break
            # F347: 1569 is the second mag (EGT rises, MAP flat). The next
            # sample, 1486, drops further with EGT falling and is the prop
            # onset. Do not fold that sample into the mag dip.
            if _prop_onset(tr, j, j + 1, baseline, lim):
                break
            j += 1
            deepest = max(deepest, baseline - float(rpm[j]))
        dur = float(t[j] - t[i]) if j > i else 0.0
        # One EDM sample (2 s) is enough. A mag hold is a few seconds; a longer
        # sag is the prop cycle or the return to idle.
        if dur <= 8.0 and deepest >= lim.mag_drop_min_rpm:
            out.append((i, j + 1, float(deepest)))
        i = j + 1
    return out


def _prop_step(tr: Trace, i: int, lim: Limits) -> bool:
    if i <= 0 or i >= tr.n:
        return False
    if not (np.isfinite(tr.map_inhg[i]) and np.isfinite(tr.rpm[i]) and np.isfinite(tr.rpm[i - 1])):
        return False
    return (tr.map_inhg[i] - tr.map_inhg[i - 1] >= lim.mag_prop_map_rise_inhg * 0.5) and (
        tr.rpm[i - 1] - tr.rpm[i] >= 40.0
    )


def _prop_onset(tr: Trace, mag_i: int, nxt: int, baseline: float, lim: Limits) -> bool:
    """True when ``nxt`` is the prop exercise starting after a mag sample.

    The mag sample itself is already a drop of at least ``mag_drop_min_rpm``.
    The onset drops RPM further, EGT stops rising, and MAP is flat until
    the prop pull. F350's 1572 RPM sample is only 8 RPM down, so the
    following 1514 RPM sample stays the second mag.
    """
    if nxt >= tr.n or mag_i < 0 or not np.isfinite(baseline):
        return False
    if not (np.isfinite(tr.rpm[mag_i]) and np.isfinite(tr.rpm[nxt])):
        return False
    if baseline - float(tr.rpm[mag_i]) < lim.mag_drop_min_rpm:
        return False
    if tr.rpm[mag_i] - tr.rpm[nxt] < 40.0:
        return False
    egt_now = float(np.nanmean(tr.egt[mag_i])) if np.isfinite(tr.egt[mag_i]).any() else float("nan")
    egt_nxt = float(np.nanmean(tr.egt[nxt])) if np.isfinite(tr.egt[nxt]).any() else float("nan")
    egt_falling = np.isfinite(egt_now) and np.isfinite(egt_nxt) and egt_nxt < egt_now - 2.0
    leads_to_prop = nxt + 1 < tr.n and _prop_step(tr, nxt + 1, lim)
    map_flat = not (
        np.isfinite(tr.map_inhg[nxt])
        and np.isfinite(tr.map_inhg[mag_i])
        and tr.map_inhg[nxt] - tr.map_inhg[mag_i] >= lim.mag_prop_map_rise_inhg
    )
    return bool(egt_falling and leads_to_prop and map_flat)


def _prop_entry(tr: Trace, a: int, b: int, baseline: float, lim: Limits) -> bool:
    """The prop exercise onset is not a mag drop.

    F347's 1486 RPM sample follows the second mag, EGT is falling, and the
    next sample is the prop pull. F350's second mag is the low sample itself
    and stays a mag even though the prop pull is the next sample.
    """
    if a <= 0 or b <= a:
        return False
    # Onset: this dip starts on a sample that already dropped further after
    # a mag, EGT is falling, and the following sample is the prop pull.
    if _prop_onset(tr, a - 1, a, baseline, lim) and b == a + 1:
        return True
    return False


def _both_held(tr: Trace, dip_start: int, baseline: float, i0: int) -> bool:
    """At least two samples near both-mags RPM before the first drop."""
    held = 0
    for i in range(max(i0, dip_start - 8), dip_start):
        if np.isfinite(tr.rpm[i]) and abs(tr.rpm[i] - baseline) <= 25.0:
            held += 1
            if held >= 2:
                return True
        else:
            held = 0
    return False


def _map_rose(tr: Trace, a: int, b: int, lim: Limits) -> bool:
    pre = tr.map_inhg[max(0, a - 3) : a]
    base_map = nan_median(pre) if pre.size else float("nan")
    mp = tr.map_inhg[a:b]
    if not (np.isfinite(base_map) and np.isfinite(mp).any()):
        return False
    return float(nan_max_safe(mp) - base_map) >= lim.mag_prop_map_rise_inhg


def _is_prop(tr: Trace, a: int, b: int, lim: Limits) -> bool:
    """Prop exercise: RPM falls while MAP rises. A mag drop leaves MAP nearly flat."""
    if b <= a:
        return False
    mp = tr.map_inhg[a:b]
    rpm = tr.rpm[a:b]
    if not (np.isfinite(mp).any() and np.isfinite(rpm).any()):
        return False
    pre = tr.map_inhg[max(0, a - 3) : a]
    base_map = nan_median(pre) if pre.size else nan_median(tr.map_inhg[max(0, a - 1) : a + 1])
    if not np.isfinite(base_map):
        return False
    map_rise = float(nan_max_safe(mp) - base_map)
    rpm_drop = float(nan_median(tr.rpm[max(0, a - 3) : a]) - np.nanmin(rpm)) if a > 0 else 0.0
    return map_rise >= lim.mag_prop_map_rise_inhg and rpm_drop >= 40.0


def nan_max_safe(arr: np.ndarray) -> float:
    finite = arr[np.isfinite(arr)]
    return float(np.max(finite)) if finite.size else float("nan")


def _egt_baseline(tr: Trace, i0: int, dip_start: int) -> np.ndarray:
    a = i0
    b = max(i0 + 1, dip_start)
    block = tr.egt[a:b]
    if block.size == 0:
        return np.full(6, np.nan)
    return np.array([nan_median(block[:, c]) for c in range(6)])


def _egt_rise(tr: Trace, a: int, b: int, base: np.ndarray) -> np.ndarray:
    block = tr.egt[a:b]
    if block.size == 0:
        return np.full(6, np.nan)
    med = np.array([nan_median(block[:, c]) for c in range(6)])
    return med - base
