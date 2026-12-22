# Kingfisher

Kingfisher is a flight data recorder for light aircraft. It runs on a
Raspberry Pi mounted in the cabin, reads sensors over IIO and ancillary
links, derives quantities like pressure altitude, magnetic declination,
and an AHRS-based attitude estimate, persists everything to a SQLite
flight database, and exposes a live cockpit UI over HTTP/WebSocket.

## Hardware

* **Main unit** mounted near the aircraft CG, inside the cabin.
  * Main controller is a `Raspberry Pi 5`.
  * Accel/gyro is a `ICM45686`.
  * GPS is a `NEO-M9N` attached via UART.
* **Pod unit** mounted out under the wing.
  * Pod controller is an `ESP32-C3-Mini-1`, variant `ESP32-C3FH4`.
  * Airspeed sensor is a `MS4525DO-DS5AI001DP`.
  * Static pressure (altimeter) sensor is a `BMP581`.
  * Magnetometer (compass) sensor is a `MMC5983MA`.

The pod is battery-powered and transmits sensor data to the main unit
wirelessly. See `internal/pod/` (Pi side) and `firmware/pod/` (ESP32
side) for the implementation.

## GPS

The `NEO-M9N` is wired to the Pi 5's GPIO UART (GPIO 14/15, header pins
8/10), enabled by `dtoverlay=uart0-pi5` in `/boot/firmware/config.txt`.

Kingfisher assumes the host wall clock is already sane. For offline operation,
discipline the Pi with `gpsd` + `chrony` first; see `docs/time-sync.md`.

**Pi 5 gotcha:** that UART is `/dev/ttyAMA0`, *not* `/dev/serial0`. On a
Pi 5 `/dev/serial0` points at the dedicated 3-pin debug-UART connector
(`ttyAMA10`), so gpsd must be told to use `/dev/ttyAMA0`. In
`/etc/default/gpsd`:

```
DEVICES="/dev/ttyAMA0"
GPSD_OPTIONS="-n -b -s 115200"
```

The `-b` (read-only) flag is deliberate. If you configured the M9N for 115200 baud
(saved to flash), you must also pass `-s 115200`; with `-b`, gpsd will not autobaud
and otherwise opens the port at 19200, which produces no fix and no TPV output. Left to manage the receiver,
gpsd subscribes a heavy set of UBX messages (NAV-SAT/SIG/POSECEF/…) that
saturate the link and drop the effective fix rate. Read-only keeps the
lean NAV-PVT-only stream the receiver is configured to emit, so we get a
clean 10 Hz.

For time discipline, prefer chrony's SOCK integration over SHM and keep
`chronyd` ahead of `gpsd` in the service order (and restart `gpsd` after any
`chronyd` restart). The repo-owned examples live in `deploy/time-sync/`. With PPS
wired, PPS disciplines the clock and the GPS serial source is marked `noselect`
(time-of-day only) — no per-receiver `offset` tuning is needed. See
`docs/time-sync.md`.

The receiver itself is configured once with `ubxtool` and the settings
are saved to its flash (they survive power-off). With gpsd running:

```bash
export UBXOPTS="-P 32.01"                      # M9N protocol version
ubxtool -z CFG-NAVSPG-DYNMODEL,7,7             # Airborne <2g (vs 0=portable)
ubxtool -z CFG-RATE-MEAS,100,7                 # 10 Hz (100 ms)
ubxtool -z CFG-RATE-NAV,1,7                    # 1 nav solution per measurement
```

To bump the link to 115200 and emit only UBX-NAV-PVT (do this with gpsd
*stopped*, talking to the port directly), set `CFG-UART1-BAUDRATE` to
`115200`, `CFG-MSGOUT-UBX_NAV_PVT_UART1` to `1`, and the other
`CFG-MSGOUT-UBX_NAV_*_UART1` items to `0`. The `,7` layer suffix writes
RAM+BBR+Flash so the config persists. The **Airborne dynamic model is the
most important setting** — the factory "portable" default filters motion
in ways that lag or drop fixes during climbs, descents, and turns.

### Rate (5 / 10 Hz)

The receiver always runs at 10 Hz; the GPS tab in the cockpit UI selects
the **recorded** rate (`rate_hz`, 5 or 10). Because gpsd is read-only,
kingfisher doesn't reconfigure the receiver — it decimates the 10 Hz
stream in software (`internal/gps`), publishing/recording every fix at
10 Hz or every other fix at 5 Hz. The setting persists in
`config.json` under `gps.rate_hz`.

### Timestamps (`ts_ns` vs fix time)

Each row in the `gps` table (and every other sensor table) has **`ts_ns`**: nanoseconds
on the Pi's disciplined wall clock. For GPS, **`ts_ns` is not the fix epoch** — it
is when kingfisher **received** the gpsd report. The receiver's fix time is stored
separately as the **`fix_time_unix_s`** column (typically **~600–700 ms earlier**
than `ts_ns` on this M9N + gpsd setup; that gap is receiver/pipeline lag, not clock
error).

For sensor fusion: align GPS with cabin IMU and pod data on **`ts_ns`**; use
**`fix_time_unix_s`** when you need GNSS solution time. Full per-source semantics
(buffered IIO, pod reconstruction, derived devices, fusion checklist) are in
**[`docs/timestamps.md`](docs/timestamps.md)**.

## Timestamps

All flight DB sensor tables store **`ts_ns`** (nanoseconds, Unix epoch) on the
Pi host wall clock (`CLOCK_REALTIME`), ideally GNSS-disciplined before recording.

| Source | `ts_ns` meaning (summary) |
|--------|---------------------------|
| Buffered IIO (ICM45686, BMP581, …) | Kernel monotonic capture time mapped onto `CLOCK_REALTIME` |
| Polled IIO | Time when the periodic sysfs read completed |
| GPS | Pi time when the TPV was **received**; fix epoch is **`fix_time_unix_s`** |
| Pod (BMP581, MS4525, MMC5983) | Sample time reconstructed onto Pi clock from pod uptime + `age_us` |
| Derived (AHRS, press_alt, geo, compass) | Time when the value was **computed** (inputs may be slightly older) |

See **[`docs/timestamps.md`](docs/timestamps.md)** for measurement error vs true
sample time, GPS fusion guidance, and implementation references.

## Engine data (JPI EDM-930)

The EDM-930 is not on the live bus. After the flight, merge one download
into the flight SQLite. This installation records no altitude and no second
TIT, so the match is the GPS ground track. Format, refusal rules, and the
`jpi_edm930` columns are in [`docs/jpi-edm930.md`](docs/jpi-edm930.md).

```bash
uv run --project analysis python scripts/analyze_flights.py jpi \
  --jpi PATH/TO/FILE.JPI \
  --db PATH/TO/FLIGHT.sqlite \
  --flight N
```

That command is a dry run. Add `--apply` to write. Do not commit the `.jpi`
file or the flight database.

## Building

```
go build ./cmd/kingfisher
```

Pod firmware lives under `firmware/pod/`; see
[`firmware/pod/README.md`](firmware/pod/README.md) for the wiring,
toolchain, and flashing steps.

## Lint hook

Once per clone:

```bash
scripts/install-git-hooks.sh
```

That sets `git config core.hooksPath .githooks`. The pre-commit hook runs
`scripts/lint.sh`: `gofmt` on staged Go files, `scripts/check-wire.sh` when
`pod_wire/` or `internal/pod/wire/` is staged or those trees have unstaged
drift, and `golangci-lint` only if it is already on `PATH`. `gofmt` and the
wire check fail the commit. Unchecked `Close`, `Rollback`, and deadline
setters are ignored in `.golangci.yml`.

## Running

```
./kingfisher
```

Kingfisher listens on **`http_addr`** (default **`:8080`**) and is meant to sit
behind a reverse proxy on the aircraft LAN. Configuration lives in
`~/.config/kingfisher/config.json`.

### HTTPS with Caddy (recommended)

[Caddy](https://caddyserver.com/) terminates TLS on port **443**, redirects HTTP
port **80** to HTTPS, and reverse-proxies to kingfisher on `localhost:8080`
(including WebSocket traffic for the live cockpit and `/terminal`).

Example Caddyfile (also in **`deploy/caddy/Caddyfile`**, the copy to install).
The aircraft Pi is **`kf-pi`**. Legacy `kingfisher` / `kingfisher.lan` names
stay for a few weeks so old bookmarks keep working. Adjust the list if you
build another host:

```caddyfile
https://kf-pi.lan, https://kf-pi, https://kf-pi.local, https://kingfisher.lan, https://kingfisher, https://192.168.10.1, https://192.168.86.151, https://127.0.0.1, https://kf-pi.mammut-alnitak.ts.net {
    tls internal
    reverse_proxy localhost:8080
}

http://kf-pi.lan, http://kf-pi, http://kf-pi.local, http://kingfisher.lan, http://kingfisher, http://192.168.10.1, http://192.168.86.151, http://127.0.0.1, http://kf-pi.mammut-alnitak.ts.net {
    redir https://{host}{uri} permanent
}
```

`tls internal` uses a **local certificate authority** managed by Caddy — fine for
a private LAN; not a public-trusted cert.

**Install on Debian / Raspberry Pi OS** (official apt repo):

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
  | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
  | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg \
  /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
sudo cp deploy/caddy/Caddyfile /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl enable --now caddy
```

Keep kingfisher on the loopback port only:

```json
"http_addr": ":8080"
```

**Trust the CA**

On the Pi (so curl and local browsers trust HTTPS):

```bash
sudo caddy trust
```

On laptops, phones, and tablets, install Caddy's root certificate once. After
Caddy has started at least once, the file is usually:

```text
/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt
```

Copy it to the device and add it to the system/browser trust store (or use
`sudo caddy trust` on each Linux machine). Until then, browsers show a
certificate warning — you can proceed for testing, but trusting the CA removes
the nag and enables secure-context APIs (clipboard, etc.) over HTTPS.

Open the cockpit at **`https://<pi-hostname-or-ip>/`** (port 443; HTTP on port 80
redirects automatically).

### EFB apps (ForeFlight, iFlyEFB)

Kingfisher can broadcast **Stratux-compatible GDL90** over UDP port **4000** so
tablets on the Pi access point receive GPS position and AHRS attitude without a
separate Stratux box. Enable in `config.json`:

```json
"gdl90": {
  "enabled": true,
  "static_ips": ["192.168.10.141", "192.168.10.40"]
}
```

On the Pi AP (NetworkManager + dnsmasq), list each tablet’s reserved IP in
`static_ips` — see **`deploy/efb/ap-setup.md`** for DHCP reservations, MAC
privacy settings, and verification.

**ForeFlight:** connect to the Pi Wi‑Fi → *More* → *Devices* → enable GDL90 at
**`192.168.10.1`**.

**iFlyEFB:** *Menu* → *About* → *Connected Devices* → Stratux/FlightBox;
*Setup* → *ADS-B* → Stratux/Flightbox (manual). Expect **GPS Data Only**.

Requires `ahrs.enabled` for attitude. Traffic and weather are not sent (no ADS-B
receiver). Check `/api/status` → `gdl90` for client count and last send time;
`tcpdump` on the AP interface (`kf-ap` / built-in Wi-Fi MAC) for UDP port 4000
should show steady packets when an EFB is connected.

### systemd user service (boot)

Kingfisher is normally run as your Pi login user (IIO device access, config under
`~/.config/kingfisher/`, flight DBs under `~/kingfisher/flights`). A **systemd user
unit** starts it at boot without keeping an SSH session open.

**Prerequisites:** gpsd and chrony configured per **`docs/time-sync.md`**. If you
use Caddy for HTTPS, enable **`caddy.service`** separately (system unit); start
kingfisher first so the reverse proxy has a backend on `:8080`.

1. **Install the binary** with `go install` (default: `$(go env GOPATH)/bin`, usually
   `~/go/bin`; override with `GOBIN` if you use it):

   ```bash
   cd ~/go/src/github.com/westphae/kingfisher
   go install ./cmd/kingfisher
   ```

2. **Install the user unit** from the repo example (path must match step 1):

   ```bash
   mkdir -p ~/.config/systemd/user
   bin="$(go env GOBIN)"
   [ -z "$bin" ] && bin="$(go env GOPATH)/bin"
   sed "s|__KINGFISHER_BIN__|$bin/kingfisher|g" \
     deploy/systemd/kingfisher.service.example \
     > ~/.config/systemd/user/kingfisher.service
   ```

3. **Enable linger** so the user service starts at boot (not only after login):

   ```bash
   sudo loginctl enable-linger "$USER"
   loginctl show-user "$USER" -p Linger   # expect Linger=yes
   ```

4. **Enable and start:**

   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now kingfisher.service
   ```

5. **Check status and logs:**

   ```bash
   systemctl --user status kingfisher.service
   journalctl --user-unit=kingfisher.service -f
   curl -s http://127.0.0.1:8080/api/status | head
   ```

   Use **`--user-unit`** (not `journalctl --user`): on Raspberry Pi OS the user
   manager logs to the **system** journal; there is no separate per-user journal
   file under `/run/user/$UID/journal`, so `journalctl --user` shows nothing even
   though `systemctl --user status` does.

The unit starts kingfisher **immediately** — there is no chrony pre-wait (the
old `kingfisher-prestart.sh` gate is retired). The UI and recording come up in
seconds on the RTC clock:

| Situation | Behavior |
|-----------|----------|
| **RTC sane (normal)** | Timestamp-named flight DB; red cockpit banner until chrony locks |
| **Any chrony step/slew ≥ 20 ms** | Row in the DB's `clock_offsets` table (see `docs/timestamps.md`) |
| **RTC dead (clock reads 1970)** | DB named `unsynced_NNNN_<tail>.db`; renamed at close once true time is known |

Startup metadata, the `clock_offsets` mapping table, and the cockpit clock
badge/banner record discipline state. `RestartSec=30` retries a failed main
process.

**After upgrading:** `go install ./cmd/kingfisher`, then
`systemctl --user restart kingfisher.service`.

**Stop/disable:**

```bash
systemctl --user disable --now kingfisher.service
```

Example unit file: **`deploy/systemd/kingfisher.service.example`**.

### Browser terminal (optional)

Kingfisher can expose a full-screen web terminal at **`/terminal`** (footer link
on the cockpit page). It is **disabled by default**; enable in `config.json`:

```json
"terminal": {
  "enabled": true,
  "user": "eric",
  "authorized_keys": [
    "ssh-ed25519 <cockpit-public-key> kingfisher-terminal"
  ],
  "allow_password": false,
  "session_timeout_min": 480,
  "max_sessions": 2
}
```

**Public-key login (recommended):** put one or more OpenSSH `authorized_keys` lines in
`authorized_keys` and set `user` to the Unix account the shell should run as. The
browser signs a one-time challenge with a private key stored locally (generate in
the terminal UI, or import an unencrypted Ed25519 `id_ed25519`). Your password is
never sent. Set `"allow_password": true` to keep PAM login as a fallback.

**Password login:** when `authorized_keys` is omitted, login uses **Linux PAM**
(same username/password as SSH). The shell runs as the authenticated user when
kingfisher runs as that user; logging in as a different user requires root or
`cap_setuid` on the kingfisher binary.

**Security:** with Caddy **`tls internal`** in front (see above), terminal traffic
including WebSockets is encrypted on the LAN. Without HTTPS, password login sends
credentials in cleartext; public-key login avoids sending passwords but session
cookies and shell I/O are still visible on the wire.

Building on Linux requires **`libpam0g-dev`** for CGO (`apt install libpam0g-dev`).

If you want DB filenames, session start times, and buffered IIO timestamps to be
meaningful immediately after boot, start kingfisher only after GNSS time sync is
healthy. `docs/time-sync.md` includes a `chronyc waitsync` systemd pattern and a
verification checklist. Per-table **`ts_ns`** semantics and sensor-fusion usage
(including GPS **`fix_time_unix_s`**) are documented in **`docs/timestamps.md`**.
