# Pi 5 + M.2 HAT+ stack — measured dimensions

Hardware input for `case/pi5_aviation_case.py`. The Geekworm X1200 UPS HAT
was abandoned on 2026-12-26; this note keeps the 2026-07-17 caliper numbers
that still apply and the mounting that replaces the UPS column.

Reference frame = Pi orientation: **front** = USB-C/HDMI edge, **right** =
Ethernet/USB edge, **left** = microSD / PCIe FPC edge, **back** = GPIO edge.

Power: external USB-C goes to the **Pi 5 USB-C** port. There is no UPS
charge port, UPS button, or UPS LED bank.

## Raspberry Pi 5

| # | Item | Value |
|---|------|-------|
| 1 | Board L×W×T | 85 × 56 × 1.6 |
| 2 | Mounting holes | 58 × 49 pattern, 3.5 mm inset, Ø2.7, **unthreaded** |
| 3 | USB-C | front edge, centre 11.2 mm from the left edge; shell 3.2 mm above the PCB top (RP-008347-DS) |
| 4 | Underside | Pi 5 is SMT; GPIO header does not stick through. 16 mm case standoffs clear the pads |
| 5 | Active Cooler | 63.5 × 42.5 × 14.0 above the PCB top |

HDMI stays closed in this case, same as v4. microSD access stays dropped
(NVMe boot).

## M.2 HAT+ (above Pi, over the Active Cooler)

Measured 2026-07-17.

| # | Item | Value |
|---|------|-------|
| 6 | Standoffs | 16 mm (measured spacer 15.8) |
| 7 | Tallest above HAT top | extended GPIO pins +9.0; IDC ribbon connector (when attached) is 15.4 tall sitting on a pin-retention strip 4.0 above HAT top → ribbon stack tops out **19.4 above HAT** |
| 8 | Ribbon between Pi and HAT? | gap is 16.0, connector 15.4 — no working pin engagement in the gap; not viable as-is |
| 9 | FPC (PCIe) ribbon | **left** side, bulges ~5 mm past HAT edge |
| 10 | Mounting | all 4 holes, 58×49 pattern |

## Mounting scheme

The four corner holes serve the whole tower: case standoff / Pi / HAT spacer
/ HAT. A bolt from the Pi top is impossible — the HAT spacers occupy the
same holes — so the bolt starts at the **HAT top**.

**Adopted scheme — one M2.5×25 through-bolt per corner:**

1. 4× **M2.5×16 female-female standoffs** (hex brass; through-threaded or
   blind-tapped ≥6 mm/end) on the case pads, under the Pi. 16 mm keeps the
   right-wall port sill above the SMA hole and leaves room for both screw
   tips.
2. 4× **M2.5×25 bolts from the HAT top**: HAT 1.6 + spacer 15.8 + Pi 1.6 =
   19.0 to the Pi underside, then **6.0 mm** into the standoff. Optionally
   swap the HAT's threaded spacers for plain 16 mm tube spacers so the bolt
   is not threading 16 mm of brass.
3. 4× **M2.5×8 pan-head case screws from below** through the counterbored
   floor+pad (2.3 mm of plastic above the counterbore) into the standoff
   bottom (**5.7 mm** engagement). Tip-collision check: 6.0 + 5.7 = 11.7 ≤
   16 → **4.3 mm** clear.

Assembly: build the tower on the bench (standoffs spun onto the protruding
bolt tips before the HAT bolts are torqued), drop it onto the plate, case
screws last. Bolt heads on the HAT top (~2.5 mm) stay far below the IDC
connector.

Shorter case standoffs (11–12 mm) would reclaim more height, but an M2.5×25
from the HAT and an M2.5×8 from the floor then meet inside the standoff.
The 16 mm length is the shortest common F-F size that keeps those fasteners
and the SMA sill.

## Case design decisions

- Tray + hood, unchanged from v4: plate with one right bulkhead, hood
  carries the other walls.
- Front wall: Pi USB-C window 13.0 × 9.0 mm with an interior pilaster so the
  plug seats ~flush. `CLR_F=4.3` stays set by the hood corner bosses.
- Left wall: FPC ribbon needs ~5 mm of interior clearance (`CLR_L=6`). No
  UPS button recess and no UPS LED pipes.
- Right wall: Ethernet/USB shells sit on the sill; SMA bulkhead unchanged.
- Bottom exterior stays flat for Dual-Lock → counterbore the 4 stack screws
  and the 4 hood screws.
- Cooling: lid grille over the cooler, left-wall slots at cooler level
  flanking the FPC keep-out, OLED flanking slots in the lid.
