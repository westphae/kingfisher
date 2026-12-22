# Pod firmware

Rust no_std firmware for the wing-pod `ESP32-C3-Mini-1` (variant
`ESP32-C3FH4`). The pod associates to the cabin Pi's WiFi AP and
transmits postcard-encoded `Frame`s (defined in `pod_wire/`) over UDP.

**Status: Phase 3c — all three I²C sensors coded.** BMP581 uses NORMAL mode +
on-chip FIFO (PT frames); the poll loop drains all pending frames each tick with
per-sample capture times. Mag and airspeed use the tick poll loop with per-sensor
pending queues (default **10 Hz** = uplink rate). Uplink ships up to
`MAX_READINGS` readings total per datagram; firmware logs
`dropped … (pending full)` or `(batch full)` when a queue or the wire batch
overflows.
**No sensor is required** at boot; missing devices are re-probed every 5 s.

## Bill of materials

| Part                          | Role                                            |
| ----------------------------- | ----------------------------------------------- |
| ESP32-C3-Mini-1 (C3FH4)       | MCU + radio                                     |
| MS4525DO-DS5AI001DP           | Airspeed (differential pressure), I²C 0x28      |
| BMP581                        | Static pressure, I²C 0x46 (or 0x47 if SDO tied) |
| MMC5983MA                     | Magnetometer, I²C 0x30                          |
| SparkFun Battery Babysitter   | BQ27441 fuel gauge, I²C 0x55 (optional)         |
| LiPo cell, 3.7 V nominal      | Power (via Battery Babysitter or direct)        |
| 3.3 V LDO (≥250 mA)           | Regulator, e.g. AP2112-3.3 or MCP1700           |
| 2× 4.7 kΩ                     | I²C pull-ups (SDA / SCL → 3V3)                  |
| Pitot/static plumbing tubing  | Routes airflow to MS4525DO and BMP581           |
| Antenna (chip or U.FL pigtail)| 2.4 GHz                                         |

The ESP32-C3-Mini-1 has an on-module PCB antenna; the variant with the
U.FL connector (`ESP32-C3-MINI-1U`) is preferable for a wing pod since
the module sits inside a (probably composite or sheet-metal) fairing.

## Wiring

BMP581 and MMC5983 run at **3.3 V** on the Qwiic bus. The **MS4525DO-DS5**
variant needs **5 V on VCC** (separate from the ESP 3.3 V); I²C lines still
join the same Qwiic chain (confirm your breakout is 3.3 V I²C-tolerant).
Use **4.7 kΩ pull-ups to 3V3** once on the bus; each Qwiic board may also
ship 2.2 kΩ — cut **I2C** on one board if the bus misbehaves when daisy-chaining.

| ESP32-C3 pin | Net     | To                                    |
| ------------ | ------- | ------------------------------------- |
| `IO5`        | `SDA`   | Qwiic / MS4525DO, BMP581, MMC5983MA, BQ27441 |
| `IO6`        | `SCL`   | Qwiic / MS4525DO, BMP581, MMC5983MA, BQ27441 |

Desk bench with [SparkFun Pro Micro ESP32-C3](https://docs.sparkfun.com/SparkFun_Pro_Micro-ESP32C3/hardware_overview/) + Qwiic cable: firmware uses **IO5/IO6** (matches SparkFun `pins_arduino.h`). A plug-in Qwiic BMP581 (SEN-20170, default **0x47**) needs no extra wiring.

**Battery Babysitter (PRT-13777):** connect the Qwiic port to the same bus. Tie **VPU** to **3.3 V** (ESP `3V3`). A LiPo must be plugged into the Babysitter for the BQ27441 to respond. Pick **750** or **2000** mAh (or type a custom value) in cockpit Settings on the `bq27441` tab. The G1A data memory is RAM-only: unplugging the pack (ITPOR) restores ROM defaults (Design Capacity 1340 mAh). Firmware rewrites **Design Capacity** and **Design Energy** only (TI/SparkFun). It does **not** write State Qmax Cell 0 (`Qmax_mAh = QmaxCell0 × DesignCap / 16384`; default QmaxCell0 is 16384, so Qmax starts at Design Capacity) or Default Design Cap (chem-ID scale). Poking learned FCC into Qmax Cell 0 left FullChargeCapacity stuck at 1340.

Planned wing pod PCB may move the bus to **IO4/IO5**; update `main.rs` when that layout is fixed.
| `IO8`        | `LED`   | Status LED (active-low, with 1 kΩ)    |
| `IO3` (ADC)  | `VBATT` | LiPo cell + ÷2 voltage divider        |
| `3V3`        | `3V3`   | LDO output to all sensors             |
| `GND`        | `GND`   | Common ground                         |
| `IO18`/`IO19`| USB D-/+| USB-C connector for flashing          |
| `EN`         | `EN`    | 10 kΩ pull-up to 3V3, optional button |

**Bench Qwiic chain:** Pro Micro → BMP581 (0x47) → [MMC5983MA](https://www.sparkfun.com/products/19921) (0x30) → MS4525 (0x28) when powered. Firmware re-probes MS4525 every 5 s if it was missing at boot.

The native USB peripheral on `IO18`/`IO19` lets `espflash` talk
directly to the chip — no external USB-UART bridge needed. A single
USB-C connector with ESD protection is sufficient.

### Pitot plumbing

* MS4525DO has two pressure ports labelled `+` and `-`.
  - `+` → pitot (total) tube on a probe ahead of the wing leading edge
  - `−` → static port on the side of the pod
* BMP581 sits in a chamber connected to the same static port (it is a
  silicon MEMS device — keep it out of the airflow stream).
* Mount the MMC5983MA on the same PCB but as far as possible from
  current-carrying traces and the LiPo, and orient it so its X axis
  is aligned with the airframe longitudinal axis when the pod is
  level. Axis corrections happen on the Pi (see the plan), so an
  approximate mount is fine — just keep it consistent.

**TODO — MMC5983 data-ready `INT`:** Wire the breakout’s Qwiic **INT** pin (active-high,
hi-Z until enabled) to a spare ESP32-C3 GPIO on the wing PCB (candidate **IO7** on the
bench Pro Micro; document the net in the table above when fixed). Firmware already sets
`INT_meas_done_en` and polls `Meas_M_Done` over I²C today; still to do: EXTI/GPIO
interrupt handler, read the 7-byte `XOUT` burst on INT (no status polling in the hot
path), and coordinate bus access with the existing async poll task.

### Power & current budget

Steady-state draw with WiFi STA active is ~120 mA average and ~350 mA
peak on transmit. A 1000 mAh LiPo gives ≥ 5 h flight time at 50 Hz
mag / 10 Hz airspeed/static. The LDO must handle the TX peak; AP2112
is OK to 600 mA. Add a 22 µF tantalum + 100 nF ceramic at the LDO
output to keep the radio happy.

A 5 V boost option (so the pod accepts a wider supply range) is fine
to add downstream but doesn't change anything firmware-side.

## Toolchain

ESP32-C3 is a RISC-V 32-bit core (`riscv32imc`). The Rust ESP ecosystem
supports it natively under stable Rust — no nightly or xtensa-llvm
required (that's only the Xtensa-core ESP32 variants).

```bash
# Once per machine:
rustup target add riscv32imc-unknown-none-elf
cargo install espflash
```

`espflash` provides both `cargo espflash` (subcommand) and a standalone
`espflash` binary. It speaks USB-CDC directly to the C3 over the
on-module USB port, so no separate driver/bridge tool is needed on
Linux.

If you also need to read the on-chip serial console while running:

```bash
espflash monitor
```

## Build & flash

Once the source tree exists:

```bash
cd firmware/pod
cargo build --release             # builds the .elf
espflash flash target/riscv32imc-unknown-none-elf/release/pod --monitor
```

The `--monitor` flag stays attached after flash and prints `defmt`
log lines from the running firmware over the same USB connection.

### Pre-shared configuration

Until provisioning lands (v2), pod WiFi and UDP settings live in the
same kingfisher JSON config as the Pi runtime (`~/.config/kingfisher/config.json`).
See [`config.example.json`](../../config.example.json) for the `pod` block shape.

```json
"pod": {
  "wifi_ssid": "kf-ap",
  "wifi_password": "",
  "udp_addr": "192.168.10.1:47808",
  "battery_capacity_mah": 850,
  "burst_soc_pct": 30,
  "burst_window_s": 60,
  "burst_voltage_v_uncalibrated": 3.60,
  "protect_voltage_v": 3.50,
  "protect_soc_pct": 5,
  "low_debounce_s": 45,
  "modem_power_save": false,
  "buffer_max_readings": 128,
  "flush_interval_s": 3,
  "flush_high_watermark": 24
}
```

`pod.udp_addr` must be the AP gateway (`ipv4.addresses` on the Pi AP
connection) and the port kingfisher listens on. `build.rs` reads the
file at compile time and injects values into `src/cfg.rs` via `env!`.
Cross-machine builds: `KINGFISHER_CONFIG=/path/to/config.json cargo build --release`.

## Deferred bench validation (Phase 3c / MS4525)

Not required for Phase 4 firmware work. Run when 5 V is available for the
MS4525DO-DS5:

| Step | Action | Pass criteria |
|------|--------|----------------|
| Power | Apply **5 V** to MS4525 VCC (3.3 V I²C on Qwiic) | Serial: `ms4525 attached at 0x28` within 5 s hot-attach |
| Flash | `cargo build --release` + `espflash flash` (FW `0x0003_0002` or later) | `uplink ok` with non-empty batches |
| Pi | `go run ./cmd/kingfisher` (not podprobe on `:47808`) | `pod` device: `static_*`, `mag_*` |
| Airspeed | Rest + light suction/blow on **+** port | `airspeed_dp_pa` ~0 at rest; moves with ΔP; `airspeed_temp_c` plausible |

## Verification

Pre-condition: Pi WiFi AP running; `~/.config/kingfisher/config.json`
`pod` block matches the AP; sensors on Qwiic (Pro Micro **IO5/IO6**).

1. **Flash**: `cargo build --release` then
   `espflash flash --monitor target/.../release/pod`. Monitor should show:
   - `pod: i2c scan: 0x47(id=0x50) … 0x30(id=0x30)` and `0x28(st=0)` when MS4525 powered
   - `pod: sensor board ready …` (ms4525 line optional if no 5 V)
   - WiFi + `sent Hello` + `uplink ok, … pkts`
2. **Kingfisher**: `go run ./cmd/kingfisher` — `pod` shows `static_*`, `mag_*`, and
   `airspeed_*` when MS4525 is on the bus.
3. **MS4525 bench** (5 V applied): `airspeed_dp_pa` near 0 at rest; suction/blow on
   the `+` port moves ΔP. Without 5 V, `ms4525 not present` is expected.

### Power protocol validation (see docs/pod-power.md)

Bench-verified 2026-07-14 with forced thresholds (temp `KINGFISHER_CONFIG`
with `burst_soc_pct: 100` / `protect_soc_pct: 100`, short `low_debounce_s`,
plus a temporary `CHARGE_CURRENT_A` bump so USB charge current doesn't force
Active):

1. **Burst cycling:** `power_mode` 3/4 in Status; radio drops between
   windows (Pi shows `burst_quiet`); each window drains the full backlog
   (tx counter jumps by ~backlog/8) and DB rows stay continuous across
   radio-off periods (max inter-row gap ≈ sample period, not window
   length). At 50 Hz static the 90% ring-fill trigger fires at ~27 s —
   expected.
2. **Protect:** `power_mode` 5 → 6 in Status, then USB/WiFi drop (deep
   sleep). Timer wake every `PROTECT_WAKE_CHECK_S`: gauge read pre-WiFi;
   recovered/charging resumes a normal boot (fresh uptime + Hello),
   still-low goes straight back to sleep.
3. **Keepalive:** exactly one Hello per association — the Pi's 5 s Ping
   refreshes `last_inbound` (a Ping that doesn't would re-Hello every
   30 s and re-trigger SetRate churn; that bug shipped in Phase 4 and was
   fixed here).

### BQ27441 gauge learning

Design capacity (`pod.battery_capacity_mah`, 750 or 2000 typically) is a **config write** to
the gauge after ITPOR or when 0x3C still shows the G1A factory 1340 mAh. Firmware patches
State subclass 82 **Design Capacity** (offset 10) and **Design Energy** (offset 12), then
SOFT_RESET. **Do not host-write Qmax Cell 0** (offset 0): TI’s default is 16384 Num, and
`Qmax_mAh = QmaxCell0 × Design Capacity / 2^14`. **Do not change Default Design Cap**
(offset 14): it is the chem-ID scale. The Pi may still Ack `QmaxCapacity` and store last FCC in
`pod.battery_learned_mah` for the Settings readout — that value is not programmed
into the chip.

The G1A has **no flash** for these parameters. Unplugging the LiPo JST sets ITPOR.
**Impedance Track learning** (Qmax, resistance profile) still needs a real
charge/discharge at representative load after Design Capacity is correct. Do not
re-enter CFGUPDATE every minute if FCC lags — that suspends gauging.

**Calibration run (bench or wing, pod at normal WiFi/sensor load):**

1. **Full charge** to 4.2 V (charger taper complete), then **rest 30–60 min**.
2. **Discharge** with the pod running normally until **~3.35–3.45 V under load**
   (or SOC ~5–10% once `full` reads near design capacity). That includes the
   discharge knee; **stop there** — do not chase ≤3.1 V for calibration.
3. **Rest ≥2 h** (overnight is fine), then **full charge** again.

One or two such cycles is usually enough. After that, partial cycles maintain
accuracy; repeat a full anchor cycle every few months or after long storage.

**Pass criteria:** serial `bq27441 design 2000 mAh verified` with `0x3C=2000`; live
`battery_capacity_full_mah` is the chip FCC (factory leftover ~1340 until IT
resims — not a Pi last-saved substitute); `battery_gauge_learned` once FCC is
70–120% of the configured pack; SOC tracks voltage on the next partial cycle.

**Cell note:** a single deep discharge to ~3.1 V loaded is unlikely to harm the pack
if it charges normally afterward, but it adds wear without much extra gauge benefit.
Treat **3.4 V under load** as the calibration target, not the operating floor.

**Status: Phase 4 — control plane and link keepalive.** Firmware answers Pi
`Ping` with `Pong`, gates `Hello` when the link is active (30 s rediscover),
handles `Cmd`/`Ack` (including `SetRate`), sends dynamic caps and periodic
`Status`. Pi assigns cmd seq, tracks pending `Ack`, and reverts failed rate changes.

### Persisted settings (Pi config)

Sampling rates set in the web UI are written to `~/.config/kingfisher/config.json`
under `pod.attrs` (e.g. `in_mag_sampling_frequency`) and survive power cycles.
Kingfisher reapplies
them on startup and after each pod Hello; changing config and saving also re-sends
`SetRate` to the pod. Firmware does not read this file — only the Pi pushes rates
over UDP after restart.

### Sampling rates and autonomic recovery (FW `0x0004_0002+`)

BMP581 uses on-chip FIFO at the configured ODR; MMC5983 runs in **continuous mode**
with **CM_Freq** matched to `SetRate` (1–100 Hz at BW=00). Each sample is a 7-byte
burst from `XOUT` after checking `Meas_M_Done` over I²C (see **TODO** above for GPIO
`INT`). Multiple mag readings per 100 ms tick are queued in the uplink batch like
static FIFO frames; airspeed uses the same pending queue (default 10 Hz). The firmware
enforces a **75 ms I²C work budget per 100 ms tick** and rejects unsustainable
combinations at `SetRate` time (Ack `ok=false`). Example: **50 Hz static + 50 Hz
mag is rejected**; **25 + 50** is OK. Hello **max Hz** shrinks when more sensors
are attached so the UI does not offer impossible pairs.

If reads fail repeatedly, a tick overruns (>80 ms of I²C), or many errors occur in
one tick, the pod **backs off** the last changed rate (or halves it) and runs
**I²C recovery** (re-init attached sensors, safe 10 Hz defaults). Serial log:
`pod: backing off …` / `pod: i2c recovery`. No wing visit required for that flight.

### Phase 4 verification

1. Flash FW `0x0004_0002` (or later); start kingfisher on the Pi AP.
2. Serial: `sent Hello` once at boot, then quiet; `uplink ok` when sensors present.
3. Pi log: no repeated `pod: ping` errors after the pod appears; `ack for_seq=…` when
   changing `sampling_frequency` on the pod settings channels (`mag`, `static`, `airspeed`) in the UI.
4. Stop kingfisher for ~30 s: Hello resumes on the pod serial log.
5. Hot-plug a sensor: next Hello lists only attached caps.

## Troubleshooting

* **`espflash` can't find a device**: hold the `BOOT` button while
  plugging USB-C, or pulse `EN` low while `IO9` is held low. If the
  C3 is in deep sleep the USB CDC interface disappears — same fix.
* **I²C reads return all-0xFF**: pull-ups missing or wrong rail; or
  two devices configured to the same address (rare here since all
  three are distinct).
* **WiFi never associates**: the Pi-side AP must be on a 2.4 GHz
  channel — the C3 has no 5 GHz radio. The bench AP also matters: a
  Pi 5 running NetworkManager `kf-ap` on the built-in Wi-Fi is the
  supported topology.
* **Packets arrive at the Pi but kingfisher never shows the pod**:
  check `tcpdump` on the AP interface for `udp port 47808` raw frames. If frames
  are present, the issue is either the CRC (most likely — re-verify
  the postcard schema matches `pod_wire/`) or the kingfisher pod
  listener is bound to a different interface; confirm with `ss -lup`.
