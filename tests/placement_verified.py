"""End-to-end verification tests for the verified Rattle `placement` crate & `placecli`.

Checks:
1. 100% exact match against `tools/placements.py` & `tools/radical.py` on ALL 127
   IfcLocalPlacement entities in `AC20-FZK-Haus.ifc` (126 exact rational frames +
   1 verified irrational-norm witness at #502), directly from raw STEP bytes.
2. Single-ID queries agree identically with `ALL` mode.
3. Comprehensive adversarial & feature tests:
   - Cycles (self-cycle, multi-node cycle)
   - Dangling references, duplicate IDs, syntax errors
   - Wrong entity types at PlacementRelTo / RelativePlacement / Location / Axis / RefDirection
   - Zero directions, collinear Axis & RefDirection
   - H2 `AxisAndRefDirProvision` (refuses partial Axis/$ or $/RefDirection on IfcAxis2Placement3D)
   - Non-orthogonal RefDirection Gram-Schmidt projection & 3D Pythagorean bases
   - 2D placements (default, Pythagorean, irrational with `axis_tag`, 2D-in-3D embedding, WR21 3D-in-2D refusal)
   - H1 full-chain validation after irrational steps (WR21, collinear parent, invalid parent not masked)
   - Deep chains (depth 64 accepted, depth 65 refused)
   - High-precision decimals & scientific notation (including 3E-15 / 4E-15 scaling)
   - Unsorted entity IDs (linear lookup fallback)
"""

from __future__ import annotations

import argparse
from fractions import Fraction
import math
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import placements as py_placements
import radical as py_radical

DEFAULT_BIN = Path(
    os.environ.get("RATTLE_PLACECLI", str(ROOT.parent / "rattle-ifc-build/bazel-bin/placecli/placecli"))
)
DEFAULT_MODEL = Path(os.environ.get("IFC_AC20_MODEL", str(Path.home() / "src/ifc-lite/tests/models/ara3d/AC20-FZK-Haus.ifc")))
DEFAULT_SCHEMA = Path(os.environ.get("IFC4_SCHEMA", str(Path.home() / "race-q/caps-base/packages/codegen/schemas/IFC4_ADD2_TC1.exp")))


def wrap_ifc(body: str) -> bytes:
    return (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\n"
        "FILE_NAME('test.ifc','2026-12-27T00:00:00',(''),(''),'','','');\n"
        "FILE_SCHEMA(('IFC4'));\n"
        "ENDSEC;\n"
        "DATA;\n"
        + body
        + "\nENDSEC;\n"
        "END-ISO-10303-21;\n"
    ).encode("ascii")


def run_placecli(binary: Path, query: str, ifc_bytes: bytes) -> tuple[int, list[str]]:
    payload = (query + "\n").encode("ascii") + ifc_bytes
    proc = subprocess.run([str(binary)], input=payload, capture_output=True, timeout=60)
    assert not proc.stderr, f"unexpected stderr: {proc.stderr!r}"
    lines = proc.stdout.decode("ascii").splitlines()
    return proc.returncode, lines


def parse_rational_line(line: str) -> tuple[int, int, int, tuple[Fraction, ...]]:
    parts = line.split()
    assert parts[0] == "P" and len(parts) == 16, f"bad P line: {line!r}"
    pid = int(parts[1])
    depth = int(parts[2])
    denom = int(parts[3])
    assert denom > 0, f"non-positive denom in {line!r}"
    entries = [int(x) for x in parts[4:]]
    # Verify orthogonality R^T R = D^2 I and det(R) = D^3 directly on integers
    c0 = (entries[0], entries[4], entries[8])
    c1 = (entries[1], entries[5], entries[9])
    c2 = (entries[2], entries[6], entries[10])
    dot = lambda a, b: a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
    cross = lambda a, b: (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    assert dot(c0, c0) == denom * denom
    assert dot(c1, c1) == denom * denom
    assert dot(c2, c2) == denom * denom
    assert dot(c0, c1) == 0 and dot(c0, c2) == 0 and dot(c1, c2) == 0
    assert dot(cross(c0, c1), c2) == denom ** 3
    mat = tuple(Fraction(v, denom) for v in entries)
    return pid, depth, denom, mat


def parse_irrational_line(line: str) -> dict:
    parts = line.split()
    assert parts[0] == "I" and len(parts) == 21, f"bad I line: {line!r}"
    pid = int(parts[1])
    depth = int(parts[2])
    norm_sq = int(parts[3])
    root = int(parts[4])
    axis_tag = int(parts[5])
    step_lp = int(parts[6])
    axis_id = int(parts[7])
    xv = tuple(int(x) for x in parts[8:11])
    yv = tuple(int(x) for x in parts[11:14])
    zv = tuple(int(x) for x in parts[14:17])
    orig = tuple(int(x) for x in parts[17:20])
    oscale = int(parts[20])
    assert root * root < norm_sq < (root + 1) * (root + 1), (root, norm_sq)
    assert math.isqrt(norm_sq) == root
    assert axis_tag in (0, 1, 2), f"bad axis_tag {axis_tag}"
    dot = lambda a, b: a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
    assert dot(xv, yv) == 0 and dot(xv, zv) == 0 and dot(yv, zv) == 0
    assert dot(xv, xv) > 0 and dot(yv, yv) > 0 and dot(zv, zv) > 0
    tagged_vec = (zv, yv, xv)[axis_tag]
    assert dot(tagged_vec, tagged_vec) == norm_sq, (axis_tag, tagged_vec, norm_sq)
    assert oscale > 0
    return {
        "id": pid,
        "depth": depth,
        "norm_sq": norm_sq,
        "root": root,
        "axis_tag": axis_tag,
        "step_lp": step_lp,
        "axis_id": axis_id,
        "x_vec": xv,
        "y_vec": yv,
        "z_vec": zv,
        "origin": tuple(Fraction(c, oscale) for c in orig),
    }


def parse_error_line(line: str) -> tuple[int, int]:
    parts = line.split()
    assert parts[0] == "E" and len(parts) == 3, f"bad E line: {line!r}"
    return int(parts[1]), int(parts[2])


def test_ac20(binary: Path, model_path: Path, schema_path: Path) -> None:
    raw = model_path.read_bytes()
    rc, lines = run_placecli(binary, "ALL", raw)
    assert rc == 0, f"placecli ALL exited {rc}"
    assert len(lines) == 127, f"expected 127 placements, got {len(lines)}"

    got_rational: dict[int, tuple[int, int, tuple[Fraction, ...]]] = {}
    got_irrational: dict[int, dict] = {}
    for line in lines:
        if line.startswith("P "):
            pid, depth, denom, mat = parse_rational_line(line)
            got_rational[pid] = (depth, denom, mat)
        elif line.startswith("I "):
            w = parse_irrational_line(line)
            got_irrational[w["id"]] = w
        else:
            raise AssertionError(f"unexpected line on AC20: {line!r}")

    assert len(got_rational) == 126, f"expected 126 rational, got {len(got_rational)}"
    assert set(got_irrational.keys()) == {502}, f"expected irrational {{#502}}, got {set(got_irrational)}"

    # Cross-check EVERY SINGLE ONE of the 126 rational placements against Python oracle
    graph = py_placements.load_graph(raw, schema_path)
    report = py_placements.audit_placements(graph)
    assert report["resolved"] == 126
    assert report["refused"] == 1
    assert set(report["results"].keys()) == set(got_rational.keys())

    for pid, expected in report["results"].items():
        depth, denom, mat = got_rational[pid]
        assert depth == expected.depth, f"#{pid}: depth {depth} != {expected.depth}"
        exp_mat = tuple(
            expected.matrix[r][c] for r in range(3) for c in range(4)
        )
        assert mat == exp_mat, f"#{pid}: matrix mismatch\n  got={mat}\n  exp={exp_mat}"

    # Cross-check #502 irrational witness against radical.py
    w502 = got_irrational[502]
    assert w502["depth"] == 4
    assert w502["axis_tag"] == 1  # y = z x ref fails perfect-square test first
    assert w502["step_lp"] == 502
    assert w502["axis_id"] == 501
    assert w502["norm_sq"] == 1000000000000660211131501
    assert w502["root"] == 1000000000000
    assert w502["x_vec"] == (-866026301390, -499998445299, 0)
    assert w502["y_vec"] == (499998445299, -866026301390, 0)
    assert w502["z_vec"] == (0, 0, 1)
    rad_origin, rad_axes, radicand, rad_chain = py_radical.evaluate(graph, 502)
    assert len(rad_chain) == 4
    assert w502["origin"] == tuple(c[0] for c in rad_origin)
    # Verify symbolic direction vectors match radical.py: x_vec / sqrt(norm_sq) == rad_axes[0]
    scale = Fraction(1, 10**12)
    assert tuple(Fraction(c) * scale for c in w502["x_vec"]) == tuple(c[1] for c in rad_axes[0])
    assert tuple(Fraction(c) * scale for c in w502["y_vec"]) == tuple(c[1] for c in rad_axes[1])
    assert tuple(Fraction(c) for c in w502["z_vec"]) == tuple(c[0] for c in rad_axes[2])
    assert Fraction(w502["norm_sq"], 10**24) == radicand

    # Spot-check single-ID mode matches ALL mode exactly (including #502, depth-6 chains, and #77635)
    deepest_ids = [pid for pid, (d, _, _) in got_rational.items() if d == 6][:2]
    for sample_id in (115, 477, 502, 14983, 16993, 20279, 35085, 77635, *deepest_ids):
        rc_s, lines_s = run_placecli(binary, str(sample_id), raw)
        assert rc_s == 0 and len(lines_s) == 1, (sample_id, rc_s, lines_s)
        matching = [l for l in lines if int(l.split()[1]) == sample_id]
        assert lines_s == matching, f"single-ID mismatch for #{sample_id}"

    print(
        f"AC20-FZK-Haus.ifc: 127/127 placements verified "
        f"(126/126 exact rational matches + #502 verified irrational witness)."
    )


def expect_err(binary: Path, query: str, ifc_bytes: bytes, expected_code: int, label: str) -> None:
    rc, lines = run_placecli(binary, query, ifc_bytes)
    assert rc != 0, f"{label}: expected non-zero exit, got rc=0 lines={lines}"
    assert len(lines) == 1 and lines[0].startswith("E "), f"{label}: expected E line, got {lines}"
    _, code = parse_error_line(lines[0])
    assert code == expected_code, f"{label}: expected error code {expected_code}, got {code}"


def test_adversarial(binary: Path) -> None:
    # 1. Self-cycle: #1 -> #1
    ifc_self_cycle = wrap_ifc(
        "#1=IFCLOCALPLACEMENT(#1,#2);\n"
        "#2=IFCAXIS2PLACEMENT3D(#3,$,$);\n"
        "#3=IFCCARTESIANPOINT((0.,0.,0.));"
    )
    expect_err(binary, "1", ifc_self_cycle, 3, "self-cycle")

    # 2. Multi-node cycle: #10 -> #20 -> #30 -> #10
    ifc_3cycle = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n"
        "#10=IFCLOCALPLACEMENT(#20,#2);\n"
        "#20=IFCLOCALPLACEMENT(#30,#2);\n"
        "#30=IFCLOCALPLACEMENT(#10,#2);"
    )
    expect_err(binary, "10", ifc_3cycle, 3, "3-node cycle")

    # 3. Dangling reference (#999 does not exist) -> file validation refusal (code 1)
    ifc_dangling = wrap_ifc(
        "#1=IFCLOCALPLACEMENT(#999,#2);\n"
        "#2=IFCAXIS2PLACEMENT3D(#3,$,$);\n"
        "#3=IFCCARTESIANPOINT((0.,0.,0.));"
    )
    expect_err(binary, "1", ifc_dangling, 1, "dangling PlacementRelTo")

    # 4. Duplicate ID -> file validation refusal (code 1)
    ifc_dup = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#1=IFCCARTESIANPOINT((1.,0.,0.));\n"
        "#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n"
        "#3=IFCLOCALPLACEMENT($,#2);"
    )
    expect_err(binary, "3", ifc_dup, 1, "duplicate ID")

    # 5. Syntax error -> file validation refusal (code 1)
    expect_err(binary, "1", b"NOT AN IFC FILE", 1, "syntax error")

    # 6. Unknown target ID and non-placement target ID -> code 2
    ifc_basic = wrap_ifc(
        "#1=IFCCARTESIANPOINT((1.,2.,3.));\n"
        "#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n"
        "#3=IFCLOCALPLACEMENT($,#2);"
    )
    expect_err(binary, "99", ifc_basic, 2, "unknown target ID")
    expect_err(binary, "1", ifc_basic, 2, "non-placement target ID")

    # 7. Wrong entity types -> code 5
    ifc_wrong_relto = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n"
        "#3=IFCLOCALPLACEMENT(#1,#2);"
    )
    expect_err(binary, "3", ifc_wrong_relto, 5, "wrong PlacementRelTo entity")

    ifc_wrong_relplace = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#3=IFCLOCALPLACEMENT($,#1);"
    )
    expect_err(binary, "3", ifc_wrong_relplace, 5, "wrong RelativePlacement entity")

    ifc_wrong_loc = wrap_ifc(
        "#1=IFCDIRECTION((1.,0.,0.));\n"
        "#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n"
        "#3=IFCLOCALPLACEMENT($,#2);"
    )
    expect_err(binary, "3", ifc_wrong_loc, 5, "wrong Location entity")

    ifc_wrong_axis = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCDIRECTION((1.,0.,0.));\n"
        "#3=IFCAXIS2PLACEMENT3D(#1,#1,#2);\n"
        "#4=IFCLOCALPLACEMENT($,#3);"
    )
    expect_err(binary, "4", ifc_wrong_axis, 5, "wrong Axis entity")

    ifc_wrong_ref = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCDIRECTION((0.,0.,1.));\n"
        "#3=IFCAXIS2PLACEMENT3D(#1,#2,#1);\n"
        "#4=IFCLOCALPLACEMENT($,#3);"
    )
    expect_err(binary, "4", ifc_wrong_ref, 5, "wrong RefDirection entity")

    # 8. Zero direction -> code 7
    ifc_zero_axis = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCDIRECTION((0.,0.,0.));\n"
        "#3=IFCDIRECTION((1.,0.,0.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);"
    )
    expect_err(binary, "5", ifc_zero_axis, 7, "zero Axis direction")

    ifc_zero_ref2d = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.));\n"
        "#2=IFCDIRECTION((0.,0.));\n"
        "#3=IFCAXIS2PLACEMENT2D(#1,#2);\n"
        "#4=IFCLOCALPLACEMENT($,#3);"
    )
    expect_err(binary, "4", ifc_zero_ref2d, 7, "zero 2D RefDirection")

    # 9. Collinear Axis & RefDirection -> code 8
    ifc_collinear = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCDIRECTION((1.,2.,3.));\n"
        "#3=IFCDIRECTION((-2.,-4.,-6.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);"
    )
    expect_err(binary, "5", ifc_collinear, 8, "collinear Axis & RefDirection")

    ifc_collinear_z = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCDIRECTION((0.,0.,1.));\n"
        "#3=IFCDIRECTION((0.,0.,5.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);"
    )
    expect_err(binary, "5", ifc_collinear_z, 8, "RefDirection collinear with Z")

    # 10. H2 AxisAndRefDirProvision: Axis and RefDirection must be both present or both absent
    ifc_axis_only = wrap_ifc(
        "#1=IFCCARTESIANPOINT((1.,2.,3.));\n"
        "#2=IFCDIRECTION((1.,0.,0.));\n"
        "#3=IFCAXIS2PLACEMENT3D(#1,#2,$);\n"
        "#4=IFCLOCALPLACEMENT($,#3);"
    )
    expect_err(binary, "4", ifc_axis_only, 6, "H2 Axis present without RefDirection")

    ifc_ref_only = wrap_ifc(
        "#1=IFCCARTESIANPOINT((1.,2.,3.));\n"
        "#2=IFCDIRECTION((1.,0.,0.));\n"
        "#3=IFCAXIS2PLACEMENT3D(#1,$,#2);\n"
        "#4=IFCLOCALPLACEMENT($,#3);"
    )
    expect_err(binary, "4", ifc_ref_only, 6, "H2 RefDirection present without Axis")

    ifc_both_default = wrap_ifc(
        "#1=IFCCARTESIANPOINT((1.,2.,3.));\n"
        "#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n"
        "#3=IFCLOCALPLACEMENT($,#2);"
    )
    rc, lines = run_placecli(binary, "3", ifc_both_default)
    assert rc == 0 and len(lines) == 1
    pid, depth, denom, mat = parse_rational_line(lines[0])
    assert (pid, depth, denom) == (3, 1, 1)
    assert mat == (
        Fraction(1), Fraction(0), Fraction(0), Fraction(1),
        Fraction(0), Fraction(1), Fraction(0), Fraction(2),
        Fraction(0), Fraction(0), Fraction(1), Fraction(3),
    )

    # 11. Non-orthogonal RefDirection Gram-Schmidt + Pythagorean normalization (3,4,5)
    ifc_gs_pythag = wrap_ifc(
        "#1=IFCCARTESIANPOINT((1.5,-2.25,0.5));\n"
        "#2=IFCDIRECTION((0.,0.,2.));\n"
        "#3=IFCDIRECTION((3.,4.,5.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);"
    )
    rc, lines = run_placecli(binary, "5", ifc_gs_pythag)
    assert rc == 0 and len(lines) == 1
    _, depth, _, mat = parse_rational_line(lines[0])
    assert depth == 1
    # x = (3/5, 4/5, 0), y = (-4/5, 3/5, 0), z = (0, 0, 1)
    assert mat == (
        Fraction(3, 5), Fraction(-4, 5), Fraction(0), Fraction(3, 2),
        Fraction(4, 5), Fraction(3, 5), Fraction(0), Fraction(-9, 4),
        Fraction(0), Fraction(0), Fraction(1), Fraction(1, 2),
    )

    # 12. 2D placement (Pythagorean), 2D irrational, 2D-in-3D embedding, and WR21 3D-in-2D refusal
    ifc_2d_chain = wrap_ifc(
        "#1=IFCCARTESIANPOINT((10.,20.,30.));\n"
        "#2=IFCDIRECTION((0.,0.,1.));\n"
        "#3=IFCDIRECTION((0.,1.,0.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);\n"
        "#6=IFCCARTESIANPOINT((2.,3.));\n"
        "#7=IFCDIRECTION((3.,4.));\n"
        "#8=IFCAXIS2PLACEMENT2D(#6,#7);\n"
        "#9=IFCLOCALPLACEMENT(#5,#8);\n"
        "#10=IFCDIRECTION((1.,1.));\n"
        "#11=IFCAXIS2PLACEMENT2D(#6,#10);\n"
        "#12=IFCLOCALPLACEMENT(#5,#11);\n"
        "#13=IFCLOCALPLACEMENT(#9,#4);"
    )
    # #9: 2D child in 3D parent (parent rotates 90 deg CCW around Z, translates by (10,20,30))
    # Parent R = [[0,-1,0],[1,0,0],[0,0,1]], t = (10,20,30)
    # Child R = [[3/5,-4/5,0],[4/5,3/5,0],[0,0,1]], t = (2,3,0)
    # Composed R = [[-4/5,-3/5,0],[3/5,-4/5,0],[0,0,1]], t = (10-3, 20+2, 30) = (7, 22, 30)
    rc, lines = run_placecli(binary, "9", ifc_2d_chain)
    assert rc == 0 and len(lines) == 1
    _, depth, _, mat = parse_rational_line(lines[0])
    assert depth == 2
    assert mat == (
        Fraction(-4, 5), Fraction(-3, 5), Fraction(0), Fraction(7),
        Fraction(3, 5), Fraction(-4, 5), Fraction(0), Fraction(22),
        Fraction(0), Fraction(0), Fraction(1), Fraction(30),
    )

    # #12: 2D irrational (1,1) -> norm_sq = 2, root = 1, axis_tag = 2 (x)
    rc, lines = run_placecli(binary, "12", ifc_2d_chain)
    assert rc == 0 and len(lines) == 1
    w12 = parse_irrational_line(lines[0])
    assert (w12["id"], w12["depth"], w12["norm_sq"], w12["root"], w12["axis_tag"]) == (12, 2, 2, 1, 2)

    # #13: 3D placement relative to 2D placement #9 -> WR21 refusal (code 6)
    expect_err(binary, "13", ifc_2d_chain, 6, "WR21 3D-in-2D refusal")

    # 13. Deep chains: depth 64 succeeds, depth 65 refused with code 4
    deep_rows = [
        "#1=IFCCARTESIANPOINT((0.25,0.,0.));",
        "#2=IFCAXIS2PLACEMENT3D(#1,$,$);",
        "#100=IFCLOCALPLACEMENT($,#2);",
    ]
    for k in range(1, 65):
        deep_rows.append(f"#{100 + k}=IFCLOCALPLACEMENT(#{99 + k},#2);")
    ifc_deep = wrap_ifc("\n".join(deep_rows))
    rc, lines = run_placecli(binary, "163", ifc_deep)
    assert rc == 0 and len(lines) == 1
    _, depth, _, mat = parse_rational_line(lines[0])
    assert depth == 64
    assert mat == (
        Fraction(1), Fraction(0), Fraction(0), Fraction(16),  # 64 * 0.25 = 16
        Fraction(0), Fraction(1), Fraction(0), Fraction(0),
        Fraction(0), Fraction(0), Fraction(1), Fraction(0),
    )
    expect_err(binary, "164", ifc_deep, 4, "depth 65 exceeds limit 64")

    # 14. High-precision decimals & scientific notation + unsorted entity IDs
    ifc_sci = wrap_ifc(
        "#50=IFCLOCALPLACEMENT(#40,#30);\n"
        "#40=IFCLOCALPLACEMENT($,#20);\n"
        "#30=IFCAXIS2PLACEMENT3D(#12,#11,#10);\n"
        "#20=IFCAXIS2PLACEMENT3D(#13,$,$);\n"
        "#13=IFCCARTESIANPOINT((1.5E-3,-2.5e+2,0.123456789012345678));\n"
        "#12=IFCCARTESIANPOINT((+1.25E-12,0.0E+0,-5.0E-1));\n"
        "#11=IFCDIRECTION((0.,0.,1.0E+4));\n"
        "#10=IFCDIRECTION((3.0E-15,4.0E-15,0.));"
    )
    rc, lines = run_placecli(binary, "50", ifc_sci)
    assert rc == 0 and len(lines) == 1
    _, depth, _, mat = parse_rational_line(lines[0])
    assert depth == 2
    assert mat == (
        Fraction(3, 5), Fraction(-4, 5), Fraction(0),
        Fraction(15, 10000) + Fraction(125, 10**14),
        Fraction(4, 5), Fraction(3, 5), Fraction(0),
        Fraction(-250),
        Fraction(0), Fraction(0), Fraction(1),
        Fraction(123456789012345678, 10**18) - Fraction(1, 2),
    )

    # 15. Non-axis-aligned 3D Pythagorean chain: Axis=(0,3,4), Ref=(1,0,0) composed with rotated child
    ifc_pyth3d = wrap_ifc(
        "#1=IFCCARTESIANPOINT((1.,2.,3.));\n"
        "#2=IFCDIRECTION((0.,3.,4.));\n"
        "#3=IFCDIRECTION((1.,0.,0.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);\n"
        "#6=IFCCARTESIANPOINT((5.,10.,15.));\n"
        "#7=IFCDIRECTION((0.,0.,1.));\n"
        "#8=IFCDIRECTION((5.,12.,0.));\n"
        "#9=IFCAXIS2PLACEMENT3D(#6,#7,#8);\n"
        "#10=IFCLOCALPLACEMENT(#5,#9);"
    )
    # Parent: x=(1,0,0), y=(0,4/5,-3/5), z=(0,3/5,4/5), t=(1,2,3)
    # Child:  x=(5/13,12/13,0), y=(-12/13,5/13,0), z=(0,0,1), t=(5,10,15)
    # Composed:
    #   R_0 = (5/13, -12/13, 0), t_0 = 1 + 5 = 6
    #   R_1 = (4/5 * 12/13, 4/5 * 5/13, 3/5) = (48/65, 4/13, 3/5), t_1 = 2 + 8 + 9 = 19
    #   R_2 = (-3/5 * 12/13, -3/5 * 5/13, 4/5) = (-36/65, -3/13, 4/5), t_2 = 3 - 6 + 12 = 9
    rc, lines = run_placecli(binary, "10", ifc_pyth3d)
    assert rc == 0 and len(lines) == 1
    _, depth, _, mat = parse_rational_line(lines[0])
    assert depth == 2
    assert mat == (
        Fraction(5, 13), Fraction(-12, 13), Fraction(0), Fraction(6),
        Fraction(48, 65), Fraction(4, 13), Fraction(3, 5), Fraction(19),
        Fraction(-36, 65), Fraction(-3, 13), Fraction(4, 5), Fraction(9),
    )

    # 16. H1: Irrational step MUST NOT hide invalid ancestors or WR21 violations
    # 16a: Irrational 3D child relative to rational 2D parent -> WR21 refusal (E 6)
    ifc_h1_irr3d_in_2d = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.));\n"
        "#2=IFCAXIS2PLACEMENT2D(#1,$);\n"
        "#3=IFCLOCALPLACEMENT($,#2);\n"
        "#4=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#5=IFCDIRECTION((0.,0.,1.));\n"
        "#6=IFCDIRECTION((1.,1.,0.));\n"
        "#7=IFCAXIS2PLACEMENT3D(#4,#5,#6);\n"
        "#8=IFCLOCALPLACEMENT(#3,#7);"
    )
    expect_err(binary, "8", ifc_h1_irr3d_in_2d, 6, "H1 irrational 3D child in 2D parent -> WR21 E 6")

    # 16b: Rational 3D child relative to irrational 2D parent -> WR21 refusal (E 6)
    ifc_h1_3d_in_irr2d = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.));\n"
        "#2=IFCDIRECTION((1.,1.));\n"
        "#3=IFCAXIS2PLACEMENT2D(#1,#2);\n"
        "#4=IFCLOCALPLACEMENT($,#3);\n"
        "#5=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#6=IFCAXIS2PLACEMENT3D(#5,$,$);\n"
        "#7=IFCLOCALPLACEMENT(#4,#6);"
    )
    expect_err(binary, "7", ifc_h1_3d_in_irr2d, 6, "H1 3D child in irrational 2D parent -> WR21 E 6")

    # 16c: Irrational child with collinear parent -> E 8
    ifc_h1_irr_collinear_parent = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCDIRECTION((1.,2.,3.));\n"
        "#3=IFCDIRECTION((2.,4.,6.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);\n"
        "#6=IFCDIRECTION((0.,0.,1.));\n"
        "#7=IFCDIRECTION((1.,1.,0.));\n"
        "#8=IFCAXIS2PLACEMENT3D(#1,#6,#7);\n"
        "#9=IFCLOCALPLACEMENT(#5,#8);"
    )
    expect_err(binary, "9", ifc_h1_irr_collinear_parent, 8, "H1 irrational child with collinear parent -> E 8")

    # 16d: Irrational child with invalid parent RelativePlacement entity -> E 5
    ifc_h1_irr_bad_parent = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCLOCALPLACEMENT($,#1);\n"
        "#3=IFCDIRECTION((0.,0.,1.));\n"
        "#4=IFCDIRECTION((1.,1.,0.));\n"
        "#5=IFCAXIS2PLACEMENT3D(#1,#3,#4);\n"
        "#6=IFCLOCALPLACEMENT(#2,#5);"
    )
    expect_err(binary, "6", ifc_h1_irr_bad_parent, 5, "H1 irrational child with invalid parent -> E 5")

    # 16e: Valid rational child with irrational 3D parent (z=(1,1,1) -> tag=0, norm_sq=3, root=1)
    ifc_h1_z_irr_parent = wrap_ifc(
        "#1=IFCCARTESIANPOINT((1.,2.,3.));\n"
        "#2=IFCDIRECTION((1.,1.,1.));\n"
        "#3=IFCDIRECTION((1.,0.,0.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);\n"
        "#6=IFCCARTESIANPOINT((4.,5.,6.));\n"
        "#7=IFCAXIS2PLACEMENT3D(#6,$,$);\n"
        "#8=IFCLOCALPLACEMENT(#5,#7);"
    )
    rc, lines = run_placecli(binary, "8", ifc_h1_z_irr_parent)
    assert rc == 0 and len(lines) == 1
    w8 = parse_irrational_line(lines[0])
    assert (w8["id"], w8["depth"], w8["norm_sq"], w8["root"], w8["axis_tag"], w8["step_lp"], w8["axis_id"]) == (
        8, 2, 3, 1, 0, 5, 4
    )

    print("All 16 adversarial, H1/H2/M2, and feature test suites passed!")


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bin", type=Path, default=DEFAULT_BIN)
    cli.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    cli.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    args = cli.parse_args()
    test_ac20(args.bin, args.model, args.schema)
    test_adversarial(args.bin)
    return 0


if __name__ == "__main__":
    sys.exit(main())
