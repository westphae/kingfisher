# Wing pod — print and build guide

This is the bench sheet for the v3 wing pod. Print the six PETG parts, heat-set
every insert, solder the leads on the bench, then assemble in the order below.
Do not skip the bench checks in section 10 before you close the shell.

Companion sheets, if you need a measurement: [`BOARD_CALIPERS.md`](BOARD_CALIPERS.md),
[`BATTERY_CALIPERS.md`](BATTERY_CALIPERS.md), [`SUN_B_CALIPERS.md`](SUN_B_CALIPERS.md).
Slicer numbers also live in [`PRINT_RECIPE.md`](PRINT_RECIPE.md). Panel pad
detail is repeated in [`TAIL_PANEL_WIRING.md`](TAIL_PANEL_WIRING.md).

Coordinate reminder: **+X aft** (nose at x = 0), **+Y** toward the board plate,
**+Z up**. The seam is Y = 0. The deep half is `pod_shell` (bowl, −Y). The
board half is `pod_tray` (+Y).

```
 nose                                                              tail
  |-- SUN-B --|-- MS4525 / MAG --|-- Boost --|-- cup + ESP32 --|-- Baby --| panel
  x=0        44                 90          122               163        235
             bowl holds SUN, battery, drain
             tray holds MS4525, MAG, Boost, Babysitter, static holes
```

The Boost sits **forward** of the static cup. The Babysitter sits **aft** of
the cup. The electrical chain is not a single nose-to-tail run. Section 8 is
the wiring plan.

![Board layout and cable runs](diagrams/pod_layout.svg)

---

## 1. Parts and hardware

### Printed parts (PETG)

| File | What it is |
|------|------------|
| `pod_shell.stl` | Deep bowl: SUN saddle, battery pocket, drain, flange inserts, aft-panel inserts |
| `pod_tray.stl` | Board plate: wall standoffs, static holes, cup-land inserts, flange clearance holes |
| `sun_clamp.stl` | Cap that closes the SUN saddle |
| `static_bay.stl` | Isolated BMP581 cup, with the Pro Micro pocket on its back |
| `pm_cover.stl` | Open frame that holds the Pro Micro down |
| `tail_panel.stl` | Aft plate: rocker, USB, two LED holders |

### Electronics and pneumatics

| Qty | Part | Notes |
|-----|------|--------|
| 1 | SparkFun Pro Micro ESP32-C3 | No mounting holes. USB-C aft. One Qwiic, on the component face. Power enters on the pad marked **VU** |
| 1 | SparkFun Battery Babysitter PRT-13777 | No Qwiic connector. I²C is the four-pin row GND, VPU, SDA, SCL |
| 1 | Holybro MS4525DO carrier | Two holes, barbs forward, JST-GH on the aft edge |
| 1 | SparkFun Qwiic 5V Boost | Four holes, Qwiic fore and aft. Powered from the Qwiic 3.3 V pin. No VIN pad |
| 1 | SparkFun BMP581 Qwiic | Two Qwiic connectors, fore and aft. Sits in the cup, sensor toward the static holes |
| 1 | SparkFun MMC5983MA Qwiic | One Qwiic, on the aft edge. Keepers stop it rotating |
| 1 | 1S LiPo **68.5 × 5.9 × 49.3 mm**, leads on the aft edge | Measured pack. Re-measure a replacement at full charge |
| 1 | ESA SUN-B Prandtl adapter | Barbs up, 45 mm protruding from the nose |
| 1 | SparkFun COM-08837 rocker | E-Switch R1966A, snap-in, 2.0–3.0 mm panel |
| 1 | SparkFun CAB-15464 Micro-B panel cable, 6 inch | Ears 17 mm apart, M3 |
| 2 | 5 mm chrome LED holder + 5 mm LED | One red, one blue. Long lead = anode |
| 2 | 1 kΩ resistor | One per panel LED. Heat-shrink |
| 1 | Qwiic cable, 50 mm | MAG aft → Boost fore |
| 1 | Qwiic cable, 50 mm | Boost aft → BMP fore gland |
| 1 | Qwiic cable, 100 mm | BMP aft gland → Pro Micro Qwiic |
| — | 28–30 AWG silicone wire | Babysitter to Pro Micro, Boost pads to MS4525, panel harness |
| — | 6 mm ID silicone hose | SUN static and pitot barbs |
| — | COTS barb reducer, 6 mm hose → ~3/32″ ID | Then 3/32″ ID silicone onto MS4525 `+` and `−` |
| — | Cap or plug for the SUN forward (TE) barb | Do not tee TE into airspeed |
| — | 3/32″ ID silicone, short | MS4525 ports only |

### Fasteners and inserts

M2.5 heat-set inserts: OD 3.47 mm, length 3.98 mm. Pilot holes are already in
the prints. **Every printed-joint screw goes into a brass insert.** Do not
self-tap PETG.

| Joint | Qty | Screw | Insert lives in |
|-------|-----|--------|-----------------|
| Clamshell, midbody (x ≈ 62…168) | 10 | **M2.5×18** | shell flange. The MMC5983 sits at z=12.40, 2.60 mm above the Ø7 boss at x=62 |
| Clamshell, x ≈ 194.5 | 2 | **M2.5×16** | shell flange |
| Clamshell, x ≈ 221 (boattail) | 2 | **M2.5×14** | shell flange |
| Clamshell / SUN nose, x = 27, z = 35 | 1 | **M2.5×10** | shell flange |
| SUN clamp cap | 4 | **M2.5×8** | shell saddle |
| MS4525, Boost, Babysitter, MMC5983 | 2+4+4+1 = 11 | **M2.5×8** | tray standoffs |
| BMP581 | 2 | **M2.5×6** | cup floor |
| Static bay to tray land | 4 | **M2.5×6** | tray land |
| Pro Micro cover | 4 | **M2.5×6** | cup back bosses |
| Tail panel | 4 | **M2.5×6** | shell aft rim |
| USB ears | 2 | **M3×8** + M3 nut | through the plate (not inserts) |

The nose flange station is only ~7.6 mm thick. An M2.5×18 there will bottom
out. The boattail stations are thinner than the midbody; do not use one length
for every clamshell screw. The station map is in section 11 and in
[`diagrams/clamshell_screws.svg`](diagrams/clamshell_screws.svg).

Insert count: 15 flange + 4 saddle + 11 board + 2 BMP + 4 cup land + 4 cover +
4 tail = **44**.

### Sealant and sundries

| Item | Use |
|------|-----|
| 1.5–1.6 mm silicone O-cord, or a thin RTV film | Tray gasket groove (S2) |
| RTV silicone | USB flange, Qwiic gland slots, cup-to-land gasket backup |
| Closed-cell foam strip | Pack each gland slot above the cable, up to the cup mouth |
| Closed-cell foam tape, ~1 mm | Cup-to-land gasket |
| Heat-shrink, 2–3 mm | LED resistors, solder joints |
| Zip tie or small clamp | TE barb cap if you use a hose stub |

---

## 2. Print settings and orientation

Printer: **AnkerMake M5C**, PETG, 0.4 mm nozzle. STLs already sit on the bed,
centred at (110, 110). **Do not rotate or re-centre them.**

Use a **5 mm brim** and **skirt off** (or one loop at 3 mm). A 5 mm brim plus
the stock 6 mm skirt will not fit: the tray is 11 mm from the bed edge.

| File | On the bed | Supports |
|------|------------|----------|
| `pod_tray.stl` | Outer skin down, cavity up, 45° | On |
| `pod_shell.stl` | Outer skin down, cavity up, 45° | On |
| `tail_panel.stl` | Large face down; counterbores up | Off |
| `static_bay.stl` | Closed cup face down | Off |
| `pm_cover.stl` | Frame face down; posts and ears up | Off |
| `sun_clamp.stl` | Split face down; half-bore up | Off |

Starting PETG recipe: 0.20 mm layers, ≥3 walls, ≥4 top/bottom, 15–25 % infill.
Paint supports out of the static holes, insert pilots, cradle bore, and the
labyrinth drain. The drain is a 2 mm internal passage; if the slicer fills it,
the pod cannot drain.

Print one body half at a time.

---

## 3. After the print

1. Peel supports off the outer skin. Dress the brim line at the parting edge.
2. Chase every hole: flange clearance, insert pilots, static array, USB/LED
   holes, rocker cutout, SUN bores, drain, and both Qwiic glands.
3. Dry-fit one Qwiic plug in each gland slot of the empty cup. A flanged
   JST-SH plug is 7.0 mm wide. The slot is 8.4 mm wide and open to the cup
   mouth. The plug must slide from the mouth down to the seated cable height.
   If it binds, open that slot evenly. Do not force the plug.
4. Check the tray mating face with a straightedge. It is the top surface of
   the print and must be flat for the gasket.
5. Dry-fit the rocker in the 19.8 × 13.0 mm cutout **before** you solder
   anything. If it will not snap in, the hole printed undersize — open it
   evenly to 19.8 mm. Do not force the switch.

### Heat-set inserts

Use a soldering iron with an M2.5 insert tip. Press straight, stop when the
insert is flush, let it cool before loading a screw.

Do **all** of these on the bench, before any board is installed. The four
cover inserts go into the back of the cup **before** the BMP581 goes into the
cup, so the iron never works next to a seated board.

| Where | Iron enters from | Count |
|-------|------------------|-------|
| Shell flange | Open seam, along −Y into the bowl | 15 |
| Shell SUN saddle | Split face of the saddle, along −Y | 4 |
| Tray board standoffs | Open seam, along +Y into the plate | 11 |
| Tray cup land | Open seam, along +Y | 4 |
| Cup floor (BMP) | Open cup mouth, along −Y | 2 |
| Cup back (pm_cover) | Back of the cup, along +Y | 4 |
| Shell aft rim | Outside the tail, along −X | 4 |

Nubs (BMP upper corners, MAG far end) get **no** insert and **no** screw.

---

## 4. Bench soldering, before any board is mounted

Solder these leads while the boards are loose on the bench. After a board is
screwed down, the pads are harder to reach and the iron is next to the rest of
the pod.

Leave each lead about **100 mm** unless the table in section 8 says otherwise.
Tin the wire, then the pad. Heat-shrink the joint.

### 4.1 Pro Micro

Read the silk. The pads you need are labelled **VU**, **3V3**, **GND**,
**SDA**, and **SCL**.

| Lead | Pro Micro pad | Goes to |
|------|---------------|---------|
| Power + | **VU** | Babysitter VOUT + |
| Power − | **GND** | Babysitter VOUT − |
| Gauge pull-up supply | **3V3** | Babysitter **VPU** |
| I²C data | **SDA** | Babysitter **SDA** |
| I²C clock | **SCL** | Babysitter **SCL** |
| I²C ground | a second **GND** | Babysitter **GND** |

**VU** is the power input. It feeds the onboard regulator, and the regulator
input is rated to 5.5 V. Babysitter VOUT is about 3.0–5.5 V, so it belongs on
**VU**. Do not put VOUT on **3V3**. That pad is the regulator output.

**VU** is tied to USB VBUS with no diode. Do not plug a USB-C cable into the
Pro Micro while Babysitter VOUT is connected to **VU**. The two supplies would
be joined. Unplug the Babysitter leads, or leave them unsoldered, before you
flash over USB-C.

The Pro Micro has one Qwiic connector. That connector is the sensor bus. The
Babysitter I²C wires go to the **SDA** and **SCL** pads, which are the same
nets as the Qwiic connector.

### 4.2 Battery Babysitter

Hold the board as it sits in the pod: I²C / VOUT edge forward, USB aft,
battery JST on the top edge, slide switch on the bottom edge. Pad positions
are in section 9 and in [`diagrams/babysitter_pads.svg`](diagrams/babysitter_pads.svg).

1. Leave the slide switch **OFF**, and leave it OFF forever.
2. Lift **R9**, the 180 Ω resistor immediately inboard of the blue **CHG** LED.
3. Solder the rocker lead to **JP12** and a ground lead for the other rocker
   terminal. Section 9 has the pad locations.
4. Solder the red and blue LED leads, each with its 1 kΩ resistor. Section 9.
5. Solder VOUT +, VOUT −, GND, VPU, SDA, and SCL to the Pro Micro leads from
   section 4.1.

### 4.3 Qwiic 5V Boost

The Boost has no VIN pad. It takes 3.3 V from either Qwiic connector and
boosts that to 5 V on the **5V** pad. Leave the **3V3/5V** jumpers at the
default **5 V** position, so the **SDA** and **SCL** pads are 5 V logic.

Solder four leads to the Boost pads marked **5V**, **GND**, **SDA**, and
**SCL**. Those four go to the MS4525. Do not put the MS4525 on the 3.3 V Qwiic
bus. The Holybro board wants 4.75–5.25 V, and its I²C level is not documented
as 3.3 V. The Boost pads are the level-shifted side.

Holybro publishes the JST-GH order as **5V, SCL, SDA, GND**. Confirm that
order on your cable with a meter before you connect it. The MS4525 end can
stay on the JST if you cut the far end off the supplied cable and solder those
four wires to the Boost pads. About 100 mm is enough; the straight span is
38 mm.

### 4.4 Pull-ups

The Pro Micro, BMP581, Boost, MMC5983, and Babysitter can all put pull-ups on
the bus. Leave the Pro Micro I²C jumper intact. If the bus fails the scan in
section 10, cut the I²C jumper on the BMP581, the Boost Qwiic side, and the
MMC5983, one at a time. Leave the Boost **I2C HV** jumper intact so the 5 V
side still has pull-ups. Leave the Babysitter pull-ups intact; they are fed
from **VPU**.

---

## 5. Populate the tail panel (bench)

Looking at the **outside** of the plate, from behind the pod, +Y to your right:

```
                 top
        (screw)        (screw)
     +---------------------------+
     |                           |
     |      COM-08837 rocker     |
     |                           |
     |   (M3)   USB jack   (M3)  |
     |                           |
     |    blue !CHG    red VOUT  |
     |                           |
     +---------------------------+
        (screw)        (screw)
                 bottom
```

Blue LED is the −Y hole, red LED is the +Y hole. Centres from the CAD:
rocker at y −8.5, z 44.85; USB at y −8.5, z 31.6; LEDs at y −14.5 and −2.5,
z 20.75. Screws at y −20 and −8, z 12 and 56.

![Tail panel](diagrams/tail_panel.svg)

1. Snap the rocker in from the outside. Point the right-angle terminals
   **inboard**, into the bowl, not toward the rim.
2. Press each LED into its holder, long lead marked. Fit the holder from the
   outside, jam nut on the inside.
3. Put a thin RTV film under the USB flange. Fasten with M3×8 and nuts behind
   the plate. The supplied M3×14 screws are too long.
4. Leave the panel leads long enough to reach the Babysitter with the plate
   held off the rim. 80 mm past the inside face of the plate is enough for
   that service loop. Destination pads are in section 9.

The plate screws are four M2.5×6 from the outside into the shell rim. Fit them
at close-up, section 11.

---

## 6. Build the static bay (bench)

Do this entirely off the pod. The cup inserts, including the four cover
inserts on the back, are already in from section 3.

The BMP sits 0.40 mm from each end wall. A Qwiic plug is about 5 mm long, so
it cannot be pushed onto a connector after the board is seated. Each gland is
a slot, 8.4 mm wide, open from the cable height through the cup mouth.

![Gland insertion sequence](diagrams/gland_sequence.svg)

1. Hold the BMP581 **outside** the cup, sensor toward the side that will face
   the open mouth. Mate the fore plug and the aft plug. Do not seat the board
   first.
2. Lower the board straight onto the posts, sensor toward the open mouth.
   Each mated plug slides down its slot. The two screw holes are on the
   **bottom** edge. The two plain nubs support the top corners.
3. Screw the BMP down with two M2.5×6.
4. Pack each slot, from the cable up to the mouth, with a strip of closed-cell
   foam. The foam closes the gap the slot leaves in the cup rim.
5. RTV the outside of each slot around its cable. Let it skin. Do not fill
   the plug, and do not bridge the cup flange with a thick RTV bead.

The foam compresses against the tray land when the cup is bolted down, so the
cup-to-tray gasket still closes. The slots are the cable exits, not a second
gasket.

The fore cable will go to the Boost. The aft cable will go to the Pro Micro.
Leave the Pro Micro and `pm_cover` off until the cup is bolted to the tray
(section 7).

---

## 7. Assembly order

Work with the tray cavity-up on the bench, then the bowl, then close.

### 7.1 Tray boards

Screw boards with M2.5×8, component face toward the seam (toward you if the
tray is cavity-up). The Boost already has its MS4525 leads soldered
(section 4.3). The Babysitter already has its harness soldered (section 4.2).

| Order | Board | Screws | Notes |
|-------|--------|--------|--------|
| 1 | MMC5983MA | 1× M2.5×8 in the single hole | Slide it between the keeper rails. Qwiic aft. The board sits at z=12.40, clear of the bottom flange boss at x=62. Do not leave it free to spin — heading depends on it |
| 2 | MS4525DO | 2× M2.5×8 | Barbs forward. This board sits high, above the SUN barrel |
| 3 | Qwiic Boost | 4× M2.5×8 | Qwiic fore and aft. The four MS4525 leads leave the component face |
| 4 | Battery Babysitter | 4× M2.5×8 | I²C/VOUT edge forward, USB aft, battery JST on the top edge, slide switch on the bottom edge |

Leave the Babysitter **slide switch OFF**.

### 7.2 Static bay onto the tray

1. Foam or RTV on the tray land.
2. Set the finished cup on the land, mouth toward the static holes. The fore
   gland faces the Boost. The aft gland faces the Babysitter.
3. Four M2.5×6 through the cup tabs into the land inserts.

### 7.3 Pro Micro

The castellated leads are already soldered (section 4.1).

1. Drop the Pro Micro into the pocket on the back of the cup, USB-C aft, bare
   back on the four pads, component face toward the bowl. The pocket clears
   the full 33.51 × 17.70 mm board by 0.55 mm per side. If it still will not
   drop in, open the pocket evenly. Do not carve only the top lip.
2. Plug the aft BMP Qwiic cable into the Pro Micro Qwiic. The cable comes out
   of the aft gland and around the cup.
3. Fit `pm_cover.stl`. Four M2.5×6 into the cup-back inserts.
4. The two forward fingers bear on bare PCB. The aft finger bears on the USB-C
   shell. That is intentional: the status LEDs leave no bare copper at the aft
   corners.

### 7.4 Bowl: SUN-B and battery

1. Tip the SUN through the nose mouth first, then drop the barrel into the
   saddle, **barbs up**. The aft cup sits on the locating boss. The nose bore
   is a clearance fit; it will not stop the brass by itself.
2. Fit `sun_clamp.stl`. Four M2.5×8 into the saddle inserts.
3. Cap the **forward** barb (TE). Leave it unused.
4. Lay the LiPo in the bowl pocket, **leads aft**. The pocket is in the bowl,
   not on the seam.

### 7.5 Before close

1. Finish every wire and hose in section 8. Tug each plug.
2. Run the bench checks in section 10.
3. Close as in section 11.

---

## 8. Routing every wire, cable, and tube

Keep service loops. Nothing should be taut when the tail plate or a Qwiic plug
has to come off.

Babysitter VOUT feeds the Pro Micro **VU** pad. The Boost has no VIN pad: it
runs from the Qwiic 3.3 V rail. The Boost sits forward of the cup, so the
fore BMP gland faces the Boost and the aft BMP gland faces the Pro Micro.
The chain below matches the boards and the CAD.

```
 LiPo --JST-- Babysitter
                 |  VOUT+ / VOUT-  -->  Pro Micro VU / GND
                 |  VPU            -->  Pro Micro 3V3
                 |  SDA / SCL / GND --> Pro Micro SDA / SCL / GND
 Pro Micro Qwiic --100 mm-- aft gland -- BMP581 -- fore gland --50 mm-- Boost aft Qwiic
 Boost fore Qwiic --50 mm-- MMC5983 aft Qwiic
 Boost 5V / GND / SDA / SCL --wires-- MS4525 JST
```

```
 MAG (x 55-74) --50 mm-- Boost fore
 Boost aft --50 mm-- BMP fore gland (x 122)
 BMP aft gland (x 155) --100 mm, around the cup-- Pro Micro Qwiic
 Babysitter (x 163) --100 mm leads-- Pro Micro pads
 MS4525 JST (x 67) --100 mm-- Boost 5V/GND/SDA/SCL
```

### Connection table

Straight spans are from the CAD connector positions. Buy the suggested length
and trim the route on the bench. Anything marked **check** still needs a look
at the physical parts.

| From | To | Cable | Gland | Suggested length | Span |
|------|----|-------|-------|------------------|------|
| MMC5983 aft Qwiic | Boost fore Qwiic | Qwiic | none | 50 mm | 26 mm |
| Boost aft Qwiic | BMP581 fore Qwiic | Qwiic | fore gland | 50 mm | 7 mm, leave a loop |
| BMP581 aft Qwiic | Pro Micro Qwiic | Qwiic | aft gland | 100 mm | 18 mm straight; the cable goes around the cup |
| Babysitter VOUT + (JP7 pin 1, or the open VOUT + pad) | Pro Micro **VU** | wire | none | 100 mm | 26 mm straight; path goes around the cup |
| Babysitter VOUT − | Pro Micro **GND** | wire | none | 100 mm | same path |
| Babysitter **VPU** | Pro Micro **3V3** | wire | none | 100 mm | same path |
| Babysitter **SDA** | Pro Micro **SDA** | wire | none | 100 mm | same path |
| Babysitter **SCL** | Pro Micro **SCL** | wire | none | 100 mm | same path |
| Babysitter **GND** | Pro Micro **GND** | wire | none | 100 mm | same path |
| Boost **5V** | MS4525 **5V** | wire or cut JST-GH | none | 100 mm | 38 mm |
| Boost **GND** | MS4525 **GND** | wire | none | 100 mm | 38 mm |
| Boost **SDA** | MS4525 **SDA** | wire | none | 100 mm | 38 mm |
| Boost **SCL** | MS4525 **SCL** | wire | none | 100 mm | 38 mm |
| LiPo JST | Babysitter battery JST | pack leads | none | pack leads | 42 mm straight. **Check** the leads reach the JST at x 183, z 45 |
| Panel USB pigtail | Babysitter Micro-B | CAB-15464, 6 inch | none | supplied | leave a loop |
| Panel rocker and LEDs | Babysitter pads in section 9 | wire | none | 80 mm past the plate | **check** |

Port counts: Pro Micro 1 Qwiic, BMP581 2, Boost 2, MMC5983 1, Babysitter 0,
MS4525 0. The chain uses every Qwiic port and does not need a splitter.

### Pneumatics

```
 SUN aft barb    --6 mm hose--> reducer --> 3/32" --> MS4525 +
 SUN middle barb --6 mm hose--> reducer --> 3/32" --> MS4525 −
 SUN forward barb  capped
 Tray static holes ------------------> BMP581 only (sealed cup)
```

![Pneumatic tubing](diagrams/pneumatics.svg)

Barbs stand up from the barrel. Take each 6 mm hose **up**, then aft and
toward the tray, then onto the reducer near the MS4525. Headroom above the
barb tips is about 12.6 mm. A 6 mm ID silicone hose is typically ~9 mm OD, so
the turn is real but tight — do not kink it. Put the reducers close to the
MS4525 so only a short small-bore run sees the sensor.

The BMP does **not** share the SUN static line.

### Where the long runs sit

The Pro Micro’s castellated wires leave both long edges, toward the bowl. The
cover is an open frame so those wires and the Qwiic stay reachable.

The long runs live in the bowl, beside the battery (battery occupies about
y −31.5 to −23.6). Do not trap a wire under the flange rail.

---

## 9. Tail-panel soldering — where each wire lands

Firmware does **not** drive the panel lamps or the rocker. These are Babysitter
hardware connections only. Solder them in section 4, before the board is
mounted.

Hold the Babysitter as it sits in the pod, component face toward you, forward
edge to the left:

![Babysitter pad map](diagrams/babysitter_pads.svg)

```
 top, battery JST
 +----------------------------------+
 |  I2C row                         |  USB
 |  GND VPU SDA SCL                 |
 |                                  |
 |  VOUT+  VOUT-          R9   CHG  |
 |                     JP12         |
 |                     slide switch |
 +----------------------------------+
 bottom
```

Eagle coordinates, millimetres, from the SparkFun v1.0 board file. Origin is
the forward-top corner when the board is drawn as above: +X on that drawing
runs toward the USB, and +Y runs toward the bottom edge.

| Pad | Eagle (x, y) | How to find it |
|-----|--------------|----------------|
| JP12 | (26.67, 22.86) | Single unlabelled hole just inboard of the slide switch. **SYSOFF** is printed on the back beside that hole |
| R9 chip-side pad | (13.97, 26.46) | The R9 pad toward the middle of the board, not the pad toward the blue LED |
| R9 LED-side pad | (13.97, 28.16) | Do not solder the panel lamp here |
| VOUT + | (22.38, 3.62) | JP7 pin 1, the screw-terminal pad nearer the middle. Silk **V OUT** + |
| VOUT − | (25.88, 3.62) | JP7 pin 2. Same ground as I²C GND |
| I²C GND, VPU, SDA, SCL | (7.62, 1.27) and the next three holes on 2.54 mm pitch | Forward edge |
| Blue CHG LED | (13.97, 31.12) | Onboard lamp, USB end |

VOUT + and − also appear on the 0.1 inch header and the JST footprint. Solder
to whichever of those is free. **Check** which footprint you left open.

### Rocker

| Panel | Goes to | Find it |
|-------|---------|---------|
| One terminal | Babysitter **JP12** | Single hole inboard of the slide switch |
| Other terminal | **GND** | VOUT −, or I²C GND |

Leave the Babysitter slide switch **OFF**. If it is ON, SYSOFF is already
grounded and the rocker does nothing.

Rocker ON grounds SYSOFF: battery feeds VOUT, charging allowed.
Rocker OFF: battery disconnected from VOUT, charging stopped.
USB still powers VOUT with the rocker off. Charging needs the rocker on.

### Red LED — pod powered

| From | Through | To |
|------|---------|-----|
| VOUT + | 1 kΩ | LED long lead (anode) |
| LED short lead (cathode) | — | VOUT − / GND |

Do **not** parallel the onboard red PWR LED. That lamp is PGOOD (valid USB),
not “pod on”.

### Blue LED — charging

Lift **R9** first. Then:

| From | Through | To |
|------|---------|-----|
| VOUT + | — | LED long lead (anode) |
| LED short lead (cathode) | 1 kΩ | The R9 pad toward the **middle** of the board (the pad that went to the chip, not the pad that went to the blue LED) |

Do not solder to the blue LED’s cathode. That node is the LED side of R9.

With the rocker off and USB in, the blue lamp can still glow even though the
cell is not charging. SparkFun documents the same behaviour on the onboard LED.

### USB

CAB-15464 Micro-B plug → Babysitter onboard Micro-B. Charge only.

### Still needs a physical check

These points were checked on the SparkFun schematic and board file, and on
the published Pro Micro, Boost, and Holybro pinouts. They were not checked on
your soldered harness:

- Which VOUT footprint you will actually solder.
- COM-08837 terminal numbering is 1 / 1a on the E-Switch drawing. Confirm with
  a meter which pair closes when the rocker is ON before you solder.
- LED holder polarity is mechanical; confirm the long lead is the anode on
  the LEDs you bought.
- Holybro JST-GH order **5V, SCL, SDA, GND**, confirmed with a meter.
- Boost pad order on the silk of the board in your hand: **GND, 3V3, SDA,
  SCL, 5V, SHDN**.
- Pro Micro silk **VU**, **3V3**, **GND**, **SDA**, **SCL**.
- Whether the Pro Micro stays up when Babysitter VOUT is near 3.0 V. The
  regulator needs some headroom above 3.3 V. If the pod browns out before the
  cell is empty, that is a power-path limit, not a wiring swap.
- Pack leads reach the Babysitter JST.

---

## 10. Bench checks before close-up

Do these with the halves still open.

1. **SUN** — 45 mm out of the nose, barbs up, aft cup on the boss, clamp snug,
   TE capped. Brass does not rock.
2. **Battery** — sits in the pocket, leads aft, no pinch on the flange. Leads
   reach the Babysitter JST.
3. **Boards** — every screw in an insert, MAG between its keepers, BMP sensor
   facing the static holes, Pro Micro captured by the cover.
4. **Hoses** — pitot to MS4525 `+`, SUN static to MS4525 `−`, no kink, TE
   capped. BMP sees only the side holes.
5. **Qwiic** — every plug fully home. Tug test. Fore gland cable goes to the
   Boost. Aft gland cable goes to the Pro Micro.
6. **Power** — slide switch OFF. Rocker OFF: VOUT dead on battery, Pro Micro
   dark. Rocker ON: VOUT up, Pro Micro **3V3** up. USB in, rocker OFF: VOUT
   still up.
7. **Boost** — with the Pro Micro powered, the Boost **5V** pad is near 5 V
   and the MS4525 power lamp is on. The Boost itself is fed from the Qwiic
   cable, not from a VIN wire.
8. **I²C** — BMP581 at 0x47, MMC5983 at 0x30, MS4525 at 0x28, BQ27441 at 0x55.
   A LiPo must be plugged in for the gauge to answer.
9. **Red LED** — on whenever VOUT is up.
10. **Blue LED** — on while charging, off when charge finishes. If it never
    lights, R9 is still in circuit or the chip-side pad was missed.
11. **USB panel jack** — charges the Babysitter.
12. **Drain** — look through the bottom hole; the channel must be open, and a
    straight pin must hit the roof, not the cavity.
13. **Static holes** — blow gently at the side array; the cup should hold
    pressure for a moment if the gland slots, foam, and gasket are sealed. Do not blow
    hard into the BMP.

---

## 11. Seal and close

![Clamshell screw lengths](diagrams/clamshell_screws.svg)

| x (mm) | z (mm) | Screw |
|--------|--------|-------|
| 27.0 | 35.0 | M2.5×10 |
| 62.0, 88.5, 115.0, 141.5, 168.0 | 54.7 and 6.3 | M2.5×18 |
| 194.5 | 54.7 and 8.1 | M2.5×16 |
| 221.0 | 54.7 and 11.5 | M2.5×14 |

1. O-cord in the tray groove, joints cut square. Or a thin RTV film on the
   flange — not both so thick that the halves cannot meet.
2. Close the halves. Fit the clamshell screws from the **outside of the
   tray**, in the lengths above. Snug, do not crush PETG.
3. Fit the populated tail panel, four M2.5×6. Confirm the USB nuts and LED jam
   nuts still clear the rim.
4. Wipe RTV around the USB flange if you have not already.
5. Leave the drain open. Do not seal the static holes.

The pod is not a submarine. The design keeps rain and spray out of the
electronics and keeps the BMP in its own plenum. Fly it, then open it and look
for water in the bowl and in the cup.

---

## 12. Decisions left as they are

These are real, and they are **not** changed in this revision:

- **Nose stop.** The nose bore is 1.40 mm radial (mouth Ø14.05, bulkhead
  Ø13.45) after the printed v3 hole was still tight. That bore also passes
  the threaded band, so the SUN is located by the aft boss and held by the
  clamp. If you want the Ø10.65→Ø11.76 shoulder to stop the SUN again, the
  nose bore has to shrink, and print-1 already showed a tight nose bore jams.
  The CAD mouth is circular. If the printed hole is oblong, chase it round;
  do not scale the STL.
- **Static port station.** The array sits at 59 % of body length. The written
  band is 40–60 %. Moving the bay forward is a layout change, not a print fix.
- **Cable lengths** in section 8 are suggested from the CAD spans. The caliper
  sheets do not record the cables you will buy. Confirm each run on the bench.

If a printed hole is tight, open that hole. Do not scale the STL.
