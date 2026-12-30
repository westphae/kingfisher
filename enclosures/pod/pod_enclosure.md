# `wing_pod_v3.py` — wing air-data pod (clamshell)

Parametric CadQuery model of the under-wing air-data pod. **v3** is a complete
redesign of the v2 shell; see "Why v3" below for what actually went wrong.

**Non-negotiables:** see [`REQUIREMENTS.md`](REQUIREMENTS.md). After every
geometry change, regenerate and run the validator (must exit 0):

```bash
cd enclosures/pod && uv run --project .. python wing_pod_v3.py
cd enclosures/pod && uv run --project .. python validate_pod.py
```

## Why v3

v2 built the outer mold line as `mid ∪ nose ∪ tail ∪ panel-pad` — four solids
fused by boolean. Two classes of defect followed from that:

- **The +Y service panel was an open hole.** `PANEL_Y` was set flush to the
  construction ellipse at the *bottom* of the rocker cut (z=59.5) while the pad
  spanned z=57.5…74.5, where the ellipse had receded to y=33.4 — so an 18 mm
  slab sat up to 6 mm proud of the skin. Worse, the pad used the **same** x/z
  rectangle for the outer body and the inner cavity, so `outer.cut(inner)` left
  its perimeter with zero wall: an ~80 × 3.5 mm slot into the electronics bay
  under the flat top, plus open slots at both X ends. The old seal check missed
  it because its leak grid only sampled six z levels near the bottom fairing.
- **The shape was a brick.** 216 mm long with a 28 mm nose and a **12 mm** tail
  on a 52 × 77 section: fineness ~3.4 and a ~3500 mm² near-flat base.
  `BOTTOM_EDGE_R` was disabled outright because a post-hoc fillet would not fuse
  with the ogives, and both fairings had been trimmed to satisfy an unstated
  bed-diagonal budget.

v3 makes both impossible rather than fixed:

- The whole OML is **one loft over one parametric section family**
  (`section_wire`). Nose, midbody and boattail are stations of that family, and
  the inner cavity is the *same call* with `inset=WALL`. A footprint mismatch
  like the v2 pad cannot be expressed. Junction steps cannot occur, so the tips
  now sit on the seam and `BOTTOM_EDGE_R` is section-native.
- The service cluster moved to the **aft face**, on a bolted, gasketed plate.
  Nothing pierces the +Y skin except the static array, so there is no local pad
  to come adrift — and the cuts sit in the base wake, the lowest-pressure and
  lowest-impingement surface on the body.
- The bed constraint is now **P0**, stated with its arithmetic, instead of being
  paid for silently out of the tail.

## Shape

~**235 × 52 × 61 mm**. Flat top (wing-fairing mate, full length aft of the
nose), flat bottom forward, radiused bottom edges, rounded-rectangle sections
that degenerate to a circle at the nose mouth.

| Station | x | |
|---|---|---|
| Nose fairing | 0 → 52 | mouth on the SUN Ø10.65 barrel, grows to full section |
| Midbody | 52 → 165 | constant; boards, battery, static bay |
| Boattail | 165 → 235 | upswept bottom + tapered sides |
| Base | 235 | 37 × 52, carries `tail_panel.stl` |

Measured: fineness **3.71** (D_eq 62.7 mm), nose 0.82 D, boattail 1.11 D, max
boattail surface angle **10.9°**, base/frontal **0.61**.

Fineness is payload-limited, not shape-limited: `OUTER_H` is set by the
battery pocket and `OUTER_W` by the board land. Base/frontal **0.70** is the
honest price of an aft-facing service panel. The long, gentle boattail is
what keeps base pressure recovered.

## Coordinate system

Origin at the outer nose tip on the seam / bottom. **+X aft**, **+Y right**,
**+Z up** (flat top at `OUTER_H`). Split plane is **Y = 0**.

Print STLs drop on the bed as-exported — **outer skin down, rotated 45°, and
centred on the bed at (110, 110)**. No slicer rotation *or repositioning*: a
corner-parked part puts its skirt/brim at negative coordinates and the slicer
rejects the job. The `.step` files carry the same print orientation as the
`.stl` (v2 kept STEPs in model orientation; v3 does not).

## Exports

| File | Role |
|------|------|
| `pod_shell.stl` / `.step` | Deep half: SUN cradle, battery, aft rim, drain. Carries the flange inserts. |
| `pod_tray.stl` / `.step` | Flat half: the board land. Through-drilled — screw heads counterbore into this flank. |
| `tail_panel.stl` / `.step` | Aft service plate: rocker, USB, two LED holders |
| `static_bay.stl` / `.step` | Isolated BMP plenum — a cup that seals to the wall land |
| `pm_cover.stl` / `.step` | Open frame that clamps the Pro Micro into the bay's pocket (no OEM holes) |
| `pod_assembly.step` | Assembled + SUN-B placeholder |
| `pod_v3_*_layout.png` | **Assembly sheet** — looking down −Y into the open right half: pod outline, every insert boss, board positions, and the hose/harness routes |
| `pod_v3_*.png` | Other QC previews (profile/sections, interior, aft panel) — unique name per revision |

## Interior, nose → aft

1. **SUN-B cradle** on the centreline, protruding 45 mm (see below).
2. **Midbody**, boards in four columns on the +Y wall land, two rows in Z where
   the pair fits the 56 mm interior:

   | Column | x | Lower row | Upper row |
   |---|---|---|---|
      | A | 44 → 74 | MMC5983 (z 12.40) | MS4525 (z 32) |
      | B | 90 → 116 | — | Qwiic Boost (z 20) |
      | C | ~124 → 154 | static bay cup: BMP581 press-fit, sensor→ports (z 17.8); **Pro Micro centered on the cup back, equal overhang fore and aft** | |
      | D | 163 → 196 | Battery Babysitter (z 12) | |

   The bottom-rail screws stay at x=62.0 and x=88.5. The MMC5983 is raised
   to z=12.40 so the PCB clears the Ø7 boss at x=62 by 2.60 mm. That boss
   reaches z=9.80.

   Re-packed for print-4 against measured **envelopes** rather than outlines
   (I6′), which moved almost every board:

   - **Column A swapped rows.** The MS4525 is the only board deep enough in Y
     to foul the SUN's brass, so it goes *above* the barrel; the MMC5983 is
     short enough to tuck under it.
   - **Column B starts at 86, not 71.** The SUN's aft shoulder bulkhead is a
     full-height plate at x 79.0…82.5 — `_cradle_plate` boxes it over the whole
     height because its Y band never reaches the outer wall, so top and bottom
     skin are its only attachment. Nothing may straddle it, and no board is
     shallow enough in Y to pass over it: the shallowest, the Pro Micro, clears
     its top by 0.2 mm, which is not a clearance worth designing to.
   - **Column B also swapped rows.** The Boost's upper mounting pair lands
     above the top flange rail, outside the insert-reach band, so those two
     become nubs (I9) and the board is free to sit high; the Pro Micro cannot,
     because its tray rim hangs 3.6 mm below the board.
   - **Columns C and D moved aft** to clear the Pro Micro tray's forward ear
     and, in D's case, because the Babysitter's USB-B pigtail reserve came down
     from 50 mm to 25 — you confirmed the cable will bend around what is in the
     way. At 25 the Babysitter's envelope ends at x 225.3 against a tail rim at
     227; at 50 it did not fit the pod at all.

   About **40 cm³ of the bowl is now reserved for the pitot/static tubing**,
   boxed as the hull of the SUN's barbs and the MS4525's fore ports inflated by
   3 × tube OD for the bend. Nothing modelled that space before, so it read as
   free and would have been packed; silicone of this size will not turn inside
   about 3 OD, and a kinked static line reads as a pressure error rather than
   as a fit problem.

   Battery slab **68.5 × 5.9 × 49.3, laid down**, on the seam at x 85 → 155.5,
   measured 2026-08-18 ([`BATTERY_CALIPERS.md`](BATTERY_CALIPERS.md)), leads on
   the **aft** edge — the only edge with more than 2.5 mm of clearance. The
   thickness across the flats sets `OUTER_H` and therefore, via P0, the length
   too; it is left with 1.7 mm of spare rather than sized to the measurement,
   because pouch cells swell.
3. **Boattail** — empty taper, drain at its forward end, service plate at the base.

The **static bay is a separate cup** (`static_bay.stl`), not walls moulded into
the right half. The half provides a flat sealing land, four M2.5 land inserts on
±Z tabs clear of the board, and the static port array. The BMP581 mounts
**inside the cup on the bench** (inserts in the cup floor, sensor toward the
static ports); both Qwiic cables are mated outside the cup, the board is
lowered so the plugs slide down the mouth slots, the slots are packed with
foam and RTV, then the finished bay bolts to the land on foam/RTV. Mounting the BMP on the open tray wall and lowering the
cup over live plugs is how a gland edge shears a connector. Integral walls plus
a service window also fail — the window has to pass a heat-set iron yet leave a
sealing frame, and at a 25.4 mm board it did neither.

The **Pro Micro** has no OEM mounting holes, so location and clamping are
separate jobs — three earlier parts failed by asking one to do both.

It drops into a **pocket on the static bay's back face**, with 0.55 mm
clearance per side around the full 33.51 × 17.70 mm board. The cup itself is a
light press on the BMP581 (0.4 mm around the PCB), not stretched to the Pro
Micro: that board is 33.51 mm long and the BMP is 25.31, and sizing the plenum
to the longer board buried the Qwiic plugs inside the fore and aft walls. The
Pro Micro is centered on the bay, so the tray overhangs the same amount fore
and aft. A lip along the bay's upper edge hooks the PCB so the board cannot
lift off — it has no mounting holes. End walls take the fore/aft slip, with a 14 mm notch
in the aft one so a thick USB-C plug passes; side ridges sit only at the fore
corners, because the long edges carry soldered castellated-pad wires and the
fore corners are the only clear PCB on the board.

`pm_cover.stl` only has to push down. Its forward edge is the board's fore
edge, so it overhangs the bay by the same amount the board does and no further.
It is an open frame — a ring
standing off the board's outline, carrying four ears that bolt to the bay and three
hold-downs: two 2 × 2 nubs flush into the fore corners on bare PCB, and one
4 × 2 standoff bearing on the **USB-C shell**, because the status LEDs run to
within 0.5 mm of both aft corners and leave no bare copper there. Nothing sits
over the middle: the Qwiic is mid-face and wires leave both long edges, so no
roof opening could be correct.

The ring's height is set by the tallest thing it passes over, not by the boss
depth. At the boss-derived height its inner face sat 1.5 mm *inside* the USB-C
shell, so the aft brace's post was buried in the ring's own thickness and the
ring itself bore on the connector, holding the cover 1.6 mm off its bosses.

The **static bay cup** has **two gland slots, in its fore and aft walls**,
facing the BMP581's two Qwiic connectors. Each slot is 8.4 mm wide and runs
from the cable height through the cup mouth, so both cables can be mated
outside the cup and the board lowered straight onto its posts. A closed hole
left a lip under the mouth, and that lip is what bent a BMP581 pin. After
the board is seated, each slot is packed with closed-cell foam and sealed
with RTV on the outside. The foam compresses against the tray land, so the
cup-to-tray gasket still closes. Two slots are twice the leak path of one
closed hole and are worth checking if the static readings look suspect.

## Pitot mount (ESA SUN-B)

**The cradle is split, and `sun_clamp.stl` is the cap.** Inverting the
clamshell moved the whole cradle into the bowl, and with it a problem nothing
checked: the bores are full circles, so the bowl wrapped the barrel through
360° and the SUN was captured. It could not drop in laterally, and it could not
slide in from the nose either — the barbs stand up off the barrel and the nose
bulkhead sits forward of the barb bay, so they had nothing to pass through. The
cradle is now cut open toward the seam over x 3.8…82.5, leaving a saddle; the
cap is exactly the material that cut removed, so cap and saddle share the bore
they came from and the brass is gripped on its own features rather than on a
printed guess. Four M2.5 hold it down — fore and aft on the two shoulder
bulkheads, either side of the bore in Z. The obvious geometry, ears at
z = axis ± (R_outer + 4), does not work: the lower ear lands at z = 6.8 against
an insert-reach band that starts at 10.5.


Calipers: [`SUN_B_CALIPERS.md`](SUN_B_CALIPERS.md).

v3 protrudes **45 mm** and clamps the **Ø11.76 threaded band** — the feature ESA
put there for mounting — instead of v2's 21.25 mm on the Ø8.93 shoulder:

- Nose mouth sits on the Ø10.65 smooth barrel, with ≥1.5 mm of PETG at the lip
  (print-1: a 0.7 mm lip tore off the left half).
- The nose bulkhead bore is Ø13.45 so the printed hole does not bind. The
  mouth ahead of the bulkhead is Ø14.05. That bore also passes the Ø11.76
  thread, so the Ø10.65 → Ø11.76 step is not a positive stop. The aft boss
  locates the SUN; the split clamp holds it. The CAD mouth is circular; a
  printed hole that measures oblong is a print artifact.
- Integral split clamp on the thread, x 7.25 → 32.6.
- Aft blind recess (Ø6.03 × 7.06) on a locating boss **4.56 mm** long, so ≥2.5 mm
  of the cup stays unused (print-1: a boss ~2 mm too long held the SUN off its
  stops).
- Barbs **up** (ESA water tip) at x 40 / 55 / 69, tips at z 39.9 with ~17 mm of
  headroom to the interior ceiling for the 6 mm hose to turn aft.

This is what pays for the boattail: it moves the SUN aft face from x=103 to
x=79, and the freed 24 mm goes into the tail.

## Pneumatics

| Line | Source | Destination |
|------|--------|-------------|
| Total | SUN-B **aft** barb | 6 mm hose → COTS reducer → MS4525 `+` |
| Static (airspeed) | SUN-B **middle** barb | 6 mm hose → COTS reducer → MS4525 `−` |
| TE | SUN-B **forward** barb | Capped / unused (Prandtl) |
| Static (baro) | Pod multi-hole side array at **59 % of body length** | Isolated BMP581 bay only |

## Aft service panel (L6)

| Role | P/N | Cut | Notes |
|------|-----|-----|-------|
| Switch | SparkFun COM-08837 (E-Switch R1966A) | 19.8 × 13.0 snap-in | Plate is 3.0 mm — the 2.0–3.0 mm band on the R1966A drawing, no rebate. SPST to **JP12 (SYSOFF)** + GND; leave onboard S1 OFF |
| USB | SparkFun CAB-15464 | 10.5 × 7.5 window + M3 Ø3.3 at 17 mm | Pigtail to the Babysitter; RTV under the flange; nuts behind the plate |
| LEDs | 5 mm chrome ABS holders | 2 × Ø8.2 | **red** = VOUT (pod powered), **blue** = `!CHG!` after lifting R9 |

Stacked in Z on the base: rocker high, USB centre, LEDs low. All four
plate screws are M2.5 into inserts in the **shell** — an insert boss runs
along X and would straddle the seam near y=0, so they sit at y ≤ −5.5.

### Babysitter wiring (PRT-13777)

The onboard slide switch is **S1**: pole `P` = SYSOFF, throw `S` = GND. ON pulls
SYSOFF to ground. OFF lets it float high (BQ24075 disconnects the battery from
the load). **USB still powers VOUT with the switch OFF** (power-path), and
charging requires the switch ON. There is no 0.1″ "EXT SW" header; there *is* an
unsilkscreened PTH **JP12** on SYSOFF.

Onboard LEDs (both anodes on VOUT): **D1** blue = `!CHG!` via R9; **D2** red =
`!PGOOD!` via R10 / SJ5 — that is *valid USB/VIN*, not "battery supplying the
load". So the remote red "pod powered" LED is VOUT → resistor → LED → GND, not
a parallel of D2.

## Drain (L8)

Labyrinth at the aft end of the flat bottom, the low point of the cavity, clear
of the battery and the flange rails: cavity → floor-level slot in the aft end
wall → 8 mm channel → down through the skin. No straight path from freestream
to interior, so it sheds condensate and equalises pressure without acting as a
ram-air inlet.

## Deferred

- **Pod↔wing fairing latch** and the inspection-plate mount. The flat top deck
  is the mate for a separate printed fairing; nothing about it is in this script.
- **U.FL antenna** grommet — PCB antenna is fine for early RF testing.
- `MS_TUBE_OD = 3.5` is still marked `(VERIFY)`.

## Archive

`wing_pod_v2.py` (and `../KingfisherPod.zip` for the v1 insert-style tray) are
superseded. Do not evolve them; tune v3 params instead.
