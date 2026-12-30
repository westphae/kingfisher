# `case/pi5_aviation_case.py` — hub enclosure script notes

Parametric CadQuery model of the cabin "hub" enclosure. **v5** (2026-12-26)
keeps the v4 tray and hood and drops the Geekworm X1200 UPS. The base is a
plate: Pi posts, GPS and IMU pedestals, and a short right bulkhead under
the Ethernet/USB shells (the SMA nut lands on that same wall). The hood is
the lid plus the front, back, and left walls, full-height right corner legs,
and the band above the ports. Stack: Raspberry **Pi 5** on printed posts →
Active Cooler → official **M.2 HAT+** on 16 mm standoffs → IDC
ribbon connector on extended GPIO pins — plus the SparkFun NEO-M9N GPS and
ICM-45686 IMU in a rear bay. The cabin BMP581 rides on posts on the hood
back wall, +X of the OLED. External USB-C power goes to the Pi 5 USB-C
port. One script generates `case_base.{step,stl}`, `case_lid.{step,stl}`
(the hood, print-oriented), and `case_assembly.step`.

- Printer/material: AnkerMake M5C, PETG. Fasteners: M2.5 heat-set inserts
  (Pi posts, bay pedestals, BMP581 lid-wall posts, and four hood corner
  bosses). The hood is four **M2.5×8 pan-head** screws up through
  counterbored holes in the plate into those bosses.
- **2026-12-30 revisions** after the printed v5 case: recessed hex seat
  for the lid button, ICM posts 12.00 → 6.48 mm, BMP581 moved onto the
  hood back wall. Validate with `validate_case.py`.
- Outer envelope: **97.0 × 113.1 × 54.6 mm** to the flat lid top.
  The 18 mm posts were 66.1 mm; lowering them to 6.48 mm saved **11.5 mm**.
  v4 was 76.2 mm.
- Hardware measurements + mounting rationale: **`m2hat_stack.md`**.
- Archives: `KingfisherCase.zip` = v1, `KingfisherCase2.zip` = v2 as printed
  (85×112×35, Pi + bay only, incl. the old `relief.png` render),
  `KingfisherPod.zip` = wing-pod **v1** insert (archived). Live pod model:
  [`pod/wing_pod_v3.py`](pod/wing_pod_v3.py) / [`pod/pod_enclosure.md`](pod/pod_enclosure.md).
- **OLED lid (2026-10-23):** SparkFun Qwiic OLED 1.3″ (LCD-23453, 128×64) over the
  GPS bay, glass flush with the flat lid top, GPIO button to the +X side (toward
  the IMU). The through opening is the measured glass plus 1 mm in X and in Y
  (35.54 × 25.13 mm) after the 34.54 × 24.13 mm hole printed tight. No visor:
  the outer face sits on the bed. QC preview: `case/case_v5_hub_revisions_20261230.png`.
  Earlier v5 top view: `case/case_v5_short_posts_20261227.png`.
  Base posts and lid-screw counterbores: `case/case_v5_imu_posts_20261230.png`.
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
| O4 | PBS110D hole Ø7.2 mm, +X of the PCB (toward the IMU). Inside hex recess AF 10.1 mm × 2.0 mm deep; 2.0 mm of lid remains so the nut can bite without the washer. Clear of lid posts and flank vents |
| O5 | Window must not overlap cooler intake grille (`INTAKE_R`) |
| O6 | Keep flanking 3×22 mm exhaust slots left/right of the bezel |
| O7 | Outer lid face is flat. No visor around the window, so that face sits on the bed when the hood is printed lid-down |
| O8 | Four M2.5×8 countersunk bolts through the ears (centres ±15.24 X, ±15.875 Y), Ø3.4, nut under the ear. The ear hole is a #4 clearance (3.30 mm); the board locates the screw |

Wiring: Qwiic joins Pi I²C-1 (IMU 3.3 V / GND / SDA / SCL until the HAT has a jack), not the NEO-M9N DDC jack. Cut the OLED I²C pull-up jumper. The OLED cable and the BMP581 share that chain; the BMP581 sits on the hood back wall beside the display so the plugs and cable bends stay in the bay. Button is GPIO4 / pin 7 to GND pin 9 (active-low). Body enters from inside the hex seat; nut tightens from the outside; washer omitted.

## Button, IMU posts, BMP581 (2026-12-30)

| Change | Before | After |
|---|---|---|
| Lid button | Ø7.2 mm through hole in the 4.0 mm lid; no recess | Same Ø7.2 hole, plus an inside hex pocket AF 10.1 mm × 2.0 mm. Remaining land 2.0 mm. Washer omitted |
| ICM posts | Ø6.0 × 12.00 mm (nubs Ø4.0 × 12.00) | Ø6.0 × 6.48 mm (nubs Ø4.0 × 6.48). Insert-relief minimum, same as the Pi posts |
| BMP581 | No plate posts in the master CAD; board lived in the bay | Two Ø6.0 × 6.0 mm insert posts and two Ø4.0 nubs on the hood back wall, X 67.9..93.1, Z 16.0..41.3. 8 mm Qwiic bend room above and below |

PBS110D drawing (MiniScience, matches the existing Ø7.2 hole): M7×0.75, thread length 5 mm, body Ø9.5, nut 9.8 mm AF, cap Ø6. Hex AF of the seating collar is **not** on that drawing. The 10.1 mm recess assumes a Ø9.5 collar plus 0.3 mm per side. **Eric should confirm** collar across-flats, usable thread length, and nut thickness.

IMU underside clearance on the 601N1 is undocumented. 6.48 mm matches the insert-relief minimum. **Confirm** nothing on the IMU underside needs more than 6.48 mm.

BMP581 dimensions are the pod calipers: 25.31 × 25.18 × 1.54 mm, holes at 2.55 / 22.76 on one edge, Qwiic on the opposite edges. Master CAD had no BMP581 posts on the plate, so there was no plate feature to delete.

## Regenerating

Python deps are managed with **uv** (workspace member `enclosures/`, CadQuery
2.8.0; see [`docs/python.md`](../docs/python.md)):

```bash
uv sync --all-packages   # from repo root → ./.venv
cd enclosures/case && uv run --project .. python pi5_aviation_case.py
cd enclosures/case && uv run --project .. python validate_case.py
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
Z-stack (abs mm): floor 3 → Pi posts 9.48 → Pi 9.48..11.08 →
  cooler →25.08 → HAT 27.08..28.68 → IDC ribbon conn →48.08 →
  headroom → lid underside 50.58
```

Top view: stack forward, bay (GPS left, IMU right, SMA bulkhead low on the
+X wall) behind a 4 mm gap. Footprint stays 97.0 × 113.1 mm.

## Stack mounting (heat-set inserts)

Four Ø6.0 × 6.48 mm printed posts rise from the 3 mm floor to Z=9.48.
That height is the insert-relief minimum: pilot 4.48 mm plus 4.0 mm of
screw relief, with 1.0 mm of post floor left. v2 used 6.0 mm to clear the
microSD holder and Active Cooler push pins, so 6.48 mm still covers the
underside. Each post takes the v2 M2.5 heat-set insert: OD 3.47 mm,
length 3.98 mm, pilot Ø3.17 × 4.48 mm, then a Ø2.9 relief. The v2 archive
does not name a vendor SKU. USB-C, vents, the port sill, and the lid
follow this deck.

One **M2.5×25** screw per corner comes down from the HAT top through the
HAT (1.6), the measured 15.8 mm spacer, and the Pi (1.6) = 19.0 mm to the
post top, then **6.0 mm** into the insert and relief. The 16 mm HAT
standoffs stay; the under-Pi female-female standoffs and the floor screws
are gone.

Lid screws are **M2.5×8 pan heads** (ISO 7045: head Ø5.0 × 2.1). Each
bottom hole is a flat counterbore **Ø5.6 × 2.3 mm**. A 3 mm plate cannot
recess that head and leave 2 mm of plastic, so each corner has a Ø6.0 ×
2.0 mm pad on the plate top. Remaining material under the recess is
**2.7 mm**. The hood corner walls are pocketed for those pads, and the
corner bosses start on the pad tops, 2 mm higher than the first v5 hood.
Screw engagement into the hood insert is **5.3 mm**. Use **M2.5×8** pan
heads; the first v5 hood used M2.5×10 countersunk screws. Bottom face
stays flat for Dual-Lock.

## Parameter groups (v5)

| Group | Key params | Notes |
|---|---|---|
| Shell | `WALL=3`, `LID_T=4` | `WALL_H`/`OZ` are **derived** from the stack |
| Z-stack | `PI_POST_H=6.48`, `HAT_STANDOFF_H=16`, `IDC_*`, `RIBBON_ON_TOP`, `STACK_HEADROOM=2.5` | `RIBBON_ON_TOP=False` (discrete harness instead of IDC) shortens the case ~10 mm |
| Lid screws | `BASE_HOLE_D`, `LID_CB_D/DEPTH`, `LID_PAD_H/D` | pan-head counterbore from below; local pad keeps ≥2 mm of plate |
| Clearances | `CLR_L=6` (FPC ribbon bulge), `CLR_F=4.3` (hood corner bosses clear the board front), `IO_CLR=0`, `BAY_GAP`, `BACK_CLR` | |
| Pi USB-C | `USBC_X`, `USBC_WIN_*` | front-wall window + pilaster on the **hood**. HDMI stays closed |
| Hood joint | `GROOVE_*`, `LAP_*`, `HOOD_BOSS_H` | plate groove, half-lap on the bulkhead, pan-head hood screws |
| Inserts/bosses | `INSERT_*`, `BOSS_D`, `POST_OFF` | Pi posts and bay pedestals on the plate; BMP581 posts and four short bosses on the hood |
| Pi/IO | `PI_*`, `ETH_FROM_PI`, `USB2_BACK_FROM_PI`, `IO_WIN_H` | port sill at `PI_BOT_Z`; aft bulkhead stays at `SMA_BULK_TOP` for the washer |
| Bay | `GPS_*`, `IMU_*`, `SMA_*`, cable clips (`INSTALL_CLIPS=False`) | IMU posts 6.48 mm; **designed to be deletable wholesale** if a custom GPS/IMU HAT happens later |
| BMP581 | `BMP_*` | posts on the hood back wall, +X of the OLED; not on the plate |
| Button | `OLED_BTN_*` | Ø7.2 hole, hex recess AF 10.1 × 2.0, land 2.0 |
| Vents | `INTAKE_*` (lid grille over cooler), `SLOT_W` + `vent_ys` | left-wall slots at cooler level, two groups flanking the FPC keep-out |

## Guard asserts

The script self-checks on every run; keep these healthy when changing params:
Pi post tall enough for the insert; HAT screw fills the insert and stays in
the relief; lid-screw counterbore leaves ≥2 mm of plate; lid screw fills the
hood insert; stack-to-lid headroom ≥2 mm; FPC ribbon inside
`CLR_L`; hood corner bosses clear the board front (`CLR_F=4.3`) and leave
≥1 mm before the Ethernet face; lid-screw pads stay out of the groove and
inside the outer corner; vertical lip engagement ≥0.5 mm; SMA nut
lands on the bulkhead and the sill stays above the SMA hole; vent slots
outside the FPC keep-out; AnkerMake M5C 220×220×250; all bay asserts
(GPS↔IMU gap, SMA position, clip spacing), IMU post height, button recess
land, BMP581 Qwiic bend room. After the solids build, `audit`
checks H1–H8 (plate has no left wall, Pi USB-C is open, former X1200
openings stay closed, sill and SMA, port mouth, Pi posts, corner screw,
counterbore and insert, lip tongues, no volumetric clash), the OLED IDs,
the button hex recess, the shortened IMU posts, and the BMP581 lid-wall
posts. `validate_case.py` rebuilds the solids, reruns that audit, and
checks the exported STL envelopes against the M5C.

## v5 tray and hood, no X1200

The stack, GPS, IMU, and SMA go on the plate with the hood off. The right
edge still meets the bulkhead (`IO_CLR=0`); the Ethernet and USB shells sit
above the sill, so they are not threaded into a window. The left wall is on
the hood and is solid except for the cooler exhaust slots.

- **Bulkhead** Y from the Ethernet front face (`BULK_FRONT`, 8.3 mm) to the
  same inset at the rear (`BULK_BACK`). The port sill follows the Pi
  underside (`PI_BOT_Z` 9.48). The SMA hole cannot move down: it is already
  1.75 mm above the plate top. A Ø10.3 mm washer reaches Z 13.15, above
  that sill, so the bulkhead aft of the USB sockets stays at
  `SMA_BULK_TOP` 16.55 mm. That leaves 1.4 mm above the washer after the
  2 mm top half-lap. ≥6 mm of wall remains behind the hole for the nut.
- **Hood right side:** full-height corner legs about 8 mm long, a band above
  the shells (`PORT_TOP`), and a wall down onto the aft SMA lip aft of USB2.
  The 1.3 mm between the corner boss and the Ethernet is the vertical half-lap
  (about 0.7 mm of engagement after `LAP_CLEAR`).
- **Other walls** drop a skirt into a 1.2 mm groove in the plate. The groove
  stops 8 mm from each corner so it stays clear of the lid-screw pads and
  counterbores.
- **Screws:** HAT screws enter the Pi-post inserts from above. Lid screws
  sit in the bottom counterbores, flush with the Dual-Lock face. The hood
  comes off after the box is lifted off the panel.
- **Pi USB-C** is a 13.0 × 9.0 mm window at `(20.2, 12.7)`, with a pilaster
  that brings the hood to 0.3 mm off the board and a sill chamfer so the
  hood can slide down over the jack. The window follows the lowered Pi
  deck. The old X1200 charge window, left-wall button recess, and LED
  openings are gone.

## Print and fit checks for Eric

- Heat-set the four Pi-post inserts (pilot Ø3.17 × 4.48) and confirm an
  M2.5×25 from the HAT top reaches the insert through the NVMe board, the
  16 mm spacers, and the Pi.
- Confirm the four M2.5 pan-head lid screws sit flush in the Ø5.6 × 2.3
  counterbores and still bite the hood inserts. Reprint the hood: the
  corner walls are pocketed for the plate pads, and the bosses start on
  those pads.
- Confirm the official Pi USB-C supply plug seats through the 13 × 9 mm
  window with the hood on.
- Confirm the SMA nut still lands on the aft bulkhead, which stays taller
  than the port sill.
- Hood prints lid-down; outer face on the bed. Print height is 52.6 mm
  (skirts start above the bed plane). Fits the M5C.
- Confirm the SMA washer still lands on the aft bulkhead, which is now
  taller than the port sill.
- OLED pocket still assumes 1.6 mm FR4.
- Seat the PBS110D in the hex recess from inside, omit the washer, and
  tighten the nut from the outside. Confirm the collar AF, 5 mm thread,
  and nut thickness.
- Confirm the IMU still clears 6.48 mm posts on the underside.
- Heat-set the two BMP581 inserts from inside the hood. Plug Qwiic with
  the hood off, then close. Confirm the board clears the GPS/IMU and the
  lid when the hood drops on.
- Hood still prints lid-down. BMP581 posts are horizontal in that
  orientation and have ribs toward the lid.

## v4 / v3 notes that still apply

- The stack is assembled on the Pi posts: HAT screws come down from the
  top into the post inserts. There are no Pi screws from below.
- The lid grille sits above the HAT; fan air comes through the lid, around
  the HAT edges, into the cooler; exhaust via left-wall slots at cooler
  level and the (large, open) I/O window.
- microSD access dropped (NVMe boot).
- `STACK_HEADROOM=2.5` absorbs the ~1 mm bench-vs-sum disagreement on the
  HAT/IDC stack.
