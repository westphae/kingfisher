#!/usr/bin/env python3
"""
Validate the hub case geometry and exported meshes.

  cd enclosures/case && uv run --project .. python validate_case.py
  cd enclosures/case && uv run --project .. python validate_case.py --stl-only

Exit 0 on success, 1 on any failure.  Called after pi5_aviation_case.py.
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
STL_FILES = ("case_base.stl", "case_lid.stl")
M5C = (220.0, 220.0, 250.0)


class CheckResult:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.notes: list[str] = []

    def ok(self, msg: str) -> None:
        self.notes.append(f"OK   {msg}")

    def fail(self, msg: str) -> None:
        self.failures.append(msg)
        self.notes.append(f"FAIL {msg}")

    @property
    def passed(self) -> bool:
        return not self.failures


def _stl_bbox(path: Path):
    data = path.read_bytes()
    if data[:5] == b"solid" and b"facet" in data[:200]:
        raise ValueError(f"{path.name} is ASCII STL; expected binary")
    n = struct.unpack_from("<I", data, 80)[0]
    xs, ys, zs = [], [], []
    off = 84
    for _ in range(n):
        vals = struct.unpack_from("<12fH", data, off)
        for i in range(3):
            xs.append(vals[3 + 3 * i])
            ys.append(vals[4 + 3 * i])
            zs.append(vals[5 + 3 * i])
        off += 50
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs), n)


def check_solids(r: CheckResult) -> None:
    sys.path.insert(0, str(CASE_DIR))
    import pi5_aviation_case as case

    base = case.build_base()
    lid = case.build_lid()
    try:
        case.audit(base, lid)
        r.ok("script audit H1–H8 / OLED / button / IMU / BMP581")
    except AssertionError as exc:
        r.fail(f"audit: {exc}")

    if abs(case.IMU_PED_H - 6.48) > 1e-6:
        r.fail(f"IMU_PED_H is {case.IMU_PED_H}, expected 6.48")
    else:
        r.ok("IMU posts 6.48 mm (insert-relief minimum)")

    if (abs(case.OLED_BTN_RECESS_DIA - 10.0) > 1e-6
            or abs(case.OLED_BTN_RECESS_D - 2.0) > 1e-6
            or abs(case.OLED_BTN_LAND - 2.0) > 1e-6):
        r.fail("button recess / land out of range")
    else:
        r.ok(f"button circular recess Ø{case.OLED_BTN_RECESS_DIA:.1f} x "
             f"{case.OLED_BTN_RECESS_D:.1f}, land {case.OLED_BTN_LAND:.1f}")

    if case.BMP_X0 < case.oled_cx:
        r.fail("BMP581 is not on the +X side of the OLED")
    else:
        r.ok(f"BMP581 on hood back wall X {case.BMP_X0:.1f}..{case.BMP_X1:.1f}")

    env = (case.OX, case.OY, case.OZ + case.LID_T)
    if any(a > b for a, b in zip(env, M5C)):
        r.fail(f"envelope {env} exceeds AnkerMake M5C {M5C}")
    else:
        r.ok(f"envelope {env[0]:.1f} x {env[1]:.1f} x {env[2]:.1f} fits M5C")


def check_stls(r: CheckResult) -> None:
    for name in STL_FILES:
        path = CASE_DIR / name
        if not path.exists():
            r.fail(f"missing {name}")
            continue
        try:
            xmin, xmax, ymin, ymax, zmin, zmax, n = _stl_bbox(path)
        except Exception as exc:
            r.fail(f"{name}: {exc}")
            continue
        dx, dy, dz = xmax - xmin, ymax - ymin, zmax - zmin
        if n < 100:
            r.fail(f"{name} has only {n} triangles")
        elif dx > M5C[0] or dy > M5C[1] or dz > M5C[2]:
            r.fail(f"{name} bbox {dx:.1f}x{dy:.1f}x{dz:.1f} exceeds M5C")
        else:
            r.ok(f"{name} {n} tris, bbox {dx:.1f} x {dy:.1f} x {dz:.1f} mm")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stl-only", action="store_true")
    args = ap.parse_args()
    r = CheckResult()
    if not args.stl_only:
        check_solids(r)
    check_stls(r)
    print("\n".join(r.notes))
    if not r.passed:
        print(f"{len(r.failures)} failure(s)")
        return 1
    print("validate_case: pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
