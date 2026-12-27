# Wing pod — print and build guide

This is the bench sheet for the v3 wing pod. Print the six PETG parts, heat-set
the inserts, then assemble in the order below. Do not skip the bench checks
before you close the shell.

Companion sheets, if you need a measurement: [`BOARD_CALIPERS.md`](BOARD_CALIPERS.md),
[`BATTERY_CALIPERS.md`](BATTERY_CALIPERS.md), [`SUN_B_CALIPERS.md`](SUN_B_CALIPERS.md).
Slicer numbers also live in [`PRINT_RECIPE.md`](PRINT_RECIPE.md).

Coordinate reminder: **+X aft** (nose at x = 0), **+Y** toward the board plate,
**+Z up**. The seam is Y = 0. The deep half is `pod_shell` (bowl, −Y). The
board half is `pod_tray` (+Y).

```
 nose                                                         tail
  |---- SUN-B ----|-- boards on tray --|-- bay+ESP32 --|-- Baby --| panel
  x=0            79                  124             163        235
                 bowl holds SUN, battery, drain
                 tray holds MS4525, MAG, Boost, Babysitter, static holes
```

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
| 1 | SparkFun Pro Micro ESP32-C3 | No mounting holes. USB-C aft. Solder castellated wires **before** it goes in the pocket |
| 1 | SparkFun Battery Babysitter PRT-13777 | Charge via onboard Micro-B |
| 1 | Holybro MS4525DO carrier | Two holes, barbs forward |
| 1 | SparkFun Qwiic 5V Boost | Four holes, Qwiic fore and aft |
| 1 | SparkFun BMP581 Qwiic | Two holes on one edge; sits in the cup, sensor toward the static holes |
| 1 | SparkFun MMC5983MA Qwiic | One hole; keepers stop it rotating |
| 1 | 1S LiPo **68.5 × 5.9 × 49.3 mm**, leads on the aft edge | Measured pack. Re-measure a replacement at full charge |
| 1 | ESA SUN-B Prandtl adapter | Barbs up, 45 mm protruding from the nose |
| 1 | SparkFun COM-08837 rocker | E-Switch R1966A, snap-in, 2.0–3.0 mm panel |
| 1 | SparkFun CAB-15464 Micro-B panel cable, 6 inch | Ears 17 mm apart, M3 |
| 2 | 5 mm chrome LED holder + 5 mm LED | One red, one blue. Long lead = anode |
| 2 | 1 kΩ resistor | One per panel LED. Heat-shrink |
| — | Qwiic cables, 50 mm and 100 mm | BMP→Pro Micro, MAG→Boost, Boost→BMP or daisy chain as wired |
| — | 6 mm ID silicone hose | SUN static and pitot barbs |
| — | COTS barb reducer, 6 mm hose → ~3/32″ ID | Then 3/32″ ID silicone onto MS4525 `+` and `−` |
| — | Cap or plug for the SUN forward (TE) barb | Do not tee TE into airspeed |
| — | 3/32″ ID silicone, short | MS4525 ports only |

Power wiring of the boards themselves (Qwiic chain, Boost 5 V to MS4525, Baby
VOUT to Boost VIN, VPU to 3.3 V) is the existing pod harness. This guide covers
where those runs go inside the printed pod.

### Fasteners and inserts

M2.5 heat-set inserts: OD 3.47 mm, length 3.98 mm. Pilot holes are already in
the prints. **Every printed-joint screw goes into a brass insert.** Do not
self-tap PETG.

| Joint | Qty | Screw | Insert lives in |
|-------|-----|--------|-----------------|
| Clamshell, midbody (x ≈ 62…168) | 10 | **M2.5×18** | shell flange |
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
for every clamshell screw.

Insert count: 15 flange + 4 saddle + 11 board + 2 BMP + 4 cup land + 4 cover +
4 tail = **44**.

### Sealant and sundries

| Item | Use |
|------|-----|
| 1.5–1.6 mm silicone O-cord, or a thin RTV film | Tray gasket groove (S2) |
| RTV silicone | USB flange, Qwiic glands, cup-to-land gasket backup |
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
   holes, rocker cutout, SUN bores, drain.
3. Check the tray mating face with a straightedge. It is the top surface of
   the print and must be flat for the gasket.
4. Dry-fit the rocker in the 19.8 × 13.0 mm cutout **before** you solder
   anything. If it will not snap in, the hole printed undersize — open it
   evenly to 19.8 mm. Do not force the switch.

### Heat-set inserts

Use a soldering iron with an M2.5 insert tip. Press straight, stop when the
insert is flush, let it cool before loading a screw.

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

Do the cup inserts on the bench, before the cup goes anywhere near the tray.

---

## 4. Populate the tail panel (bench)

Looking at the **outside** of the plate, nose of the pod away from you, +Y to
your right:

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

Blue LED is the −Y hole, red LED is the +Y hole.

1. Snap the rocker in from the outside. Point the right-angle terminals
   **inboard**, into the bowl, not toward the rim.
2. Press each LED into its holder, long lead marked. Fit the holder from the
   outside, jam nut on the inside.
3. Put a thin RTV film under the USB flange. Fasten with M3×8 and nuts behind
   the plate. The supplied M3×14 screws are too long.
4. Solder the panel harness now, or leave flying leads with a service loop of
   at least 40 mm so the plate can come off later. Destination pads are in
   section 8.

The plate screws are four M2.5×6 from the outside into the shell rim.

---

## 5. Build the static bay (bench)

Do this entirely off the pod.

1. Heat-set the two BMP inserts in the cup floor, iron through the open mouth.
2. Set the BMP581 on the posts, **sensor toward the open mouth** (that face
   will point at the tray’s static holes). The two holes are on the **bottom**
   edge. The two plain nubs support the top corners.
3. Screw the BMP down with two M2.5×6.
4. Plug a Qwiic cable into each BMP connector. Pass each cable out through the
   matching gland (fore cable forward, aft cable aft). Do not lower a cup over
   a plugged board — that is how a gland sheared a connector last time.
5. Seal each gland around its cable with RTV. Let it skin.
6. Heat-set the four cover inserts in the bosses on the **back** of the cup.

Leave the Pro Micro and `pm_cover` off until the cup is bolted to the tray
(section 6). You can dry-fit them now if you want.

---

## 6. Assembly order

Work with the tray cavity-up on the bench, then the bowl, then close.

### 6.1 Tray boards

Heat-set first if you have not already. Screw boards with M2.5×8, component
face toward the seam (toward you if the tray is cavity-up).

| Order | Board | Screws | Notes |
|-------|--------|--------|--------|
| 1 | MMC5983MA | 1× M2.5×8 in the single hole | Slide it between the keeper rails. Qwiic aft. Do not leave it free to spin — heading depends on it |
| 2 | MS4525DO | 2× M2.5×8 | Barbs forward. This board sits high, above the SUN barrel |
| 3 | Qwiic Boost | 4× M2.5×8 | Qwiic fore and aft. VIN/VOUT wires leave the component face |
| 4 | Battery Babysitter | 4× M2.5×8 | I²C/VOUT edge forward, USB aft, battery JST on the top edge, slide switch on the bottom edge |

Leave the Babysitter **slide switch OFF** and leave it OFF forever. The panel
rocker is the power switch.

### 6.2 Static bay onto the tray

1. Foam or RTV on the tray land.
2. Set the finished cup on the land, mouth toward the static holes.
3. Four M2.5×6 through the cup tabs into the land inserts.

### 6.3 Pro Micro

Solder the castellated harness **before** the board goes in. Reset and Boot do
not need to be reachable after close-up; flash over USB-C with the tail open,
or before the cover goes on.

1. Drop the Pro Micro into the pocket on the back of the cup, USB-C aft, bare
   back on the four pads.
2. Plug its Qwiic cable.
3. Fit `pm_cover.stl`. Four M2.5×6 into the cup-back inserts.
4. The two forward fingers bear on bare PCB. The aft finger bears on the USB-C
   shell. That is intentional: the status LEDs leave no bare copper at the aft
   corners.

### 6.4 Bowl: SUN-B and battery

1. Heat-set the four saddle inserts if you have not already.
2. Tip the SUN through the nose mouth first, then drop the barrel into the
   saddle, **barbs up**. The aft cup sits on the locating boss. The nose bore
   is a clearance fit; it will not stop the brass by itself.
3. Fit `sun_clamp.stl`. Four M2.5×8 into the saddle inserts.
4. Cap the **forward** barb (TE). Leave it unused.
5. Lay the LiPo in the bowl pocket, **leads aft**. The pocket is in the bowl,
   not on the seam.

### 6.5 Close

1. Finish every wire and hose in section 7. Tug each plug.
2. Run the bench checks in section 8.
3. Lay O-cord in the tray groove, or wipe a thin RTV film on the flange.
4. Bring the halves together. Fit clamshell screws from the **outside of the
   tray**, using the lengths in the fastener table. Snug, do not crush PETG.
5. Fit the populated tail panel, four M2.5×6.

---

## 7. Routing every wire, cable, and tube

Keep service loops. Nothing should be taut when the tail plate or a Qwiic plug
has to come off.

### Pneumatics

```
 SUN aft barb    --6 mm hose--> reducer --> 3/32" --> MS4525 +
 SUN middle barb --6 mm hose--> reducer --> 3/32" --> MS4525 −
 SUN forward barb  capped
 Tray static holes ------------------> BMP581 only (sealed cup)
```

Barbs stand up from the barrel. Take each 6 mm hose **up**, then aft and
toward the tray, then onto the reducer near the MS4525. Headroom above the
barb tips is about 12.6 mm. A 6 mm ID silicone hose is typically ~9 mm OD, so
the turn is real but tight — do not kink it. Put the reducers close to the
MS4525 so only a short small-bore run sees the sensor.

The BMP does **not** share the SUN static line.

### Qwiic and power

Typical chain:

```
 Pro Micro Qwiic --> BMP581 (through the cup glands) --> Boost --> MMC5983
                                                      \-> MS4525 JST (I²C)
 Baby VOUT --> Boost VIN
 Baby I²C  --> same bus (SDA/SCL)
 Baby VPU  --> 3.3 V
 LiPo JST  --> Baby battery JST
```

| Run | Path |
|-----|------|
| BMP fore Qwiic | Out the fore gland, around the cup, to the Pro Micro Qwiic on the cup back |
| BMP aft Qwiic | Out the aft gland, to the Boost or the next board in your chain |
| MAG → Boost | Short hop, MAG is just forward of the Boost |
| MS4525 JST | Aft off the MS4525, to the Boost or the bus adapter you actually use |
| Baby VOUT | Forward off the Baby, along the bowl floor, to Boost VIN/VOUT pads |
| LiPo leads | Aft out of the pack, across to the Baby JST on the top edge of that board |
| Panel USB pigtail | From the tail plate forward to the Baby Micro-B. 6 inch cable; leave a loop |
| Panel rocker / LEDs | Same tail harness, to the Baby pads in section 8 |

The Pro Micro’s castellated wires leave both long edges, toward the bowl. The
cover is an open frame so those wires and the Qwiic stay reachable.

The long runs live in the bowl, beside the battery (battery occupies about
y −31.5 to −23.6). Do not trap a wire under the flange rail.

---

## 8. Tail-panel soldering — where each wire lands

Firmware does **not** drive the panel lamps or the rocker. These are Babysitter
hardware connections only.

Hold the Babysitter as it sits in the pod, component face toward you:

```
 USB end (aft)
 +----------------------------------+
 |  blue CHG LED     red PWR LED    |
 |  R9 180 ohm       R10            |
 |                                  |
 |                     slide switch |  <-- bottom edge
 |                     JP12 hole    |
 |  battery JST                     |  <-- top edge
 |                                  |
 |  I2C: GND VPU SDA SCL     VOUT   |
 +----------------------------------+
 I2C / VOUT end (forward)
```

JP12 is the single unlabelled hole just inboard of the slide switch. **SYSOFF**
is printed on the **back** of the board beside that hole.

R9 is the 180 Ω chip resistor immediately inboard of the blue **CHG** LED.

VOUT + and − are the pads labelled **V OUT** on the I²C end. Use the screw
terminal, the 0.1 inch header, or the JST footprint — whichever is free.
VOUT − is ground. The I²C **GND** pin is the same ground.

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

### Unverified on your physical boards

These points were checked on the SparkFun schematic and board file, not on
your soldered harness:

- Which VOUT footprint you will actually solder (screw terminal vs header vs
  JST) depends on what you left open.
- COM-08837 terminal numbering is 1 / 1a on the E-Switch drawing. Confirm with
  a meter which pair closes when the rocker is ON before you solder.
- LED holder polarity is mechanical; confirm the long lead is the anode on
  the LEDs you bought.

---

## 9. Bench checks before close-up

Do these with the halves still open.

1. **SUN** — 45 mm out of the nose, barbs up, aft cup on the boss, clamp snug,
   TE capped. Brass does not rock.
2. **Battery** — sits in the pocket, leads aft, no pinch on the flange.
3. **Boards** — every screw in an insert, MAG between its keepers, BMP sensor
   facing the static holes, Pro Micro captured by the cover.
4. **Hoses** — pitot to MS4525 `+`, SUN static to MS4525 `−`, no kink, TE
   capped. BMP sees only the side holes.
5. **Qwiic** — every plug fully home. Tug test.
6. **Power switch** — slide switch OFF. Rocker OFF: VOUT dead on battery.
   Rocker ON: VOUT up. USB in, rocker OFF: VOUT still up.
7. **Red LED** — on whenever VOUT is up.
8. **Blue LED** — on while charging, off when charge finishes. If it never
   lights, R9 is still in circuit or the chip-side pad was missed.
9. **USB panel jack** — charges the Babysitter.
10. **Drain** — look through the bottom hole; the channel must be open, and a
    straight pin must hit the roof, not the cavity.
11. **Static holes** — blow gently at the side array; the cup should hold
    pressure for a moment if the glands and gasket are sealed. Do not blow
    hard into the BMP.

---

## 10. Seal and close

1. O-cord in the tray groove, joints cut square. Or a thin RTV film on the
   flange — not both so thick that the halves cannot meet.
2. Close the halves. Fit the clamshell screws in the lengths above.
3. Fit the tail panel. Confirm the USB nuts and LED jam nuts still clear the
   rim.
4. Wipe RTV around the USB flange if you have not already.
5. Leave the drain open. Do not seal the static holes.

The pod is not a submarine. The design keeps rain and spray out of the
electronics and keeps the BMP in its own plenum. Fly it, then open it and look
for water in the bowl and in the cup.

---

## 11. Decisions left as they are

These are real, and they are **not** changed in this revision:

- **Nose stop.** The nose bore was opened to 0.90 mm radial after printed
  holes bound on the brass. That bore also passes the threaded band, so the
  SUN is located by the aft boss and held by the clamp. If you want the
  Ø10.65→Ø11.76 shoulder to stop the SUN again, the nose bore has to shrink,
  and print-1 already showed a tight nose bore jams.
- **Static port station.** The array sits at 59 % of body length. The written
  band is 40–60 %. Moving the bay forward is a layout change, not a print fix.
- **Qwiic cable lengths** were not on the caliper sheets. Buy 50 mm and 100 mm
  and trim the route on the bench.

If a printed hole is tight, open that hole. Do not scale the STL.
