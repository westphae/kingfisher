# AGENTS.md

Operational notes for Cursor agents (including Grok) working in this repo.
`CLAUDE.md` is the architecture guide. This file is the resume point for
JPI EDM-930 work on the aircraft Pi. The cloud transcript that wrote the
ingest is not on the Pi.

## Before touching JPI code

Read these first:

- `CLAUDE.md`
- `docs/jpi-edm930.md` (format, alignment, and the `jpi_edm930` table)
- `analysis/testdata/jpi/README.md` (where dumps go, and what not to commit)

## Code and entry point

Code lives in `analysis/jpi/` (`parse.py`, `align.py`, `store.py`, `cli.py`).
Entry point:

```bash
uv run --project analysis python scripts/analyze_flights.py jpi \
  --jpi PATH/TO/FILE.JPI \
  --db PATH/TO/FLIGHT.sqlite \
  --flight N
```

Dry-run is the default. `--apply` writes `jpi_edm930` and the
`jpi_edm930_*` metadata keys. More than one flight in the download
requires `--flight` before `--apply`. A refused match exits non-zero and
writes nothing.

`jpi-auto` is the unattended pass: it applies only when those same gates
pass, records every attempt in `~/kingfisher/engine/ingest.json`, and does
not write NAS copies. The timer is `deploy/jpi/`. The engine scorecard is
`engine` (`docs/analysis/engine.md`). Neither path touches `live.Hub`.

Nothing on the timer path may re-read every download or every flight DB.
`jpi-auto` opens only DBs whose stored span overlaps a new or changed
download (spans live in `ingest.json`; `ALIGN_VERSION` and
`DECODER_VERSION` queue a one-time retry or refit). Spans and the GPS
fit use `clock_offsets` so a pre-step timeline does not overlap a
different flight. `engine --changed`
reviews only changed DBs and new or changed raw files; `engine --all` and
`engine --resync-jpi` are the manual full passes. `engine --refresh-jpi NAME`
re-parses one raw download. Each JPI capture is
one engine review, keyed by its clock-corrected start when a recording
holds several flights or a flight spans recordings. A `REVIEWER_VERSION` or
limits change leaves unchanged flights' reviews stale (logged) instead of
re-reviewing them; `engine --refresh-db NAME` refreshes one. `catalog
--changed` (also on the timer) classifies only new or changed DBs; the
full `catalog` scan is manual. On 11/28/26 the old
re-review of all ~300 raw files was running each time kf-pi lost power.

The analysis viewer (`serve`, port 8765) runs on kf-pi as the system unit
`kingfisher-viewer.service` (`deploy/viewer/`, playbook Phase 12b):
http://kf-pi.mammut-alnitak.ts.net:8765 over Tailscale. It is read-only and
must stay light: `/api/engine/summary` serves the `summary.json` that
`engine --changed` wrote and never calls `review_all()` or
`flag_sessions()`; the session list caches DB headers by file stamp. It is
deliberately not behind Caddy; do not change Caddy or kingfisher's server
config for it without Eric's yes. Restarting the viewer is fine;
`kingfisher.service` (the recorder) is never stopped.


Weather enrichment is `wx-auto` (`docs/analysis/weather.md`). The same
code runs on kf-pi, artoo, or any associated server; paths come from
`--flights-dir` / `--cache` / `--ledger` or `KINGFISHER_FLIGHTS_DIR` /
`KINGFISHER_WX_CACHE` / `KINGFISHER_WX_LEDGER`. There is no artoo-only
code path. For now, run the HRRR/RAP step on artoo and sync `wx_*`
tables back, because of the X1200 power cuts. Bumping `WX_VERSION`
forces one re-enrichment. `--resync` is the manual full pass. Live
sessions are skipped with the same 120 s WAL heuristic as `jpi-auto`.
The viewer weather panel reads only `wx_sample` summaries already in
the DB; restart `kingfisher-viewer` after a UI pull.


## This installation

The pilot's EDM-930 download has no altitude and no second TIT. Alignment
is GPS ground track only. Altitude rate-of-climb is the fallback for a
download that actually carries `alt_ft`; it will not fire on this file.

Model:

```text
t_kingfisher = t_jpi + offset_s + drift_s_per_s * (t_jpi - t_ref)
```

Search ±15 min of offset and ±3 min of accumulated drift. Refusal for the
track fit: path longer than 1.5 km, at least 20 fixes, median error
≤ 750 m, and a distinct peak. OAT is a check, not a fit input. Score fix
epochs only. Fixes arrive every ~10–14 s; the position quantum is
~1/6000 degree. Held rows between GPS sentences are not extra measurements.

## Real download (not in git)

`U260921.JPI` was parsed and left untracked. `analysis/testdata/jpi/`
gitignores real `.jpi` / `.dat` dumps and flight SQLite files. The pilot
copies the file onto the Pi. Do not commit it, and do not commit a flight
database.

What that parse showed:

- Protocol-2 model 930, 12 flights, 2 s interval, about 20,000 samples.
- Channels present: RPM, MAP, fuel flow, fuel used, EGT1–6, CHT1–6, TIT1,
  oil temp, oil pressure, OAT °C, CDT, IAT, volts, amps, percent power,
  lat/lon. No `alt_ft`, no `tit2`.
- Eight flights have a usable track (about 60–950 km). Four do not: a
  frozen header, unsettled GPS, or a 2 km hop with two fixes. Those four
  must be refused.
- Impossible GPS steps (>250 kt, including a 0xFF latitude glitch of
  about 1,200 km) are dropped. Do not put those samples back.
- The GPS-init mark (±100 counts on both axes at once, while the running
  total is still at the header fix) is the offset from the header position
  to the real one. It was dropped until decoder version 3 (11/28/26); that
  left tracks 1.6–1.9 km off and refused flight 341. It is now applied once,
  as libjpiedm does. A later ±100/±100 step is still ignored.
- `fuel_used_gal` is the monitor counter / 10. It tracked integrated fuel
  flow within about a gallon except where the totalizer resets.

The RPM high byte (index 42) does not carry the sign of a falling step; a
16-bit step is ±(hi << 8 | lo) with the low byte's sign (decoder version 2,
11/28/26). Reading it as +256 is what put RPM 256–1,024 too high after a
high-byte step (post-landing on flight 340). `DECODER_VERSION` in
`analysis/jpi/parse.py` names the decode; bumping it makes `jpi-auto` refit
stored captures once.

## Next task on the Pi

Dry-run the real download against the matching flight DB. `--apply` only
if the residual passes the gates above.

```bash
python3 -m unittest analysis.test_jpi_parse analysis.test_jpi_align analysis.test_jpi_store
```

Optional extra coverage: `JPI_SAMPLE=/path/to/file.jpi`.

## Constraints

Pre-commit lint: `scripts/install-git-hooks.sh` sets `core.hooksPath` to `.githooks`, which runs `scripts/lint.sh` (staged `gofmt`, `scripts/check-wire.sh` when the wire trees change, optional `golangci-lint`).
Do not add a GitHub Actions workflow for lint; the sibling replaces and PAM headers are not available there.

Sibling Go replaces in `go.mod` (`../go-iio`, `../goflying`, `../geomag`,
`../magkal`) must not be dropped. If imports fail, fix the sibling
checkout.

JPI is post-flight only. Do not wire it through `live.Hub` or
`sensors.runOne`.
