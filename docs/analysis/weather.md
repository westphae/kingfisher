# Post-flight weather

`analyze_flights.py wx-auto` attaches the weather that applied to each
minute of a flight, in hindsight, so analysis can use OAT / ISA deviation,
winds aloft, takeoff and landing surface wind, altimeter setting, density
altitude, and GPS-versus-baro / model height.

The **same code** runs on kf-pi, artoo, or any other associated server.
There are no hostname checks and no artoo-only paths. Paths come from
flags or environment variables:

| Variable | Flag | Default |
|----------|------|---------|
| `KINGFISHER_FLIGHTS_DIR` | `--flights-dir` | `~/kingfisher/flights` |
| `KINGFISHER_WX_CACHE` | `--cache` | `~/kingfisher/weather/cache` |
| `KINGFISHER_WX_LEDGER` | `--ledger` | `~/kingfisher/weather/ledger.json` |

`KINGFISHER_FLIGHTS_DIR` is also honored by the shared `analyze_flights.py`
default, so catalog / engine / JPI use the same flight directory wherever
they run.

## Deployment

Eric wants everything on one box (kf-pi) eventually. The X1200 UPS is the
leading suspect for the power cuts, so **for now the heavy step (HRRR/RAP
GRIB download and decode) should be run on artoo**, writing `wx_*` into
flight DB copies and syncing those tables back, or running against a
checkout of `flights/` that is later copied to the Pi.

That remote copy/sync is an optional deployment layered on this core, not
a second implementation. Once the Pi is stable without the X1200 in the
5 V path, the same command can run there:

```bash
uv sync --all-packages   # from the repo root, on either machine
uv run --project analysis python scripts/analyze_flights.py wx-auto
uv run --project analysis python scripts/analyze_flights.py wx-auto --db 20261127T161850Z_n456t.db
uv run --project analysis python scripts/analyze_flights.py wx-auto --resync   # rebuild every selected DB
uv run --project analysis python scripts/analyze_flights.py wx-auto --no-model # airport products only
```

Live recorder sessions (the same 120 s WAL heuristic as `jpi-auto`) are
always skipped. Do not point this at the open recording database.

Dependencies (Herbie, eccodes, cfgrib, xarray) are regular analysis
dependencies, not optional extras, so `uv sync --all-packages` installs
the same stack on both machines. Both artoo (Arch/Asahi) and kf-pi
(Debian, Pi 5) are aarch64. The lockfile uses `eccodeslib` wheels that
ship the eccodes C library (`manylinux_2_28_aarch64`), plus the `eccodes`
Python bindings, `cfgrib`, `xarray`, and `herbie-data`.

The reliable GRIB path is an `.idx` byte-range subset plus cfgrib.
Herbie is used only when it imports, as a supported downloader; it is
not required at runtime. `--no-model` runs the airport products without
those libraries if a host cannot install them, but the intended install
is the full stack on every associated server.

A wx-auto no-op (ledger current) opens no flight DB and downloads nothing.
`--resync` rebuilds `wx_*` even when size/mtime/`wx_version` match.
Bumping `WX_VERSION` in `analysis/wx/const.py` also forces one re-enrichment.

## Products

| Product | Source | What it is for |
|---------|--------|----------------|
| METAR / SPECI | [IEM ASOS](https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py) | Surface wind, temperature, altimeter; interpolation in time. Prefer the takeoff/landing field's own ASOS/AWOS (T74 has METARs). If that ident is not in the network, use the nearest reporting station by distance (KEDC is closer to T74 than KAUS). |
| 1-minute ASOS | [IEM asos1min](https://mesonet.agron.iastate.edu/cgi-bin/request/asos1min.py) (NCEI, ~24 h delay) | Wind and station pressure at the exact minute of takeoff/landing. `pres1` is station pressure; altimeter setting is computed from field elevation with the same ISA as the recorder (`internal/derive/altitude.go`) |
| TAF | [IEM TAF](https://mesonet.agron.iastate.edu/cgi-bin/request/taf.py) | Forecast context from the nearest TAF-issuing site (KAUS for T74; T74 itself has no TAF) |
| FD / FB winds aloft | [IEM tempwind](https://mesonet.agron.iastate.edu/cgi-bin/request/tempwind_aloft.py) | Only for flights that start before **2026-11-03 12:00 UTC**, when NWS retired the text tables (SCN 26-47). Nearest FD point to Conroe is **HOU**, then **CLL** — not IAH or CXO |
| HRRR 3 km analysis | [NOAA HRRR on AWS/GCS](https://noaa-hrrr-bdp-pds.s3.amazonaws.com/), `wrfprsf00` | OAT, ISA deviation, wind, and geopotential height at the aircraft's lat/lon/altitude. Preferred |
| RAP 13 km analysis | NOAA RAP `awp130pgrbf00` | Fallback when an HRRR cycle is missing |

PIREPs, AIRMET/SIGMET, and radar are intentionally not stored.

Station lists are cached under `--cache` (IEM `allasos` plus TAF issuers, merged with a built-in list that includes T74 and EDC). Takeoff and landing airports come from the GPS track: the last `gs < 15 kt` fix before becoming airborne and the first after landing, snapped to the nearest airport within 4 nm (OurAirports, including private and small fields). A ground session more than 4 nm from a field is unlabeled.

IEM is called at most once per 1.2 s and responses are cached under
`--cache`. HRRR/RAP `.idx` files select TMP/UGRD/VGRD/HGT on 1000–500 mb
plus surface pressure; only those messages are downloaded (HTTP 206
Range). RAP often packs U and V in one GRIB message (same idx start
byte); the parser uses the next *distinct* start as the end.

## Schema

Each product is its own table. A one-minute `wx_sample` row ties the
weather that applied at that minute to the GPS time and position. GPS is
not tagged at 10 Hz. Minutes with no valid fix (`fix < 2`, or lat/lon
near 0) are omitted, so a delayed first fix does not pick weather for
`(0,0)`.

| Table | Role |
|-------|------|
| `wx_metar` | Routine + special METARs (`ts_ns` is the observation time) |
| `wx_asos1min` | 1-minute ASOS, with computed `altimeter_inhg` |
| `wx_taf` | TAF periods (`ts_ns` is the forecast-valid time; numeric wind/visibility are plottable, `raw` is text) |
| `wx_fd` | FD/FB levels (pre-retirement flights) |
| `wx_model` | Per-minute HRRR/RAP interpolated values (flight `ts_ns`) |
| `wx_sample` | One row per UTC minute of the GPS track |

Product tables store `ts_ns` so they appear in the viewer's Tables
section and plot on the same time axis as GPS and JPI. METAR, ASOS, TAF,
and FD times are already UTC and are not clock-aligned; `wx_sample` and
`wx_model` use the flight clock and follow the Align toggle.

`wx_sample` includes: effective altimeter (`altimeter_inhg`, `altimeter_source`
=`asos1min` \| `metar_interp` \| `metar`, station id and distance);
surface wind/temp; field density altitude; onboard `press_alt` columns
when present (`pressure_alt_ft`, `indicated_alt_panel_ft`, `kollsman_panel_inhg`);
`indicated_alt_wx_ft` from pressure altitude and the weather altimeter;
`gps_minus_baro_ft` / `gps_minus_palt_ft`; JPI OAT and ISA deviation;
model OAT, ISA deviation, wind, level, geopotential height,
`model_press_alt_ft`, and `gps_minus_model_hgt_ft`.

Flights that have no `press_alt` (the pod was not logged) leave the
onboard baro columns and `indicated_alt_wx_ft` null. The weather
altimeter and GPS-versus-model height are still stored.

Metadata keys (`wx_version`, `wx_updated`, `wx_n_samples`, `wx_model`,
`wx_notes`) use the `wx_` prefix. `analysis/db.py` lists `wx_` in
`META_PREFIXES` so these tables are not treated as sensor streams in
the catalog. The viewer still lists them under Tables and offers their
numeric columns as plot series.

A rewrite drops every `wx_*` table and `wx_*` metadata key, then writes
the new set in one transaction, the same pattern as `jpi_edm930`.

## Altimeter

For each minute, in order:

Stations are considered nearest-first. A METAR at the field (T74, 0.2 km)
wins over a 1-minute ASOS 40 km away. At the same station, 1-minute ASOS
within 90 s still beats the METAR.

1. At the nearest station, 1-minute ASOS within 30 nm and 90 s of the
   minute mark, if it exists. Station pressure (`pres1`) and field
   elevation are converted to an altimeter setting with the recorder's ISA.
2. Otherwise, linear interpolation of that station's METAR `alti` in time.
   A report more than 90 minutes from the sample is not used (no long
   extrapolation). Then the next-nearest station is tried.

That setting is what lets GPS altitude be compared to what a correctly
set altimeter would have read. When `press_alt` exists, `indicated_alt_wx_ft`
is the indicated altitude using the weather altimeter rather than the
Kollsman stored in the cockpit at the time.

## Viewer

The analysis viewer flight page shows a light weather panel (takeoff,
cruise, landing) from `session_detail`. That payload reads `wx_sample`
min/max/highest-altitude rows and `wx_*` metadata only — no extra heavy
request and no scan of every GPS sample.

The flight page has **Plot** and **Table** tabs. Plot is the existing
chart, weather chip, and series picker. Table lists every session table
with its row count and columns; picking one shows a paginated grid of
the actual values (100 rows at a time, via `LIMIT`/`OFFSET` on `ts_ns`).
**Jump to plot time** opens the page around the current cursor.

On the plot, the readout under the chart includes station identifiers
and observation/issue times for the nearest METAR, ASOS, TAF, and FD
rows at the cursor, even though those text fields are not plottable
series.

The plot defaults to **Stacked**: series are grouped by unit (RPM, inHg,
gph, g, °C, …) into separate panes that share the time axis, which is
the useful view for timing alignment. **Overlay** puts them on one plot
with independent y-axes. The toggle is remembered in the browser.

### `wx_sample` vs `wx_model`

`wx_sample` is the joined, per-minute record along the GPS track. Each
row is one UTC minute of the flight: lat/lon/altitude, the surface
METAR or 1-minute ASOS chosen for that minute (station, observation,
altimeter), TAF and FD pointers, and a copy of the model fields. Use it
when you want surface weather, altimeter, or “what applied at this
minute of the flight” on one row.

`wx_model` is only the HRRR/RAP analysis interpolated to that same
flight time and position: temperature, ISA deviation, wind, pressure
level, geopotential height, and pressure altitude. `wx_sample.model_id`
and the `wx_sample.model_*` columns refer to the matching `wx_model`
row. Model OAT or wind can be plotted from either table; station
identity and METAR text live on the product tables and on `wx_sample`,
not on `wx_model`.

The session list labels flights by takeoff and landing airport
(`T74 to CXO`). Restart `kingfisher-viewer` after pulling a UI change.
Do not change Caddy.

## First runs and backfill

Process a couple of flights first and inspect the values before
backfilling the archive. A typical CXO local flight needs two or three
HRRR analysis hours. Each wrfprs cycle is about 400 MB full; the
byte-range subset used here is about 55 MB per hour for 1000–500 mb
every 25 mb (TMP/U/V/HGT plus surface pressure). IEM text is negligible.

Typical first-pass cost is on the order of 7 GB and a couple of hours on
artoo for the 2026 flying year, skipping desk, soak, and multi-day open
sessions. The Pi should not run a full backfill while the X1200 power
issue is open.
