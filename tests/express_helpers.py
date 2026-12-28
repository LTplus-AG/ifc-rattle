"""Synthetic tests for tools/express_helpers.py across both pinned IFC schemas.

Usage:
    python3 tests/express_helpers.py SCHEMA_DIR BIN_DIRECTORY
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

from parser import build

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from entity_rules import Evaluator, Ref, Typed, evaluate
from express_ast import Unsupported
from express_helpers import dimension, unique
from relations import Relations
from typed_graph import Graph


def assert_raises(exc_types, fn, *args):
    try:
        got = fn(*args)
    except exc_types:
        return
    raise AssertionError(f"expected {exc_types}, got {got!r}")


def project(source: bytes, schema: Path, bin_dir: Path) -> Graph:
    return Graph._project(source, schema, bin_dir / "ifc-columns", bin_dir / "ifc-objects")


def make_vm(source: bytes, schema: Path, bin_dir: Path) -> Evaluator:
    graph = project(source, schema, bin_dir)
    rel = Relations(graph, schema)
    return Evaluator(graph, schema, rel.inverse, rel.entity_inverses)


def run_eval(source: bytes, schema: Path, bin_dir: Path) -> dict:
    return evaluate(
        source,
        schema,
        bin_dir / "ifc-columns",
        bin_dir / "ifc-objects",
        bin_dir / "ifc-aggregate",
        bin_dir / "ifc-logic",
        bin_dir / "ifc-big",
    )


def issue_map(report: dict) -> dict[tuple[int, str], str]:
    return {(eid, rule): status for eid, rule, status, _ in report["issues"]}


def check_pinned_schema_functions(schema_path: Path, is_4x3: bool) -> None:
    """Confirm the pinned schema function bodies match our modeled set."""
    text = schema_path.read_text(encoding="utf-8-sig")
    found = {
        m.group(1).upper(): m.group(0)
        for m in re.finditer(r"FUNCTION\s+(\w+)\b.*?END_FUNCTION;", text, re.S | re.I)
    }
    expected = {
        "IFCCURVEDIM",
        "IFCPOINTLISTDIM",
        "IFCUNIQUEPROPERTYNAME",
        "IFCUNIQUEQUANTITYNAMES",
        "IFCUNIQUEDEFINITIONNAMES",
        "IFCUNIQUEPROPERTYSETNAMES",
    }
    if is_4x3:
        expected |= {"IFCPOINTDIM", "IFCSEGMENTDIM"}
    missing = expected - set(found)
    assert not missing, f"{schema_path.name} missing functions: {missing}"
    assert "SIZEOF(Names) + Unnamed = SIZEOF(Properties)" in found["IFCUNIQUEPROPERTYSETNAMES"]
    assert "IFCPROPERTYSETDEFINITIONSET" in found["IFCUNIQUEDEFINITIONNAMES"].upper()
    assert "SIZEOF(Names) = SIZEOF(Properties)" in found["IFCUNIQUEPROPERTYNAME"]
    assert "SIZEOF(Names) = SIZEOF(Properties)" in found["IFCUNIQUEQUANTITYNAMES"]


def test_dimension_direct(schema: Path, bin_dir: Path, is_4x3: bool) -> None:
    tag = ",$" if is_4x3 else ""
    lines = [
        b"#1=IFCCARTESIANPOINT((0.,0.));",
        b"#2=IFCCARTESIANPOINT((1.,0.));",
        b"#3=IFCCARTESIANPOINT((0.,0.,0.));",
        b"#4=IFCCARTESIANPOINT((1.,0.,0.));",
        b"#5=IFCDIRECTION((1.,0.));",
        b"#6=IFCDIRECTION((1.,0.,0.));",
        b"#7=IFCVECTOR(#5,1.);",
        b"#8=IFCVECTOR(#6,1.);",
        b"#9=IFCLINE(#1,#7);",
        b"#10=IFCLINE(#3,#8);",
        b"#11=IFCAXIS2PLACEMENT2D(#1,$);",
        b"#12=IFCAXIS2PLACEMENT3D(#3,$,$);",
        b"#13=IFCCIRCLE(#11,2.);",
        b"#14=IFCCIRCLE(#12,2.);",
        b"#15=IFCPOLYLINE((#1,#2));",
        b"#16=IFCPOLYLINE((#3,#4));",
        b"#17=IFCTRIMMEDCURVE(#15,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);",
        b"#18=IFCTRIMMEDCURVE(#16,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);",
        b"#19=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#15);",
        b"#20=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#16);",
        b"#21=IFCCOMPOSITECURVE((#19),.F.);",
        b"#22=IFCCOMPOSITECURVE((#20),.F.);",
        b"#23=IFCBSPLINECURVEWITHKNOTS(1,(#1,#2),.UNSPECIFIED.,.F.,.F.,(2,2),(0.,1.),.UNSPECIFIED.);",
        b"#24=IFCBSPLINECURVEWITHKNOTS(1,(#3,#4),.UNSPECIFIED.,.F.,.F.,(2,2),(0.,1.),.UNSPECIFIED.);",
        b"#25=IFCOFFSETCURVE2D(#15,1.,.F.);",
        b"#26=IFCOFFSETCURVE3D(#16,1.,.F.,#6);",
        b"#27=IFCPLANE(#12);",
        b"#28=IFCPCURVE(#27,#15);",
        f"#29=IFCCARTESIANPOINTLIST2D(((0.,0.),(1.,0.)){tag});".encode(),
        f"#30=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(1.,0.,0.)){tag});".encode(),
        b"#31=IFCINDEXEDPOLYCURVE(#29,$,.F.);",
        b"#32=IFCINDEXEDPOLYCURVE(#30,$,.F.);",
        b"#33=IFCSURFACECURVE(#16,(#28),.CURVE3D.);",
        b"#34=IFCTRIMMEDCURVE(#33,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);",
        b"#35=IFCPOINTONCURVE(#15,0.5);",
        b"#36=IFCPOINTONCURVE(#16,0.5);",
        b"#37=IFCPOINTONCURVE(#33,0.5);",
        b"#38=IFCPOINTONSURFACE(#27,0.5,0.5);",
    ]
    if is_4x3:
        lines.extend([
            b"#40=IFCCURVESEGMENT(.CONTINUOUS.,#11,IFCPARAMETERVALUE(0.),IFCPARAMETERVALUE(1.),#15);",
            b"#41=IFCCURVESEGMENT(.CONTINUOUS.,#12,IFCPARAMETERVALUE(0.),IFCPARAMETERVALUE(1.),#16);",
            b"#42=IFCCURVESEGMENT(.CONTINUOUS.,#11,IFCPARAMETERVALUE(0.),IFCPARAMETERVALUE(1.),#33);",
            b"#43=IFCGRADIENTCURVE((#40),.F.,#15,$);",
            b"#44=IFCSEGMENTEDREFERENCECURVE((#40),.F.,#15,$);",
            b"#45=IFCPOINTBYDISTANCEEXPRESSION(IFCLENGTHMEASURE(0.),$,$,$,#15);",
            b"#46=IFCPOINTBYDISTANCEEXPRESSION(IFCLENGTHMEASURE(0.),$,$,$,#16);",
            b"#47=IFCPOINTBYDISTANCEEXPRESSION(IFCLENGTHMEASURE(0.),$,$,$,#33);",
            b"#48=IFCOFFSETCURVEBYDISTANCES(#15,(#45),$);",
            b"#49=IFCPOLYNOMIALCURVE(#11,(0.,1.),(0.,1.),$);",
            b"#50=IFCPOLYNOMIALCURVE(#11,(0.,1.),(0.,1.),(0.,1.));",
            b"#51=IFCPOLYNOMIALCURVE(#12,(0.,1.),(0.,1.),$);",
            b"#52=IFCPOLYNOMIALCURVE(#12,(0.,1.),(0.,1.),(0.,1.));",
            b"#53=IFCCLOTHOID(#11,10.);",
            b"#54=IFCCLOTHOID(#12,10.);",
        ])

    vm = make_vm(build(b"".join(lines))[0], schema, bin_dir)

    curve_cases = [
        (9, 2), (10, 3), (13, 2), (14, 3), (15, 2), (16, 3),
        (17, 2), (18, 3), (21, 2), (22, 3), (23, 2), (24, 3),
        (25, 2), (26, 3), (28, 3), (31, 2), (32, 3), (33, None), (34, None),
    ]
    if is_4x3:
        curve_cases.extend([
            (43, 3), (44, 3), (48, 3), (49, 2), (50, 3), (51, 3), (52, 3), (53, 2), (54, 3),
        ])
    for eid, want in curve_cases:
        got = dimension(vm, "IFCCURVEDIM", Ref(eid))
        assert got == want, f"{schema.name} IFCCURVEDIM #{eid}: expected {want!r}, got {got!r}"

    point_cases = [(1, 2), (3, 3), (35, 2), (36, 3), (37, None), (38, 3)]
    if is_4x3:
        point_cases.extend([(45, 2), (46, 3), (47, None)])
    for eid, want in point_cases:
        got = dimension(vm, "IFCPOINTDIM", Ref(eid))
        assert got == want, f"{schema.name} IFCPOINTDIM #{eid}: expected {want!r}, got {got!r}"

    assert dimension(vm, "IFCPOINTLISTDIM", Ref(29)) == 2
    assert dimension(vm, "IFCPOINTLISTDIM", Ref(30)) == 3
    assert dimension(vm, "ifcpointlistdim", Ref(29)) == 2  # case-insensitive op

    seg_cases = [(19, 2), (20, 3)]
    if is_4x3:
        seg_cases.extend([(40, 2), (41, 3), (42, None)])
    for eid, want in seg_cases:
        got = dimension(vm, "IFCSEGMENTDIM", Ref(eid))
        assert got == want, f"{schema.name} IFCSEGMENTDIM #{eid}: expected {want!r}, got {got!r}"

    # Absent and invalid inputs must not crash.
    for op in ("IFCCURVEDIM", "IFCPOINTDIM", "IFCPOINTLISTDIM", "IFCSEGMENTDIM"):
        assert dimension(vm, op, None) is None
        assert_raises(Unsupported, dimension, vm, op, 9)
        assert_raises(Unsupported, dimension, vm, op, "bad")
        assert_raises(Unsupported, dimension, vm, op, Ref(9999))
        assert_raises(NotImplementedError, dimension, vm, op, Ref(5))  # IfcDirection

    assert_raises(Unsupported, dimension, vm, "IFCBOGUSDIM", Ref(9))
    assert_raises(Unsupported, dimension, vm, 123, Ref(9))

    # Unsupported schema check.
    bad_vm = make_vm(build(b"#1=IFCCARTESIANPOINT((0.,0.));")[0], schema, bin_dir)
    bad_vm.g.schema = "IFC2X3"
    assert_raises(NotImplementedError, dimension, bad_vm, "IFCPOINTDIM", Ref(1))


def test_dimension_invalid_and_cyclic(schema: Path, bin_dir: Path, is_4x3: bool) -> None:
    lines = [
        b"#1=IFCCURVE();",
        b"#2=IFCPOINT();",
        b"#3=IFCCARTESIANPOINTLIST();",
        b"#4=IFCCOMPOSITECURVE((),.F.);",
        b"#5=IFCBSPLINECURVEWITHKNOTS(1,(),.UNSPECIFIED.,.F.,.F.,(2,2),(0.,1.),.UNSPECIFIED.);",
        b"#6=IFCLINE($,$);",
        b"#7=IFCTRIMMEDCURVE(#7,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);",
        b"#8=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#9);",
        b"#9=IFCCOMPOSITECURVE((#8),.F.);",
        b"#10=IFCDIRECTION((1.,0.));",
        b"#11=IFCVECTOR(#10,1.);",
        b"#12=IFCPOINTONCURVE(#13,0.);",
        b"#13=IFCLINE(#12,#11);",
    ]
    if is_4x3:
        lines.extend([
            b"#14=IFCSEGMENT(.CONTINUOUS.);",
            b"#15=IFCPOINTBYDISTANCEEXPRESSION(IFCLENGTHMEASURE(0.),$,$,$,#16);",
            b"#16=IFCLINE(#15,#11);",
            b"#17=IFCCURVESEGMENT(.CONTINUOUS.,#18,IFCPARAMETERVALUE(0.),IFCPARAMETERVALUE(1.),#19);",
            b"#18=IFCAXIS2PLACEMENT2D(#12,$);",
            b"#19=IFCCOMPOSITECURVE((#17),.F.);",
        ])
    src = build(b"".join(lines))[0]
    vm = make_vm(src, schema, bin_dir)

    assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(1))
    assert_raises(NotImplementedError, dimension, vm, "IFCPOINTDIM", Ref(2))
    assert_raises(NotImplementedError, dimension, vm, "IFCPOINTLISTDIM", Ref(3))
    assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(4))
    assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(5))
    assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(6))
    assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(7))
    assert_raises(NotImplementedError, dimension, vm, "IFCSEGMENTDIM", Ref(8))
    assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(9))
    assert_raises(NotImplementedError, dimension, vm, "IFCPOINTDIM", Ref(12))
    assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(13))
    if is_4x3:
        assert_raises(NotImplementedError, dimension, vm, "IFCSEGMENTDIM", Ref(14))
        assert_raises(NotImplementedError, dimension, vm, "IFCPOINTDIM", Ref(15))
        assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(16))
        assert_raises(NotImplementedError, dimension, vm, "IFCSEGMENTDIM", Ref(17))
        assert_raises(NotImplementedError, dimension, vm, "IFCCURVEDIM", Ref(19))

    # Full audit on cyclic curves must report unsupported cleanly, never RecursionError.
    cyclic_src = build(
        b"#1=IFCTRIMMEDCURVE(#1,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);"
        b"#2=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#3);"
        b"#3=IFCCOMPOSITECURVE((#2),.F.);"
    )[0]
    report = run_eval(cyclic_src, schema, bin_dir)
    assert report["counts"]["unsupported"] >= 1


def test_unique_direct(schema: Path, bin_dir: Path) -> None:
    lines = [
        # Properties
        b"#1=IFCPROPERTYSINGLEVALUE('A',$,$,$);",
        b"#2=IFCPROPERTYSINGLEVALUE('B',$,$,$);",
        b"#3=IFCPROPERTYSINGLEVALUE('A',$,$,$);",
        b"#4=IFCPROPERTYSINGLEVALUE('a',$,$,$);",
        b"#5=IFCPROPERTYSINGLEVALUE('',$,$,$);",
        b"#6=IFCPROPERTYSINGLEVALUE('',$,$,$);",
        b"#7=IFCPROPERTYSINGLEVALUE($,$,$,$);",
        b"#8=IFCCOMPLEXPROPERTY('C1',$,'u',(#8,#1));",
        b"#9=IFCCOMPLEXPROPERTY('C1',$,'u',(#8,#9));",
        # Quantities
        b"#10=IFCQUANTITYLENGTH('L1',$,$,1.,$);",
        b"#11=IFCQUANTITYLENGTH('L2',$,$,2.,$);",
        b"#12=IFCQUANTITYLENGTH('L1',$,$,3.,$);",
        b"#13=IFCQUANTITYLENGTH($,$,$,4.,$);",
        b"#14=IFCPHYSICALCOMPLEXQUANTITY('CQ',$,(#14,#10),'d',$,$);",
        # PropertySetDefinitions: IfcPropertySet, IfcElementQuantity, IfcDoorLiningProperties
        b"#20=IFCPROPERTYSET('0000000000000000000001',$,'Pset_A',$,(#1));",
        b"#21=IFCPROPERTYSET('0000000000000000000002',$,'Pset_B',$,(#2));",
        b"#22=IFCPROPERTYSET('0000000000000000000003',$,'Pset_A',$,(#2));",
        b"#23=IFCPROPERTYSET('0000000000000000000004',$,$,$,(#1));",
        b"#24=IFCELEMENTQUANTITY('0000000000000000000005',$,'Pset_A',$,$,(#10));",
        b"#25=IFCELEMENTQUANTITY('0000000000000000000006',$,'Pset_A',$,$,(#11));",
        b"#26=IFCELEMENTQUANTITY('0000000000000000000007',$,$,$,$,(#10));",
        b"#27=IFCDOORLININGPROPERTIES('0000000000000000000008',$,$,$,$,$,$,$,$,$,$,$,$,$,$,$,$);",
        b"#28=IFCDOORLININGPROPERTIES('0000000000000000000009',$,'Pset_A',$,$,$,$,$,$,$,$,$,$,$,$,$,$);",
        # Wall (non-property / non-property-set-definition)
        b"#30=IFCWALL('0000000000000000000010',$,'W1',$,$,$,$,$,$);",
        # IfcRelDefinesByProperties
        b"#40=IFCRELDEFINESBYPROPERTIES('0000000000000000000011',$,$,$,(#30),#20);",
        b"#41=IFCRELDEFINESBYPROPERTIES('0000000000000000000012',$,$,$,(#30),#21);",
        b"#42=IFCRELDEFINESBYPROPERTIES('0000000000000000000013',$,$,$,(#30),#22);",
        b"#43=IFCRELDEFINESBYPROPERTIES('0000000000000000000014',$,$,$,(#30),#23);",
        b"#44=IFCRELDEFINESBYPROPERTIES('0000000000000000000015',$,$,$,(#30),#24);",
        b"#45=IFCRELDEFINESBYPROPERTIES('0000000000000000000016',$,$,$,(#30),#25);",
        b"#46=IFCRELDEFINESBYPROPERTIES('0000000000000000000017',$,$,$,(#30),#20);",
        b"#47=IFCRELDEFINESBYPROPERTIES('0000000000000000000018',$,$,$,(#30),$);",
        b"#48=IFCRELDEFINESBYPROPERTIES('0000000000000000000019',$,$,$,(#30),#30);",
        b"#49=IFCRELDEFINESBYPROPERTIES('0000000000000000000020',$,$,$,(#30),IFCLABEL('bad'));",
        b"#50=IFCRELDEFINESBYPROPERTIES('0000000000000000000021',$,$,$,(#30),IFCPROPERTYSETDEFINITIONSET((#20,#21)));",
        b"#51=IFCRELDEFINESBYPROPERTIES('0000000000000000000022',$,$,$,(#30),IFCPROPERTYSETDEFINITIONSET((#20,#22)));",
        b"#52=IFCRELDEFINESBYPROPERTIES('0000000000000000000023',$,$,$,(#30),IFCPROPERTYSETDEFINITIONSET((#20,#22,#23)));",
        b"#53=IFCRELDEFINESBYPROPERTIES('0000000000000000000024',$,$,$,(#30),IFCPROPERTYSETDEFINITIONSET((#20,#23)));",
        b"#54=IFCRELDEFINESBYPROPERTIES('0000000000000000000025',$,$,$,(#30),IFCPROPERTYSETDEFINITIONSET((#20,#24,#25,#26,#27)));",
        b"#55=IFCRELDEFINESBYPROPERTIES('0000000000000000000026',$,$,$,(#30),IFCPROPERTYSETDEFINITIONSET((#20,#20)));",
        b"#56=IFCRELDEFINESBYPROPERTIES('0000000000000000000027',$,$,$,(#30),IFCPROPERTYSETDEFINITIONSET((#20,$,#22)));",
        b"#57=IFCRELDEFINESBYPROPERTIES('0000000000000000000028',$,$,$,(#30),IFCPROPERTYSETDEFINITIONSET((#20,#30)));",
        b"#58=IFCRELDEFINESBYPROPERTIES('0000000000000000000029',$,$,$,(#30),#23);",
    ]
    vm = make_vm(build(b"".join(lines))[0], schema, bin_dir)

    # 1. IFCUNIQUEPROPERTYNAME
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", ()) is True
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(1), Ref(2))) is True
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(1), Ref(4))) is True  # case-sensitive
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(1), Ref(5))) is True  # empty string ok
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(5), Ref(6))) is False  # duplicate empty string
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(1), Ref(3))) is False  # duplicate 'A'
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(1), Ref(3), Ref(7))) is False  # dup + missing Name
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(1), Ref(7))) is False  # missing Name
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(7),)) is False  # single missing Name
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(1), None)) is False  # absent element
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(1), Ref(3), None)) is False
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(8), Ref(1))) is True  # cyclic complex prop, distinct
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", (Ref(8), Ref(9))) is False  # cyclic complex prop, dup

    # 2. IFCUNIQUEQUANTITYNAMES
    assert unique(vm, "IFCUNIQUEQUANTITYNAMES", ()) is True
    assert unique(vm, "IFCUNIQUEQUANTITYNAMES", (Ref(10), Ref(11))) is True
    assert unique(vm, "IFCUNIQUEQUANTITYNAMES", (Ref(10), Ref(12))) is False
    assert unique(vm, "IFCUNIQUEQUANTITYNAMES", (Ref(10), Ref(12), Ref(13))) is False  # dup + missing
    assert unique(vm, "IFCUNIQUEQUANTITYNAMES", (Ref(10), Ref(13))) is False  # missing Name
    assert unique(vm, "IFCUNIQUEQUANTITYNAMES", (Ref(13),)) is False
    assert unique(vm, "IFCUNIQUEQUANTITYNAMES", (Ref(14), Ref(10))) is True  # self-ref complex qty

    # 3. IFCUNIQUEPROPERTYSETNAMES
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", ()) is True
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(20), Ref(21))) is True
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(20), Ref(22))) is False
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(20), Ref(22), Ref(23))) is False  # dup + missing
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(20), Ref(23))) is False  # missing Name on pset
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(23),)) is False  # single pset missing Name
    # Non-property-set definitions increment Unnamed regardless of duplicate or missing Name.
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(24), Ref(25))) is True
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(26), Ref(27))) is True
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(20), Ref(24), Ref(26), Ref(27), Ref(28))) is True
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(20), Ref(22), Ref(26))) is False
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(20), Ref(23), Ref(24))) is False
    assert unique(vm, "IFCUNIQUEPROPERTYSETNAMES", (Ref(20), Ref(22), None)) is False

    # 4. IFCUNIQUEDEFINITIONNAMES
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", ()) is True
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(40), Ref(41))) is True
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(40), Ref(42))) is False
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(40), Ref(42), Ref(43))) is False  # dup + missing
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(40), Ref(43))) is False  # pset missing Name
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(43),)) is False
    # Same IfcPropertySet instance referenced twice is deduplicated by Properties SET union.
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(40), Ref(46))) is True
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(43), Ref(58))) is False  # same unnamed pset still fails
    # Non-property-sets (IfcElementQuantity) with same name pass.
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(40), Ref(44), Ref(45))) is True
    # Absent RelatingPropertyDefinition or wrong SELECT member does not crash.
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(47),)) is True
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(40), Ref(47), Ref(48), Ref(49), None)) is True
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(40), Ref(42), Ref(47))) is False
    # IfcPropertySetDefinitionSet
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(50),)) is True
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(51),)) is False
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(52),)) is False
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(53),)) is False
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(54),)) is True
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(55),)) is True  # same ref twice in set
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(56),)) is False  # None inside set + dup
    assert unique(vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(42), Ref(50))) is False  # dup across single + set
    assert_raises(Unsupported, unique, vm, "IFCUNIQUEDEFINITIONNAMES", (Ref(57),))  # wall inside set

    # Absent, invalid, and wrong-type inputs must not crash.
    for op in (
        "IFCUNIQUEPROPERTYNAME",
        "IFCUNIQUEQUANTITYNAMES",
        "IFCUNIQUEDEFINITIONNAMES",
        "IFCUNIQUEPROPERTYSETNAMES",
    ):
        assert unique(vm, op, None) is None
        assert_raises(Unsupported, unique, vm, op, 42)
        assert_raises(Unsupported, unique, vm, op, "not-an-aggregate")
        assert_raises(Unsupported, unique, vm, op, Ref(1))
        assert_raises(Unsupported, unique, vm, op, (Ref(9999),))
        assert_raises(Unsupported, unique, vm, op, (42,))
        assert_raises(Unsupported, unique, vm, op, (Ref(30),))  # IfcWall

    assert_raises(Unsupported, unique, vm, "IFCBOGUSUNIQUE", ())
    assert_raises(Unsupported, unique, vm, None, ())
    assert unique(vm, "IFCUNIQUEPROPERTYNAME", Typed("SET", (Ref(1), Ref(2)))) is True


def test_end_to_end_rules(schema: Path, bin_dir: Path, is_4x3: bool) -> None:
    """Exercise entity_rules.evaluate end-to-end through the real WHERE clauses."""
    tag = ",$" if is_4x3 else ""
    lines = [
        # Duplicate named properties alongside missing Name -> must fail UniquePropertyNames
        b"#1=IFCPROPERTYSINGLEVALUE('Dup',$,$,$);",
        b"#2=IFCPROPERTYSINGLEVALUE('Dup',$,$,$);",
        b"#3=IFCPROPERTYSINGLEVALUE($,$,$,$);",
        b"#4=IFCPROPERTYSINGLEVALUE('Ok',$,$,$);",
        b"#10=IFCPROPERTYSET('0000000000000000000101',$,'Pset_DupAndMissing',$,(#1,#2,#3));",
        b"#11=IFCPROPERTYSET('0000000000000000000102',$,'Pset_MissingOnly',$,(#4,#3));",
        b"#12=IFCPROPERTYSET('0000000000000000000103',$,'Pset_Clean',$,(#1,#4));",
        b"#13=IFCCOMPLEXPROPERTY('C_Cyclic',$,'u',(#13,#4));",
        b"#14=IFCCOMPLEXPROPERTY('C_Dup',$,'u',(#1,#2,#3));",
        # Quantities: duplicate + missing Name -> must fail UniqueQuantityNames
        b"#20=IFCQUANTITYLENGTH('Q',$,$,1.,$);",
        b"#21=IFCQUANTITYLENGTH('Q',$,$,2.,$);",
        b"#22=IFCQUANTITYLENGTH($,$,$,3.,$);",
        b"#23=IFCELEMENTQUANTITY('0000000000000000000104',$,'Qset_DupMissing',$,$,(#20,#21,#22));",
        b"#24=IFCELEMENTQUANTITY('0000000000000000000105',$,'Qset_SameName',$,$,(#20));",
        b"#25=IFCELEMENTQUANTITY('0000000000000000000106',$,'Qset_SameName',$,$,(#21));",
        b"#26=IFCPHYSICALCOMPLEXQUANTITY('CQ_Dup',$,(#20,#21,#22),'d',$,$);",
        b"#27=IFCPHYSICALCOMPLEXQUANTITY('CQ_Cyclic',$,(#27,#20),'d',$,$);",
        # IfcTypeObject with duplicate non-pset definitions (pass) vs duplicate psets (fail)
        b"#30=IFCPROPERTYSET('0000000000000000000107',$,'Shared',$,(#4));",
        b"#31=IFCPROPERTYSET('0000000000000000000108',$,'Shared',$,(#4));",
        b"#32=IFCPROPERTYSET('0000000000000000000109',$,$,$,(#4));",
        b"#40=IFCWALLTYPE('0000000000000000000110',$,'WT_Pass',$,$,(#30,#24,#25),$,$,$,.STANDARD.);",
        b"#41=IFCWALLTYPE('0000000000000000000111',$,'WT_FailDupMissing',$,$,(#30,#31,#32),$,$,$,.STANDARD.);",
        b"#42=IFCWALLTYPE('0000000000000000000112',$,'WT_FailMissing',$,$,(#30,#32),$,$,$,.STANDARD.);",
        # IfcObject + IfcRelDefinesByProperties (single + IFCPROPERTYSETDEFINITIONSET + absent $)
        b"#50=IFCWALL('0000000000000000000113',$,'W_Pass',$,$,$,$,$,$);",
        b"#51=IFCWALL('0000000000000000000114',$,'W_Fail',$,$,$,$,$,$);",
        b"#52=IFCRELDEFINESBYPROPERTIES('0000000000000000000115',$,$,$,(#50),IFCPROPERTYSETDEFINITIONSET((#30,#24,#25)));",
        b"#53=IFCRELDEFINESBYPROPERTIES('0000000000000000000116',$,$,$,(#50),$);",
        b"#54=IFCRELDEFINESBYPROPERTIES('0000000000000000000117',$,$,$,(#51),IFCPROPERTYSETDEFINITIONSET((#30,#31,#32)));",
        # Dimension rules via IfcCompositeCurve.SameDim & IfcSurfaceCurve.CurveIs3D
        b"#59=IFCCARTESIANPOINT((0.,0.));",
        b"#60=IFCCARTESIANPOINT((1.,0.));",
        b"#61=IFCCARTESIANPOINT((0.,0.,0.));",
        b"#62=IFCCARTESIANPOINT((1.,0.,0.));",
        b"#63=IFCAXIS2PLACEMENT3D(#61,$,$);",
        b"#64=IFCPLANE(#63);",
        b"#65=IFCPOLYLINE((#59,#60));",
        b"#66=IFCPOLYLINE((#61,#62));",
        b"#67=IFCPCURVE(#64,#65);",
        f"#68=IFCCARTESIANPOINTLIST2D(((0.,0.),(1.,0.)){tag});".encode(),
        f"#69=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(1.,0.,0.)){tag});".encode(),
        b"#70=IFCINDEXEDPOLYCURVE(#68,$,.F.);",
        b"#71=IFCINDEXEDPOLYCURVE(#69,$,.F.);",
        b"#72=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#70);",
        b"#73=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#65);",
        b"#74=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#71);",
        b"#75=IFCCOMPOSITECURVE((#72,#73),.F.);",
        b"#76=IFCCOMPOSITECURVE((#72,#74),.F.);",
        b"#77=IFCSURFACECURVE(#71,(#67),.CURVE3D.);",
        b"#78=IFCSURFACECURVE(#70,(#67),.CURVE3D.);",
        b"#79=IFCSURFACECURVE(#77,(#67),.CURVE3D.);",
    ]
    if is_4x3:
        lines.extend([
            # IFC4X3: IfcSegmentDim (IfcCurveSegment), IfcPointDim, IfcGradientCurve=3,
            # and IfcPolynomialCurve.CorrectPositionDim / IfcCurveDim
            b"#80=IFCAXIS2PLACEMENT2D(#59,$);",
            b"#81=IFCCURVESEGMENT(.CONTINUOUS.,#80,IFCPARAMETERVALUE(0.),IFCPARAMETERVALUE(1.),#70);",
            b"#82=IFCCURVESEGMENT(.CONTINUOUS.,#63,IFCPARAMETERVALUE(0.),IFCPARAMETERVALUE(1.),#71);",
            b"#83=IFCCOMPOSITECURVE((#81,#82),.F.);",
            b"#84=IFCGRADIENTCURVE((#81),.F.,#65,$);",
            b"#85=IFCSURFACECURVE(#84,(#67),.CURVE3D.);",
            b"#86=IFCPOLYNOMIALCURVE(#80,(0.,1.),(0.,1.),$);",
            b"#87=IFCPOLYNOMIALCURVE(#80,(0.,1.),(0.,1.),(0.,1.));",
            b"#88=IFCSURFACECURVE(#86,(#67),.CURVE3D.);",
            b"#89=IFCSURFACECURVE(#87,(#67),.CURVE3D.);",
        ])

    report = run_eval(build(b"".join(lines))[0], schema, bin_dir)
    issues = issue_map(report)

    assert issues.get((10, "IFCPROPERTYSET.UniquePropertyNames")) == "fail"
    assert issues.get((11, "IFCPROPERTYSET.UniquePropertyNames")) == "fail"
    assert (12, "IFCPROPERTYSET.UniquePropertyNames") not in issues
    assert issues.get((13, "IFCCOMPLEXPROPERTY.WR21")) == "fail"  # self-ref
    assert (13, "IFCCOMPLEXPROPERTY.WR22") not in issues  # distinct names, no cycle crash
    assert issues.get((14, "IFCCOMPLEXPROPERTY.WR22")) == "fail"
    assert issues.get((23, "IFCELEMENTQUANTITY.UniqueQuantityNames")) == "fail"
    assert (24, "IFCELEMENTQUANTITY.UniqueQuantityNames") not in issues
    assert issues.get((26, "IFCPHYSICALCOMPLEXQUANTITY.UniqueQuantityNames")) == "fail"
    assert issues.get((27, "IFCPHYSICALCOMPLEXQUANTITY.NoSelfReference")) == "fail"
    assert (27, "IFCPHYSICALCOMPLEXQUANTITY.UniqueQuantityNames") not in issues
    assert (40, "IFCTYPEOBJECT.UniquePropertySetNames") not in issues
    assert issues.get((41, "IFCTYPEOBJECT.UniquePropertySetNames")) == "fail"
    assert issues.get((42, "IFCTYPEOBJECT.UniquePropertySetNames")) == "fail"
    assert (50, "IFCOBJECT.UniquePropertySetNames") not in issues
    assert issues.get((51, "IFCOBJECT.UniquePropertySetNames")) == "fail"
    assert (75, "IFCCOMPOSITECURVE.SameDim") not in issues
    assert issues.get((76, "IFCCOMPOSITECURVE.SameDim")) == "fail"
    assert (77, "IFCSURFACECURVE.CurveIs3D") not in issues
    assert issues.get((78, "IFCSURFACECURVE.CurveIs3D")) == "fail"
    assert issues.get((79, "IFCSURFACECURVE.CurveIs3D")) == "unknown"
    if is_4x3:
        assert issues.get((83, "IFCCOMPOSITECURVE.SameDim")) == "fail"
        assert (85, "IFCSURFACECURVE.CurveIs3D") not in issues  # IfcGradientCurve has Dim=3
        assert (86, "IFCPOLYNOMIALCURVE.CorrectPositionDim") not in issues
        assert issues.get((87, "IFCPOLYNOMIALCURVE.CorrectPositionDim")) == "fail"
        assert issues.get((88, "IFCSURFACECURVE.CurveIs3D")) == "fail"  # 2D polynomial
        assert (89, "IFCSURFACECURVE.CurveIs3D") not in issues  # 3D polynomial (has Z)
    unexpected_unsupported = [
        row for row in report["issues"]
        if row[2] == "unsupported" and row[1] != "IFCINDEXEDPOLYCURVE.Consecutive"
    ]
    assert not unexpected_unsupported, unexpected_unsupported


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("schema_dir", type=Path)
    cli.add_argument("bin_dir", type=Path)
    args = cli.parse_args()

    for filename, is_4x3 in (("IFC4_ADD2_TC1.exp", False), ("IFC4X3.exp", True)):
        schema = args.schema_dir / filename
        check_pinned_schema_functions(schema, is_4x3)
        test_dimension_direct(schema, args.bin_dir, is_4x3)
        test_dimension_invalid_and_cyclic(schema, args.bin_dir, is_4x3)
        test_unique_direct(schema, args.bin_dir)
        test_end_to_end_rules(schema, args.bin_dir, is_4x3)
        print(f"OK {filename}: dimension + unique direct, edge, cyclic and end-to-end checks passed.")


if __name__ == "__main__":
    main()
