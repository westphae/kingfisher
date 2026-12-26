# `case/pi5_aviation_case.py` — hub enclosure script notes

Parametric CadQuery model of the cabin "hub" enclosure. **v5** (2026-12-26)
keeps the v4 tray and hood and drops the Geekworm X1200 UPS. The base is a
plate: stack pads, GPS and IMU pedestals, and a short right bulkhead under
the Ethernet/USB shells (the SMA nut lands on that same wall). The hood is
the lid plus the front, back, and left walls, full-height right corner legs,
and the band above the ports. Stack: Raspberry **Pi 5** on 16 mm F-F
standoffs → Active Cooler → official **M.2 HAT+** on 16 mm standoffs → IDC
ribbon connector on extended GPIO pins — plus the SparkFun NEO-M9N GPS and
ICM-45686 IMU in a rear bay. External USB-C power goes to the Pi 5 USB-C
port. One script generates `case_base.{step,stl}`, `case_lid.{step,stl}`
(the hood, print-oriented), and `case_assembly.step`.

- Printer/material: AnkerMake M5C, PETG. Fasteners: M2.5 heat-set inserts
  (bay pedestals + four hood corner bosses). The stack mounts on its own
  metal standoffs. The hood is four **M2.5×10 countersunk** screws up through
  the plate into those bosses.
- Outer envelope: **97.0 × 113.1 × 66.1 mm** to the flat lid top.
  v4 was 76.2 mm; **10.1 mm** shorter.
- Hardware measurements + mounting rationale: **`m2hat_stack.md`**.
- Archives: `KingfisherCase.zip` = v1, `KingfisherCase2.zip` = v2 as printed
  (85×112×35, Pi + bay only, incl. the old `relief.png` render),
  `KingfisherPod.zip` = wing-pod **v1** insert (archived). Live pod model:
  [`pod/wing_pod_v3.py`](pod/wing_pod_v3.py) / [`pod/pod_enclosure.md`](pod/pod_enclosure.md).
- **OLED lid (2026-10-23):** SparkFun Qwiic OLED 1.3″ (LCD-23453, 128×64) over the
  GPS bay, glass flush with the flat lid top, GPIO button to the +X side (toward
  the IMU). The through opening is the measured glass plus 1 mm in X and in Y
  (35.54 × 25.13 mm) after the 34.54 × 24.13 mm hole printed tight. No visor:
  the outer face sits on the bed. QC preview: `case/case_v5_usbc_20261226.png`.
  Earlier OLED lids: `case/case_v4_oled_win_20261023.png`,
  `case/case_v4_oled_flat_20261021.png`, `case/case_v4_oled_flush_20261020.png`,
  `case/case_v4_tray_hood_20261019.png`. `case_lid_oled_qc_20260821.png` is the
  v3 lid only.

## OLED lid IDs

| ID | Requirement |
|---|---|
| O1 | Through opening 35.54 × 25.13 mm, centered: measured glass 34.54 × 24.13 mm plus 1 mm in X and in Y. 34.54 mm is case X (datasheet panel 34.5); 24.13 mm is case Y (panel 23.0). The opening stays inside the PCB outline. Countersinks stay ≥0.5 mm off the opening |
| O2 | Underside pocket for the ear outline 35.56 × 36.83 mm + 0.4 mm. Depth seats an assumed 1.6 mm FR4 so the measured 4.52 mm stack is flush with the lid top (pocket 1.08 mm; the board hangs 0.52 mm below the underside) |
| O3 | No outside Qwiic opening. The jacks are on the back of the board and face the GPS bay; plug a long cable from inside before the hood goes on |
| O4 | Tactile button hole Ø7.2 mm, +X of the PCB (toward the IMU), clear of lid posts and flank vents |
| O5 | Window must not overlap cooler intake grille (`INTAKE_R`) |
| O6 | Keep flanking 3×22 mm exhaust slots left/right of the bezel |
| O7 | Outer lid face is flat. No visor around the window, so that face sits on the bed when the hood is printed lid-down |
| O8 | Four M2.5×8 countersunk bolts through the ears (centres ±15.24 X, ±15.875 Y), Ø3.4, nut under the ear. The ear hole is a #4 clearance (3.30 mm); the board locates the screw |

Wiring: Qwiic joins Pi I²C-1 (IMU 3.3 V / GND / SDA / SCL until the HAT has a jack), not the NEO-M9N DDC jack. Cut the OLED I²C pull-up jumper. The cable plugs into the jack on the back of the board and hangs in the GPS bay. Button is GPIO4 / pin 7 to GND pin 9 (active-low).

## Regenerating

Python deps are managed with **uv** (workspace member `enclosures/`, CadQuery
2.8.0; see [`docs/python.md`](../docs/python.md)):

```bash
uv sync --all-packages   # from repo root → ./.venv
cd enclosures/case && uv run --project .. python pi5_aviation_case.py
```

Exports land in the CWD — run from `enclosures/case/` so STEP/STL sit beside
the script.

**nlopt:** `uv sync` currently pulls an `nlopt` wheel (incl. aarch64). If that
ever regresses, the old fallback was a source build into
`~/.venvs/cadquery` (cmake + swig); prefer fixing the lock/wheel first.

## Coordinate system & layout

Origin = outer bottom-left-front corner. X = Pi long axis, Y = depth (stack in
front/low-Y, GPS/IMU bay behind/high-Y), Z = up. `io(x, y)` maps interior →
global coords (adds `WALL`). Interior size derives from contents; **all deck
heights derive from the Z-stack parameters** — `PI_DECK_Z` (Pi PCB top) is the
master deck that wall cutouts follow automatically.

```
Z-stack (abs mm): floor 3 → pads 5 → [16 standoffs] → Pi 21.0..22.6 →
  cooler →36.6 → HAT 38.6..40.2 → IDC ribbon conn →59.6 →
  headroom → lid underside 62.1
```

Top view: stack forward, bay (GPS left, IMU right, SMA bulkhead low on the
+X wall) behind a 4 mm gap. Footprint stays 97.0 × 113.1 mm.

## Stack mounting (no inserts)

Four M2.5 F-F **16 mm standoffs** sit on the floor pads under the Pi. One
**M2.5×25** bolt per corner comes down from the HAT top through the HAT,
spacer, and Pi into the standoff (~6.0 mm). **Case screws (M2.5×8 pan) come
up from outside the floor** through counterbored holes in Ø11×2 raised pads,
into the standoffs' female ends (~5.7 mm). Tips clear by ~4.3 mm. Bottom face
stays flat for Dual-Lock.

## Parameter groups (v5)

| Group | Key params | Notes |
|---|---|---|
| Shell | `WALL=3`, `LID_T=4` | `WALL_H`/`OZ` are **derived** from the stack |
| Z-stack | `PAD_H`, `PI_STANDOFF_H=16`, `HAT_STANDOFF_H=16`, `IDC_*`, `RIBBON_ON_TOP`, `STACK_HEADROOM=2.5` | `RIBBON_ON_TOP=False` (discrete harness instead of IDC) shortens the case ~10 mm |
| Base screws | `BASE_HOLE_D`, `BASE_CB_D/DEPTH` | counterbored flush from below |
| Clearances | `CLR_L=6` (FPC ribbon bulge), `CLR_F=4.3` (hood corner bosses clear the board front), `IO_CLR=0`, `BAY_GAP`, `BACK_CLR` | |
| Pi USB-C | `USBC_X`, `USBC_WIN_*` | front-wall window + pilaster on the **hood**. HDMI stays closed |
| Hood joint | `GROOVE_*`, `LAP_*`, `HOOD_BOSS_H`, `CSK_*` | plate groove, half-lap on the bulkhead, countersunk hood screws |
| Inserts/bosses | `INSERT_*`, `BOSS_D`, `POST_OFF` | bay pedestals on the plate; four short bosses on the hood |
| Pi/IO | `PI_*`, `ETH_FROM_PI`, `USB2_BACK_FROM_PI`, `IO_WIN_H` | bulkhead runs Ethernet-front to the same rear inset; sill at `PI_BOT_Z` |
| Bay | `GPS_*`, `IMU_*`, `SMA_*`, cable clips (`INSTALL_CLIPS=False`) | unchanged; **designed to be deletable wholesale** if a custom GPS/IMU HAT happens later |
| Vents | `INTAKE_*` (lid grille over cooler), `SLOT_W` + `vent_ys` | left-wall slots at cooler level, two groups flanking the FPC keep-out |

## Guard asserts

The script self-checks on every run; keep these healthy when changing params:
Pi standoff ≥6 mm; HAT bolt and case screw tips clear inside the standoff;
counterbore floor ≥2 mm; stack-to-lid headroom ≥2 mm; FPC ribbon inside
`CLR_L`; hood corner bosses clear the board front (`CLR_F=4.3`) and leave
≥1 mm before the Ethernet face; vertical lip engagement ≥0.5 mm; SMA nut
lands on the bulkhead and the sill stays above the SMA hole; vent slots
outside the FPC keep-out; AnkerMake M5C 220×220×250; all bay asserts
(GPS↔IMU gap, SMA position, clip spacing). After the solids build, `audit`
checks H1–H8 (plate has no left wall, Pi USB-C is open, former X1200
openings stay closed, sill and SMA, port mouth, corner screw and insert,
lip tongues, no volumetric clash) and the OLED IDs.

## v5 tray and hood, no X1200

The stack, GPS, IMU, and SMA go on the plate with the hood off. The right
edge still meets the bulkhead (`IO_CLR=0`); the Ethernet and USB shells sit
above the sill, so they are not threaded into a window. The left wall is on
the hood and is solid except for the cooler exhaust slots.

- **Bulkhead** Y from the Ethernet front face (`BULK_FRONT`, 8.3 mm) to the
  same inset at the rear (`BULK_BACK`). Top at the Pi underside (`PI_BOT_Z`
  21.0). SMA hole unchanged, with ≥6 mm of wall behind it for the nut and
  9.75 mm of wall above the hole.
- **Hood right side:** full-height corner legs about 8 mm long, a band above
  the shells (`PORT_TOP`), and a wall down onto the sill aft of USB2. The
  1.3 mm between the corner boss and the Ethernet is the vertical half-lap
  (about 0.7 mm of engagement after `LAP_CLEAR`).
- **Other walls** drop a skirt into a 1.2 mm groove in the plate. The groove
  stops 8 mm from each corner so it stays clear of the countersinks.
- **Screws** are under the Dual-Lock face, with the stack screws. Heads are
  flush. The hood comes off after the box is lifted off the panel.
- **Pi USB-C** is a 13.0 × 9.0 mm window at `(20.2, 24.2)`, with a pilaster
  that brings the hood to 0.3 mm off the board and a sill chamfer so the
  hood can slide down over the jack. The old X1200 charge window, left-wall
  button recess, and LED openings are gone.

## Print and fit checks for Eric

- Confirm a 16 mm F-F standoff, M2.5×25 from the HAT top, and M2.5×8 from
  the floor match the hardware on the bench.
- Confirm the official Pi USB-C supply plug seats through the 13 × 9 mm
  window with the hood on.
- Confirm the SMA nut still lands on the shortened bulkhead.
- Hood prints lid-down; outer face on the bed. Print height is 64.1 mm
  (skirts start above the bed plane). Fits the M5C.
- OLED pocket still assumes 1.6 mm FR4.

## v4 / v3 notes that still apply

- The stack is assembled outside the case, then drops in and is fastened by
  4 screws from below.
- The lid grille sits above the HAT; fan air comes through the lid, around
  the HAT edges, into the cooler; exhaust via left-wall slots at cooler
  level and the (large, open) I/O window.
- microSD access dropped (NVMe boot).
- `STACK_HEADROOM=2.5` absorbs the ~1 mm bench-vs-sum disagreement on the
  HAT/IDC stack.
