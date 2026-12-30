#!/usr/bin/env python3
# =============================================================================
#  Raspberry Pi 5 aviation enclosure  (Stratux-style: Pi + GPS + IMU)
#  Parametric model -> STEP (editable in Fusion) + STL (print-ready)
#  Printer: AnkerMake M5C / PETG.  Fasteners: M2.5 heat-set inserts + screws
#  (Pi posts, bay pedestals, hood corner bosses).
#
#  v5 (2026-12-26): Geekworm X1200 UPS abandoned. Same tray + hood as v4,
#     shorter by the UPS, 18650s, and pogo spacers. USB-C power goes straight
#     into the Pi. X1200 charge window, button recess, and LED openings are gone.
#     2026-12-27: Pi sits on printed posts with heat-set inserts (v2 scheme).
#     Screws come down from the HAT. Lid screws are M2.5 pan heads in
#     counterbores on the bottom of the plate.
#     2026-12-27 later: PI_POST_H dropped to the insert-relief minimum.
#     The port sill follows the Pi; the aft bulkhead stays tall enough for
#     the SMA washer and the top half-lap.
#     2026-12-30: lid button is a recessed PBS110D (hex seat, no washer);
#     ICM posts drop to the insert-relief minimum; cabin BMP581 moves from
#     the bay floor onto posts on the hood back wall, beside the OLED.
#
#  v4 (tray + hood):
#   - base is a plate: stack pads, bay pedestals, and a short right bulkhead
#     under the Ethernet/USB shells (SMA bulkhead in that same wall)
#   - bulkhead runs from the Ethernet front face to the same inset at the rear
#   - hood carries the lid, the front/back/left walls, right corner legs, and
#     the band above the ports.
#   - hood screws: four M2.5 pan heads from the bottom into short corner
#     bosses (inserts) on the hood. All four bosses are backed by full-height walls
#   - right-wall lip is a half-lap on the three free edges of the bulkhead
#
#  v3 changes from v2:
#   - official M.2 HAT+ ABOVE the Pi (16 mm standoffs, over the active cooler),
#     IDC ribbon connector on extended GPIO pins above the HAT (RIBBON_ON_TOP)
#   - explicit Z-stack: every deck height derives from the stack parameters;
#     wall cutouts (USB-C, I/O window) follow the Pi deck automatically
#   - Pi posts carry the same M2.5 heat-set inserts as the v2 case.
#   - CLR_L 1.0 -> 6.0: PCIe FPC ribbon bulges ~5 mm past the HAT's left edge
#   - microSD L-access removed (NVMe boot; SD is vestigial)
#   - left exhaust slots at cooler level in two groups flanking the FPC keep-out
#
#  v2 changes from first print feedback:
#   - tighter clearances below & around (cooling proven to be fine)
#   - USB-A/Ethernet sit ~flush: I/O wall pulled in, window widened
#   - velcro pad removed (flat solid bottom for Dual-Lock)
#   - lid lip split into segments with corner breaks (cleared the screw posts)
#   - lid exported upside-down (prints with no lip support)
# =============================================================================
import math
import cadquery as cq

# ----------------------------------------------------------------------------- PARAMETERS (mm)
WALL        = 3.0
LID_T       = 4.0
# tray/hood joint. Groove is in the plate; skirts on the hood drop into it.
GROOVE_D    = 1.2       # depth into the 3 mm plate
GROOVE_SIDE = 0.2       # skirt steps in from the outer face
GROOVE_IN   = 0.4       # groove continues this far past the inner face
CORNER_SKIP = 8.0       # groove stays clear of the corner counterbores
HOOD_BOSS_H = 10.0      # corner-boss height above the lid-screw pads (insert from below)
LID_PAD_H   = 2.0       # local pad so the pan-head counterbore leaves ≥2 mm of plate
LID_PAD_D   = 6.0       # pad OD matches the hood boss; stays clear of the lip
LAP_T       = 1.5       # half-wall lip thickness
LAP_Z       = 2.0       # top-lip engagement, aft of the USB sockets
LAP_CLEAR   = 0.3       # fit gap on the bulkhead lip
LAP_X_GAP   = 0.15      # thickness-direction gap so the two tongues don't bind
CSK_D       = 5.2       # M2.5 90° countersunk head, slightly oversize

# clearances around the Pi/HAT footprint (they share the 85x56 outline)
CLR_L       = 6.0       # left (-X): PCIe FPC ribbon bulges FPC_BULGE past the HAT
                        # edge
CLR_F       = 4.3       # front (-Y) gap. Set so the hood's front corner bosses clear
                        # the board edge: POST_OFF + BOSS_D/2 + 0.3 (the bosses
                        # slide down those corners when the hood goes on)
IO_CLR      = 0.0       # right (+X): board edge at the inner wall plane, connectors
                        # ride in the open I/O window and end flush with the wall face
BAY_GAP     = 4.0       # gap between the stack and the GPS/IMU bay
BACK_CLR    = 6.0       # behind GPS, for the two rear posts

# --- the Pi stack (Z), floor -> lid.  All decks DERIVE from these. ----------
# Mounting (see ../m2hat_stack.md): printed posts with M2.5 heat-set inserts,
# same insert family as the v2 case and the GPS/IMU pedestals. One M2.5x25
# screw per corner comes down from the HAT top: HAT 1.6 + spacer 15.8 + Pi
# 1.6 = 19.0 to the post top, then 6.0 mm into the insert and relief.
# PI_POST_H is the insert-relief minimum. v2 used 6.0 mm to clear the
# microSD holder and Active Cooler push pins; the insert plus 6 mm screw
# relief needs 6.48 mm so 1 mm of post floor remains. USB-C, vents, sill,
# and lid follow PI_DECK_Z.
PI_UNDER_H      = 6.0   # v2 underside clearance: microSD + cooler pins
PI_POST_H       = 6.48  # printed post height above the floor top
PI_PCB_T        = 1.6
COOLER_L, COOLER_W, COOLER_H = 63.5, 42.5, 14.0
HAT_STANDOFF_H  = 16.0  # official M.2 HAT+ standoffs (clears the active cooler)
HAT_PCB_T       = 1.6
GPIO_EXT_H      = 9.0   # extended GPIO pins above the HAT
IDC_STRIP_H     = 4.0   # pin-retention strip the ribbon connector presses onto
IDC_H           = 15.4  # IDC ribbon connector height (incl. strain relief)
RIBBON_ON_TOP   = True  # option A: IDC lives on the pins above the HAT.
                        # False = pins only (discrete harness), case ~10 shorter
STACK_HEADROOM  = 2.5   # stack top -> lid underside (also absorbs the ~1 mm
                        # bench-vs-sum measurement disagreement)

# Lid screws: M2.5 pan head (ISO 7045: dk 5.0, k 2.1), up through the plate
# into the hood inserts. Flat-bottom counterbore, not a countersink.
BASE_HOLE_D   = 2.8
LID_CB_D      = 5.6     # pan-head counterbore, 0.6 over the 5.0 mm head
LID_CB_DEPTH  = 2.3     # head 2.1 + 0.2 so the head sits flush or just below

# --- M2.5 brass heat-set inserts (Pi posts, bay pedestals, hood bosses) -----
# Same dimensions as the v2 hub case (KingfisherCase2.zip) and the current
# GPS/IMU pedestals. No vendor SKU is named in that archive; the inputs are
# the measured insert OD and length. Pilot 3.17 mm = 3.47 - 0.30 melt allowance.
INSERT_OD   = 3.47      # insert outside diameter (knurled body), mm
INSERT_LEN  = 3.98      # insert length = how deep it sits when pressed flush, mm
MELT_ALLOWANCE   = 0.30 # pilot hole is OD minus this (PETG; confirm on a coupon)
HOLE_DEPTH_EXTRA = 0.50 # drill past the insert so it seats flush w/ relief room
INS_HOLE_D  = INSERT_OD  - MELT_ALLOWANCE
INS_DEPTH   = INSERT_LEN + HOLE_DEPTH_EXTRA
SCREW_RELIEF_D     = 2.9   # narrower bore continuing below the insert
SCREW_RELIEF_EXTRA = 4.0   # how far the relief reaches past the insert
SCREW_RELIEF_FLOOR = 1.0   # min plastic left at the far end

BOSS_D      = 6.0       # boss OD around an insert; lean but wall-fused (see v2)
POST_OFF    = 1.0       # hood corner-boss centre, in from the corner

# Raspberry Pi 5 (mount-hole pattern on the 85x56 outline)
PI_L, PI_W  = 85.0, 56.0
PI_HOLE_INSET, PI_HOLE_DX, PI_HOLE_DY = 3.5, 58.0, 49.0
USBC_X      = 11.2      # Pi USB-C centre from the left board edge
USBC_H      = 3.2       # USB-C shell height above the PCB top (RP-008347-DS)
USBC_WIN_W, USBC_WIN_H = 13.0, 9.0  # window passes the plug OVERMOLD so the
                        # plug fully seats on the recessed connector ("flush")

# I/O (+X short) edge connector layout, from the RPi5 mechanical drawing:
#   Ethernet ~1.0..19.4, USB3 ~22.4..35.8, USB2 ~40.3..53.7 (from front corner)
ETH_FROM_PI        = 1.0
USB2_BACK_FROM_PI  = 53.7
IO_WIN_H           = 18.0  # covers the ~16 mm connector stack above the PCB bottom

# PCIe FPC ribbon Pi->HAT: left side, centred on the edge
FPC_BULGE = 5.0         # sticks out this far past the HAT's left edge
FPC_W     = 8.6

# SparkFun NEO-M9N SMA (1.60 x 1.45 in); 4 corner holes 0.10" in.
GPS_L, GPS_W    = 40.64, 36.83
GPS_HOLE_INSET  = 2.54
GPS_PED_H       = 6.0    # GPS sits low: just tall enough to hold the inserts
SMA_ADAPTER_EXT = 18.0   # jack + right-angle adapter reach, +X off the GPS edge

# ICM-45686 IMU breakout (two insert bosses forward, two plain nubs aft)
IMU_L, IMU_W   = 20.6, 17.8
IMU_HOLE_SHORT_INSET, IMU_HOLE_LONG_INSET = 2.5, 5.0
IMU_NUB_FAR_INSET = 5.0
IMU_PED_H      = 6.48    # insert-relief minimum, same as PI_POST_H.
                         # Was 12.0 mm for cable room under the board.
                         # 601N1 underside is undocumented; confirm ≤6.48 mm.

# SMA panel-mount bulkhead on the RIGHT (+X) wall, low, in line with the GPS jack
SMA_D          = 6.5
SMA_WASHER_D   = 10.3   # SMA bulkhead washer, Ø10.26 rounded up
SMA_NUT_CLEAR  = 1.4    # wall left past the washer, same margin as the hole

# vents
INTAKE_R, INTAKE_HOLE_D, INTAKE_PITCH = 21.0, 4.0, 6.5
SLOT_W      = 3.0        # left-wall exhaust slot width

# SparkFun Qwiic OLED 1.3" LCD-23453 (SSD1306), lid-rear over the GPS bay.
# Drawing (inches): 1.40 body width, 1.00 between the route-outs, ears on the
# short edges, hole centres 1.20 × 1.25. Eagle layer 20: X 0..35.56, ear tips
# Y −5.715..31.115. Glass is the bottom of the PCB (package faces bottom);
# the Qwiic jacks are on the other face. Glass-up puts the jacks down in the
# GPS bay, so the cable is plugged from inside before the hood goes on.
# Measured PCB+glass is 4.52 mm. FR4 thickness is assumed 1.6 mm (the board
# file has none). The pocket seats that FR4 so the glass is flush with the
# lid top. The outer face is flat (no visor): that face is the bed contact.
# See OLED IDs in enclosures/pi5_aviation_case.md.
OLED_PANEL_X, OLED_PANEL_Y = 34.5, 23.0       # datasheet panel
OLED_ACTIVE_X, OLED_ACTIVE_Y = 29.42, 14.7
OLED_GLASS_X, OLED_GLASS_Y = 34.54, 24.13      # measured glass + bezel
OLED_WIN_FIT = 1.0                            # printed opening over the glass (O1)
OLED_WIN_X, OLED_WIN_Y = OLED_GLASS_X + OLED_WIN_FIT, OLED_GLASS_Y + OLED_WIN_FIT
OLED_PCB_X, OLED_PCB_Y = 35.56, 36.83         # body width × ear-tip span (O2)
OLED_BODY_Y = 25.40                           # 1.00 in between the route-outs
OLED_CLR = 0.4                               # pocket vs ear outline
OLED_STACK = 4.52                            # measured PCB + glass
OLED_PCB_T = 1.6                             # assumed FR4; the ears are this thick
OLED_POCKET_D = OLED_PCB_T - (OLED_STACK - LID_T)  # seats the ears; glass flush
OLED_BTN_D = 7.2                             # PBS110D panel hole (drawing Ø7.2)
OLED_BTN_OFF_X = 8.0                         # PCB +X edge → button centre
# Lid GPIO button: PBS110D / 7 mm panel-mount momentary. The existing Ø7.2
# hole matches the MiniScience PBS110D drawing. Body is inserted from
# inside; the nut is tightened from the outside. The 4 mm lid is thicker
# than the documented 5 mm of M7×0.75 thread once the nut is on, and the
# washer does not fit. Recess from the inside so 2.0 mm of lid remains
# (2.0 land + ~2 mm nut engagement < 5 mm thread). Washer is omitted.
# Hex AF of the seating collar is not on the drawing (body Ø9.5, nut 9.8
# AF). Recess AF 10.1 mm assumes a Ø9.5 collar plus 0.3 mm/side. Eric
# should confirm collar AF, usable thread length, and nut thickness.
OLED_BTN_THREAD_L = 5.0                      # PBS110D drawing, M7 thread length
OLED_BTN_BODY_D   = 9.5                      # PBS110D drawing, body diameter
OLED_BTN_NUT_AF   = 9.8                      # PBS110D drawing, hex nut AF
OLED_BTN_HEX_AF   = 10.1                     # assumed recess AF; CONFIRM
OLED_BTN_HEX_AC   = OLED_BTN_HEX_AF / math.cos(math.pi / 6.0)
OLED_BTN_LAND     = 2.0                      # lid left outside the recess
OLED_BTN_RECESS_D = LID_T - OLED_BTN_LAND    # 2.0 mm hex pocket from inside
OLED_FLANK_GAP = 18.0                        # PCB half-width → flanking exhaust centre
# Ears are drilled for a #4 screw (3.30 mm). M2.5 matches the rest of the
# case; Ø3.4 is clearance and the ear hole is the fit. Nut under the ear.
OLED_BOLT_DX, OLED_BOLT_DY = 15.24, 15.875   # hole centres from the board centre
OLED_BOLT_D = 3.4
OLED_CSK_H = (CSK_D - OLED_BOLT_D) / 2.0     # 90° head on the OLED ear bolts

# Cabin SparkFun BMP581 (Qwiic), measured on the pod board (BOARD_CALIPERS.md).
# Master never modelled a plate mount; the printed hub carried the board in
# the bay. It now sits on posts on the hood back wall, +X of the OLED, so it
# stays on the display Qwiic chain. Component face looks into the bay.
BMP_L, BMP_W     = 25.31, 25.18
BMP_PCB_T        = 1.54
BMP_COMP_H       = 3.08
BMP_HOLE_U       = (2.55, 22.76)             # both holes on one edge
BMP_HOLE_V       = 2.55
BMP_NUB_V        = 22.63
BMP_QWIIC_W      = 5.96
BMP_QWIIC_H      = 3.06
BMP_QWIIC_CABLE  = 8.0                       # plug + bend, same as pod Boost C4a
BMP_POST_H       = 6.0                       # insert posts, GPS-pedestal height
BMP_POST_D       = 6.0
BMP_NUB_D        = 4.0
# Board origin: +X of the OLED pocket, holes toward the floor, Qwiic on
# the ±Z edges so the plugs do not eat the narrow X gap beside the OLED.
BMP_X0_OFF       = 1.2                       # gap from OLED pocket to board

# ----------------------------------------------------------------------------- DERIVED
# The Z-stack, floor -> lid. PI_DECK_Z (Pi PCB top) is the master deck height.
PI_BOT_Z     = WALL + PI_POST_H
PI_DECK_Z    = PI_BOT_Z + PI_PCB_T
COOLER_TOP_Z = PI_DECK_Z + COOLER_H
HAT_BOT_Z    = PI_DECK_Z + HAT_STANDOFF_H
HAT_TOP_Z    = HAT_BOT_Z + HAT_PCB_T
STACK_TOP_Z  = HAT_TOP_Z + (IDC_STRIP_H + IDC_H if RIBBON_ON_TOP else GPIO_EXT_H)

INT_X = CLR_L + PI_L + IO_CLR
INT_Y = CLR_F + PI_W + BAY_GAP + GPS_W + BACK_CLR
OX, OY = 2*WALL + INT_X, 2*WALL + INT_Y
OZ     = STACK_TOP_Z + STACK_HEADROOM
WALL_H = OZ - WALL                     # interior wall height (reference)
# AnkerMake M5C: 220 x 220 x 250 mm. Hood prints lid-down, so Z is OZ+LID_T.
assert OX <= 220.0 and OY <= 220.0 and (OZ + LID_T) <= 250.0, \
    "case exceeds AnkerMake M5C build volume"

def io(x, y): return (WALL + x, WALL + y)

PIx0, PIy0 = io(CLR_L, CLR_F)
pi_holes = [(PIx0 + PI_HOLE_INSET + dx, PIy0 + PI_HOLE_INSET + dy)
            for dx in (0, PI_HOLE_DX) for dy in (0, PI_HOLE_DY)]
cooler_cx, cooler_cy = PIx0 + PI_L/2, PIy0 + PI_W/2

lid_posts = [io(POST_OFF, POST_OFF), io(INT_X-POST_OFF, POST_OFF),
             io(POST_OFF, INT_Y-POST_OFF), io(INT_X-POST_OFF, INT_Y-POST_OFF)]

# stack guards. The assembled stack drops straight in from the top, so the
# posts only need HORIZONTAL clearance to the 85x56 outline (the HAT pokes
# 0.25 past it in Y; the FPC bulge is on the left, away from the posts).
assert IMU_PED_H >= INS_DEPTH + 2.0, "IMU posts too short for the heat-set insert"
assert WALL + IMU_PED_H >= INS_DEPTH + SCREW_RELIEF_EXTRA + SCREW_RELIEF_FLOOR, \
    "IMU post cannot take the insert, 4 mm screw relief, and 1 mm floor"
assert OLED_BTN_LAND >= 1.6, "button recess leaves too little lid"
assert OLED_BTN_LAND + 2.0 <= OLED_BTN_THREAD_L, \
    "remaining lid plus a 2 mm nut exceeds the documented 5 mm thread"
assert OLED_BTN_HEX_AF >= OLED_BTN_BODY_D, "hex recess is smaller than the button body"
assert PI_POST_H >= PI_UNDER_H, "Pi posts do not clear the underside components"
assert PI_POST_H >= INS_DEPTH + 2.0, "Pi post too short for the heat-set insert"
assert WALL + PI_POST_H >= INS_DEPTH + SCREW_RELIEF_EXTRA + SCREW_RELIEF_FLOOR, \
    "Pi post cannot take the insert, 6 mm screw relief, and 1 mm floor"
assert WALL + LID_PAD_H - LID_CB_DEPTH >= 2.0, \
    "lid-screw counterbore leaves too little plate"
# M2.5x25 from the HAT top (measured 15.8 mm spacer) must reach the insert
# and stay inside the relief.
_HAT_SCREW_PAST_PI = 25.0 - (HAT_PCB_T + 15.8 + PI_PCB_T)
assert _HAT_SCREW_PAST_PI >= INSERT_LEN, "HAT screw does not fill the Pi-post insert"
assert _HAT_SCREW_PAST_PI <= INS_DEPTH + SCREW_RELIEF_EXTRA - 0.5, \
    "HAT screw bottoms out in the Pi post"
# M2.5x8 pan lid screw: through the remaining plate+pad, then into the insert.
_LID_SCREW_ENGAGE = 8.0 - (WALL + LID_PAD_H - LID_CB_DEPTH)
assert _LID_SCREW_ENGAGE >= INSERT_LEN - 0.2, "lid screw does not fill the hood insert"
assert _LID_SCREW_ENGAGE <= HOOD_BOSS_H - SCREW_RELIEF_FLOOR, \
    "lid screw bottoms out in the hood boss"
assert STACK_HEADROOM >= 2.0, "stack too close to the lid"
assert CLR_L >= FPC_BULGE + 1.0, "FPC ribbon touches the left wall"
# Hood-on: the front corner bosses slide down in front of the board. The
# board edge has to clear the boss OD (this is what pins CLR_F).
assert PIy0 >= WALL + POST_OFF + BOSS_D/2 + 0.25, \
    "hood corner bosses foul the board front (raise CLR_F)"
# front-right boss vs the Ethernet face. The corner leg ends at that face,
# so this gap is also the plastic left for the vertical lip.
FR_CONN_GAP = (PIy0 + ETH_FROM_PI) - io(0, POST_OFF)[1] - BOSS_D/2
assert FR_CONN_GAP >= 1.0, f"front-right boss leaves {FR_CONN_GAP:.2f} mm before the Ethernet"

# Pi USB-C on the front edge; FPC keep-out stays centred on the left face.
USBC_CX  = PIx0 + USBC_X
USBC_CZ  = PI_DECK_Z + USBC_H/2
FPC_CY   = PIy0 + PI_W/2

# left-wall exhaust slots at cooler level, two groups flanking the FPC keep-out
VENT_Z0 = PI_DECK_Z + 0.8
VENT_H  = COOLER_H - 0.8                 # slots end at the cooler top
vent_ys = [PIy0 + o for o in (5.5, 13.0, 20.5, 35.5, 43.0, 50.5)]
FPC_KEEP = (FPC_CY - FPC_W/2 - 1.5, FPC_CY + FPC_W/2 + 1.5)
for _vy in vent_ys:
    assert _vy + SLOT_W/2 <= FPC_KEEP[0] or _vy - SLOT_W/2 >= FPC_KEEP[1], \
        f"vent slot at y={_vy:.1f} chafes the FPC ribbon"
    assert _vy + SLOT_W/2 <= PIy0 + PI_W, "vent slot overruns the stack footprint"

GPSx0, GPSy0 = io(3, CLR_F + PI_W + BAY_GAP)
gps_holes = [(GPSx0 + hx, GPSy0 + hy)
             for hx in (GPS_HOLE_INSET, GPS_L - GPS_HOLE_INSET)
             for hy in (GPS_HOLE_INSET, GPS_W - GPS_HOLE_INSET)]

# OLED on the lid, glass up, centred over the GPS bay (not the cooler).
# The opening is the measured glass plus OLED_WIN_FIT, split equally each side.
oled_cx, oled_cy = OX / 2.0, GPSy0 + GPS_W / 2.0
oled_win_x, oled_win_y = OLED_WIN_X, OLED_WIN_Y
oled_pocket_x = OLED_PCB_X + 2 * OLED_CLR
oled_pocket_y = OLED_PCB_Y + 2 * OLED_CLR
oled_btn_x = oled_cx + OLED_PCB_X / 2.0 + OLED_BTN_OFF_X
oled_btn_y = oled_cy
oled_bolts = [(oled_cx + sx * OLED_BOLT_DX, oled_cy + sy * OLED_BOLT_DY)
              for sx in (1.0, -1.0) for sy in (1.0, -1.0)]
_dx, _dy = oled_cx - cooler_cx, oled_cy - cooler_cy
assert (_dx * _dx + _dy * _dy) ** 0.5 > INTAKE_R + oled_win_y / 2.0 + 3.0, \
    "O5 OLED window overlaps cooler intake grille"
assert OLED_PCB_X - OLED_WIN_X >= 0.0, "O1 opening cuts past the PCB width"
assert OLED_BODY_Y - OLED_WIN_Y >= 0.0, "O1 opening cuts past the PCB body in Y"
assert OLED_WIN_X >= OLED_PANEL_X and OLED_WIN_Y >= OLED_PANEL_Y, \
    "O1 opening is smaller than the datasheet panel"
_ear_gap = OLED_BOLT_DY - OLED_WIN_Y / 2.0 - CSK_D / 2.0
assert _ear_gap >= 0.5, f"O1 countersink breaks into the window ({_ear_gap:.2f} mm left)"
assert OLED_BOLT_DX + OLED_BOLT_D / 2.0 + 0.4 < oled_pocket_x / 2.0, \
    "O8 bolt leaves the pocket in X"
assert OLED_BOLT_DY + OLED_BOLT_D / 2.0 + 0.4 < oled_pocket_y / 2.0, \
    "O8 bolt leaves the pocket in Y"
assert abs((OLED_STACK - OLED_PCB_T) - (LID_T - OLED_POCKET_D)) < 1e-6, \
    "O2 glass is not flush with the lid top"
assert oled_cx - oled_pocket_x / 2.0 > WALL + 2.0, "O2 OLED pocket hits left wall"
assert oled_cx + oled_pocket_x / 2.0 < OX - WALL - 2.0, "O2 OLED pocket hits right wall"
assert oled_cy - oled_pocket_y / 2.0 > PIy0 + PI_W + 1.0, "O2 OLED pocket overlaps stack"
assert oled_cy + oled_pocket_y / 2.0 < OY - WALL - 2.0, "O2 OLED pocket hits back wall"
assert LID_T - OLED_POCKET_D >= 1.0, "O2 OLED pocket leaves <1 mm lid lip"
assert oled_btn_x + OLED_BTN_HEX_AC / 2.0 < OX - WALL - 1.0, \
    "O4 OLED button hex recess overruns right wall"
assert oled_btn_x - OLED_BTN_HEX_AC / 2.0 > oled_cx + oled_pocket_x / 2.0 + 0.4, \
    "O4 OLED button hex recess hits the OLED pocket"
for sx in (oled_cx - OLED_PCB_X / 2.0 - OLED_FLANK_GAP,
           oled_cx + OLED_PCB_X / 2.0 + OLED_FLANK_GAP):
    assert abs(sx - oled_btn_x) > OLED_BTN_HEX_AC / 2.0 + SLOT_W / 2.0 + 2.0, \
        "O6 OLED flanking vent overlaps the button"
for _px, _py in lid_posts:
    _d = ((_px - oled_btn_x) ** 2 + (_py - oled_btn_y) ** 2) ** 0.5
    assert _d > BOSS_D / 2.0 + OLED_BTN_HEX_AC / 2.0 + 2.0, \
        f"O4 OLED button fouls lid post at ({_px:.1f},{_py:.1f})"
    _d = ((_px - oled_cx) ** 2 + (_py - oled_cy) ** 2) ** 0.5
    assert _d > BOSS_D / 2.0 + max(oled_pocket_x, oled_pocket_y) / 2.0, \
        f"O2 OLED pocket fouls lid post at ({_px:.1f},{_py:.1f})"


# IMU centred laterally between the GPS right edge and the right (bulkhead) wall.
IMUy0 = io(0, CLR_F + PI_W + BAY_GAP + 2)[1]
IMUx0 = ((GPSx0 + GPS_L) + (OX - WALL)) / 2 - IMU_L / 2
imu_holes = [(IMUx0 + IMU_HOLE_SHORT_INSET,        IMUy0 + IMU_HOLE_LONG_INSET),
             (IMUx0 + IMU_L - IMU_HOLE_SHORT_INSET, IMUy0 + IMU_HOLE_LONG_INSET)]
imu_nubs  = [(IMUx0 + 3,         IMUy0 + IMU_W - IMU_NUB_FAR_INSET),
             (IMUx0 + IMU_L - 3, IMUy0 + IMU_W - IMU_NUB_FAR_INSET)]

SMA_GAP = IMUx0 - (GPSx0 + GPS_L)        # GPS right edge -> IMU left edge
assert SMA_GAP >= 4.0, f"GPS-IMU gap {SMA_GAP:.1f} too small"
assert IMUx0 + IMU_L <= OX - WALL - 1.0, "IMU overruns the right wall"

# SMA bulkhead: RIGHT (+X) wall, in line with the GPS jack, low near the floor
SMA_Y = GPSy0 + GPS_W - 11.18              # jack sits 11.18 mm from the GPS back edge
SMA_Z = WALL + 5.0
# Hole is already 1.75 mm above the plate top; it cannot move down. The
# washer is taller than a sill that follows the lowered Pi, so the bulkhead
# aft of the USB sockets stays at SMA_BULK_TOP. LAP_Z is included because
# the top half-lap steps the outer face down through the SMA station.
SMA_BULK_TOP = SMA_Z + SMA_WASHER_D/2 + SMA_NUT_CLEAR + LAP_Z
assert SMA_Z - SMA_D/2 >= WALL + 1.4, "SMA hole too low: <1.4 mm wall below it"
assert SMA_Z - SMA_WASHER_D/2 >= WALL - 0.2, "SMA washer runs off the bottom of the bulkhead"
assert SMA_BULK_TOP - (SMA_Z + SMA_WASHER_D/2) >= SMA_NUT_CLEAR + LAP_Z, \
    "aft bulkhead does not cover the SMA washer above the half-lap"
assert SMA_Y - WALL > (IMUy0 - WALL) + IMU_W + 3, "SMA bulkhead not clear behind the IMU"

# Right bulkhead on the plate: Ethernet front face, same inset at the rear,
# top at the Pi underside (the sill under the port shells).
BULK_FRONT = PIy0 + ETH_FROM_PI
BULK_BACK  = OY - BULK_FRONT
BOSS_REACH = WALL + POST_OFF + BOSS_D/2          # boss OD, measured from the outer face
USB_BACK   = PIy0 + USB2_BACK_FROM_PI
PORT_TOP   = PI_BOT_Z + IO_WIN_H
AFT_WALL_Y = USB_BACK + LAP_CLEAR                # hood wall comes down to the aft lip here
assert BULK_FRONT - BOSS_REACH >= 1.0, "no room for the corner leg behind the boss"
assert POST_OFF + LID_PAD_D/2 <= CORNER_SKIP, "lid-screw pad runs into the plate groove"
assert LID_PAD_D/2 + 0.3 <= POST_OFF + WALL, "lid-screw pad overhangs the outer corner"
# tongues: base inner tongue starts just past the boss; hood outer tongue
# stops just short of the Ethernet face. They overlap in Y, split in X.
LAP_BASE_Y0 = BOSS_REACH + LAP_CLEAR
HOOD_TONGUE_Y = BULK_FRONT - LAP_CLEAR
assert HOOD_TONGUE_Y - LAP_BASE_Y0 >= 0.5, \
    f"vertical lip engagement {HOOD_TONGUE_Y - LAP_BASE_Y0:.2f} mm < 0.5"
assert BULK_BACK - (SMA_Y + SMA_D/2) >= 6.0, "SMA nut runs off the rear of the bulkhead"
assert AFT_WALL_Y + 10 < BULK_BACK, "top lip aft of the USB sockets is too short"
assert BULK_FRONT < USB_BACK - 20, "bulkhead does not carry the port stack"
assert SMA_Y - SMA_WASHER_D/2 > AFT_WALL_Y, "SMA washer overlaps the port sill"
assert SMA_BULK_TOP + 1.0 < OZ, "aft SMA bulkhead hits the lid"
assert USBC_CZ - USBC_WIN_H/2 > WALL + 1.0, "USB-C window drops into the plate"
assert (USBC_CZ - USBC_WIN_H/2 - 2.0) > WALL + LID_PAD_H + 0.4, \
    "USB-C pilaster hits the lid-screw pad"
# OLED hangs 0.52 mm below the lid underside. IMU pedestals are 6.48 mm.
assert OZ - (OLED_STACK - LID_T) > WALL + IMU_PED_H + 8.0, \
    "OLED collides with the IMU bay"
assert OZ - (OLED_STACK - LID_T) > WALL + GPS_PED_H + 8.0, \
    "OLED collides with the GPS bay"

# cable hold-down clips (see v2 notes; positions still being found empirically)
INSTALL_CLIPS = False
cable_clips = [(GPSx0 + GPS_L + 11.0, SMA_Y,                'x'),
               (IMUx0 + IMU_L*0.55,   SMA_Y,                'x'),
               ((GPSx0 + GPS_L + IMUx0)/2, IMUy0 + IMU_W*0.45, 'y')]
assert SMA_Y - 3.5 > IMUy0 + IMU_W, "X cable clips would touch the IMU back edge"
_gx = (GPSx0 + GPS_L + IMUx0)/2
assert GPSx0 + GPS_L < _gx - 2.8 and _gx + 2.8 < IMUx0, "gap (Y) clip overruns GPS/IMU"

# BMP581 on the hood back wall, +X of the OLED. Qwiic jacks face ±Z.
BMP_WALL_Y = OY - WALL
BMP_X0 = oled_cx + oled_pocket_x / 2.0 + BMP_X0_OFF
BMP_Z0 = 16.0                                 # board bottom; Qwiic ±Z needs 8 mm bend
bmp_holes = [(BMP_X0 + BMP_HOLE_V, BMP_Z0 + u) for u in BMP_HOLE_U]
# After a 90° turn, measured u runs in Z and the hole edge (v) runs in X.
bmp_nubs = [(BMP_X0 + BMP_NUB_V, BMP_Z0 + u) for u in BMP_HOLE_U]
BMP_Z1 = BMP_Z0 + BMP_L
BMP_X1 = BMP_X0 + BMP_W
assert BMP_X0 >= oled_cx + oled_pocket_x / 2.0 + 1.0, "BMP581 hits the OLED pocket"
assert BMP_X1 <= OX - WALL - 0.6, "BMP581 overruns the right wall"
assert BMP_Z1 + BMP_QWIIC_CABLE <= OZ - 0.4, \
    "BMP581 upper Qwiic bend hits the lid"
assert BMP_Z0 > WALL + IMU_PED_H + 2.0, "BMP581 collides with the IMU when the hood closes"
# GPS sits on the left of the bay; the BMP is +X of the OLED, so the lower
# Qwiic can drop past the GPS deck without sharing XY.
assert BMP_X0 >= GPSx0 + GPS_L + 2.0, "BMP581 overlaps the GPS in X"
assert BMP_POST_H >= INS_DEPTH, "BMP581 post shorter than the insert pilot"
# Rear corner boss sits at the back-right corner, low (top Z=15). The BMP
# posts start at Z 18.55, so an X overlap with that boss is fine.
_brx, _bry = lid_posts[3]
_bmp_low_z = min(z for _, z in bmp_holes + bmp_nubs) - BMP_POST_D / 2.0
assert BMP_X1 < _brx - BOSS_D / 2.0 - 0.4 or _bmp_low_z > WALL + LID_PAD_H + HOOD_BOSS_H + 0.5, \
    "BMP581 hits the rear-right hood boss"

# ----------------------------------------------------------------------------- BASE
def boss(points, top_z, with_insert=True, d=BOSS_D):
    s = cq.Workplane("XY").pushPoints(points).circle(d/2).extrude(top_z)
    if with_insert:
        s = s.faces(">Z").workplane().pushPoints(points).hole(INS_HOLE_D, INS_DEPTH)
        relief = min(INS_DEPTH + SCREW_RELIEF_EXTRA, top_z - SCREW_RELIEF_FLOOR)
        if relief > INS_DEPTH:
            s = s.faces(">Z").workplane().pushPoints(points).hole(SCREW_RELIEF_D, relief)
    return s

def slab(x0, y0, z0, x1, y1, z1):
    """Axis-aligned box. Callers overlap neighbours by ~0.2 mm so the fuse is a volume."""
    return (cq.Workplane("XY")
            .box(x1 - x0, y1 - y0, z1 - z0, centered=False)
            .translate((x0, y0, z0)))

def _u(a, b):
    return b if a is None else a.union(b)

# Right-wall lip, split through the thickness. Inner tongue stays on the
# plate; outer tongue is on the hood and hides the seam.
X_IN, X_OUT = OX - WALL, OX
X_SPLIT = OX - LAP_T
X_BASE_T = X_SPLIT - LAP_X_GAP
X_HOOD_T = X_SPLIT + LAP_X_GAP

def cable_clip(cx, cy, axis='x', slot_w=2.60, wall_t=1.5, h=3.4, length=5.0,
               nib=0.26, roof_t=0.9):
    # Snug snap clip for the 2.48 mm coax; see v2 notes.
    roof_z = h - roof_t
    g = None
    for s in (-1, 1):
        off  = s * (slot_w/2 + wall_t/2)
        noff = s * (slot_w/2 - nib/2)
        if axis == 'x':
            w  = (cq.Workplane("XY").box(length, wall_t, h, centered=(True,True,False))
                  .translate((cx, cy + off, WALL)))
            nb = (cq.Workplane("XY").box(length, nib, roof_t, centered=(True,True,False))
                  .translate((cx, cy + noff, WALL + roof_z)))
        else:
            w  = (cq.Workplane("XY").box(wall_t, length, h, centered=(True,True,False))
                  .translate((cx + off, cy, WALL)))
            nb = (cq.Workplane("XY").box(nib, length, roof_t, centered=(True,True,False))
                  .translate((cx + noff, cy, WALL + roof_z)))
        w = w.union(nb)
        g = w if g is None else g.union(w)
    try:
        g = g.faces(">Z").chamfer(0.25)
    except Exception:
        pass
    return g

def build_base():
    # Plate. The other three walls live on the hood.
    b = slab(0, 0, 0, OX, OY, WALL)

    # Perimeter groove the hood skirts drop into. Stopped short of the
    # corners so it doesn't break into the lid-screw counterbores.
    b = b.cut(slab(0, CORNER_SKIP, WALL - GROOVE_D,
                   WALL + GROOVE_IN, OY - CORNER_SKIP, WALL + 0.2))
    b = b.cut(slab(CORNER_SKIP, 0, WALL - GROOVE_D,
                   OX - CORNER_SKIP, WALL + GROOVE_IN, WALL + 0.2))
    b = b.cut(slab(CORNER_SKIP, OY - (WALL + GROOVE_IN), WALL - GROOVE_D,
                   OX - CORNER_SKIP, OY, WALL + 0.2))

    # Right bulkhead: sill under the Ethernet/USB shells follows the Pi.
    # Aft of the sockets the wall stays at SMA_BULK_TOP so the washer and
    # the top half-lap still land on plastic.
    b = _u(b, slab(X_IN, BULK_FRONT, 0, X_OUT, AFT_WALL_Y, PI_BOT_Z))
    b = _u(b, slab(X_IN, AFT_WALL_Y - 0.2, 0, X_OUT, BULK_BACK, SMA_BULK_TOP))
    # Inner tongues reach toward the corner bosses. The hood's outer tongue
    # slides down beside them.
    b = _u(b, slab(X_IN, LAP_BASE_Y0, 0, X_BASE_T, BULK_FRONT + 0.2, PI_BOT_Z))
    b = _u(b, slab(X_IN, BULK_BACK - 0.2, 0, X_BASE_T, OY - LAP_BASE_Y0, SMA_BULK_TOP))
    # Top lip aft of the USB sockets: outer half steps down, hood tongue fills it.
    b = b.cut(slab(X_SPLIT, AFT_WALL_Y, SMA_BULK_TOP - LAP_Z,
                   X_OUT, BULK_BACK, SMA_BULK_TOP + 0.5))

    # Pi posts: v2 insert pillars at the lowered stack height.
    b = _u(b, boss(pi_holes, PI_BOT_Z))
    b = _u(b, boss(gps_holes, WALL + GPS_PED_H))
    b = _u(b, boss(imu_holes, WALL + IMU_PED_H))
    b = _u(b, boss(imu_nubs,  WALL + IMU_PED_H, with_insert=False, d=4.0))
    # Cabin BMP581 is on the hood back wall, not the plate.
    # Local pads under the lid screws so the pan-head counterbore leaves plate.
    b = _u(b, boss(lid_posts, WALL + LID_PAD_H, with_insert=False, d=LID_PAD_D))

    if INSTALL_CLIPS:
        for (cx, cy, ax) in cable_clips:
            b = _u(b, cable_clip(cx, cy, ax))

    # Hood screws: M2.5 pan heads, counterbored flush from below.
    b = b.cut(cq.Workplane("XY").workplane(offset=-0.1).pushPoints(lid_posts)
              .circle(BASE_HOLE_D/2).extrude(WALL + LID_PAD_H + 0.3))
    b = b.cut(cq.Workplane("XY").workplane(offset=-0.1).pushPoints(lid_posts)
              .circle(LID_CB_D/2).extrude(LID_CB_DEPTH + 0.1))

    # SMA bulkhead, in line with the GPS jack.
    b = b.cut(cq.Workplane("YZ").workplane(offset=OX - WALL*1.5).center(SMA_Y, SMA_Z)
              .circle(SMA_D/2).extrude(WALL*3))
    return b

# ----------------------------------------------------------------------------- HOOD (exported as the lid)
def _bmp_wall_posts():
    """Insert posts and nubs on the hood back wall. Printable with 45° ribs."""
    y_tip = BMP_WALL_Y - BMP_POST_H
    s = None
    for x, z in bmp_holes:
        post = cq.Workplane("XZ", origin=(0, BMP_WALL_Y, 0)).center(x, z) \
                 .circle(BMP_POST_D / 2.0).extrude(BMP_POST_H)
        s = _u(s, post)
        # Rib toward the lid so the horizontal post is supported lid-down.
        rib = (cq.Workplane("XZ", origin=(0, BMP_WALL_Y, 0))
               .polyline([(x - 1.2, z), (x + 1.2, z), (x + 1.2, z + BMP_POST_H),
                          (x - 1.2, z + BMP_POST_H)])
               .close().extrude(BMP_POST_H))
        s = _u(s, rib)
    for x, z in bmp_nubs:
        s = _u(s, cq.Workplane("XZ", origin=(0, BMP_WALL_Y, 0)).center(x, z)
                 .circle(BMP_NUB_D / 2.0).extrude(BMP_POST_H))
    s = s.cut(cq.Workplane("XZ", origin=(0, y_tip - 0.1, 0))
              .pushPoints(bmp_holes).circle(INS_HOLE_D / 2.0)
              .extrude(-(INS_DEPTH + 0.1)))
    relief = min(INS_DEPTH + 2.0, BMP_POST_H + WALL - SCREW_RELIEF_FLOOR)
    if relief > INS_DEPTH:
        s = s.cut(cq.Workplane("XZ", origin=(0, y_tip - 0.1, 0))
                  .pushPoints(bmp_holes).circle(SCREW_RELIEF_D / 2.0)
                  .extrude(-(relief + 0.1)))
    return s

def _corner_bosses():
    """Short insert bosses, open at the bottom. The screw comes up from the plate."""
    s = None
    z0 = WALL + LID_PAD_H
    for px, py in lid_posts:
        s = _u(s, cq.Workplane("XY").workplane(offset=z0).center(px, py)
                 .circle(BOSS_D/2).extrude(HOOD_BOSS_H))
    s = s.cut(cq.Workplane("XY").workplane(offset=z0 - 0.1).pushPoints(lid_posts)
              .circle(INS_HOLE_D/2).extrude(INS_DEPTH + 0.1))
    relief = min(INS_DEPTH + SCREW_RELIEF_EXTRA, HOOD_BOSS_H - SCREW_RELIEF_FLOOR)
    if relief > INS_DEPTH:
        s = s.cut(cq.Workplane("XY").workplane(offset=z0 - 0.1).pushPoints(lid_posts)
                  .circle(SCREW_RELIEF_D/2).extrude(relief + 0.1))
    return s

def _wall_skirts():
    """Necks that drop into the plate groove. Corners are skipped with the groove."""
    z0, z1 = WALL - GROOVE_D + 0.2, WALL + 0.2
    s = slab(GROOVE_SIDE, CORNER_SKIP + 0.2, z0, WALL, OY - CORNER_SKIP - 0.2, z1)
    s = _u(s, slab(CORNER_SKIP + 0.2, GROOVE_SIDE, z0,
                   OX - CORNER_SKIP - 0.2, WALL, z1))
    s = _u(s, slab(CORNER_SKIP + 0.2, OY - WALL, z0,
                   OX - CORNER_SKIP - 0.2, OY - GROOVE_SIDE, z1))
    return s

def _right_side():
    """Corner legs full height, a band over the ports, and the sill lip aft of USB2."""
    z_top = OZ + 0.2
    y_rear_tongue = OY - HOOD_TONGUE_Y
    y_rear_boss = OY - BOSS_REACH
    s = slab(X_IN, 0, WALL, X_OUT, BOSS_REACH, z_top)                  # front leg
    s = _u(s, slab(X_HOOD_T, BOSS_REACH - 0.2, WALL, X_OUT, HOOD_TONGUE_Y, z_top))
    s = _u(s, slab(X_IN, y_rear_boss, WALL, X_OUT, OY, z_top))          # rear leg
    s = _u(s, slab(X_HOOD_T, y_rear_tongue, WALL, X_OUT, y_rear_boss + 0.2, z_top))
    # Band above the shells, tying the two legs together.
    s = _u(s, slab(X_IN, HOOD_TONGUE_Y - 0.2, PORT_TOP, X_OUT, y_rear_tongue + 0.2, z_top))
    # Aft of USB2 the wall comes down onto the SMA bulkhead lip.
    z_outer = SMA_BULK_TOP - LAP_Z + LAP_CLEAR
    z_inner = SMA_BULK_TOP + LAP_CLEAR
    s = _u(s, slab(X_IN, AFT_WALL_Y, z_inner, X_BASE_T, y_rear_tongue + 0.2, PORT_TOP + 0.2))
    s = _u(s, slab(X_HOOD_T, AFT_WALL_Y, z_outer, X_OUT, y_rear_tongue + 0.2, PORT_TOP + 0.2))
    return s

def _pi_usbc_port(hood):
    """Pi 5 USB-C power. Pilaster brings the hood to 0.3 mm off the board."""
    y_face = WALL + CLR_F - 0.3
    pil_y0 = WALL - 0.4
    # Front-left Pi post is inboard of this pilaster. Keep the window sill
    # 2 mm below the USB-C opening so the plug can seat.
    pil_z0 = USBC_CZ - USBC_WIN_H/2 - 2.0
    hood = _u(hood, slab(USBC_CX - (USBC_WIN_W + 4)/2, pil_y0, pil_z0,
                         USBC_CX + (USBC_WIN_W + 4)/2, y_face, USBC_CZ + USBC_WIN_H/2 + 2.0))
    z0 = USBC_CZ - USBC_WIN_H/2
    hood = hood.cut(cq.Workplane("XY")
                    .box(USBC_WIN_W, 2*(WALL + CLR_F), USBC_WIN_H, centered=(True, True, False))
                    .translate((USBC_CX, WALL, z0)))
    # Outer lead-in so a USB-C overmold can seat.
    hood = hood.cut(cq.Workplane("XY")
                    .box(USBC_WIN_W + 3, 2.4, USBC_WIN_H + 3, centered=(True, True, False))
                    .translate((USBC_CX, 0.0, USBC_CZ - (USBC_WIN_H + 3)/2)))
    # Sill chamfer so the frame can slide down past the jack.
    x0 = USBC_CX - (USBC_WIN_W + 6)/2
    cham = (cq.Workplane("YZ").workplane(offset=x0)
            .moveTo(y_face, z0).lineTo(y_face - 1.6, z0).lineTo(y_face, z0 - 1.6)
            .close().extrude(USBC_WIN_W + 6))
    return hood.cut(cham)

def build_lid():
    z_top = OZ + 0.2
    lid = slab(0, 0, OZ, OX, OY, OZ + LID_T)
    lid = _u(lid, slab(0, 0, WALL, WALL, OY, z_top))            # left
    lid = _u(lid, slab(0, 0, WALL, OX, WALL, z_top))            # front
    lid = _u(lid, slab(0, OY - WALL, WALL, OX, OY, z_top))      # back
    lid = _u(lid, _right_side())
    lid = _u(lid, _wall_skirts())
    lid = _u(lid, _corner_bosses())
    lid = _u(lid, _bmp_wall_posts())
    # Plate pads rise 2 mm into the corner walls. Pocket them so the hood
    # can sit down; the insert bosses start on the pad tops.
    lid = lid.cut(cq.Workplane("XY").workplane(offset=WALL - 0.1).pushPoints(lid_posts)
                  .circle(LID_PAD_D/2 + 0.25).extrude(LID_PAD_H + 0.35))
    lid = _pi_usbc_port(lid)

    # Cooler exhaust — left wall, two groups flanking the FPC keep-out.
    slot = cq.Workplane("XY").box(WALL*3, SLOT_W, VENT_H, centered=(True, True, False))
    for y in vent_ys:
        lid = lid.cut(slot.translate((0, y, VENT_Z0)))

    # intake grille over the cooler (air path: lid -> around the HAT -> fan)
    pts, n = [], int(INTAKE_R/INTAKE_PITCH)+1
    for i in range(-n, n+1):
        for j in range(-n, n+1):
            px, py = i*INTAKE_PITCH, j*INTAKE_PITCH
            if px*px+py*py <= (INTAKE_R-INTAKE_HOLE_D/2)**2:
                pts.append((cooler_cx+px, cooler_cy+py))
    lid = lid.cut(cq.Workplane("XY").pushPoints(pts).circle(INTAKE_HOLE_D/2)
                  .extrude(LID_T+1).translate((0,0,OZ-0.5)))

    # Viewing aperture through the lid (measured glass + 1 mm). The outer
    # face stays flat so it can sit on the bed.
    lid = lid.cut(cq.Workplane("XY").box(oled_win_x, oled_win_y, LID_T + 2, centered=True)
                  .translate((oled_cx, oled_cy, OZ + LID_T / 2.0)))

    # Ear pocket from the underside. Depth seats a 1.6 mm FR4 so the glass
    # is flush with the lid top. Rectangular: the route-outs have no FR4,
    # and this cut does not pierce the lid.
    lid = lid.cut(cq.Workplane("XY").box(oled_pocket_x, oled_pocket_y, OLED_POCKET_D + 0.2, centered=True)
                  .translate((oled_cx, oled_cy, OZ + OLED_POCKET_D / 2.0 - 0.1)))

    # M2.5 countersunk through-bolts, head on the lid top, nut under the ear.
    lid = lid.cut(cq.Workplane("XY").pushPoints(oled_bolts)
                  .circle(OLED_BOLT_D / 2.0)
                  .extrude(LID_T + 2).translate((0, 0, OZ - 0.5)))
    for bx, by in oled_bolts:
        cone = cq.Solid.makeCone(CSK_D / 2.0, OLED_BOLT_D / 2.0, OLED_CSK_H + 0.05,
                                 cq.Vector(bx, by, OZ + LID_T + 0.05),
                                 cq.Vector(0, 0, -1))
        lid = lid.cut(cq.Workplane("XY").newObject([cone]))

    # PBS110D, +X of the PCB. Through hole Ø7.2; hex seat from the inside
    # so the body cannot turn while the nut is tightened from the outside.
    lid = lid.cut(cq.Workplane("XY").pushPoints([(oled_btn_x, oled_btn_y)])
                  .circle(OLED_BTN_D / 2.0)
                  .extrude(LID_T + 2).translate((0, 0, OZ - 0.5)))
    hex_cut = (cq.Workplane("XY")
               .polygon(6, OLED_BTN_HEX_AC)
               .extrude(OLED_BTN_RECESS_D + 0.15)
               .translate((oled_btn_x, oled_btn_y, OZ - 0.15)))
    lid = lid.cut(hex_cut)

    # flanking exhaust slots left/right of the OLED (bay still vents)
    for sx in (oled_cx - OLED_PCB_X / 2.0 - OLED_FLANK_GAP,
               oled_cx + OLED_PCB_X / 2.0 + OLED_FLANK_GAP):
        lid = lid.cut(cq.Workplane("XY").box(SLOT_W, 22.0, LID_T + 1, centered=True)
                      .translate((sx, oled_cy, OZ + LID_T / 2.0)))
    return lid

# ----------------------------------------------------------------------------- QC PNG (top view, unique per OLED lid revision)
def _png_rgb(path, rows):
    import struct, zlib
    h, w = len(rows), len(rows[0])
    def chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xffffffff
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)
    raw = b"".join(b"\x00" + bytes(c for p in row for c in p) for row in rows)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))

def write_lid_qc_png(path):
    """Top view of the tray/hood split. A new filename per shape revision."""
    scale = 4  # px / mm
    w, h = int(OX * scale) + 1, int(OY * scale) + 1
    bg, wall, cut, win, btn = (40, 44, 52), (180, 186, 196), (20, 22, 26), (220, 230, 255), (240, 180, 80)
    recess, bolt = (96, 104, 116), (200, 90, 70)
    bulk = (70, 120, 150)
    rows = [[bg] * w for _ in range(h)]

    def fill_rect(x0, y0, x1, y1, color):
        ix0, iy0 = max(0, int(x0 * scale)), max(0, int(y0 * scale))
        ix1, iy1 = min(w - 1, int(x1 * scale)), min(h - 1, int(y1 * scale))
        for y in range(iy0, iy1 + 1):
            row = rows[h - 1 - y]  # Y-up
            for x in range(ix0, ix1 + 1):
                row[x] = color

    def fill_circle(cx, cy, r, color):
        ir = int(r * scale) + 1
        icx, icy = int(cx * scale), int(cy * scale)
        r2 = (r * scale) ** 2
        for y in range(max(0, icy - ir), min(h, icy + ir + 1)):
            row = rows[h - 1 - y]
            for x in range(max(0, icx - ir), min(w, icx + ir + 1)):
                if (x - icx) ** 2 + (y - icy) ** 2 <= r2:
                    row[x] = color

    fill_rect(0, 0, OX, OY, wall)
    fill_rect(X_IN, BULK_FRONT, X_OUT, BULK_BACK, bulk)
    fill_rect(X_IN, HOOD_TONGUE_Y, X_OUT, AFT_WALL_Y, cut)   # port mouth
    fill_rect(USBC_CX - USBC_WIN_W/2, 0, USBC_CX + USBC_WIN_W/2, WALL, cut)
    n = int(INTAKE_R / INTAKE_PITCH) + 1
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            px, py = i * INTAKE_PITCH, j * INTAKE_PITCH
            if px * px + py * py <= (INTAKE_R - INTAKE_HOLE_D / 2) ** 2:
                fill_circle(cooler_cx + px, cooler_cy + py, INTAKE_HOLE_D / 2, cut)
    fill_rect(oled_cx - oled_pocket_x / 2, oled_cy - oled_pocket_y / 2,
              oled_cx + oled_pocket_x / 2, oled_cy + oled_pocket_y / 2, recess)
    fill_rect(oled_cx - oled_win_x / 2, oled_cy - oled_win_y / 2,
              oled_cx + oled_win_x / 2, oled_cy + oled_win_y / 2, win)
    for bx, by in oled_bolts:
        fill_circle(bx, by, CSK_D / 2, bolt)
        fill_circle(bx, by, OLED_BOLT_D / 2, cut)
    fill_circle(oled_btn_x, oled_btn_y, OLED_BTN_HEX_AF / 2, recess)
    fill_circle(oled_btn_x, oled_btn_y, OLED_BTN_D / 2, btn)
    for sx in (oled_cx - OLED_PCB_X / 2.0 - OLED_FLANK_GAP,
               oled_cx + OLED_PCB_X / 2.0 + OLED_FLANK_GAP):
        fill_rect(sx - SLOT_W / 2, oled_cy - 11, sx + SLOT_W / 2, oled_cy + 11, cut)
    for px, py in lid_posts:
        fill_circle(px, py, BOSS_D/2, btn)
        fill_circle(px, py, BASE_HOLE_D/2, cut)
    fill_circle(OX - WALL/2, SMA_Y, SMA_D/2, cut)
    _png_rgb(path, rows)

def write_base_qc_png(path):
    """Base top view (Pi posts) beside the bottom view (lid-screw counterbores)."""
    scale = 4
    gap = 8
    pw, ph = int(OX * scale) + 1, int(OY * scale) + 1
    w, h = pw * 2 + gap, ph
    bg, plate, post, hole, cb, bulk = (
        (40, 44, 52), (180, 186, 196), (90, 150, 110), (20, 22, 26), (200, 90, 70), (70, 120, 150))
    rows = [[bg] * w for _ in range(h)]

    def put(x, y, color, xoff):
        if 0 <= x < pw and 0 <= y < ph:
            rows[ph - 1 - y][x + xoff] = color

    def fill_rect(x0, y0, x1, y1, color, xoff):
        for y in range(max(0, int(y0 * scale)), min(ph, int(y1 * scale) + 1)):
            for x in range(max(0, int(x0 * scale)), min(pw, int(x1 * scale) + 1)):
                put(x, y, color, xoff)

    def fill_circle(cx, cy, r, color, xoff):
        ir = int(r * scale) + 1
        icx, icy = int(cx * scale), int(cy * scale)
        r2 = (r * scale) ** 2
        for y in range(max(0, icy - ir), min(ph, icy + ir + 1)):
            for x in range(max(0, icx - ir), min(pw, icx + ir + 1)):
                if (x - icx) ** 2 + (y - icy) ** 2 <= r2:
                    put(x, y, color, xoff)

    # Left: top of the plate. Right: bottom, X mirrored so the front edge stays down.
    fill_rect(0, 0, OX, OY, plate, 0)
    fill_rect(X_IN, BULK_FRONT, X_OUT, BULK_BACK, bulk, 0)
    for hx, hy in pi_holes:
        fill_circle(hx, hy, BOSS_D / 2, post, 0)
        fill_circle(hx, hy, INS_HOLE_D / 2, hole, 0)
    for hx, hy in gps_holes + imu_holes:
        fill_circle(hx, hy, BOSS_D / 2, post, 0)
        fill_circle(hx, hy, INS_HOLE_D / 2, hole, 0)
    for px, py in lid_posts:
        fill_circle(px, py, LID_PAD_D / 2, post, 0)
        fill_circle(px, py, BASE_HOLE_D / 2, hole, 0)

    xoff = pw + gap
    fill_rect(0, 0, OX, OY, plate, xoff)
    for px, py in lid_posts:
        fill_circle(OX - px, py, LID_CB_D / 2, cb, xoff)
        fill_circle(OX - px, py, BASE_HOLE_D / 2, hole, xoff)
    _png_rgb(path, rows)

def _inside(shape, x, y, z):
    return bool(shape.isInside((x, y, z)))

def audit(base, hood):
    """H1–H8. Fail with the requirement id before any export."""
    assert len(base.solids().vals()) == 1, "base is not a single solid"
    assert len(hood.solids().vals()) == 1, "hood is not a single solid"
    bs, hs = base.val(), hood.val()

    def need(shape, p, want, msg):
        got = _inside(shape, *p)
        assert got is want, f"{msg}: inside={got} at {p}"

    # OLED lid. Glass opening, ear pocket, no cable slot, bolts, flat face.
    z_mid = OZ + LID_T / 2.0
    z_lip = OZ + LID_T - 0.25
    z_pocket = OZ + OLED_POCKET_D / 2.0
    z_above = OZ + LID_T + 0.4
    need(hs, (oled_cx, oled_cy, z_mid), False, "O1 window is closed")
    need(hs, (oled_cx, oled_cy, z_above), False, "O1 window is covered above the lid")
    y_land = oled_cy + OLED_BOLT_DY - (CSK_D / 2.0 + 0.55)
    need(hs, (oled_cx + OLED_BOLT_DX, y_land, z_lip), True,
         "O1 countersink breaks the window land")
    bx, by = oled_bolts[0]
    need(hs, (bx, by, z_mid), False, "O8 ear bolt hole is closed")
    need(hs, (bx, by, z_lip), False, "O8 ear countersink is closed")
    need(hs, (oled_cx, oled_cy + OLED_PCB_Y / 2.0 - 0.4, z_pocket), False,
         "O2 ear pocket is missing")
    need(hs, (oled_cx, oled_cy + OLED_BOLT_DY, z_lip), True,
         "O3 route-out is a through slot")
    need(hs, (oled_cx, oled_cy - oled_pocket_y / 2.0 - 1.5, z_mid), True,
         "O3 cable slot is still open")
    need(hs, (oled_btn_x, oled_btn_y, z_mid), False, "O4 button hole is closed")
    need(hs, (oled_btn_x + OLED_BTN_HEX_AF / 2.0 - 0.4, oled_btn_y, OZ + 0.5),
         False, "O4 button hex recess is missing")
    # CadQuery hex has a vertex on +X and a flat on +Y. A round pocket of
    # radius HEX_AF/2 would leave plastic at the vertex and cut the flat.
    need(hs, (oled_btn_x + OLED_BTN_HEX_AC / 2.0 - 0.35, oled_btn_y, OZ + 0.5),
         False, "O4 button hex vertex is missing")
    need(hs, (oled_btn_x, oled_btn_y + OLED_BTN_HEX_AF / 2.0 + 0.35, OZ + 0.5),
         True, "O4 button recess is round, not hex")
    need(hs, (oled_btn_x + OLED_BTN_HEX_AF / 2.0 - 0.4, oled_btn_y,
              OZ + LID_T - 0.4), True, "O4 button recess broke through the lid")
    need(hs, (oled_btn_x + OLED_BTN_D / 2.0 + 0.6, oled_btn_y, OZ + LID_T - 0.4),
         True, "O4 button land beside the hole is missing")
    for sx in (oled_cx - OLED_PCB_X / 2.0 - OLED_FLANK_GAP,
               oled_cx + OLED_PCB_X / 2.0 + OLED_FLANK_GAP):
        need(hs, (sx, oled_cy, z_mid), False, "O6 flanking vent is closed")
    deck_xy = (oled_cx, oled_cy + oled_win_y / 2.0 + 1.2)
    need(hs, (*deck_xy, z_above), False, "O7 screen frame still stands above the lid")
    need(hs, (*deck_xy, OZ + LID_T - 0.3), True, "O7 lid deck is missing beside the window")
    need(hs, (OX / 2.0, WALL + 8.0, z_above), False, "O7 something stands above the lid face")

    # y=35 sits between the exhaust slots.
    need(bs, (WALL/2, 35, 20), False, "H1 plate grew a left wall")
    need(hs, (WALL/2, 35, 20), True, "H1 hood is missing the left wall")
    need(hs, (USBC_CX, WALL/2, USBC_CZ), False, "H2 Pi USB-C is closed")
    need(hs, (USBC_CX, WALL + 1.5, USBC_CZ), False, "H2 Pi USB-C pilaster is closed")
    # Front-left Pi post occupies this point. The USB-C pilaster must not.
    ix, iy = imu_holes[0]
    need(bs, (ix, iy, WALL + IMU_PED_H - 1.0), False, "IMU insert is closed")
    need(bs, (ix + 2.2, iy, WALL + IMU_PED_H - 1.0), True, "IMU post is missing")
    need(bs, (ix + 2.2, iy, WALL + IMU_PED_H + 0.6), False,
         "IMU post is still at the old 12 mm height")
    bx, bz = bmp_holes[0]
    need(hs, (bx + 2.2, BMP_WALL_Y - 3.0, bz), True, "BMP581 wall post is missing")
    need(hs, (bx, BMP_WALL_Y - BMP_POST_H + 1.0, bz), False,
         "BMP581 wall insert is closed")
    need(bs, (bx, BMP_WALL_Y - 8.0, WALL + 4.0), False,
         "BMP581 post is still on the plate")
    need(bs, (pi_holes[0][0], pi_holes[0][1], PI_BOT_Z - 1.0), False,
         "H8 Pi post insert is closed")
    need(bs, (pi_holes[0][0] + 2.2, pi_holes[0][1], PI_BOT_Z - 1.0), True,
         "H8 Pi post is missing")
    need(bs, (pi_holes[0][0], pi_holes[0][1], 1.0), True,
         "H8 Pi post is open through the floor")
    need(hs, (12.5, 6.2, 4.0), False, "H8 USB-C pilaster hits a Pi post")
    # Former X1200 openings stay closed: charge window, button, LED slot.
    need(hs, (PIx0 + 52.5, WALL/2, PI_BOT_Z + 4), True, "H3 leftover X1200 charge window")
    need(hs, (WALL/2, PIy0 + PI_W - 14.0, max(WALL + 2.0, PI_BOT_Z - 4.0)), True,
         "H3 leftover X1200 button hole")
    need(hs, (WALL/2, FPC_CY, WALL + 5.0), True, "H3 leftover X1200 LED slot")
    y_port = (BULK_FRONT + USB_BACK) / 2
    need(bs, (OX - WALL/2, y_port, PI_BOT_Z - 2), True, "H4 no sill under the ports")
    need(bs, (OX - WALL/2, y_port, PI_BOT_Z + 4), False, "H4 sill rises into the ports")
    need(bs, (OX - WALL/2, SMA_Y, SMA_Z), False, "H5 SMA hole is closed")
    need(bs, (OX - WALL/2, SMA_Y, SMA_Z + SMA_WASHER_D/2 + 0.4), True,
         "H5 no bulkhead above the SMA washer")
    need(bs, (X_IN + 0.4, SMA_Y, SMA_BULK_TOP - 0.4), True, "H5 aft bulkhead is short")
    need(bs, (OX - WALL/2, (BULK_FRONT + USB_BACK) / 2, PI_BOT_Z + 1.0), False,
         "H4 port sill did not drop with the Pi")
    need(hs, (OX - WALL/2, PIy0 + 10, PI_BOT_Z + 8), False, "H6 hood fills the port mouth")
    need(bs, (OX - WALL/2, PIy0 + 10, PI_BOT_Z + 8), False, "H6 plate fills the port mouth")
    px, py = lid_posts[0]
    need(bs, (px, py, WALL/2), False, "H7 corner screw hole missing")
    need(bs, (px + 2.4, py, 0.4), False, "H7 pan-head counterbore missing")
    need(bs, (px + 2.4, py, LID_CB_DEPTH + 0.3), True, "H7 counterbore broke through the plate")
    need(hs, (px + 2.2, py, WALL + LID_PAD_H + 3), True, "H7 corner boss missing")
    need(hs, (px, py, WALL + LID_PAD_H + 1.0), False, "H7 insert is not open from below")
    need(hs, (px, py, WALL + LID_PAD_H/2), False, "H7 hood does not pocket the lid-screw pad")
    need(bs, (px + 2.2, py, WALL + LID_PAD_H/2), True, "H7 lid-screw pad missing")
    # Vertical lip: inner tongue on the plate, outer tongue on the hood.
    y_lap = (LAP_BASE_Y0 + HOOD_TONGUE_Y) / 2
    z_lip = PI_BOT_Z - 1.0
    need(bs, ((X_IN + X_BASE_T)/2, y_lap, z_lip), True, "H4 base lip tongue missing")
    need(hs, ((X_HOOD_T + X_OUT)/2, y_lap, z_lip), True, "H4 hood lip tongue missing")
    gap_x = (X_BASE_T + X_HOOD_T) / 2
    need(bs, (gap_x, y_lap, z_lip), False, "H8 base fills the lip gap")
    need(hs, (gap_x, y_lap, z_lip), False, "H8 hood fills the lip gap")
    # The walls sit on the plate, so the two solids share a face. A 0.05 mm
    # lift is smaller than every designed gap; anything still overlapping is a
    # real collision.
    lifted = hood.translate((0, 0, 0.05))
    both = base.intersect(lifted)
    solids = both.solids().vals()
    vol = sum(s.Volume() for s in solids)
    if vol >= 1.0:
        for s in solids:
            bb = s.BoundingBox()
            print(f"H8 overlap {s.Volume():.2f} mm^3  "
                  f"X {bb.xmin:.2f}..{bb.xmax:.2f}  "
                  f"Y {bb.ymin:.2f}..{bb.ymax:.2f}  "
                  f"Z {bb.zmin:.2f}..{bb.zmax:.2f}")
    assert vol < 1.0, f"H8 hood intersects the plate by {vol:.2f} mm^3"

# ----------------------------------------------------------------------------- BUILD + EXPORT
if __name__ == "__main__":
    base = build_base()
    lid  = build_lid()
    audit(base, lid)

    # Hood prints lid-down, walls up. The outer face is flat on the bed.
    asm_bb = lid.val().BoundingBox()
    assert abs(asm_bb.zmax - (OZ + LID_T)) < 0.05, \
        f"O7 hood top is {asm_bb.zmax:.2f}, lid face is {OZ + LID_T:.2f}"
    lid_print = lid.rotate((0,0,0),(1,0,0),180)
    pre = lid_print.val().BoundingBox()
    lid_print = lid_print.translate((-pre.xmin, -pre.ymin, -pre.zmin))

    def on_bed(x, y):
        """A point 0.3 mm under the outer face must land on the bed and be plastic."""
        z = OZ + LID_T - 0.3
        p = (x - pre.xmin, -y - pre.ymin, -z - pre.zmin)
        assert lid_print.val().isInside(p), f"O7 deck is not on the bed at {p}"
        assert p[2] < 0.5, f"O7 bed face is {p[2]:.2f} mm up at {p}"

    on_bed(oled_cx, oled_cy + oled_win_y / 2.0 + 1.2)
    on_bed(OX / 2.0, WALL + 15.0)

    cq.exporters.export(base, "case_base.step")
    cq.exporters.export(base, "case_base.stl", tolerance=0.05)
    cq.exporters.export(lid_print, "case_lid.step")
    cq.exporters.export(lid_print, "case_lid.stl", tolerance=0.05)
    cq.exporters.export(lid, "_lid_asm.stl", tolerance=0.05)   # assembled, render only

    asm = cq.Assembly()
    asm.add(base, name="base", color=cq.Color(0.30,0.45,0.65))
    asm.add(lid,  name="lid",  color=cq.Color(0.75,0.78,0.82))
    asm.save("case_assembly.step")

    write_lid_qc_png("case_v5_hub_revisions_20261230.png")
    write_base_qc_png("case_v5_imu_posts_20261230.png")

    print(f"Outer footprint : {OX:.1f} x {OY:.1f} x {OZ+LID_T:.1f} mm (flat lid, no visor)")
    print(f"Bulkhead Y {BULK_FRONT:.1f}..{BULK_BACK:.1f}, sill Z {PI_BOT_Z:.1f}, "
          f"SMA wall Z {SMA_BULK_TOP:.2f}; "
          f"vertical lip {HOOD_TONGUE_Y - LAP_BASE_Y0:.2f} mm")
    print(f"Z-stack: floor {WALL:.1f} | Pi post top {PI_BOT_Z:.1f} | "
          f"Pi deck {PI_DECK_Z:.1f} | cooler top {COOLER_TOP_Z:.1f} | "
          f"HAT top {HAT_TOP_Z:.1f} | stack top {STACK_TOP_Z:.1f} | lid underside {OZ:.1f}")
    print(f"Pi USB-C window {USBC_WIN_W:.1f}x{USBC_WIN_H:.1f} @ "
          f"({USBC_CX:.1f},{USBC_CZ:.1f})")
    print(f"OLED window {oled_win_x:.2f}x{oled_win_y:.2f} @ ({oled_cx:.1f},{oled_cy:.1f}); "
          f"pocket {oled_pocket_x:.2f}x{oled_pocket_y:.2f} deep {OLED_POCKET_D:.2f}; "
          f"button Ø{OLED_BTN_D:.1f} hex AF {OLED_BTN_HEX_AF:.1f} recess "
          f"{OLED_BTN_RECESS_D:.1f} land {OLED_BTN_LAND:.1f} @ "
          f"({oled_btn_x:.1f},{oled_btn_y:.1f})")
    print(f"IMU posts Ø{BOSS_D:.1f} x {IMU_PED_H:.2f} (was 12.00)")
    print(f"BMP581 lid-wall posts Ø{BMP_POST_D:.1f} x {BMP_POST_H:.1f} at "
          f"X {BMP_X0:.1f}..{BMP_X1:.1f}, Z {BMP_Z0:.1f}..{BMP_Z1:.1f}")
    print(f"OLED ear bolts: 4× M2.5×8 countersunk, Ø{OLED_BOLT_D:.1f}, "
          f"nut under the ear (FR4 assumed {OLED_PCB_T:.1f} mm)")
    print(f"Pi posts Ø{BOSS_D:.1f} x {PI_POST_H:.2f} with insert pilot "
          f"Ø{INS_HOLE_D:.2f} x {INS_DEPTH:.2f}")
    print(f"Lid screws: M2.5x8 pan, counterbore Ø{LID_CB_D:.1f} x {LID_CB_DEPTH:.1f}, "
          f"pad Ø{LID_PAD_D:.1f} x {LID_PAD_H:.1f}, plate left "
          f"{WALL + LID_PAD_H - LID_CB_DEPTH:.1f} mm")
    print(f"HAT stack screws: M2.5x25, {_HAT_SCREW_PAST_PI:.1f} mm into the post insert")
    print("Exported base/lid .step/.stl (+ assembly, QC PNG). "
          "Lid STL is the hood, print-oriented (lid on the bed, walls up).")
