# Timestamps in flight databases

Every sensor table in a kingfisher flight DB has a **`ts_ns`** column: nanoseconds
since the Unix epoch. Values are written exactly as each producer sets
`live.Sample.TsNs` — the store does not restamp rows at flush time.

All streams are intended to share one time base: the Pi host **`CLOCK_REALTIME`**
wall clock, ideally GNSS-disciplined via chrony (and PPS when wired). See
`docs/time-sync.md` for bringing that clock up before recording.

This document explains what `ts_ns` means per source, how close it is to the
**actual measurement instant**, and how to use timestamps for later sensor
fusion — especially GPS.

## Quick reference

| Table / source | What `ts_ns` represents | vs actual measurement | Notes |
|----------------|-------------------------|------------------------|-------|
| Buffered IIO (cabin) | Kernel capture time mapped onto `CLOCK_REALTIME` | Best case: sample time on Pi clock; small FIFO/read delay | Buffers run on `current_timestamp_clock == monotonic`; `ts_ns` is `mono + (realtime − monotonic)` |
| Polled IIO (`use_buffer: false`) | `time.Now()` when sysfs read finishes | Earlier by up to one poll period + bus latency | Legacy / fallback |
| **`gps`** | Pi wall clock when gpsd TPV is **received** | Fix computed ~600–700 ms earlier (see below) | Fix epoch stored separately as **`fix_time_unix_s`** |
| Pod sensors (`bmp581`, `mmc5983`, `ms4525`, …) | Sample time reconstructed on Pi clock | Pod `uptime − age_us`, mapped via EMA sync | UDP / batch jitter adds uncertainty |
| Derived (`ahrs`, `press_alt`, `geo`, `compass`) | `time.Now()` when value is **computed** | Inputs may be tens of ms older | Not the timestamp of fused inputs |
| **Howgozit** (`hgz_*` tables) | `time.Now()` when the pilot taps **+** (editable) | User may backdate via time cell | Manual annotations; join to sensors on `ts_ns` |
| **`jpi_edm930`** | Pi clock after a post-flight fit (`offset + drift`) | JPI face is not GNSS-disciplined; original time is `jpi_time` | Written by `analyze_flights.py jpi`. See `docs/jpi-edm930.md` |
| `sensor_attrs` | When the attr snapshot was logged | N/A (configuration, not a sample) | |
| `_session.start_time`, DB filename | Pi wall clock at session open | N/A | |

## Cabin IIO (buffered capture)

When a device uses the kernel IIO buffer (`scan_elements` present, default path
in `internal/sensors/buffer.go`):

1. Kingfisher sets `current_timestamp_clock` to **`monotonic`** on every
   buffered cabin device (ICM-45686, BMP581/`bmp580`, and any other IIO
   buffer). `CLOCK_MONOTONIC` does not jump when chrony steps the wall
   clock. ICM-45686 hwfifo needs this because `inv_sensors_timestamp`
   adds the chip period and refuses to follow a `CLOCK_REALTIME` step;
   BMP581 exposes the same attribute, so every buffered stream uses one
   mapping.
2. Each driver timestamp is mapped onto the current `CLOCK_REALTIME`
   (`mono + (realtime − monotonic)`). Sample spacing stays the driver's.
   Stored `ts_ns` remains Unix-epoch wall time so GPS, pod, and derived
   rows still join on one clock.
3. If `current_timestamp_clock` cannot be set, kingfisher keeps the
   realtime driver timestamp. A step-sized mismatch between that timeline
   and the wall clock is applied as a constant offset; the value is still
   the driver timestamp plus that offset, not `time.Now()`.
4. If the buffer has no timestamp channel, kingfisher falls back to
   `time.Now()` when the frame is read.

`sensor_attrs` records `current_timestamp_clock` after the switch, so a
flight DB shows `monotonic` while sample `ts_ns` values are mapped wall
times.

When `sampling_frequency` is above the stored `sample_hz`, frames are
boxcar-averaged and **`ts_ns` is the midpoint** of the first and last kernel
timestamps in that window (not the last frame, and not `time.Now()`).

Typical residual error vs the chip's physical sample instant:

- Trigger/FIFO depth and batch read latency (often **sub‑ms to a few ms** at
  100 Hz+).
- Half a boxcar when the average spans many chip frames (about 18 ms for a
  200 Hz chip stored at 25 Hz) — the midpoint removes the previous end-of-window bias.
- Any host clock slewing from chrony (usually negligible with PPS).

Implementation: `internal/sensors/buffer.go::sampleTimeNs` and
`publishedTimestampNs`.

## Cabin IIO (polled / legacy)

With `"use_buffer": false`, `sensors.runOne` sets `ts_ns` to **`time.Now()`**
when the periodic sysfs read completes (`internal/sensors/sensors.go`).

The measurement happened **before** that instant — by roughly half a poll
interval on average, plus I²C/SPI transfer time. At 10 Hz, expect on the order
of **tens of milliseconds** of ambiguity vs true sample time.

## GPS (`gps` table)

GPS is the most important special case.

### Two different times in each row

| Field | Meaning |
|-------|---------|
| **`ts_ns`** | Pi wall clock when kingfisher **received** the gpsd TPV report (`time.Now()` at ingest). Use this to align GPS rows with cabin IIO, pod, and derived streams on the **same Pi timeline**. |
| **`fix_time_unix_s`** (value column) | GNSS **fix epoch** from the receiver, as reported by gpsd in the TPV. Use this when you care about **when the navigation solution is valid in GPS time** — not for direct join to IMU `ts_ns` without accounting for the gap below. |

Implementation: `internal/gps/gpsd.go::onTPV`.

### Why `ts_ns − fix_time_unix_s ≈ +600–700 ms`

On the M9N with lean UBX-NAV-PVT over gpsd (read-only, 10 Hz), the fix epoch
in each TPV is typically **600–700 ms earlier** than `ts_ns`. That is **not**
a broken Pi clock and **not** fixed by PPS:

- **PPS + chrony** discipline the Pi wall clock to sub‑millisecond accuracy.
- **`fix_time_unix_s`** still reflects the receiver/gpsd navigation pipeline
  (solution time tag, binary stream, gpsd TPV generation).

Wire latency (UART at 115200) is only milliseconds; changing USB vs GPIO UART
does not remove this gap. Kingfisher records both timestamps so downstream
fusion can choose the right one.

### GPS and sensor fusion

- **Fuse GPS position/velocity with cabin IMU on one timeline:** use **`ts_ns`**
  for GPS rows and IMU rows (nearest-neighbor or interpolation in Pi time).
- **Analyze position vs GNSS solution time:** use **`fix_time_unix_s`**, not
  `ts_ns`.
- **Do not assume** `ts_ns` equals fix time. If you must relate them, use the
  recorded **`fix_time_unix_s`** column (or a per-flight median of
  `ts_ns − fix_time_unix_s` as a sanity check, not as a substitute for the
  column).

Recorded rate (`gps.rate_hz` 5 or 10) decimates the 10 Hz receiver stream in
software; both `ts_ns` and `fix_time_unix_s` come from the same TPV for each
kept row.

## Pod (wing sensors)

Pod readings arrive in UDP batches. For each sample (`internal/pod/pod.go::onBatch`):

```text
ts_ns ≈ (pod_uptime_ns − age_us) + EMA_offset_to_Pi_wall
```

So `ts_ns` is the **estimated measurement instant on the Pi clock**, not UDP
receive time (except before the EMA time sync converges).

Residual error vs true wing-side sample time:

- Pod free-running clock vs Pi (EMA smoothed, not PPS on the pod).
- **`age_us`** per reading (good for samples in a multi-reading batch).
- Radio/UDP jitter and batching (usually **ms** scale unless the link is lossy).

Pod tables use chip names (`bmp581`, `mmc5983`, `ms4525`, …), same `ts_ns`
semantics per reading.

## Derived virtual devices

`ahrs`, `press_alt`, `geo`, `compass`, and `airspeed` set `ts_ns` to
**`time.Now()`** when the derivation runs (`internal/derive/*.go`). They read
the latest hub snapshot at that moment; input samples may be slightly older.

For tight fusion, prefer **source** device timestamps (IMU, GPS, mag, baro,
pitot) rather than derived `ts_ns`. Derived rows are convenient for logging
and UI, not a substitute for input-sample time alignment.

### AHRS and the GPS fix epoch

`internal/derive/ahrs.go` sets goflying's `Measurement.T` from the hub
snapshot's wall clock and `Measurement.TW` from `gps.Fix.Time` (the GNSS fix
epoch, not receive `ts_ns`). Simple AHRS differences `TW` and, when `TW` does
not advance, returns without integrating gyro. A constant 600–700 ms pipeline
lag cancels in that difference, so GPS acceleration uses the interval between
fix epochs. Stamp `TW` with a new value only when the fix is new. Putting wall
clock into `TW` on every 20 Hz tick would assign one GPS velocity change to a
single AHRS period. Kingfisher calls `Compute` only when `TW` advances, or
when the GPS sample has been silent for one second, so a healthy 5–10 Hz GPS
stream is not logged as a stall on the 20 Hz AHRS ticks between fixes.

### Airspeed and altitude columns

`airspeed.ias_kt` is calibrated airspeed from the subsonic ASI equation at
sea-level ISA (impact pressure only; no position error). `airspeed.tas_kt` is
isentropic true airspeed at the static pressure and the temperature paired
with that static source. `press_alt.indicated_alt_ft` uses the same standard
atmosphere as pressure altitude, with 29.92 inHg defined as 1013.25 hPa.
`press_alt.density_alt_ft` is ISA density altitude from that pressure and
temperature. The temperature is the sensor reading (`static_temp_c` or cabin
`temp_c`), not a recovery-corrected OAT.

## Other database timestamps

- **`sensor_attrs.ts_ns`** — when attributes were snapshotted (startup, after
  the buffered timestamp-clock switch, reload, or attr change), not sensor
  physics time. `current_timestamp_clock` is the buffer clock (`monotonic`
  after a successful switch), not the mapped `ts_ns` time base.
- **`_session.start_time`** and the **DB filename** — Pi wall clock at open.
  Kingfisher starts *before* chrony syncs (RTC keeps the clock within ~1 s), so
  the filename is normally accurate to ~1 s. If the wall clock is untrusted at
  open — RTC lost time at boot and chrony not yet synced (note systemd's
  clock-epoch floor advances a dead RTC's 1970 to a plausible recent date, so
  the raw year can't be trusted) — the DB is named `NOTIME_NNNN_<tail>.db` instead
  and renamed to the corrected timestamp at graceful close once true time is
  learned (`clock_true_start_utc` records it either way). Older directories
  may still contain files with the legacy `unsynced_` fallback prefix.

## Clock corrections (`clock_offsets` table)

All `ts_ns` stamps are `CLOCK_REALTIME`, which chrony may adjust after startup.
The `clock_offsets` table is a piecewise log of the realtime↔monotonic mapping
that makes those adjustments exactly correctable:

| Column | Meaning |
|--------|---------|
| `ts_ns` | `CLOCK_REALTIME` at the event (nanoseconds) |
| `monotonic_ns` | `CLOCK_MONOTONIC` at the same instant |
| `delta_ns` | Change in (realtime − monotonic) since the previous row |
| `note` | `anchor` (one row at open), `step`, or `slew` |

Detection is hybrid: a kernel `timerfd` (`TFD_TIMER_CANCEL_ON_SET`) fires the
instant the clock is **stepped** from any source (µs latency), and a 1 Hz
sampler records accumulated **slew** ≥ 20 ms (one 50 Hz sample period). chrony
is configured `makestep 0.2 -1` + `maxslewrate 1000`, so corrections > 0.2 s
arrive as discrete logged steps and residual slew distorts intervals ≤ 0.1 %.

**Reconstructing a continuous timeline:** for a row at monotonic time *m* with
cumulative offset *o(m)* (anchor offset + sum of `delta_ns` up to *m*), any
stored `ts_ns` maps to the monotonic axis as `mono = ts_ns − o` using the *o*
in effect when that row was written (rows are bracketed by the `clock_offsets`
timestamps). Equivalently: to place all samples on the *final* (synced) wall
clock, add `(o_final − o_at_sample)` to each pre-step `ts_ns`. With zero step
rows (the normal case) no correction is needed.

Worked example (2026-07-13 live test): injected `date -s` `+0.868 s`, chrony
counter-stepped `−1.204 s` then `+0.346 s`, residual +10 ms slewed silently —
net wall-clock error ≈ 0 and every discontinuity captured with exact magnitude.

## Flight DB metadata (`metadata` table)

At DB open, kingfisher writes startup clock keys (Pi wall vs GPS fix epoch probe
plus chrony/PPS discipline snapshot):

| Key | Meaning |
|-----|---------|
| `clock_startup_state` | GPS cross-check state (`aligned`, `offset_high`, …) |
| `clock_startup_fallback` | `true` if startup did not pass the GPS discipline check |
| `clock_startup_reason` | Human-readable probe outcome (when set) |
| `clock_startup_offset_ms` | Pi recv time minus fix epoch at probe (when fix present) |
| `clock_startup_pps_present` | `/dev/pps0` existed at open |
| `clock_startup_pps_steering` | chrony active source was PPS (`#* PPS`) |
| `clock_startup_chrony_available` | `chronyc` responded |
| `clock_startup_chrony_synced` | chrony reported a valid reference |
| `clock_startup_chrony_source` | Classified source: `pps`, `gps`, `ntp`, `local`, `unknown` |
| `clock_startup_chrony_source_label` | Raw chrony ref id label (e.g. `PPS`, `GPS`) |
| `clock_startup_chrony_stratum` | Stratum when available |

Once chrony first syncs after startup, two more keys are written:

| Key | Meaning |
|-----|---------|
| `clock_synced_at_utc` | Wall time of first chrony PPS/GPS lock after open |
| `clock_true_start_utc` | True session start (sync time minus monotonic elapsed) |

These are **session snapshots**, not time series. Clock *adjustments* during
the flight are logged row-by-row in `clock_offsets` (above); for PPS/chrony
discipline detail use post-flight `chronyc` logs or the cockpit header.

## Practical fusion checklist

1. **One clock** — Treat all `ts_ns` values as Pi `CLOCK_REALTIME` (disciplined
   when chrony/PPS is configured).
2. **Align streams in Pi time** — Join IMU, pod, and GPS on **`ts_ns`** (GPS
   included).
3. **GPS fix epoch** — Use column **`fix_time_unix_s`**, not `ts_ns`, when the
   question is GNSS solution time.
4. **Expect ~650 ms** between GPS `ts_ns` and `fix_time_unix_s` on this
   hardware; that is pipeline lag, not an error to “correct” into IMU time.
5. **Derived AHRS/compass** — Timestamp at compute; for Kalman filters, feed
   raw IMU/GPS/mag with their own `ts_ns`.
6. **Pod vs cabin IMU** — Both on Pi clock after mapping; allow small offset
   and interpolate; pod adds link jitter.

## Howgozit manual logs

Pilot-entered rows live in per-log tables named `hgz_<log_id>` (registry in
`howgozit_log`). Each row has **`ts_ns`** set at row creation (Pi wall clock,
UTC-aligned) and custom REAL/TEXT columns from templates in `config.json`
(`howgozit`). The cockpit time field is **UTC** entered as **HHMM** or
**HHMMSS** (no colon); new rows prepopulate with the current UTC time in that
format.

To annotate sensor data with a manual entry, join on Pi time — for example,
nearest sensor sample within a window:

```sql
SELECT s.*, h.*
FROM icm20948 s
JOIN hgz_flight_conditions h
  ON ABS(s.ts_ns - h.ts_ns) < 500000000;  -- 500 ms
```

Schema snapshots are stored in `howgozit_log.schema_json` so exported DBs
remain self-describing if templates change later.

## Related docs

- `docs/time-sync.md` — gpsd, chrony, PPS, Pi clock discipline
- `README.md` — GPS hardware and rate settings
- `CLAUDE.md` — producer implementation map (`live.Sample` contract)
