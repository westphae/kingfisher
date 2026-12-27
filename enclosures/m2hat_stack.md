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
| 4 | Underside | Pi 5 is SMT; GPIO header does not stick through. 6.48 mm printed posts clear the microSD holder and Active Cooler push pins (v2 used 6.0 mm) and keep the Pi underside at Z 9.48 |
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

The four corner holes serve the whole tower: printed post / Pi / HAT spacer
/ HAT. A bolt from the Pi top is impossible — the HAT spacers occupy the
same holes — so the bolt starts at the **HAT top**.

**Adopted scheme — one M2.5×25 screw per corner, into a heat-set insert:**

1. 4× **printed posts** Ø6.0 × 6.48 mm on the 3 mm floor, Pi underside at
   Z 9.48. Each post takes the same M2.5 heat-set insert as the v2 case
   (OD 3.47, length 3.98, pilot Ø3.17 × 4.48). 6.48 mm is the insert plus
   screw-relief minimum. The port sill follows the Pi. The SMA washer is
   taller than that sill, so the bulkhead aft of the USB sockets stays at
   16.55 mm.
2. 4× **16 mm HAT spacers** between the Pi and the M.2 HAT+ (measured
   15.8). Optionally swap the HAT's threaded spacers for plain 16 mm tube
   spacers so the screw is not threading 16 mm of brass.
3. 4× **M2.5×25 screws from the HAT top**: HAT 1.6 + spacer 15.8 + Pi 1.6 =
   19.0 to the Pi underside, then **6.0 mm** into the insert. The insert is
   3.98 mm long; the Ø2.9 relief continues 4.0 mm past the pilot so the
   tip does not bottom on plastic.

Assembly: heat-set the post inserts, build the tower on the posts, screws
from the HAT top last. Screw heads on the HAT top (~2.5 mm) stay far below
the IDC connector. There are no Pi screws from below the plate.

Lid screws are separate: 4× **M2.5×8 pan heads** up through Ø5.6 × 2.3
counterbores into the hood inserts (5.3 mm engagement). Local Ø6.0 × 2.0
pads on the plate leave 2.7 mm under the recess. The hood corner walls
are pocketed so those pads can rise into them.

## Case design decisions

- Tray + hood, unchanged from v4: plate with one right bulkhead, hood
  carries the other walls.
- Front wall: Pi USB-C window 13.0 × 9.0 mm with an interior pilaster so the
  plug seats ~flush. `CLR_F=4.3` stays set by the hood corner bosses.
- Left wall: FPC ribbon needs ~5 mm of interior clearance (`CLR_L=6`). No
  UPS button recess and no UPS LED pipes.
- Right wall: Ethernet/USB shells sit on the sill at the Pi underside.
  The SMA hole stays at Z 8.0; the aft bulkhead stays tall enough for the
  washer and the top half-lap.
- Bottom exterior stays flat for Dual-Lock → counterbore the 4 hood screws.
  The Pi is held from above, into the post inserts.
- Cooling: lid grille over the cooler, left-wall slots at cooler level
  flanking the FPC keep-out, OLED flanking slots in the lid.
