# Wing pod v3 — non-negotiable requirements

Source of truth for agents and humans editing `wing_pod_v3.py`.
After any geometry change: regenerate, then run `validate_pod.py` (must exit 0)
before calling an STL print-ready.

```bash
cd enclosures/pod && uv run --project .. python wing_pod_v3.py
cd enclosures/pod && uv run --project .. python validate_pod.py
```

## P0 — Build volume (governing constraint)

**This is the requirement that decides every other length in the design.** It
was only implicit in v2, and the cost of leaving it implicit was a 12 mm tail.

| ID | Requirement |
|----|-------------|
| P0 | Every printed part fits the **AnkerMake M5C** build volume **220 × 220 × 250 mm** with ≥10 mm margin in X/Y for skirt/brim — a rotated AABB of **210 × 210 × 250**. Body halves print **outer skin down** and may be rotated **45° about Z**, so for a half of length `L` and height `H` the governing inequality is `(L + H)/√2 ≤ 210`, i.e. **`L + H ≤ 297 mm`**. Asserted at import and re-checked per exported solid. **Do not buy bed fit by silently shortening the nose or tail** — re-proportion the section, or split the part and say so. |

v2: 216 + 77 = 293 (and a 12 mm tail). v3: 235 + 61 = 296, 45° AABB 209.3 mm.

## Envelope & aero

| ID | Requirement |
|----|-------------|
| A1 | Overall **~235 × 52 × 61 mm** (L×W×H); asymmetric about the seam (thin left cover, wider right for the electronics land). `OUTER_H` is set by the battery pocket between the flange rails (see L1), `OUTER_W` by the board land. |
| A2 | The **entire outer mold line is ONE loft over ONE parametric section family** (`section_wire`). Nose, midbody and boattail are stations of that family. There is no `mid ∪ nose ∪ tail` fuse and there must never be one again. |
| A3 | Nose fairing ≥ **0.8 × D_eq**, boattail ≥ **1.1 × D_eq**. Nose mouth fairs into the SUN **Ø10.65 smooth barrel** with a print-durable lip (`NOSE_LIP_WALL` ≥ 1.5 mm radial — 0.7 mm PETG tore on the left half). Tips sit **on the seam**; v2 had to hold them off it to keep an OCCT fuse alive, and that constraint is gone. |
| A5 | **No planar freestream-facing butt** anywhere. This now holds *by construction*: the section laws are C1 (`_nose_law` has f'(1)=0, `_tail_law` has g'(0)=0), so the fairing↔midbody joins have no slope step to create one. |
| A6 | **Flat top** for the wing-fairing mate, running the full length aft of the nose: real chord width, genuinely planar (validated as planar faces at `z = OUTER_H`, not merely "near" it). Top edge may be square; a ~1.2 mm radius is kept so OCCT never sees a zero-length arc. |
| A7 | **Flat bottom** forward so the pod stands upright; the boattail sweeps it up. Bottom↔side edge carries an aero radius (`BOTTOM_EDGE_R`) that is **section-native** — a corner radius in the wire, not a post-hoc fillet. v2 disabled it entirely because a fillet would not fuse with the ogives. |
| A8 | Both halves reach a real nose tip (xmin ≈ 0). |
| A9 | Tail tip stays **fused** to each half (xmax ≈ `OUTER_L`); no dropped scrap, no flat nub. |
| A10 | The OML is **C1-continuous**: max slope jump across the section laws < 0.06. Validator samples 2000 stations. |
| A11 | Max boattail surface angle to the freestream ≤ **12°**. Each of the three tapers (left side, right side, bottom upsweep) is budgeted separately — a *proportional* split loads ~12 mm of the 15 mm width reduction onto the +Y side alone and measures 13.2°. |
| A12 | Report and bound **fineness ratio** (≥ 3.70) and **base/frontal** (≤ 0.70). Current: 3.71 and 0.70. Fineness is payload-limited, not shape-limited — `OUTER_H` is the battery pocket and `OUTER_W` is the board land. |

## Shell seal

| ID | Requirement |
|----|-------------|
| S1 | The closed L+R cavity has **no freestream openings** except: (1) Prandtl/SUN tip mouth, (2) multi-hole static array into the isolated BMP bay, (3) the **aft service panel** opening and its cluster cuts, (4) the **labyrinth drain**. **Nothing pierces the +Y skin except the static array** — the service cluster moved to the aft face precisely so the side skin has no cutouts and no local pad. No exterior battery door: the pack goes in from the open mating face before close-up. |
| S2 | Mating faces seal with an O-cord in the right-half groove and/or RTV on the flange. The groove **hugs the skin** (`WALL + GASKET_W/2`) so the battery notch cannot reach it. |
| S3 | Static-port holes open **only** into an isolated BMP plenum, formed by a **separate cup** (`static_bay.stl`) that seals to a flat land on the +Y wall with a foam/RTV gasket and four M2.5 into land inserts (Qwiic glands in the cup). The BMP **mounts inside the cup on the bench**: heat-set its floor inserts through the open mouth, mate both Qwiic cables with the board outside the cup, lower the board so the mated plugs slide down slots that open to the mouth, pack each slot with foam, RTV the outside, then bolt the finished bay to the land. Each slot is 8.4 mm wide. The foam compresses against the tray land so the cup-to-tray seal stays closed. The tray keeps only the flange inserts and the hole array — no BMP posts on the wall. Mounting the BMP on the open tray wall first forced fishing live plugs through the glands under the cup and sheared connectors. Integral walls plus a service window also fail: the window must pass a heat-set iron yet leave a sealing frame, and at that board size it does neither. |
| W1 | **Minimum wall.** Stepping inward from the outer skin by `0.55 × WALL` along the surface normal must land in material at every sampled point, except inside a declared S1 opening. This is the direct gate on the v2 failure. |

## Interior must stay interior

| ID | Requirement |
|----|-------------|
| I1 | Flange rail, pitot bulkheads, electronics land, standoffs and static-bay walls are **intersected with the outer envelope** before union. No locating nubs as a board mount. |
| I2 | Built halves must not protrude outside `full_body_solid(0)` (extra volume ≈ 0). |
| I3 | Wall-board mounts, static-bay land inserts and static holes exist **only on `pod_tray`**; BMP standoffs/nubs/inserts live on **`static_bay`** (cup floor); `pod_shell` carries the SUN cradle, battery and drain. Clamshell: heat-set inserts in the **shell** flange, clearance + counterbore through the **tray** — the reverse of this survived the clamshell inversion by three revisions and meant M2.5×43 screws through the deep half. **Aft-panel inserts sit in the shell**, all four at y ≤ −5.5: an insert boss runs along X and would straddle the seam near y=0. |
| I4 | Mating face stays **open for install**, and the validator samples the cover's bay plus the battery and SUN insertion volumes to prove it. The SUN probe is the brass itself (smooth, thread, barrel), not the clearance bore: after the nose opened to Ø13.45 the old `CRADLE_R_SMOOTH` cylinder was wider than the clamp and barrel bores and reported fouling the SUN does not have. Every other check looks for *missing* material or material *outside* the envelope; none of them notices unwanted material sitting in the cavity. The flange is a **perimeter rail + local screw bosses**, not a bulkhead across the bay. |
| I5 | Wall boards **wall-mount** on the right +Y inner skin (XZ plane) on **raised standoffs** (PCB not flush on the land). Standoff/insert axes are **±Y** so heat-set irons enter from the open mating face — no floor posts in wells. The BMP is the exception: it mounts on the cup floor with the component face toward +Y (see S3). |
| I6 | Each board's **3-D keepout** stays inside the cavity and clear of neighbours, the battery and the cradle, with `BOARD_GAP` between columns. **Every separately-printed part must also fit where it sits**: `pm_cover`, `static_bay`, `sun_clamp` and `tail_panel` are built in assembly position and intersected against both halves. A part that is in neither half cannot foul either half until something checks — which is how the old `pm_tray`'s rim came to overlap the wall land by 1 mm. **I6″** additionally intersects the printed parts against EACH OTHER, after the bay's bosses and the cover's ears were generated from one position list and occupied the same 2 mm of Y. |
| I6′ | **A connector needs room, not just an outline.** Every board's *envelope* — its keepout plus a box per connector for the room the mated cable needs before it can bend — must clear every other envelope, the battery, the SUN and its cradle, the static bay, and the **pitot/static hose corridor**. This is the check print-3 needed and did not have: the MS4525's aft JST landed where the Boost had to go, and both boards individually fitted their footprints perfectly. Three obstacles in that list were absent until they bit — the SUN's shoulder bulkheads were modelled as discs about the bore when `_cradle_plate` actually boxes them over the full height; the static bay was not an obstacle at all, so the Pro Micro sat 3 mm inside its forward wall while the check reported clear; and nothing reserved the ~40 cm³ of bowl the tubing from the barbs to the MS4525 ports consumes. |
| I16 | **Every board's full PCB rectangle must clear the printed hardware.** I6′ never treated a flange screw boss as an obstacle — the rail box stops at z=6.50, and the Ø7 boss at the bottom rail reaches z=9.80 — so the MMC5983 could sit 1.30 mm inside that post and the check stayed green. The same check never saw the Pro Micro pocket: the pocket is on the cup's −Y back, outside the Y band of `cup_obstacles()`, so a 0.25 mm pocket clearance passed and the printed bay still had to be carved. I16 tests each board's PCB rectangle and connector envelope against every flange boss, requires Pro Micro pocket clearance of at least 0.40 mm per side, and I16′ intersects each PCB rectangle with the tray, shell, cup and cover. |
| I9 | **No invented holes.** A printed post is legitimate only if it is a measured hole from `BOARD_CALIPERS.md`, a nub or keeper that sheet explicitly calls for, or a tray fixing. v2 generated four corner standoffs per board regardless, which is how the MS4525 got two posts supporting nothing and the Pro Micro got four for holes it does not have. A measured hole whose world Z falls outside the insert-reach band is **demoted to a nub** rather than vetoing the placement — the Boost's upper pair lands above the top flange rail, and a hole you cannot fit an insert into is a nub whether the model says so or not. |
| I7 | **Every insert pilot must be physically reachable by a heat-set iron.** The validator sweeps a Ø`BOARD_POST_D` corridor along the iron's path — from the open mating face to the pilot for seam-access inserts, and from the open cup mouth to the pilot for cup-access BMP inserts — and fails if anything is in it. `insert_inventory()` in the model is the explicit list of all inserts and the axis each is entered on (`seam` / `aft` / `cup`). This is not a geometry property: the old static bay was a perfectly valid, watertight solid whose −Y frame simply left no corridor to the BMP's pilots when they lived on the tray wall. Aft-panel inserts are entered from outside the base and are free by construction. |
| I8 | **Every board must be RESTRAINED** — not merely screwed. The old rule was "at least two holes", which existed to catch a board whose fasteners had been forgotten. With the holes now measured that rule is simply wrong: the MMC5983 has one hole, the BMP581 has two on the same edge, and the Pro Micro has none. What matters is that nothing can rotate or rock — a screwed hole, a support nub, a keeper or a tray all count, and the validator checks the combination, not the count. |
| I15 | **A boss has to sit on the part it grows from.** `pm_cover` bosses are tested against `static_bay` built without those bosses: the boss footprint must already be material. A union of a boss that hangs past the bay is a valid solid, so I6 never sees it — which is how the aft bosses stuck off the back of the bay. |

## Print / export (AnkerMake M5C)

| ID | Requirement |
|----|-------------|
| P1 | Each of `pod_shell.stl`, `pod_tray.stl`, `tail_panel.stl`, `static_bay.stl`, `pm_cover.stl`, `sun_clamp.stl` is a **single solid**. |
| P2 | Each STL is **watertight** (zero boundary edges after tessellation). |
| P3 | Tessellation tight enough for P2 (`tol ≤ 0.03`, `ang ≤ 0.05`). |
| P4 | Body halves export **outer skin down**, cavity up, **rotated 45°** for the bed diagonal. Flange-down packed the cavity with support (print-3). Signs are per-side. |
| P5 | SUN-B protrudes **45 mm**. The nose bulkhead bore is Ø13.45 (`CRADLE_CLEAR_SMOOTH` 1.40 mm radial) so the printed hole does not bind; the mouth ahead of the bulkhead is Ø14.05. That bore also passes the Ø11.76 thread, so the Ø10.65→Ø11.76 step is **not** a positive stop. Axial location is the aft locating boss in the Ø6.03 cup, and the split clamp holds the threaded band. The aft pin must not bottom in the cup: `SUN_RECESS_BOSS_LEN` ≤ cup depth − 2.5 mm. The CAD mouth is circular; an oblong printed hole is a print artifact. |
| P6 | **All printed-joint screws** (clamshell, board, tray, static cover, aft panel) are **M2.5 into heat-set inserts** with **screw relief deeper than the insert**. No self-tap into PETG. LED holders use their own jam nuts. CAB-15464 USB ears are **M3 through-holes Ø3.3 + nuts behind the plate**. Rocker is snap-in. |
| P7 | Nose lip survives print/handling (`NOSE_LIP_WALL` ≥ 1.5 mm). |
| P8 | `static_bay.stl` is a single watertight solid, and prints **closed face down** so its flange tabs are a short overhang rather than a 29 mm bridge. |
| P9 | `pm_cover.stl` and `sun_clamp.stl` are single watertight solids. |
| P10 | `tail_panel.stl` is a single watertight solid and prints flat, no supports. |

Slicer settings live in [`PRINT_RECIPE.md`](PRINT_RECIPE.md) — not in the STLs.

## Layout & pneumatics (do not silently change)

| ID | Requirement |
|----|-------------|
| L1 | Battery **68.5 × 5.9 × 49.3 mm** (X×Y×Z), **measured** 2026-08-18 ([`BATTERY_CALIPERS.md`](BATTERY_CALIPERS.md)) — **laid down**, not standing. Leads exit the **aft** edge, the only one with more than 2.5 mm of clearance. Y is thin across the seam. Pocket adds 1 mm/side in X/Y and 0.5 mm/side in Z. **The pocket must clear the flange rails**: usable height is `OUTER_H − 2×(WALL + BATT_SEAL_KEEP)`, and that inequality is what actually sets `OUTER_H`. The pocket notches interior material only and never reaches the sealing land or a screw boss. |
| L2 | Pitot: **ESA SUN-B**, protruding **45 mm**, clamped on its **Ø11.76 threaded band** — the feature ESA put there for mounting. Caliper ODs are the source; printed bores add per-station FDM allowance (print-1: 0.20 mm radial slip was OK on the aft barrel; 0.08 mm on the clamp was far too tight). |
| L3 | SUN aft barb → pitot → MS4525 `+`; middle → static → MS4525 `−`; forward TE capped. Multi-hole **skin** array → isolated BMP581 bay only, positioned at **40–60 % of body length** where a side port reads closest to freestream. |
| L4 | SUN barbs: **6 mm ID** hose → COTS reducer → MS4525 3/32″ ID (~2.38 mm). |
| L5 | Hose/Qwiic/USB **routes are a layout aid**, not geometry. `build_routes()` names every run and the assembly render draws them. The battery sits in the bowl (y ≈ −31.5…−23.6); the long electrical runs use the open bowl beside it. `build_routes()` polylines are drawn in the QC PNGs and cut nothing, so the validator does not pretend to test them against real solids. If a route ever needs real clearance, cut it and say so here. |
| L6 | Service cluster **locked and on the aft face**, on `tail_panel.stl`: SparkFun **COM-08837** rocker (E-Switch R1966A, snap-in **19.8 × 13.0** for a 2.0–3.0 mm panel — plate is 3.0 mm, no rebate), SparkFun **CAB-15464** Micro-B (10.5 × 7.5 window, M3 ears at **17 mm**, through-holes + nuts, RTV under the flange), two **Ø8.2 mm** holes for 5 mm chrome ABS LED holders. Stacked in Z: rocker high, USB centre, LEDs low. Wiring is [`TAIL_PANEL_WIRING.md`](TAIL_PANEL_WIRING.md): rocker between Babysitter **JP12** and ground with onboard S1 left **OFF**; red lamp is VOUT through 1 kΩ; blue lamp is !CHG after lifting R9. |
| L7 | SparkFun Pro Micro has **no OEM mounting holes**, so it cannot be screwed down at all. Location and clamping are separate jobs: it drops into a **pocket on the static bay** (end walls take the fore/aft slip, side ridges at the fore corners only, **0.55 mm** clearance per side around the full 33.51 × 17.70 mm rectangle) and is trapped by `pm_cover.stl`, an open frame with three hold-downs — two 2×2 nubs on the bare fore corners and one bearing on the USB-C shell, since the LEDs run to within 0.5 mm of both aft corners. The whole component face stays open: the Qwiic sits mid-face and wires leave both long edges, so no roof opening can be right. Three earlier attempts failed by asking one part to locate AND clamp through three small contact patches. |
| L8 | **Labyrinth drain** at the aft end of the flat bottom (the cavity low point), clear of the battery and the flange rails: cavity → floor-level slot in the aft end wall → channel → down through the skin. No straight path from freestream to interior. |

## Process for agents

1. Read this file and `pod_enclosure.md` before editing.
2. Prefer changing params over inventing a new section family.
3. **Never** rebuild the OML as a union of separate solids. If the shape must
   change, change `section_params` / the scale laws.
4. After regen: `validate_pod.py` green; unique preview PNG name per revision.
5. Do not call STLs print-ready unless validate exits 0.
6. **Printed artifacts (`.stl` / `.step`) are committed only once the parts
   have been printed and checked**, and only with the user's explicit
   agreement for that commit. A green validator is not sufficient: every
   printed revision so far passed validation and still had defects that only
   the physical part revealed. The QC PNGs are small and meaningful, so they
   travel with the code. **P11** flags any STL not built from the current
   `wing_pod_v3.py`, so artifacts lagging the script is visible rather than
   silent. Verify reproducibility before an artifact commit: a fresh run must
   reproduce the STLs byte-for-byte.
7. Enclosure-only work stays on `master` (no PR) unless the user asks otherwise.
