"""Exercise exact Fraction IFC local placement chain evaluation and adversaries."""

from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from parser import build
from real_model import SHA256

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from placements import (
    PlacementRefusal,
    PlacementResult,
    audit_placements,
    evaluate_axis_placement,
    evaluate_placement,
    exact_sqrt,
    is_identity_rotation,
    is_right_handed_orthonormal,
    transform_coordinates,
    transform_point,
)
from typed_graph import Graph


def resolve_schemas(schema_arg: Path | None) -> tuple[Path, Path | None]:
    """Resolve IFC4_ADD2_TC1.exp (required) and optional sibling IFC4X3.exp."""
    if schema_arg is None:
        env_dir = os.environ.get("IFC_SCHEMAS")
        if not env_dir:
            raise ValueError("supply --schema PATH (file or directory) or set IFC_SCHEMAS")
        schema_arg = Path(env_dir)
    if schema_arg.is_dir():
        ifc4 = schema_arg / "IFC4_ADD2_TC1.exp"
        ifc4x3 = schema_arg / "IFC4X3.exp"
        return ifc4, ifc4x3 if ifc4x3.is_file() else None
    ifc4x3 = schema_arg.parent / "IFC4X3.exp"
    if schema_arg.name == "IFC4X3.exp":
        ifc4 = schema_arg.parent / "IFC4_ADD2_TC1.exp"
        if not ifc4.is_file():
            raise ValueError(f"expected IFC4_ADD2_TC1.exp alongside {schema_arg}")
        return ifc4, schema_arg
    return schema_arg, ifc4x3 if ifc4x3.is_file() else None


def verify_step_spans(source: bytes, result: PlacementResult):
    """Verify every recorded source span in a PlacementResult slices exact bytes."""
    assert result.chain, "placement chain must be non-empty"
    assert result.chain[0].placement_rel_to is None
    assert result.chain[-1].id == result.placement
    for idx, step in enumerate(result.chain):
        if idx > 0:
            assert step.placement_rel_to == result.chain[idx - 1].id
        rec = source[slice(*step.span)]
        assert rec.startswith(b"#") and rec.endswith(b";"), rec
        rel_to_bytes = source[slice(*step.placement_rel_to_span)]
        if step.placement_rel_to is None:
            assert rel_to_bytes == b"$", rel_to_bytes
        else:
            assert rel_to_bytes.startswith(b"#") and int(rel_to_bytes[1:]) == step.placement_rel_to
        rel_ref = source[slice(*step.relative_placement_ref_span)]
        assert rel_ref.startswith(b"#") and int(rel_ref[1:]) == step.relative_placement.id

        frame = step.relative_placement
        axis_rec = source[slice(*frame.span)]
        assert axis_rec.startswith(b"#") and axis_rec.endswith(b";"), axis_rec

        loc = frame.location
        loc_ref = source[slice(*loc.reference)]
        assert loc_ref.startswith(b"#") and int(loc_ref[1:]) == loc.point
        loc_rec = source[slice(*loc.span)]
        assert loc_rec.startswith(b"#") and loc_rec.endswith(b";"), loc_rec
        assert len(loc.coordinates) == frame.dimension
        for cspan in loc.coordinates:
            assert loc.span[0] < cspan[0] < cspan[1] < loc.span[1]
            token = source[slice(*cspan)]
            assert token and token == token.strip(), token

        for dprov in (frame.axis, frame.ref_direction):
            if dprov is None:
                continue
            if dprov.default:
                assert source[slice(*dprov.span)] == b"$", source[slice(*dprov.span)]
            else:
                dref = source[slice(*dprov.reference)]
                assert dref.startswith(b"#") and int(dref[1:]) == dprov.direction
                drec = source[slice(*dprov.span)]
                assert drec.startswith(b"#") and drec.endswith(b";"), drec
                assert len(dprov.ratios) == frame.dimension
                for rspan in dprov.ratios:
                    assert dprov.span[0] < rspan[0] < rspan[1] < dprov.span[1]
                    token = source[slice(*rspan)]
                    assert token and token == token.strip(), token


def expect_refusal(fn, expected_code: str, *, source: bytes | None = None) -> PlacementRefusal:
    try:
        fn()
    except PlacementRefusal as err:
        assert err.code == expected_code, (expected_code, err.code, err.message)
        if source is not None and err.span is not None:
            start, end = err.span
            assert 0 <= start < end <= len(source), (err.code, err.span, len(source))
        return err
    raise AssertionError(f"expected PlacementRefusal({expected_code!r}), but succeeded")


def test_exact_sqrt():
    assert exact_sqrt(Fraction(0)) == Fraction(0)
    assert exact_sqrt(Fraction(1)) == Fraction(1)
    assert exact_sqrt(Fraction(25)) == Fraction(5)
    assert exact_sqrt(Fraction(9, 16)) == Fraction(3, 4)
    assert exact_sqrt(Fraction(18, 8)) == Fraction(3, 2)
    assert exact_sqrt(Fraction(2)) is None
    assert exact_sqrt(Fraction(3)) is None
    assert exact_sqrt(Fraction(2, 9)) is None
    assert exact_sqrt(Fraction(9, 2)) is None
    assert exact_sqrt(Fraction(-1)) is None


def test_2d_placements(read_strict):
    body = (
        b"#1=IFCCARTESIANPOINT((+001.500E+01,-.25));\n"
        b"#2=IFCAXIS2PLACEMENT2D(#1,$);\n"
        b"#3=IFCLOCALPLACEMENT($,#2);\n"
        b"#4=IFCCARTESIANPOINT((2.,-3.));\n"
        b"#5=IFCDIRECTION((3.,4.));\n"
        b"#6=IFCAXIS2PLACEMENT2D(#4,#5);\n"
        b"#7=IFCLOCALPLACEMENT(#3,#6);\n"
        b"#8=IFCCARTESIANPOINT((1.,2.));\n"
        b"#9=IFCDIRECTION((-5.,12.));\n"
        b"#10=IFCAXIS2PLACEMENT2D(#8,#9);\n"
        b"#11=IFCLOCALPLACEMENT(#7,#10);\n"
        b"#12=IFCCARTESIANPOINT((13.,26.));\n"
        b"#13=IFCDIRECTION((0.,-2.5));\n"
        b"#14=IFCAXIS2PLACEMENT2D(#4,#13);\n"
        b"#15=IFCLOCALPLACEMENT($,#14);\n"
    )
    source = build(body)[0]
    graph = read_strict(source)

    # Default 2D placement
    r3 = evaluate_placement(graph, 3)
    assert r3.local_dimension == 2 and r3.dimension == 2 and r3.depth == 1
    assert r3.origin == (Fraction(15), Fraction(-1, 4))
    assert r3.axes == ((Fraction(1), Fraction(0)), (Fraction(0), Fraction(1)))
    assert is_identity_rotation(r3.axes)
    assert is_right_handed_orthonormal(r3.axes)
    verify_step_spans(source, r3)

    # Non-unit axis-aligned 2D direction (0, -2.5) -> X=(0,-1), Y=(1,0)
    r15 = evaluate_placement(graph, 15)
    assert r15.axes == ((Fraction(0), Fraction(-1)), (Fraction(1), Fraction(0)))
    assert is_right_handed_orthonormal(r15.axes)
    verify_step_spans(source, r15)

    # 2-level 2D composition with Pythagorean (3,4) -> X=(3/5,4/5), Y=(-4/5,3/5)
    r7 = evaluate_placement(graph, 7)
    assert r7.depth == 2 and r7.dimension == 2
    assert r7.origin == (Fraction(17), Fraction(-13, 4))
    assert r7.axes == ((Fraction(3, 5), Fraction(4, 5)), (Fraction(-4, 5), Fraction(3, 5)))
    assert is_right_handed_orthonormal(r7.axes)
    verify_step_spans(source, r7)

    # 3-level 2D composition: R7 @ R10, origin = O7 + R7 @ (1, 2)
    # R7 @ (1, 2) = (3/5 - 8/5, 4/5 + 6/5) = (-1, 2)
    # O11 = (17 - 1, -13/4 + 2) = (16, -5/4)
    # R7 @ (-5/13, 12/13) = (-15/65 - 48/65, -20/65 + 36/65) = (-63/65, 16/65)
    r11 = evaluate_placement(graph, 11)
    assert r11.depth == 3 and r11.dimension == 2
    assert r11.origin == (Fraction(16), Fraction(-5, 4))
    assert r11.axes == (
        (Fraction(-63, 65), Fraction(16, 65)),
        (Fraction(-16, 65), Fraction(-63, 65)),
    )
    assert is_right_handed_orthonormal(r11.axes)
    verify_step_spans(source, r11)

    # Transform point #12 = (13, 26) step-by-step vs composed transform
    tp = transform_point(graph, 11, 12)
    assert tp.point == 12
    assert source[slice(*tp.point_span)] == b"#12=IFCCARTESIANPOINT((13.,26.));"
    assert [source[slice(*s)] for s in tp.coordinate_spans] == [b"13.", b"26."]
    # Step 1 (in #10 -> #7): (1,2) + 13*(-5/13, 12/13) + 26*(-12/13, -5/13) = (-28, 4)
    # Step 2 (in #6 -> #3): (2,-3) + (-28)*(3/5,4/5) + 4*(-4/5,3/5) = (-18, -23)
    # Step 3 (in #2 -> world): (15, -1/4) + (-18, -23) = (-3, -93/4)
    assert tp.world_coordinates == (Fraction(-3), Fraction(-93, 4))
    assert transform_coordinates(r11, (Fraction(13), Fraction(26))) == tp.world_coordinates

    # Guard against accidental float arguments
    try:
        transform_coordinates(r11, (1.0, 2.0))
    except TypeError:
        pass
    else:
        raise AssertionError("transform_coordinates accepted float coordinates")


def test_3d_placements_and_composition(read_strict):
    # Forward references, zero-padded IDs, comments, nontrivial 3D axes,
    # non-orthogonal Gram-Schmidt RefDirection with irrational raw norm,
    # 2D-in-3D embedding, and non-commutativity check.
    body = (
        # Child declared BEFORE parent (forward reference) with comments and zero-padded ID
        b"#30=IFCLOCALPLACEMENT(/*p*/#0020,/*r*/#31);\n"
        b"#31=IFCAXIS2PLACEMENT3D(#32,#33,#34);\n"
        b"#32=IFCCARTESIANPOINT((2.,0.,0.));\n"
        # Axis=(1,2,2) -> Z=(1/3,2/3,2/3); Ref=(3,0,3) has ||r||=sqrt(18) (irrational!)
        # Projected w = (3,0,3) - 3*(1/3,2/3,2/3) = (2,-2,1), ||w||=3 -> X=(2/3,-2/3,1/3)
        # Y = Z x X = (2/3, 1/3, -2/3)
        b"#33=IFCDIRECTION((1.,2.,2.));\n"
        b"#34=IFCDIRECTION((3.,0.,3.));\n"
        # Parent #20: origin (10, 0, 0), +90 deg around Z via non-orthogonal Ref=(0, 8, 5)
        # Wait: (0, 8, 5) projected perp to (0,0,1) is (0, 8, 0) -> X=(0,1,0), Y=(-1,0,0), Z=(0,0,1)
        b"#20=IFCLOCALPLACEMENT(#10,#21);\n"
        b"#21=IFCAXIS2PLACEMENT3D(#22,#23,#24);\n"
        b"#22=IFCCARTESIANPOINT((10.,0.,0.));\n"
        b"#23=IFCDIRECTION((0.,0.,2.5));\n"
        b"#24=IFCDIRECTION((0.,8.,5.));\n"
        # Root #10: 3D default axes ($, $)
        b"#10=IFCLOCALPLACEMENT($,#11);\n"
        b"#11=IFCAXIS2PLACEMENT3D(#12,$,$);\n"
        b"#12=IFCCARTESIANPOINT((-1.,3.,4.));\n"
        # Standalone non-orthogonal Ref=(6,8,5) with Axis=(0,0,1) -> X=(3/5,4/5,0), Y=(-4/5,3/5,0)
        b"#40=IFCLOCALPLACEMENT($,#41);\n"
        b"#41=IFCAXIS2PLACEMENT3D(#12,#23,#42);\n"
        b"#42=IFCDIRECTION((6.,8.,5.));\n"
        # 2D-in-3D child #50 under 3D #20, and 2D grandchild #60 under #50
        b"#50=IFCLOCALPLACEMENT(#20,#51);\n"
        b"#51=IFCAXIS2PLACEMENT2D(#52,#53);\n"
        b"#52=IFCCARTESIANPOINT((5.,-1.));\n"
        b"#53=IFCDIRECTION((3.,4.));\n"
        b"#60=IFCLOCALPLACEMENT(#50,#61);\n"
        b"#61=IFCAXIS2PLACEMENT2D(#62,$);\n"
        b"#62=IFCCARTESIANPOINT((0.,10.));\n"
        # Query points
        b"#70=IFCCARTESIANPOINT((3.,6.,9.));\n"
        b"#71=IFCCARTESIANPOINT((5.,0.));\n"
        # Reversed parent/child order to verify non-commutativity:
        # #80 has #31 at root and #21 as child
        b"#80=IFCLOCALPLACEMENT($,#31);\n"
        b"#81=IFCLOCALPLACEMENT(#80,#21);\n"
    )
    source = build(body)[0]
    graph = read_strict(source)

    # Default 3D root
    r10 = evaluate_placement(graph, 10)
    assert r10.local_dimension == 3 and r10.dimension == 3 and r10.depth == 1
    assert r10.origin == (Fraction(-1), Fraction(3), Fraction(4))
    assert is_identity_rotation(r10.axes)
    verify_step_spans(source, r10)

    # Non-orthogonal projected RefDirection (6,8,5) -> (3/5,4/5,0)
    r40 = evaluate_placement(graph, 40)
    assert r40.axes == (
        (Fraction(3, 5), Fraction(4, 5), Fraction(0)),
        (Fraction(-4, 5), Fraction(3, 5), Fraction(0)),
        (Fraction(0), Fraction(0), Fraction(1)),
    )
    verify_step_spans(source, r40)

    # Parent #20: origin (-1+10, 3+0, 4+0) = (9, 3, 4), X=(0,1,0), Y=(-1,0,0), Z=(0,0,1)
    r20 = evaluate_placement(graph, 20)
    assert r20.origin == (Fraction(9), Fraction(3), Fraction(4))
    assert r20.axes == (
        (Fraction(0), Fraction(1), Fraction(0)),
        (Fraction(-1), Fraction(0), Fraction(0)),
        (Fraction(0), Fraction(0), Fraction(1)),
    )
    verify_step_spans(source, r20)

    # Child #30 under #20:
    # Origin in #20 is (2, 0, 0) -> along #20's X=(0,1,0) -> world origin (9, 5, 4)!
    # Local #31 axes: X=(2/3,-2/3,1/3), Y=(2/3,1/3,-2/3), Z=(1/3,2/3,2/3)
    # Rotated by R20 (x,y,z)->(-y,x,z):
    #   X_w = (2/3, 2/3, 1/3), Y_w = (-1/3, 2/3, -2/3), Z_w = (-2/3, 1/3, 2/3)
    r30 = evaluate_placement(graph, 30)
    assert r30.depth == 3 and r30.dimension == 3 and r30.local_dimension == 3
    assert r30.origin == (Fraction(9), Fraction(5), Fraction(4))
    assert r30.axes == (
        (Fraction(2, 3), Fraction(2, 3), Fraction(1, 3)),
        (Fraction(-1, 3), Fraction(2, 3), Fraction(-2, 3)),
        (Fraction(-2, 3), Fraction(1, 3), Fraction(2, 3)),
    )
    assert is_right_handed_orthonormal(r30.axes)
    assert r30.matrix == (
        (Fraction(2, 3), Fraction(-1, 3), Fraction(-2, 3), Fraction(9)),
        (Fraction(2, 3), Fraction(2, 3), Fraction(1, 3), Fraction(5)),
        (Fraction(1, 3), Fraction(-2, 3), Fraction(2, 3), Fraction(4)),
        (Fraction(0), Fraction(0), Fraction(0), Fraction(1)),
    )
    verify_step_spans(source, r30)
    # Check exact zero-padded reference span in #30
    assert source[slice(*r30.chain[-1].placement_rel_to_span)] == b"#0020"

    # Transform 3D point #70 = (3, 6, 9) through #30:
    # Step in #31 -> #20: (2,0,0) + 3*(2/3,-2/3,1/3) + 6*(2/3,1/3,-2/3) + 9*(1/3,2/3,2/3)
    #   = (2+2+4+3, 0-2+2+6, 0+1-4+6) = (11, 6, 3)
    # Step in #20 -> world: (9,3,4) + (-6, 11, 3) = (3, 14, 7)
    tp70 = transform_point(graph, 30, 70)
    assert tp70.world_coordinates == (Fraction(3), Fraction(14), Fraction(7))
    assert source[slice(*tp70.point_span)] == b"#70=IFCCARTESIANPOINT((3.,6.,9.));"

    # Non-commutativity: #81 (#31 then #21) != #30 (#21 then #31)
    r81 = evaluate_placement(graph, 81)
    assert r81.axes != r30.axes
    assert is_right_handed_orthonormal(r81.axes)

    # 2D-in-3D: #50 (2D) under #20 (3D)
    # #51 origin (5,-1,0) in #20 -> (9,3,4) + (1, 5, 0) = (10, 8, 4)
    # #51 axes: X=(3/5,4/5,0), Y=(-4/5,3/5,0), Z=(0,0,1)
    # In #20 (x,y,z)->(-y,x,z):
    #   X_w = (-4/5, 3/5, 0), Y_w = (-3/5, -4/5, 0), Z_w = (0, 0, 1)
    r50 = evaluate_placement(graph, 50)
    assert r50.local_dimension == 2 and r50.dimension == 3 and r50.depth == 3
    assert r50.origin == (Fraction(10), Fraction(8), Fraction(4))
    assert r50.axes == (
        (Fraction(-4, 5), Fraction(3, 5), Fraction(0)),
        (Fraction(-3, 5), Fraction(-4, 5), Fraction(0)),
        (Fraction(0), Fraction(0), Fraction(1)),
    )
    assert is_right_handed_orthonormal(r50.axes)
    verify_step_spans(source, r50)

    # 3D -> 2D -> 2D grandchild #60: origin (0, 10) in #50 -> (10,8,4) + 10*(-3/5,-4/5,0) = (4, 0, 4)
    r60 = evaluate_placement(graph, 60)
    assert r60.local_dimension == 2 and r60.dimension == 3 and r60.depth == 4
    assert r60.origin == (Fraction(4), Fraction(0), Fraction(4))
    assert r60.axes == r50.axes
    verify_step_spans(source, r60)

    # Transform 2D point #71 = (5, 0) through 2D-in-3D #60 -> (4,0,4) + 5*(-4/5,3/5,0) = (0, 3, 4)
    tp71 = transform_point(graph, 60, 71)
    assert tp71.local_dimension == 2 and tp71.dimension == 3
    assert tp71.world_coordinates == (Fraction(0), Fraction(3), Fraction(4))

    # Standalone axis placement evaluation
    ax31 = evaluate_axis_placement(graph, 31)
    assert ax31.dimension == 3 and ax31.origin == (Fraction(2), Fraction(0), Fraction(0))


def test_adversaries(read_strict, read_projected, schema_ifc4x3: Path | None, columns: Path, objects: Path):
    base = (
        b"#1=IFCCARTESIANPOINT((0.,0.));\n"
        b"#2=IFCCARTESIANPOINT((0.,0.,0.));\n"
        b"#3=IFCDIRECTION((1.,0.));\n"
        b"#4=IFCDIRECTION((0.,0.,1.));\n"
        b"#5=IFCDIRECTION((1.,0.,0.));\n"
        b"#6=IFCAXIS2PLACEMENT2D(#1,$);\n"
        b"#7=IFCAXIS2PLACEMENT3D(#2,$,$);\n"
    )

    # 1. Cycles: self-loop, 2-cycle, lasso into cycle
    cycles_src = build(
        base
        + b"#10=IFCLOCALPLACEMENT(#10,#7);\n"
        b"#20=IFCLOCALPLACEMENT(#21,#7);\n"
        b"#21=IFCLOCALPLACEMENT(#20,#7);\n"
        b"#30=IFCLOCALPLACEMENT(#31,#7);\n"
        b"#31=IFCLOCALPLACEMENT(#32,#7);\n"
        b"#32=IFCLOCALPLACEMENT(#31,#7);\n"
    )[0]
    g = read_strict(cycles_src)
    e10 = expect_refusal(lambda: evaluate_placement(g, 10), "placement_cycle", source=cycles_src)
    assert e10.cycle == (10, 10) and cycles_src[slice(*e10.span)] == b"#10"
    e20 = expect_refusal(lambda: evaluate_placement(g, 20), "placement_cycle", source=cycles_src)
    assert e20.cycle == (20, 21, 20) and cycles_src[slice(*e20.span)] == b"#20"
    e30 = expect_refusal(lambda: evaluate_placement(g, 30), "placement_cycle", source=cycles_src)
    assert e30.cycle == (31, 32, 31) and cycles_src[slice(*e30.span)] == b"#31"

    # 2. Irrational unit normalizations (must NEVER approximate with float!)
    irr_src = build(
        base
        + b"#10=IFCDIRECTION((1.,1.));\n"
        b"#11=IFCAXIS2PLACEMENT2D(#1,#10);\n"
        b"#12=IFCLOCALPLACEMENT($,#11);\n"
        b"#13=IFCDIRECTION((0.7071067811865476,0.7071067811865476));\n"
        b"#14=IFCAXIS2PLACEMENT2D(#1,#13);\n"
        b"#15=IFCLOCALPLACEMENT($,#14);\n"
        b"#20=IFCDIRECTION((0.8660254037844386,0.5,0.));\n"
        b"#21=IFCAXIS2PLACEMENT3D(#2,#4,#20);\n"
        b"#22=IFCLOCALPLACEMENT($,#21);\n"
        b"#23=IFCDIRECTION((1.,1.,0.));\n"
        b"#24=IFCAXIS2PLACEMENT3D(#2,#23,#4);\n"
        b"#25=IFCLOCALPLACEMENT($,#24);\n"
        b"#26=IFCDIRECTION((1.,1.,1.));\n"
        b"#27=IFCDIRECTION((1.,-1.,0.));\n"
        b"#28=IFCAXIS2PLACEMENT3D(#2,#26,#27);\n"
        b"#29=IFCLOCALPLACEMENT($,#28);\n"
        # Rational Axis (0,0,1) but projected Ref (1,1,5) -> (1,1,0) has norm sqrt(2)
        b"#30=IFCDIRECTION((1.,1.,5.));\n"
        b"#31=IFCAXIS2PLACEMENT3D(#2,#4,#30);\n"
        b"#32=IFCLOCALPLACEMENT($,#31);\n"
        # Valid child poisoned by irrational parent
        b"#33=IFCLOCALPLACEMENT(#32,#7);\n"
    )[0]
    g = read_strict(irr_src)
    for pid, expected_dir_id in [(12, 10), (15, 13), (22, 20), (25, 23), (29, 26), (32, 30), (33, 30)]:
        err = expect_refusal(lambda p=pid: evaluate_placement(g, p), "irrational_normalization", source=irr_src)
        assert err.node_id == expected_dir_id, (pid, err.node_id, expected_dir_id)

    # 3. EXPRESS WHERE rules on Axis2Placement and LocalPlacement
    where_src = build(
        base
        # AxisAndRefDirProvision XOR violations
        + b"#10=IFCAXIS2PLACEMENT3D(#2,#4,$);\n"
        b"#11=IFCLOCALPLACEMENT($,#10);\n"
        b"#12=IFCAXIS2PLACEMENT3D(#2,$,#5);\n"
        b"#13=IFCLOCALPLACEMENT($,#12);\n"
        # AxisToRefDirPosition collinear & antiparallel (including irrational norm)
        b"#20=IFCDIRECTION((0.,0.,3.));\n"
        b"#21=IFCAXIS2PLACEMENT3D(#2,#4,#20);\n"
        b"#22=IFCLOCALPLACEMENT($,#21);\n"
        b"#23=IFCDIRECTION((1.,1.,0.));\n"
        b"#24=IFCDIRECTION((-2.,-2.,0.));\n"
        b"#25=IFCAXIS2PLACEMENT3D(#2,#23,#24);\n"
        b"#26=IFCLOCALPLACEMENT($,#25);\n"
        # WR21: 3D child under 2D parent, and 3D -> 2D -> 3D
        b"#30=IFCLOCALPLACEMENT($,#6);\n"
        b"#31=IFCLOCALPLACEMENT(#30,#7);\n"
        b"#32=IFCLOCALPLACEMENT($,#7);\n"
        b"#33=IFCLOCALPLACEMENT(#32,#6);\n"
        b"#34=IFCLOCALPLACEMENT(#33,#7);\n"
        # Dimension WHERE rules on Location, Axis, RefDirection
        b"#40=IFCAXIS2PLACEMENT2D(#2,$);\n"
        b"#41=IFCLOCALPLACEMENT($,#40);\n"
        b"#42=IFCAXIS2PLACEMENT2D(#1,#4);\n"
        b"#43=IFCLOCALPLACEMENT($,#42);\n"
        b"#44=IFCAXIS2PLACEMENT3D(#1,$,$);\n"
        b"#45=IFCLOCALPLACEMENT($,#44);\n"
        b"#46=IFCAXIS2PLACEMENT3D(#2,#3,#5);\n"
        b"#47=IFCLOCALPLACEMENT($,#46);\n"
        b"#48=IFCAXIS2PLACEMENT3D(#2,#4,#3);\n"
        b"#49=IFCLOCALPLACEMENT($,#48);\n"
    )[0]
    g = read_strict(where_src)
    e11 = expect_refusal(lambda: evaluate_placement(g, 11), "axis_ref_direction_provision", source=where_src)
    assert e11.field == "RefDirection" and where_src[slice(*e11.span)] == b"$"
    e13 = expect_refusal(lambda: evaluate_placement(g, 13), "axis_ref_direction_provision", source=where_src)
    assert e13.field == "Axis" and where_src[slice(*e13.span)] == b"$"
    expect_refusal(lambda: evaluate_placement(g, 22), "collinear_axes", source=where_src)
    expect_refusal(lambda: evaluate_placement(g, 26), "collinear_axes", source=where_src)
    expect_refusal(lambda: evaluate_placement(g, 31), "placement_dimension_mismatch", source=where_src)
    expect_refusal(lambda: evaluate_placement(g, 34), "placement_dimension_mismatch", source=where_src)
    expect_refusal(lambda: evaluate_placement(g, 41), "location_dimension", source=where_src)
    expect_refusal(lambda: evaluate_placement(g, 43), "direction_dimension", source=where_src)
    expect_refusal(lambda: evaluate_placement(g, 45), "location_dimension", source=where_src)
    expect_refusal(lambda: evaluate_placement(g, 47), "direction_dimension", source=where_src)
    expect_refusal(lambda: evaluate_placement(g, 49), "direction_dimension", source=where_src)

    # Point transform dimension mismatches (2D on 3D, 3D on 2D, 3D on 2D-in-3D)
    expect_refusal(lambda: transform_point(g, 30, 2), "point_dimension_mismatch", source=where_src)
    expect_refusal(lambda: transform_point(g, 33, 2), "point_dimension_mismatch", source=where_src)
    expect_refusal(lambda: transform_point(g, 32, 1), "point_dimension_mismatch", source=where_src)

    # 4. Unsupported placement rules: IfcGridPlacement (direct and as parent)
    grid_src = build(
        base
        + b"#10=IFCPOLYLINE((#1,#1));\n"
        b"#11=IFCGRIDAXIS('A',#10,.T.);\n"
        b"#12=IFCGRIDAXIS('1',#10,.T.);\n"
        b"#13=IFCVIRTUALGRIDINTERSECTION((#11,#12),(0.,0.));\n"
        b"#14=IFCGRIDPLACEMENT(#13,$);\n"
        b"#15=IFCLOCALPLACEMENT(#14,#7);\n"
    )[0]
    g = read_strict(grid_src)
    e14 = expect_refusal(lambda: evaluate_placement(g, 14), "unsupported_placement", source=grid_src)
    assert e14.entity == "IFCGRIDPLACEMENT"
    e15 = expect_refusal(lambda: evaluate_placement(g, 15), "unsupported_placement", source=grid_src)
    assert e15.node_id == 14 and e15.entity == "IFCGRIDPLACEMENT"

    # 5. Schema/field adversaries under Graph._project (bypassing Graph.validate)
    proj_bad_src = build(
        base
        + b"#10=IFCLOCALPLACEMENT($);\n"
        b"#11=IFCLOCALPLACEMENT($,#7,$);\n"
        b"#12=IFCLOCALPLACEMENT($,$);\n"
        b"#13=IFCLOCALPLACEMENT(*,#7);\n"
        b"#14=IFCWALL('0000000000000000000001',$,$,$,$,$,$,$,$);\n"
        b"#15=IFCLOCALPLACEMENT(#14,#7);\n"
        b"#16=IFCAXIS1PLACEMENT(#2,#4);\n"
        b"#17=IFCLOCALPLACEMENT($,#16);\n"
        b"#18=IFCAXIS2PLACEMENT3D($,$,$);\n"
        b"#19=IFCLOCALPLACEMENT($,#18);\n"
        b"#20=IFCAXIS2PLACEMENT3D(#2,*,$);\n"
        b"#21=IFCLOCALPLACEMENT($,#20);\n"
        b"#22=IFCAXIS2PLACEMENT3D(#2,#1,#5);\n"
        b"#23=IFCLOCALPLACEMENT($,#22);\n"
        b"#24=IFCOBJECTPLACEMENT();\n"
        b"#25=IFCLOCALPLACEMENT(#24,#7);\n"
    )[0]
    gp = read_projected(proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 10), "invalid_schema", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 11), "invalid_schema", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 12), "invalid_field", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 13), "invalid_field", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 15), "invalid_entity", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 17), "invalid_entity", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 19), "invalid_field", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 21), "invalid_field", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 23), "invalid_entity", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 24), "invalid_entity", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 25), "invalid_entity", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 9999), "unknown_instance", source=proj_bad_src)
    expect_refusal(lambda: evaluate_placement(gp, 1), "invalid_entity", source=proj_bad_src)

    # 6. Precision budget & depth limit
    huge_digits = b"1" + b"0" * 520 + b"."
    budget_src = build(
        base
        + b"#10=IFCCARTESIANPOINT((1e600,0.,0.));\n"
        b"#11=IFCAXIS2PLACEMENT3D(#10,$,$);\n"
        b"#12=IFCLOCALPLACEMENT($,#11);\n"
        b"#13=IFCDIRECTION((0.,1e-9999));\n"
        b"#14=IFCAXIS2PLACEMENT2D(#1,#13);\n"
        b"#15=IFCLOCALPLACEMENT($,#14);\n"
        b"#16=IFCCARTESIANPOINT((" + huge_digits + b",0.));\n"
        b"#17=IFCAXIS2PLACEMENT2D(#16,$);\n"
        b"#18=IFCLOCALPLACEMENT($,#17);\n"
        b"#20=IFCLOCALPLACEMENT($,#7);\n"
        b"#21=IFCLOCALPLACEMENT(#20,#7);\n"
        b"#22=IFCLOCALPLACEMENT(#21,#7);\n"
    )[0]
    gb = read_strict(budget_src)
    expect_refusal(lambda: evaluate_placement(gb, 12), "precision_budget", source=budget_src)
    expect_refusal(lambda: evaluate_placement(gb, 15), "precision_budget", source=budget_src)
    expect_refusal(lambda: evaluate_placement(gb, 18), "precision_budget", source=budget_src)
    assert evaluate_placement(gb, 21, max_depth=2).depth == 2
    expect_refusal(lambda: evaluate_placement(gb, 22, max_depth=2), "depth_limit", source=budget_src)

    # 7. Unrelated schema violation (AC20-style IFCRELSPACEBOUNDARY missing RelatedBuildingElement)
    unrelated_src = build(
        base
        + b"#10=IFCLOCALPLACEMENT($,#7);\n"
        b"#20=IFCSPACE('0000000000000000000001',$,$,$,$,#10,$,$,$,$,$);\n"
        b"#21=IFCRELSPACEBOUNDARY('0000000000000000000002',$,$,$,#20,$,$,.VIRTUAL.,.EXTERNAL.);\n"
    )[0]
    try:
        read_strict(unrelated_src)
    except ValueError as err:
        assert "RelatedBuildingElement" in str(err), err
    else:
        raise AssertionError("strict Graph.read accepted missing RelatedBuildingElement")
    gu = read_projected(unrelated_src)
    assert evaluate_placement(gu, 10).origin == (Fraction(0), Fraction(0), Fraction(0))

    # 8. IFC4X3-specific rules: IfcLinearPlacement & LocationIsCP (IfcPointOnCurve)
    if schema_ifc4x3 is not None:
        x3_src = build(
            base
            + b"#10=IFCPOLYLINE((#1,#1));\n"
            b"#11=IFCPOINTONCURVE(#10,0.5);\n"
            b"#12=IFCAXIS2PLACEMENT2D(#11,$);\n"
            b"#13=IFCLOCALPLACEMENT($,#12);\n"
            b"#14=IFCAXIS2PLACEMENTLINEAR(#11,$,$);\n"
            b"#15=IFCLINEARPLACEMENT($,#14,$);\n"
            b"#16=IFCLOCALPLACEMENT(#15,#7);\n"
            b"#17=IFCLOCALPLACEMENT($,#7);\n"
        )[0]
        gx3 = Graph.read(x3_src, schema_ifc4x3, columns, objects)
        assert evaluate_placement(gx3, 17).origin == (Fraction(0), Fraction(0), Fraction(0))
        expect_refusal(lambda: evaluate_placement(gx3, 13), "invalid_entity", source=x3_src)
        e15 = expect_refusal(lambda: evaluate_placement(gx3, 15), "unsupported_placement", source=x3_src)
        assert e15.entity == "IFCLINEARPLACEMENT"
        e16 = expect_refusal(lambda: evaluate_placement(gx3, 16), "unsupported_placement", source=x3_src)
        assert e16.node_id == 15 and e16.entity == "IFCLINEARPLACEMENT"
        print("IFC4X3 placement checks (IfcLinearPlacement & LocationIsCP) passed.")


def test_audit_and_cli(schema_ifc4: Path, columns: Path, objects: Path):
    # Mixed model with resolved 2D, resolved 3D, resolved 2D-in-3D,
    # cycle, irrational direction, WR21 violation, and IfcGridPlacement,
    # plus an unrelated IFCRELSPACEBOUNDARY violation so --strict vs projected is exercised.
    body = (
        b"#1=IFCCARTESIANPOINT((0.,0.));\n"
        b"#2=IFCCARTESIANPOINT((1.,2.,3.));\n"
        b"#3=IFCDIRECTION((3.,4.));\n"
        b"#4=IFCDIRECTION((1.,1.));\n"
        b"#5=IFCAXIS2PLACEMENT2D(#1,#3);\n"
        b"#6=IFCAXIS2PLACEMENT3D(#2,$,$);\n"
        b"#7=IFCAXIS2PLACEMENT2D(#1,#4);\n"
        b"#10=IFCLOCALPLACEMENT($,#5);\n"        # resolved 2d (non-identity)
        b"#11=IFCLOCALPLACEMENT($,#6);\n"        # resolved 3d (identity)
        b"#12=IFCLOCALPLACEMENT(#11,#5);\n"      # resolved 2d_in_3d (non-identity)
        b"#13=IFCLOCALPLACEMENT($,#7);\n"        # refused: irrational_normalization
        b"#14=IFCLOCALPLACEMENT(#10,#6);\n"      # refused: placement_dimension_mismatch (WR21)
        b"#15=IFCLOCALPLACEMENT(#15,#6);\n"      # refused: placement_cycle
        b"#20=IFCPOLYLINE((#1,#1));\n"
        b"#21=IFCGRIDAXIS('A',#20,.T.);\n"
        b"#22=IFCGRIDAXIS('1',#20,.T.);\n"
        b"#23=IFCVIRTUALGRIDINTERSECTION((#21,#22),(0.,0.));\n"
        b"#16=IFCGRIDPLACEMENT(#23,$);\n"        # refused: unsupported_placement
        b"#30=IFCCARTESIANPOINT((5.,10.));\n"
        b"#40=IFCSPACE('0000000000000000000001',$,$,$,$,#11,$,$,$,$,$);\n"
        b"#41=IFCRELSPACEBOUNDARY('0000000000000000000002',$,$,$,#40,$,$,.VIRTUAL.,.EXTERNAL.);\n"
    )
    source = build(body)[0]
    graph = Graph._project(source, schema_ifc4, columns, objects)
    audit = audit_placements(graph)
    assert audit["total_object_placements"] == 7
    assert audit["local_placements"] == 6
    assert audit["other_object_placements"] == 1
    assert audit["resolved"] == 3 and audit["refused"] == 4
    assert audit["by_dimension"] == {"2d": 1, "3d": 1, "2d_in_3d": 1}
    assert audit["non_identity_rotation"] == 2
    assert audit["max_chain_depth"] == 2
    assert audit["refusal_counts"] == {
        "irrational_normalization": 1,
        "placement_cycle": 1,
        "placement_dimension_mismatch": 1,
        "unsupported_placement": 1,
    }

    with TemporaryDirectory() as tmp:
        model = Path(tmp) / "mixed.ifc"
        model.write_bytes(source)

        def run_cli(*extra, expected_exit: int):
            cmd = [
                sys.executable,
                str(ROOT / "tools/placements.py"),
                str(model),
                "--schema",
                str(schema_ifc4),
                "--columns",
                str(columns),
                "--objects",
                str(objects),
                *extra,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            assert proc.returncode == expected_exit, (cmd, proc.returncode, proc.stdout[:400], proc.stderr[:400])
            return proc.stdout

        # --summary (projected mode succeeds even with unrelated boundary finding)
        summary = json.loads(run_cli("--summary", expected_exit=0))
        assert summary["graph_mode"] == "projected"
        assert summary["resolved"] == 3 and summary["refused"] == 4
        assert summary["refusal_counts"] == audit["refusal_counts"]

        # --strict rejects the unrelated IFCRELSPACEBOUNDARY violation
        strict_err = json.loads(run_cli("--summary", "--strict", expected_exit=1))
        assert "RelatedBuildingElement" in strict_err["error"]

        # --report exits 1 because 4 placements are refused
        report = json.loads(run_cli("--report", expected_exit=1))
        assert len(report["refusals"]) == 4

        # --id on resolved 2d_in_3d placement + --point #30 (5, 10)
        # Origin (1,2,3) + 5*(3/5,4/5,0) + 10*(-4/5,3/5,0) = (1+3-8, 2+4+6, 3) = (-4, 12, 3)
        pt_json = json.loads(run_cli("--id", "12", "--point", "30", expected_exit=0))
        assert pt_json["status"] == "resolved"
        assert pt_json["world_coordinates"] == ["-4", "12", "3"]
        assert source[slice(*pt_json["point_span"])] == b"#30=IFCCARTESIANPOINT((5.,10.));"

        # --id + --coords
        coords_json = json.loads(run_cli("--id", "12", "--coords", "5,10", expected_exit=0))
        assert coords_json["world_coordinates"] == ["-4", "12", "3"]

        # --id on refused placement exits 1 with structured refusal JSON
        refused_json = json.loads(run_cli("--id", "13", expected_exit=1))
        assert refused_json["status"] == "refused"
        assert refused_json["refusal"]["code"] == "irrational_normalization"

        # Default JSONL mode emits 7 lines and exits 1 (refusals present)
        lines = [json.loads(line) for line in run_cli(expected_exit=1).splitlines()]
        assert len(lines) == 7
        assert sum(1 for row in lines if row["status"] == "resolved") == 3
        assert sum(1 for row in lines if row["status"] == "refused") == 4

    # Existing tiny repository fixtures (dist/boundary.ifc and dist/segment.ifc)
    for fixture, strict_exit in ((ROOT / "dist/boundary.ifc", 1), (ROOT / "dist/segment.ifc", 0)):
        if not fixture.is_file():
            continue
        for extra, code in ((("--summary",), 0), (("--summary", "--strict"), strict_exit)):
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "tools/placements.py"),
                    str(fixture),
                    "--schema",
                    str(schema_ifc4),
                    "--columns",
                    str(columns),
                    "--objects",
                    str(objects),
                    *extra,
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert proc.returncode == code, (fixture, extra, proc.returncode, proc.stdout, proc.stderr)
            if code == 0:
                data = json.loads(proc.stdout)
                assert data["total_object_placements"] == 0 and data["resolved"] == 0 and data["refused"] == 0


def test_real_model(model_path: Path, schema_ifc4: Path, columns: Path, objects: Path):
    source = model_path.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    if digest != SHA256:
        raise ValueError(f"expected AC20-FZK-Haus.ifc SHA-256 {SHA256}, got {digest}")

    graph = Graph._project(source, schema_ifc4, columns, objects)
    audit = audit_placements(graph)
    results = audit["results"]
    assert audit["total_object_placements"] > 0
    assert audit["resolved"] + audit["refused"] == audit["total_object_placements"]

    for pid, res in results.items():
        assert is_right_handed_orthonormal(res.axes), pid
        verify_step_spans(source, res)
        zero = (Fraction(0),) * res.local_dimension
        assert transform_coordinates(res, zero) == res.origin, pid

    # Spot-check uncached evaluation agrees identically with cached audit
    for pid in list(results)[:25]:
        uncached = evaluate_placement(graph, pid)
        assert uncached == results[pid], pid

    for refusal in audit["refusals"]:
        if refusal["span"] is not None:
            start, end = refusal["span"]
            assert 0 <= start < end <= len(source), refusal

    # Cross-check CLI --summary output against library audit
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools/placements.py"),
            str(model_path),
            "--schema",
            str(schema_ifc4),
            "--columns",
            str(columns),
            "--objects",
            str(objects),
            "--summary",
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, (proc.returncode, proc.stderr[:400], proc.stdout[:400])
    cli_summary = json.loads(proc.stdout)
    for key in (
        "total_object_placements",
        "local_placements",
        "other_object_placements",
        "resolved",
        "refused",
        "by_dimension",
        "non_identity_rotation",
        "max_chain_depth",
        "refusal_counts",
    ):
        assert cli_summary[key] == audit[key], (key, cli_summary[key], audit[key])

    print(
        f"AC20-FZK-Haus.ifc placement audit (Graph._project): "
        f"total={audit['total_object_placements']} "
        f"(local={audit['local_placements']}, other={audit['other_object_placements']}), "
        f"resolved={audit['resolved']} (by_dimension={audit['by_dimension']}, "
        f"non_identity_rotation={audit['non_identity_rotation']}, "
        f"max_chain_depth={audit['max_chain_depth']}), "
        f"refused={audit['refused']} (reasons={audit['refusal_counts']})."
    )


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--schema", type=Path, default=None, help="pinned EXPRESS file or schema directory")
    cli.add_argument("--columns", type=Path, default=ROOT / "dist/ifc-columns")
    cli.add_argument("--objects", type=Path, default=ROOT / "dist/ifc-objects")
    cli.add_argument("--model", type=Path, default=None, help="optional pinned AC20-FZK-Haus.ifc")
    args = cli.parse_args(argv)

    schema_ifc4, schema_ifc4x3 = resolve_schemas(args.schema)

    def read_strict(source: bytes) -> Graph:
        return Graph.read(source, schema_ifc4, args.columns, args.objects)

    def read_projected(source: bytes) -> Graph:
        return Graph._project(source, schema_ifc4, args.columns, args.objects)

    test_exact_sqrt()
    test_2d_placements(read_strict)
    test_3d_placements_and_composition(read_strict)
    test_adversaries(read_strict, read_projected, schema_ifc4x3, args.columns, args.objects)
    test_audit_and_cli(schema_ifc4, args.columns, args.objects)
    print("Synthetic placement evaluation, composition, provenance, adversary, and CLI checks passed.")

    if args.model is not None:
        test_real_model(args.model, schema_ifc4, args.columns, args.objects)
    else:
        print("Pinned AC20 placement audit skipped. Supply --model AC20-FZK-Haus.ifc to include it.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AssertionError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
