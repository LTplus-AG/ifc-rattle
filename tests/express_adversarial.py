"""Adversarial regression suite for EXPRESS entity WHERE evaluation across pinned revisions.

Usage:
    python3 tests/express_adversarial.py SCHEMA_DIR BIN_DIRECTORY
"""
import argparse
from pathlib import Path
import sys

from parser import build

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from entity_rules import Evaluator, Ref, evaluate
from express_ast import Parser, Unsupported
from typed_graph import Graph, SCHEMAS

REVISIONS = (
    ("IFC4_ADD2_TC1.exp", "IFC4_ADD2_TC1", "IFC4."),
    ("IFC4X3.exp", "IFC4X3_DEV_923b0514", "IFC4X3_DEV_923b0514."),
)
UNPINNED_SCHEMAS = ("IFC2X3_TC1.exp", "IFC4X1.exp", "IFC4X2.exp")


def assert_raises(exc_type, fn, label):
    try:
        got = fn()
    except exc_type as exc:
        return exc
    except BaseException as exc:
        raise AssertionError(
            f"{label}: expected {exc_type.__name__}, got {type(exc).__name__}: {exc}"
        ) from exc
    raise AssertionError(f"{label}: expected {exc_type.__name__}, got {got!r}")


def check_revision(schema_path: Path, expected_schema: str, prefix: str, other_prefix: str, bins: dict):
    def project(body: bytes):
        return Graph._project(build(body)[0], schema_path, bins["columns"], bins["objects"])

    def run(body: bytes):
        return evaluate(
            build(body)[0],
            schema_path,
            bins["columns"],
            bins["objects"],
            bins["aggregate"],
            bins["logic"],
            bins["big"],
        )

    def issues_summary(report):
        return [row[:3] for row in report["issues"]]

    # --- 1. TYPEOF(?) returns empty set; revision-pinned TYPEOF prefixes ---
    pt_graph = project(b"#1=IFCCARTESIANPOINT((0.,0.,0.));")
    assert pt_graph.schema == expected_schema
    vm = Evaluator(pt_graph, schema_path, {})
    assert vm.prefix == prefix

    assert vm.eval(Parser("TYPEOF(?)").parse(), Ref(1), {}) == frozenset()
    assert vm.eval(Parser("SIZEOF(TYPEOF(?))").parse(), Ref(1), {}) == 0
    assert vm.eval(Parser(f"'{prefix}IFCSTYLEDITEM' IN TYPEOF(?)").parse(), Ref(1), {}) is False
    assert vm.record(
        vm.eval(Parser(f"NOT('{prefix}IFCSTYLEDITEM' IN TYPEOF(?))").parse(), Ref(1), {})
    ) is True

    pt_types = vm.eval(Parser("TYPEOF(SELF)").parse(), Ref(1), {})
    assert f"{prefix}IFCCARTESIANPOINT" in pt_types
    assert f"{prefix}IFCPOINT" in pt_types
    assert f"{other_prefix}IFCCARTESIANPOINT" not in pt_types

    # Typed SELECT value TYPEOF includes defined supertype chain with revision prefix.
    prop_graph = project(
        b"#1=IFCPROPERTYENUMERATION('E',(IFCPOSITIVELENGTHMEASURE(1.),IFCLABEL('A')),$);"
    )
    prop_vm = Evaluator(prop_graph, schema_path, {})
    assert prop_vm.eval(
        Parser("TYPEOF(SELF.EnumerationValues[1])").parse(), Ref(1), {}
    ) == frozenset({f"{prefix}IFCPOSITIVELENGTHMEASURE", f"{prefix}IFCLENGTHMEASURE"})
    assert prop_vm.eval(
        Parser("TYPEOF(SELF.EnumerationValues[2])").parse(), Ref(1), {}
    ) == frozenset({f"{prefix}IFCLABEL"})

    # --- 2. IfcStyledItem with Item=$ must pass; self-styled must fail ---
    styled_base = (
        b"#1=IFCCOLOURRGB($,1.,0.,0.);"
        b"#2=IFCSURFACESTYLESHADING(#1,$);"
        b"#3=IFCSURFACESTYLE('s',.BOTH.,(#2));"
    )
    styled_null = styled_base + b"#4=IFCSTYLEDITEM($,(#3),$);"
    rep = run(styled_null)
    assert rep["schema"] == expected_schema
    assert SCHEMAS[rep["schema_sha256"]] == expected_schema
    assert rep["issues"] == [], rep["issues"]
    assert dict(rep["by_rule"]["IFCSTYLEDITEM.ApplicableItem"]) == {"pass": 1}

    styled_point = styled_base + b"#4=IFCCARTESIANPOINT((0.,0.,0.));#5=IFCSTYLEDITEM(#4,(#3),$);"
    assert run(styled_point)["issues"] == []

    styled_nested = styled_null + b"#5=IFCSTYLEDITEM(#4,(#3),$);"
    assert issues_summary(run(styled_nested)) == [[5, "IFCSTYLEDITEM.ApplicableItem", "fail"]]

    # --- 3. Virtual IfcRelSpaceBoundary with missing RelatedBuildingElement ($) must fail ---
    def boundary(elem: bytes, phys_or_virt: bytes) -> bytes:
        return (
            b"#10=IFCRELSPACEBOUNDARY('0___________________$0',$,'B',$,$,"
            + elem + b",$, " + phys_or_virt + b",.INTERNAL.);"
        )

    rep_virt_missing = run(boundary(b"$", b".VIRTUAL."))
    assert issues_summary(rep_virt_missing) == [[10, "IFCRELSPACEBOUNDARY.CorrectPhysOrVirt", "fail"]]

    # Physical and NotDefined with missing RelatedBuildingElement evaluate to pass under WHERE
    # (structural required-attribute checks are separate from WHERE evaluation).
    assert run(boundary(b"$", b".PHYSICAL."))["issues"] == []
    assert run(boundary(b"$", b".NOTDEFINED."))["issues"] == []

    # Direct Evaluator checks of CorrectPhysOrVirt with real target element entities
    # (honoring the IFC4 8-field vs IFC4X3 9-field IfcVirtualElement layout).
    space = b"#1=IFCSPACE('1___________________$1',$,'S',$,$,$,$,$,$,$,$);"
    ve = (
        b"#2=IFCVIRTUALELEMENT('2___________________$2',$,'V',$,$,$,$,$);"
        if expected_schema == "IFC4_ADD2_TC1"
        else b"#2=IFCVIRTUALELEMENT('2___________________$2',$,'V',$,$,$,$,$,$);"
    )
    oe = b"#3=IFCOPENINGELEMENT('3___________________$3',$,'O',$,$,$,$,$,$);"
    wall = b"#4=IFCWALL('4___________________$4',$,'W',$,$,$,$,$,$);"
    for label, elem, pv, expected in (
        ("virtual-missing", b"$", b".VIRTUAL.", False),
        ("virtual-ve", b"#2", b".VIRTUAL.", True),
        ("virtual-oe", b"#3", b".VIRTUAL.", True),
        ("virtual-wall", b"#4", b".VIRTUAL.", False),
        ("physical-ve", b"#2", b".PHYSICAL.", False),
        ("physical-wall", b"#4", b".PHYSICAL.", True),
        ("notdefined-wall", b"#4", b".NOTDEFINED.", True),
    ):
        g = project(space + ve + oe + wall + (
            b"#10=IFCRELSPACEBOUNDARY('0___________________$0',$,'B',$,#1,"
            + elem + b",$, " + pv + b",.INTERNAL.);"
        ))
        bvm = Evaluator(g, schema_path, {})
        rule_tree = bvm.rules["IFCRELSPACEBOUNDARY"]["CorrectPhysOrVirt"]
        got = bvm.record(bvm.eval(rule_tree, Ref(10), {}))
        assert got is expected, f"{expected_schema} {label}: expected {expected}, got {got}"

    # --- 4. Unsupported functions with $ and unsupported operators with ? raise Unsupported even in OR ---
    unsupported_exprs = (
        "NOSUCHFUNC(?)",
        "TRUE OR NOSUCHFUNC(?)",
        "NOSUCHFUNC(?) OR TRUE",
        "FALSE AND NOSUCHFUNC(?)",
        "IFCCONSECUTIVESEGMENTS(?)",
        "TRUE OR IFCCONSECUTIVESEGMENTS(?)",
        "BLENGTH(?)",
        "TRUE OR (BLENGTH(?) = 0)",
        "IFCCORRECTFILLAREASTYLE(?)",
        "TRUE OR IFCCORRECTFILLAREASTYLE(?)",
        "? LIKE 'a'",
        "'a' LIKE ?",
        "TRUE OR (? LIKE 'a')",
        "TRUE OR ('a' LIKE ?)",
        "(? LIKE 'a') OR TRUE",
        "FALSE AND (? LIKE 'a')",
        "? DIV 2",
        "4 DIV ?",
        "TRUE OR (? DIV 2 = 1)",
        "TRUE OR (4 DIV ? = 1)",
        "[1] || ?",
        "? MOD 2",
        "4 MOD ?",
        "TRUE OR (? MOD 2 = 0)",
        "TRUE OR (4 MOD ? = 0)",
        "? ** 2",
        "2 ** ?",
        "TRUE OR (? ** 2 = 4)",
        "TRUE OR (2 ** ? = 4)",
    )
    for expr in unsupported_exprs:
        tree = Parser(expr).parse()
        assert_raises(Unsupported, lambda t=tree: vm.eval(t, Ref(1), {}), f"{expected_schema} {expr}")

    # Controls: supported functions/operators with ? still produce indeterminate / Kleene OR.
    assert vm.eval(Parser("? IN []").parse(), Ref(1), {}) is None
    assert vm.eval(Parser("? IN TYPEOF(?)").parse(), Ref(1), {}) is None
    assert vm.eval(Parser("SIZEOF(?)").parse(), Ref(1), {}) is None
    assert vm.record(vm.eval(Parser("TRUE OR (SIZEOF(?) = 0)").parse(), Ref(1), {})) is True
    assert vm.eval(Parser("? + 1").parse(), Ref(1), {}) is None
    assert vm.record(vm.eval(Parser("TRUE OR (? = 1)").parse(), Ref(1), {})) is True

    # Real schema WHERE rule: IfcIndexedPolyCurve.Consecutive calls IfcConsecutiveSegments(Segments)
    # inside OR. In IFC4X3, LHS is NOT(EXISTS(Segments)) which is TRUE when Segments=$;
    # in IFC4, LHS is SIZEOF(Segments) = 0 (UNKNOWN). Both revisions must report unsupported.
    cpl = (
        b"#1=IFCCARTESIANPOINTLIST2D(((0.,0.),(1.,0.)));"
        if expected_schema == "IFC4_ADD2_TC1"
        else b"#1=IFCCARTESIANPOINTLIST2D(((0.,0.),(1.,0.)),$);"
    )
    poly_rep = run(cpl + b"#2=IFCINDEXEDPOLYCURVE(#1,$,$);")
    assert issues_summary(poly_rep) == [[2, "IFCINDEXEDPOLYCURVE.Consecutive", "unsupported"]]

    # Real schema WHERE rule: IfcBlobTexture.RasterCodeByteStream uses BLENGTH and MOD with $.
    blob_rep = run(b"#1=IFCBLOBTEXTURE(.T.,.T.,$,$,$,'PNG',$);")
    assert issues_summary(blob_rep) == [[1, "IFCBLOBTEXTURE.RasterCodeByteStream", "unsupported"]]
    assert dict(blob_rep["by_rule"]["IFCBLOBTEXTURE.SupportedRasterFormat"]) == {"pass": 1}

    # --- 5. IfcPropertyEnumeratedValue.WR21 typed enumeration pass, fail, and type mismatch ---
    enum_lbl = b"#1=IFCPROPERTYENUMERATION('E',(IFCLABEL('A'),IFCLABEL('B')),$);"
    enum_len = b"#1=IFCPROPERTYENUMERATION('E',(IFCLENGTHMEASURE(1.),IFCLENGTHMEASURE(2.)),$);"
    enum_bool = b"#1=IFCPROPERTYENUMERATION('E',(IFCBOOLEAN(.T.),IFCBOOLEAN(.F.)),$);"

    def prop_enum(base: bytes, vals: bytes, ref: bytes = b"#1") -> bytes:
        return base + b"#2=IFCPROPERTYENUMERATEDVALUE('P',$, " + vals + b"," + ref + b");"

    # Large exponents may only be reduced to a sign for comparisons with zero.
    tiny = enum_len.replace(b"1.", b"1.E-9999")
    rep = run(prop_enum(tiny, b"(IFCLENGTHMEASURE(9.E-9999))"))
    assert issues_summary(rep) == [[2, "IFCPROPERTYENUMERATEDVALUE.WR21", "unsupported"]], rep

    for label, body in (
        ("valid-single-label", prop_enum(enum_lbl, b"(IFCLABEL('A'))")),
        ("valid-multi-label", prop_enum(enum_lbl, b"(IFCLABEL('A'),IFCLABEL('B'))")),
        ("valid-length-decimal-equiv", prop_enum(enum_len, b"(IFCLENGTHMEASURE(1.0))")),
        ("valid-boolean", prop_enum(enum_bool, b"(IFCBOOLEAN(.T.))")),
        ("optional-missing-values", prop_enum(enum_lbl, b"$")),
        ("optional-missing-reference", prop_enum(b"", b"(IFCLABEL('A'))", b"$")),
    ):
        rep = run(body)
        assert rep["issues"] == [], f"{expected_schema} {label}: {rep['issues']}"

    for label, body in (
        ("invalid-label-value", prop_enum(enum_lbl, b"(IFCLABEL('C'))")),
        ("partial-invalid-label", prop_enum(enum_lbl, b"(IFCLABEL('A'),IFCLABEL('C'))")),
        ("mismatch-text-vs-label", prop_enum(enum_lbl, b"(IFCTEXT('A'))")),
        ("mismatch-identifier-vs-label", prop_enum(enum_lbl, b"(IFCIDENTIFIER('A'))")),
        ("partial-type-mismatch", prop_enum(enum_lbl, b"(IFCLABEL('A'),IFCTEXT('B'))")),
        ("invalid-length-value", prop_enum(enum_len, b"(IFCLENGTHMEASURE(3.))")),
        ("mismatch-real-vs-length", prop_enum(enum_len, b"(IFCREAL(1.))")),
        ("mismatch-area-vs-length", prop_enum(enum_len, b"(IFCAREAMEASURE(1.))")),
        ("mismatch-int-vs-length", prop_enum(enum_len, b"(IFCINTEGER(1))")),
        ("mismatch-int-vs-bool", prop_enum(enum_bool, b"(IFCINTEGER(1))")),
    ):
        rep = run(body)
        assert issues_summary(rep) == [[2, "IFCPROPERTYENUMERATEDVALUE.WR21", "fail"]], (
            f"{expected_schema} {label}: {rep['issues']}"
        )

    # Sanity check: mixed types inside IfcPropertyEnumeration itself fail WR01.
    mixed_enum = run(b"#1=IFCPROPERTYENUMERATION('E',(IFCLABEL('A'),IFCTEXT('B')),$);")
    assert issues_summary(mixed_enum) == [[1, "IFCPROPERTYENUMERATION.WR01", "fail"]]

    # --- 6. Malformed field access cannot leak AttributeError ---
    # Missing Location ($): in IFC4 only LocationIs3D (unknown); in IFC4X3 LocationIsCP also
    # fails because TYPEOF(?) is empty set.
    missing_loc = run(b"#1=IFCAXIS2PLACEMENT3D($,$,$);")
    expected_missing_loc = (
        [[1, "IFCAXIS2PLACEMENT3D.LocationIs3D", "unknown"]]
        if expected_schema == "IFC4_ADD2_TC1"
        else [
            [1, "IFCAXIS2PLACEMENT3D.LocationIs3D", "unknown"],
            [1, "IFCAXIS2PLACEMENT3D.LocationIsCP", "fail"],
        ]
    )
    assert sorted(issues_summary(missing_loc)) == sorted(expected_missing_loc), (
        f"{expected_schema} missing location: {missing_loc['issues']}"
    )

    for label, bad_loc, location_cp_status in (
        ("string", b"#1=IFCAXIS2PLACEMENT3D('bad',$,$);", "unsupported"),
        ("number", b"#1=IFCAXIS2PLACEMENT3D(42,$,$);", "unsupported"),
        ("list", b"#1=IFCAXIS2PLACEMENT3D((1.,2.,3.),$,$);", "unsupported"),
        ("enum", b"#1=IFCAXIS2PLACEMENT3D(.NOTDEFINED.,$,$);", "unsupported"),
        ("typed", b"#1=IFCAXIS2PLACEMENT3D(IFCLABEL('bad'),$,$);", "fail"),
    ):
        expected_bad_loc_rules = (
            [[1, "IFCAXIS2PLACEMENT3D.LocationIs3D", "unsupported"]]
            if expected_schema == "IFC4_ADD2_TC1"
            else [
                [1, "IFCAXIS2PLACEMENT3D.LocationIs3D", "unsupported"],
                [1, "IFCAXIS2PLACEMENT3D.LocationIsCP", location_cp_status],
            ]
        )
        bad_rep = run(bad_loc)
        assert sorted(issues_summary(bad_rep)) == sorted(expected_bad_loc_rules), (
            f"{expected_schema} malformed {label}: {bad_rep['issues']}"
        )
        bad_vm = Evaluator(project(bad_loc), schema_path, {})
        assert_raises(
            Unsupported,
            lambda bvm=bad_vm: bvm.eval(Parser("SELF\\IfcPlacement.Location.Dim").parse(), Ref(1), {}),
            f"{expected_schema} direct field on malformed {label}",
        )

    # Direct malformed field access on Axis, RefDirection, EnumerationReference, and USEDIN.
    bad_axis_vm = Evaluator(
        project(b"#1=IFCCARTESIANPOINT((0.,0.,0.));#2=IFCAXIS2PLACEMENT3D(#1,'bad','bad');"),
        schema_path,
        {},
    )
    for expr in ("Axis.Dim", "RefDirection.Dim", "IfcCrossProduct(Axis, RefDirection)"):
        assert_raises(
            Unsupported,
            lambda e=expr: bad_axis_vm.eval(Parser(e).parse(), Ref(2), {}),
            f"{expected_schema} malformed axis {expr}",
        )

    bad_enum_ref = run(b"#1=IFCPROPERTYENUMERATEDVALUE('P',$,(IFCLABEL('A')),'bad');")
    assert issues_summary(bad_enum_ref) == [[1, "IFCPROPERTYENUMERATEDVALUE.WR21", "unsupported"]]

    bad_shape_rep = run(b"#1=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',('bad'));")
    bad_shape_by_rule = {rule: result for _, rule, result, _ in bad_shape_rep["issues"]}
    assert bad_shape_by_rule["IFCSHAPEREPRESENTATION.CorrectItemsForType"] == "unsupported"
    assert bad_shape_by_rule["IFCSHAPEREPRESENTATION.NoTopologicalItem"] == "unsupported"
    assert bad_shape_by_rule["IFCSHAPEREPRESENTATION.CorrectContext"] == "fail"

    assert_raises(Unsupported, lambda: vm.field("bad", "DIM"), f"{expected_schema} field('bad', 'DIM')")
    assert_raises(
        Unsupported,
        lambda: vm.eval(Parser(f"USEDIN('bad', '{prefix}IFCSTYLEDITEM.ITEM')").parse(), Ref(1), {}),
        f"{expected_schema} USEDIN malformed target",
    )

    # Revision-specific USEDIN foreign-role guard.
    assert_raises(
        Unsupported,
        lambda: vm.eval(Parser(f"USEDIN(SELF, '{other_prefix}IFCSTYLEDITEM.ITEM')").parse(), Ref(1), {}),
        f"{expected_schema} USEDIN foreign role",
    )


def check_revision_guards(schemas_dir: Path, bins: dict):
    tiny = build(b"#1=IFCCARTESIANPOINT((0.,0.,0.));")[0]

    # Unpinned schema files must be refused by Graph / evaluate.
    checked_unpinned = 0
    for name in UNPINNED_SCHEMAS:
        path = schemas_dir / name
        if path.exists():
            checked_unpinned += 1
            assert_raises(
                ValueError,
                lambda p=path: evaluate(
                    tiny, p, bins["columns"], bins["objects"], bins["aggregate"], bins["logic"], bins["big"]
                ),
                f"unpinned schema {name}",
            )
    assert checked_unpinned > 0, f"expected at least one unpinned schema in {schemas_dir}"

    # Cross-revision mismatch between Graph and Evaluator schema argument must fail.
    ifc4 = schemas_dir / "IFC4_ADD2_TC1.exp"
    ifc4x3 = schemas_dir / "IFC4X3.exp"
    g4 = Graph._project(tiny, ifc4, bins["columns"], bins["objects"])
    g4x3 = Graph._project(tiny, ifc4x3, bins["columns"], bins["objects"])
    assert_raises(ValueError, lambda: Evaluator(g4, ifc4x3, {}), "IFC4 graph with IFC4X3 rules")
    assert_raises(ValueError, lambda: Evaluator(g4x3, ifc4, {}), "IFC4X3 graph with IFC4 rules")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("schemas", type=Path, help="directory containing pinned IFC EXPRESS schemas")
    cli.add_argument("bin_dir", type=Path, help="directory containing compiled ifc-* binaries")
    args = cli.parse_args()

    bins = {
        name: args.bin_dir / f"ifc-{name}"
        for name in ("columns", "objects", "aggregate", "logic", "big")
    }
    for name, path in bins.items():
        if not path.exists():
            raise FileNotFoundError(f"missing binary {name}: {path}")

    for index, (filename, schema_id, prefix) in enumerate(REVISIONS):
        other_prefix = REVISIONS[1 - index][2]
        check_revision(args.schemas / filename, schema_id, prefix, other_prefix, bins)
        print(f"{filename} ({schema_id}): adversarial EXPRESS regression suite passed.")

    check_revision_guards(args.schemas, bins)
    print("Revision pin and cross-revision mismatch guards passed.")


if __name__ == "__main__":
    main()
