# Engine review

Post-flight scorecard for the TAT turbonormalized IO-550-B in N456T
(AFMS-550 Rev K, STC SA5223NM), from a merged `jpi_edm930` table or from a
raw EDM-930 download. It does not subscribe to `live.Hub`. Boost-pump
position, cowl flaps, and mixture are not logged; the review infers them
from fuel flow, EGT, MAP, and RPM.

```bash
uv run --project analysis python scripts/analyze_flights.py engine --db ~/kingfisher/flights/FLIGHT.db
uv run --project analysis python scripts/analyze_flights.py engine --all
uv run --project analysis python scripts/analyze_flights.py engine --jpi ~/kingfisher/engine/raw/U261112.JPI
```

`--all` reviews every flight DB that has `jpi_edm930` rows, then any raw
`U*` download whose flight does not already overlap a reviewed DB (the
Jan–May 2026 downloads, which have no Kingfisher database). GPS and IAS
checks are skipped when those columns are absent. Results are cached under
`analysis-cache/engine/` and reused until the DB bytes or the limits file
change.

The browser (`serve`, port 8765) loads `GET /api/sessions/<file>/engine`
when a session opens and draws the scorecard under the plot. Clicking an
event or a phase zooms the chart to that window and adds the series the
event names. **All flights** calls `GET /api/engine/summary`, which
returns the cached `analysis-cache/engine/summary.json` written by the
last `engine` run (503 if there is none). It never re-reviews on page load.

## What is measured

Phases come from RPM, MAP, fuel flow, groundspeed, and altitude:
taxi, mag check, takeoff, climb, level-off, cruise, descent, landing,
shutdown. A high-power climb stays a climb through a brief level bump.
Without altitude, a descent flown at cruise power stays cruise and the
descent check says so.

A session can contain more than one EDM recording. Each JPI capture is
scored as its own flight. Phase logic, rolling windows, and boost/vapor
steps run inside that capture. A gap is not filled in, and a second
engine start gets its own taxi and takeoff. When Kingfisher is left
running across flights, the reviews are keyed by each capture's
clock-corrected start time rather than lumped under one flight number.

One EDM flight can also land in two Kingfisher recordings when the Pi
stops mid-flight and the same capture is merged into both databases.
That flight is scored once, using Kingfisher altitude, groundspeed, and
IAS from every recording that holds the capture. The two copies' JPI
alignment offsets can differ by about a second; the earlier recording's
JPI timeline is the one scored.

The flight list shows `JPI`, `JPI ×N`, `no JPI`, or `JPI refused`.

Each item is pass, caution, fail, or skip. Skip is not a pass. The flight
fails if any item fails. The observed value and the limit are both on the
row. Events carry a timestamp so the chart can zoom to them.

Defaults are AFMS Rev K where the supplement states a number:

- Takeoff fuel flow 35 gph below 80°F OAT, 34 at 81–90°F, 33 above 90°F.
  The table is a minimum: more than 1.5 gph under it fails and a richer
  takeoff passes (41–42 gph on cold 11/27/26 takeoffs is fine). The OAT is
  the EDM's, which reads warm after a ground run. A lean start of the roll
  is scored even when the later median recovers. The first seconds, while
  fuel flow is still climbing with the throttle, are the normal ramp.
  About 28 gph held 30–60 s then full rich matches Eric's short-field
  setting and is still flagged, with that note. A takeoff roll at 20 gph
  or more still counts as a takeoff, so a lean start is scored.
- Takeoff TIT 1250–1320°F. Climb TIT 1260–1310°F. TIT redline 1650°F.
- Takeoff MAP at or below 32.0 in Hg passes. A brief excursion over 32.0
  that is quickly corrected passes with a note that it was caught;
  sustained or uncorrected time over 32.0 fails. Whenever MAP exceeds 32.0
  the oil temperature at that time is reported, and oil about 160°F or
  warmer is flagged.
- Climb 2700 RPM (2650 is the noise-abatement set), wide-open throttle,
  full rich about 35 gph, hottest CHT under 380°F. 410°F is the review's
  fail below the 460°F redline. Climb IAS 115–120 KIAS when IAS is usable.
- Level-off: 1–2 minutes level at climb power and full rich before the
  lean. The hold is counted from the level-off, taken as 100 ft below the
  altitude flown level (`level_off_lead_ft`), to the last full-rich sample
  before the pull; the climb before it is not counted. 340 and 341
  (11/27/26) hold 56 s this way, where the old count from the climb gave
  204 and 228 s. A long full-rich hold is measured in full. Without an
  altitude the old count is the fallback.
- Mag check at 1600 RPM (the AFMS says 1700; Eric's prop requires 1600,
  `mag_rpm_target`; both-mags is often 1,500–1,600). Eric usually does
  B-L-B-R-B: both, left, both, right, both, about 5 s per mag, drop at
  most 150 RPM, the two sides within 50 RPM. Detection treats the two
  drops as separate when RPM returns to the both-mags baseline between
  them. One low EDM sample counts as a drop. Short 2–4 s drops of 20–30
  RPM count. EGT rise tells a mag drop from the prop exercise (MAP rises
  as RPM falls). A second mag that runs into the prop exercise still
  counts when EGT rises and MAP stays flat; the following sample, where
  RPM drops further and EGT falls, is the prop onset. One detected drop
  is reported as a partial check, not as "not detected".
- Cruise wide open at 2500 RPM / 15.5–17.5 gph or 2300 RPM / 14.0–16.0 gph,
  never below 2300. Lean of peak at least 60°F, ideally 50–100. The red box
  is between 50°F lean of peak and 125°F rich of peak above 65% power.
  Rich of peak is limited to 25 in Hg and 2500 RPM and at least 125°F rich.
  Lean-of-peak horsepower is fuel flow times 14.9.

## Reference peak

Lean of peak is measured against a stored TIT peak for the cruise RPM, not
against the hottest TIT of the flight being scored (a flight flown lean of
peak never reaches peak, so its maximum is not the peak). Eric finds the
peak once per RPM on a dedicated lean-find flight. The defaults hold 2300
RPM: 1,541°F TIT at about 16.2 gph and 29.6 in Hg, from JPI flight 306 on
08/30/26 (U260921.JPI, three slow sweeps between 11:40 and 11:49 CDT). The
probe lags, so leaning showed the peak at 15.5–15.7 gph and enriching at
16.8; the stored fuel flow is the mean. The fuel flow decides which side of
peak cruise is on (more than 0.4 gph under it is lean of peak).

A cruise RPM within 75 RPM of a stored entry uses it. With no entry, the
cruise-mixture and red-box checks are skips that say "no reference peak for
N RPM", not failures. A lean find in the scored
flight is reported but not expected; a flight without one skips that line.
A lean-find is a deliberate mixture sweep at steady MAP and RPM. A TIT
rise from a descent or MAP change is not a lean-find, and a single-step
mixture pull is not one either.

2500 RPM peak TIT is 1,580°F, measured on the 19 Dec 2026 lean-finds:
F345 peaked at 1,579°F at 15:53 CST near 8,600 ft, and F344 peaked at
1,575°F at 4,400 ft. Cruise mixture and the red box use peak TIT minus
cruise TIT, the same way as 2300 RPM. Recording a later peak replaces
the whole entry.

To record a new peak after a lean-find flight:

```sh
uv run --project analysis python scripts/analyze_flights.py engine-peak \
    --rpm 2500 --db ~/kingfisher/flights/<session>.db          # prints the entry
uv run --project analysis python scripts/analyze_flights.py engine-peak \
    --rpm 2500 --jpi U2612xx.JPI --jpi-flight 342 --write       # merges into limits.json
```

`engine-peak` looks for slow mixture sweeps at that RPM and steady MAP in
which TIT rises to a maximum and falls at least 20°F on both sides. It can
also be typed by hand: `ref_peaks` in `limits.json` is merged over the
defaults, for example `{"ref_peaks": {"2500": {"tit_f": 1580, "ff_gph":
18.5, "source": "11/30/26 lean find"}}}`. A new entry changes the limits
fingerprint, so the next engine run re-reviews every flight.
- Descent keeps CHT at or above 240°F. Approach fuel flow is reported, not
  scored: TAT guidance keeps the cruise lean-of-peak mixture through the
  approach (go-around: mixture, prop, throttle full), so a lean approach is
  not a caution. After a high-power taxi, idle 10–20 seconds before
  shutdown.
- Oil pressure red below 10 and above 100, yellow 10–30, green to 60.
  Oil temperature red 240°F, green 100–240. The wastegate note is about
  45 psi to hold rated MAP up high.

These are review judgments, not lines in the supplement. Eric accepted the
current defaults: takeoff MAP at or below 32.0 in Hg passes, CHT
fail at 410°F, a missing mag check as a caution, taxi lean at 6 gph, and
vapor residual at 0.35 gph. The other inferred sizes stay as coded: boost
steps from the 11/11 ground test (LO about +0.5 gph and +20°F EGT, HI
about +3.5 gph, +60°F EGT, +0.2 in Hg) and the LO-lowers-fuel-flow anomaly.
A fuel-flow step is only the pump when the EDM fuel pressure steps up with
it, by at least 0.5 psi (`boost_fp_step_psi`). On 11/11 HI took fuel
pressure from 10.8 to 11.8 psi; LO did not move it, so with fuel pressure
recorded a LO selection is not inferred. Without a fuel-pressure channel a
step is listed as unconfirmed and never fails a check; a HI-sized step on
the takeoff roll is "unknown" (skip). A high takeoff fuel flow is not boost
by itself: 340 and 341 (11/27/26) ran 41–42 gph with fuel pressure rising
with it from the start of the roll and no step.
LO is expected above 5,000 ft density altitude and HI above 10,000. Density
altitude is estimated from the altitude source plus OAT. A missing mag check
on a flight that had a takeoff is a caution, not a failed drop.

Altitude is `press_alt` when that table exists, otherwise `gps.alt_msl`.
The scorecard names which one it used. IAS comes from `airspeed.ias_kt`.
A series that sits on 230 kt, sits near zero, jumps around, or does not
agree with GPS groundspeed is unusable. IAS is judged per climb segment,
so one bad stretch does not skip a good climb or score a bad one.

CHT3 is compared with the mean of the other cylinders in climb and cruise.
Eric's probe runs about 14–18°F hot, with a few degrees of wiggle. The
summary correlates that offset with inferred boost use once three or more
flights have an offset.

## Tuning

`~/kingfisher/engine/limits.json` is a flat object of override keys. Missing
file means the defaults. Unknown keys are ignored and printed. Example:

```json
{
  "cht_high_f": 400,
  "cold_oil_f": 160,
  "taxi_lean_ff_gph": 7
}
```

Pass `--limits path` on the CLI to point somewhere else. The web UI reads
the default path.

## Cache and duplicates

`analysis-cache/engine/<capture>.json` plus `summary.json` and `state.json`.
A flight is recomputed when any covering database mtime or size changes.
After a `REVIEWER_VERSION` bump in `analysis/engine/cache.py` (version 9
on 12/27/26: mag check sequence named B-L-B-R-B; earlier version 8
kept JPI rows already on the final clock from being shifted again)
or a limits change, an unchanged flight keeps its older
review and the run logs how many are stale; nothing automatic re-reads
every flight DB. Refresh one
flight with `engine --refresh-db <file>.db` (repeatable), or every flight
with `engine --all`. The hourly ingest uses `engine --changed`, which
reuses cached reviews and finishes in seconds when nothing is new.
A version-3 cache still has one review per DB. Any `engine --refresh-db`
from that cache rescores every recording whose old row covered several
flights, or one half of a split flight, so the summary keeps one row per
flight. Ordinary single-flight v3 rows may stay stale. The matching raw
JPI rows stay suppressed, and the old `<session>.db.json` cache file is
removed once those captures have been rewritten.

Cruise power's full-throttle check compares cruise MAP with the highest MAP
seen above 2500 RPM in climb and cruise (never takeoff, so a takeoff
overboost is scored only by the takeoff MAP redline), capped at 32.0 in Hg.
Cruise more than 2.5 in Hg below that cautions, and the check's detail says
so with both numbers.

Raw downloads that were never merged into a flight DB are cached one file
at a time in `analysis-cache/engine/jpi/<U*.JPI>.json`, keyed on the file's
mtime and size. `engine --changed` parses only a new or changed download.
After a `REVIEWER_VERSION` or limits change, raw-file reviews are reused and
the run logs how many are stale. Nothing automatic re-reads every download.
To refresh them, run this by hand (it parses all ~300 files):

```
uv run --project analysis python scripts/analyze_flights.py engine --resync-jpi
```

The first run after the per-file cache was added seeded each entry from
the previous summary. Those rows omitted flights that were DB-backed at
the time, so a seeded file can list no flights even though the download
still holds them. If a later ingest retry drops a capture from the DB,
`engine --changed` re-parses only that download and the uncovered flight
comes back as a JPI-only review. To repair one file whose capture is
already gone from `state.json`, name it:

```
uv run --project analysis python scripts/analyze_flights.py engine --changed --refresh-jpi U261112.JPI
```

`--refresh-jpi` is repeatable and does not parse the other raw files.
Two flights in one download stay two reviews even when the gap between
them is under the 15 min JPI clock window (F342 then F343 on 12/10/26).
The same flight in overlapping downloads, and a raw flight whose capture
already has a DB review, are still suppressed.

Engine traces are scored on the step-corrected clock (`clock_offsets`:
`ts_aligned = ts_ns + (o_final − o_at_sample)`). `_session.start_time` is
not rewritten when chrony steps, so matching, separation, and labels use
the corrected start. The cache stores those corrected event times; the
web response does not shift them again.

`jpi_edm930` rows are written after the flight, so a stamp can already
be on the final clock even when it is a few seconds before the step's
recorded `ts_ns`. Those rows are left alone. Rows that were written back
on the pre-step stored clock are still shifted. `jpi_time` continuity
and the capture fit (`offset_s`, `t_ref_unix`) tell the two layouts
apart. A raw download whose capture already has a DB-backed review is
not added as a second summary row.

`jpi-auto` records suspected duplicate sessions in
`~/kingfisher/engine/ingest.json` under `flags`. See `deploy/jpi/verify.md`.
