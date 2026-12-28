# JPI EDM-930 post-flight ingest

The EDM-930 in the Bonanza records MAP, RPM, fuel flow, TIT, and the rest of
the engine page. Kingfisher does not see that stream in flight. This tool
parses a download and merges one flight into an existing flight SQLite on
the Pi clock.

It is not a hub device. Nothing here calls `sensors.runOne` or `live.Hub`.

```bash
uv run --project analysis python scripts/analyze_flights.py jpi \
  --jpi analysis/testdata/jpi/FILE.jpi \
  --db ~/kingfisher/flights/FLIGHT.sqlite \
  --flight N \
  --apply
```

Without `--apply` the command prints the fit and does not write. `--db` is
required to align. If the download contains more than one flight, `--apply`
also requires `--flight` (the `$D` flight number, or the 1-based CSV flight).
A suggestion is printed from coarse time overlap. A refused fit exits
non-zero and does not write.

Drop files in `analysis/testdata/jpi/`. See that directory's README.
Extensions: `.jpi` and `.dat` for the USB/EZTrends binary, `.csv` and `.txt`
for a spreadsheet export. Recognition is by content.

## File format

Implemented format: the protocol-2 download used by EDM-830 and by the
EDM-900/930/960 family (JPI's USB stick file, which EZTrends opens).

1. ASCII header. Lines are `$X,...*HH` with CRLF. `HH` is the NMEA XOR of
   the bytes between `$` and `*`. `$D, flight_id, halfsize` is one flight;
   the binary length is `halfsize * 2` bytes, sometimes one byte shorter.
   `$L` ends the header. `$C` carries the model (`930`) and the °F/°C flags.
   `$F` field 1 is the fuel unit (`0` = US gallons). `$P, 2` selects the
   additive checksum.
2. Big-endian flight records. A 29-byte header (flight id, config words,
   lat/lon as int32 counts of 1/6000 degree, interval, packed date and time,
   checksum). Then delta records: two identical mask words, a repeat byte,
   one control byte per set mask bit, sign bytes (mask bits 6 and 7 reuse
   the signs from bits 0 and 3), one delta byte per set control bit, and a
   checksum byte. A valid record sums to 0 mod 256.
3. Running totals start at 240, except the high byte of a 16-bit pair and
   percent power, which start at 0. A 16-bit step is one signed number,
   `±(hi << 8 | lo)`, with the low byte's sign. The RPM high byte (index
   42) has a sign bit of its own that the EDM-930 leaves clear on a falling
   step; reading it as +256 left RPM after landing 512–1,024 too high on
   flight 340 (11/27/26). libjpiedm combines the pair the same way. The first non-zero delta establishes
   the reading. Fuel flow, fuel used, MAP, volts, and amps are tenths when
   the fuel unit is gallons. MAP is inches of mercury. Fuel pressure
   (index 69, `fuel_press_psi`) is tenths of psi from the 240 seed: about
   3 psi at idle, 23–26 psi at full-rich takeoff, 10 psi lean at cruise. Engine temperatures
   follow the `$C` unit flag (`egt1_f` or `egt1_c`, and the same for CHT,
   TIT, oil temp, CDT, IAT, OAT).

A channel that never leaves the seed is omitted. A stored 0 is a real zero
(for example fuel flow after the first delta lands on 0). `alt_ft` is the
same rule. `lat_deg` / `lon_deg` come from the header plus later deltas of
1/6000 degree (about 19 m of latitude, about 16 m of longitude). A header
position that never moves is stored and is not used as an alignment track.

A step of exactly ±100 counts on both axes at once, while the running
total is still at the header fix, is the GPS init mark. It is the offset
from the header position to the real one and applies to the whole flight,
so it is added once and the rows before it are moved by the same amount.
libjpiedm does the same. Until decoder version 3 Kingfisher dropped it,
which left the track 1.6–1.9 km off: flight 341 (11/27/26) was refused at
a 1.7 km median error and fits at 24 m with it applied, and several
earlier flights were refused or merged at the wrong offset. A ±100/±100
step after the track has moved, or a second one, is not applied.

A sample whose step from the last published fix is faster
than 250 kt is omitted from `lat_deg`/`lon_deg`. The running total is
kept, so the next plausible fix is still on the track. That is what a
high byte of 0xFF does: one sample about 1,200 km away, cancelled by the
next record down to a few counts.

Flight split for a binary download: one flight per `$D` record. The monitor
already closes a flight when it stops recording. A non-zero repeat byte is
an in-flight gap: the new sample is delayed by `repeat * interval` seconds
on top of the normal interval. No filler rows are written. With a 6 s
interval the stamps are `t`, `t+6`, and `t+30` when the third record's
repeat is 3.

CSV is a thin reader. Values are display units. Blank cells are null. A gap
longer than 5 minutes, or a change in a `flight` column, starts the next
flight. CSV temperatures without a unit suffix are treated as Fahrenheit.

An unrecognized file is an error. Legacy EDM-700 downloads (no protocol 2)
are refused.

Checked against a real protocol-2 EDM-830 download (public sample, not in
this repo): flight 1196, 216 samples at 1 s, first row RPM 1024, EGT1 1159 °F,
CHT1 125 °F, fuel flow 0.3 gph, 12.7 V. That flight had no MAP and no TIT
bits set. A model-930 download was parsed locally and left untracked. It
has 12 flights, one per `$D`, every one at a 2 s interval, about 20,000
samples from a few seconds up to about 3.4 h. Every flight has RPM, MAP,
fuel flow, fuel used, EGT1–6, CHT1–6, TIT1, oil temperature and pressure,
OAT in °C, CDT, IAT, volts, amps, percent power, and lat/lon. `tit2_f` and
`alt_ft` are absent, so altitude cannot align this installation. Eight of
the twelve flights have a GPS path longer than 1.5 km and at least 20
fixes (about 60 km to about 950 km). The others are a frozen header, a
short run whose GPS steps never settled, or a 2 km hop with two fixes.
Fixes arrive about every 10–14 s. The step between them is about 0.9–1.1 km
at cruise because that is how far the airplane flew, not because the
quantization is a kilometer. The synthetic fixture is still the committed
model-930 sample.
Fuel-used tenths follow the published scale. On the 830 file the totalizer
moved 38 counts over a stretch whose integrated fuel flow was about 7.4 gal,
so that cross-check did not close. On the 930 download the same `/10`
counter tracked integrated fuel flow within about a gallon on the flights
whose totalizer was not reset. Amps use the tenths scale; on this download
they sit within a few amps of zero.

TIT1 is the low byte at index 6 plus the high byte at 54, seeded like an
EGT (240 and 0). libjpiedm seeds TIT at 0, so its TIT reads 240°F lower.
The 240 seed is the one that fits the engine: on 11/27/26 Kingfisher's
cruise TIT (1,495–1,515°F) sits a few degrees above the hottest EGT and
takeoff TIT (about 1,255°F) is inside the AFMS 1,250–1,320 band. With
the 0 seed, cruise TIT would be about 230°F below every EGT and takeoff
TIT about 1,015°F. Kingfisher keeps 240.

`DECODER_VERSION` in `parse.py` names the decode. When it changes, the
next `jpi-auto` reopens every DB that holds a merged capture or that was
refused on the GPS track, refits it, and rewrites `jpi_edm930`. Other DBs
keep their skip. `jpi_edm930_decoder` in `metadata` and `decoder` in each
captures-JSON entry record the version that wrote the rows.

## Alignment

The JPI face is not GNSS-disciplined. The model is two parameters:

```text
t_kingfisher = t_jpi + offset_s + drift_s_per_s * (t_jpi - t_ref)
```

`t_ref` is the mean JPI time of the overlap, so the offset is the correction
at that instant. `drift_s_per_s` is seconds of Pi clock per second of JPI
clock, minus one. The report also prints `drift_s_per_h`. The JPI timestamp
is read as UTC. The default search is ±15 minutes and ±3 minutes of
accumulated drift. Widen it with `--window-s` only on purpose.

Kingfisher `ts_ns` values are read through `clock_offsets` before the
span check and the fit, so a session whose RTC did not hold is matched
on the step-corrected clock. `_session.start_time` stays at the pre-step
open time; it is not the overlap window. Fitted JPI rows are written
back on the timestamps stored in that DB so the table still joins GPS.
On read, a row that is already on the final clock is not shifted again:
ingest can stamp a sample a few seconds before the step's recorded
`ts_ns` when the flight started before chrony locked. `jpi_time`
continuity and the stored `offset_s` / `t_ref_unix` distinguish that
layout from rows that were written back on the pre-step stored clock.

1. If lat/lon form a track longer than 1.5 km and at least 20 fixes, match
   it to `gps.lat` / `gps.lon`. Only samples where the position changes are
   scored. The held rows between GPS sentences are not extra measurements;
   at a 10–14 s update they would add about half a kilometer of along-track
   staleness and sit next to the refusal line. The score is the median
   horizontal error of the fixes. Above 750 m, or a flat peak, refuses.
   That gate is unchanged. At a correct match the residual should be the
   1/6000-degree quantization (about 20 m) plus groundspeed times whatever
   time error is left: about 150 m for 2 s at 150 kt, and the 750 m line is
   about 10 s of along-track error at that speed. A different route stays
   well above it. No Kingfisher flight database was in this environment, so
   the 930 download was not written into one.
2. Otherwise correlate rate of climb, with demeaned altitude at 25% weight
   so a constant altimeter bias does not dominate. Kingfisher source, in
   order: `press_alt.pressure_alt_ft`, `press_alt.indicated_alt_ft`,
   `gps.alt_msl` converted to feet. Refusal is a rate correlation below 0.55
   or a peak that is not distinct inside the window.
3. OAT against `bmp581.static_temp_c` (else another `static_temp_c`, else a
   cabin `temp_c`) is reported, including the offset OAT would have liked.
   It is not in the fit. Thermal lag is a different clock.

## Table

`jpi_edm930.ts_ns` is the aligned Pi `CLOCK_REALTIME` nanosecond, the same
base as every other flight table (`docs/timestamps.md`). `jpi_time` is the
monitor face, `YYYY-MM-DDTHH:MM:SS`, text, no timezone. `capture_id` is
`<file>#<flight id>`. One Kingfisher session can hold several EDM recordings
(a taxi to the pump, then a restart). They share this table. Captures do
not overlap in time; an overlap is refused instead of writing a second
value at the same timestamp.

The fit is stored once in `metadata`, keys `jpi_edm930_*`:

| Key | Meaning |
|---|---|
| `jpi_edm930_method` | `gps_track` or `altitude_roc` |
| `jpi_edm930_offset_s` | seconds added at `t_ref` |
| `jpi_edm930_drift_s_per_s` | linear drift, seconds per second |
| `jpi_edm930_drift_s_per_h` | the same drift in seconds per hour |
| `jpi_edm930_t_ref_unix` | Unix seconds the offset refers to |
| `jpi_edm930_residual` | median meters, or ft/s RMS of rate of climb |
| `jpi_edm930_residual_unit` | unit of that residual |
| `jpi_edm930_source` | file name |
| `jpi_edm930_sha256` | sha256 of that file, empty if the manual merge did not pass one |
| `jpi_edm930_flight_id` | `$D` id or CSV flight number |
| `jpi_edm930_oat_pearson` | OAT check at the fitted offset, may be empty |
| `jpi_edm930_oat_source` | Kingfisher temperature column used |
| `jpi_edm930_detail` | which streams were compared |
| `jpi_edm930_captures` | how many recordings are in the table |
| `jpi_edm930_capture_ids` | comma-separated `capture_id` values |
| `jpi_edm930_captures_json` | per-recording offset, hash, and whether the clock was shared |

The single-flight keys describe the recording with the most samples. A
short taxi that has no GPS track of its own reuses the offset from another
flight in the same download (`method` ends in `+shared`). A re-run with the
same file hash does not refit that recording. A download whose bytes
changed is fitted again; a refusal keeps the previous rows. Running again
rewrites the table as a set, so a second apply does not append.

The analysis flight list reads `jpi_edm930_captures` (or treats a legacy
table with no count as one capture) plus the ingest ledger. It does not
scan the data rows. The chip is `JPI`, `JPI ×N`, `no JPI`, or `JPI refused`.

## Automatic ingest

`jpi-auto` walks `~/kingfisher/flights` and `~/kingfisher/engine/raw` and
keeps every EDM recording whose time falls inside a session. Each recording
is fitted on its own, with the same gates as `jpi`. A short recording with
no GPS track reuses the clock from another flight in that download.
Overlapping times are not written. A recording whose file hash is unchanged
is not refitted. A refused re-fit keeps the previous rows. The ledger is
`~/kingfisher/engine/ingest.json`, one row per recording.

One flight database is open at a time. The fit reads GPS, pressure
altitude, and pod `bmp581` temperature at one sample per second. It does
not load an IMU `temp_c` column, and it does not keep every parsed
download in memory for the whole run. A session the recorder still has
open is skipped: a non-empty `-wal` written in the last two minutes, or
the newest `*.db` when its `-wal`/`-shm` was written in that window. A
finished flight is merged once those sidecars go quiet. `--since
YYYY-MM-DD` skips older sessions (the timestamp in the filename, or the
file mtime when the name has none). `--limit N` opens at most N databases
after those filters.

```bash
uv run --project analysis python scripts/analyze_flights.py jpi-auto
uv run --project analysis python scripts/analyze_flights.py jpi-auto --dry-run
uv run --project analysis python scripts/analyze_flights.py jpi-auto --since 2026-09-01 --limit 20
```

The hourly timer that pulls `U*.JPI` from the NAS and then runs this is
`deploy/jpi/`. The NAS account is forced to `rrsync -ro` rooted at the JPI
folder, so the source is `eric@192.168.86.40:` (no path). The restricted
key is `~/.ssh/nas_ro` on the Pi, named by path in
`~/.config/kingfisher/jpi.env`. That env file, the key, and the host key
stay out of git. The pull is `U*.JPI` only, with no `--delete`, and it
does not fetch flight databases. Merges are applied to the Pi's flight
databases only. The one-flight `jpi` command is unchanged: dry-run unless
`--apply`.
