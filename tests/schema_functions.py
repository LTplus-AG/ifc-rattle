"""Lightweight synthetic tests for tools/schema_functions.py across both pinned IFC schemas.

Usage:
    python3 tests/schema_functions.py SCHEMAS_DIR COLUMNS OBJECTS
"""

import argparse
from pathlib import Path
import re
import sys

from parser import build

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import schema_functions
from schema_functions import (
    SI_UNIT_DIMENSIONS,
    UNIT_TYPE_DIMENSIONS,
    _SIMPLE_REP_TYPES_BY_SCHEMA,
    correct_dimensions,
    shape_types,
)
from typed_graph import Graph


def assert_raises_not_implemented(fn, *args):
    try:
        result = fn(*args)
    except NotImplementedError:
        return
    raise AssertionError(f"expected NotImplementedError, got {result!r}")


def check_schema_tables(schema_path: Path, schema_name: str):
    """Cross-check hard-coded tables directly against the pinned EXPRESS file."""
    text = schema_path.read_text(encoding="utf-8-sig")

    def extract_block(kind: str, name: str) -> str:
        m = re.search(
            rf"\b{kind}\s+{name}\b(.*?)\bEND_{kind}\s*;",
            text,
            re.S | re.I,
        )
        assert m, f"missing {kind} {name} in {schema_path.name}"
        return m.group(0)

    unit_block = extract_block("TYPE", "IfcUnitEnum")
    unit_enums = set(re.findall(r"[A-Z0-9_]+", unit_block.split("(", 1)[1].rsplit(")", 1)[0]))
    assert unit_enums == set(UNIT_TYPE_DIMENSIONS) | {"USERDEFINED"}

    si_block = extract_block("TYPE", "IfcSIUnitName")
    si_enums = set(re.findall(r"[A-Z0-9_]+", si_block.split("(", 1)[1].rsplit(")", 1)[0]))
    assert si_enums == set(SI_UNIT_DIMENSIONS)

    cd_block = extract_block("FUNCTION", "IfcCorrectDimensions")
    parsed_cd = {
        m.group(1): tuple(int(x.strip()) for x in m.group(2).split(","))
        for m in re.finditer(
            r"([A-Z_]+)\s*:\s*IF\s+Dim\s*=\s*\(\s*IfcDimensionalExponents\s*\(([^)]+)\)",
            cd_block,
        )
    }
    assert parsed_cd == UNIT_TYPE_DIMENSIONS

    si_fn_block = extract_block("FUNCTION", "IfcDimensionsForSiUnit")
    parsed_si = {
        m.group(1): tuple(int(x.strip()) for x in m.group(2).split(","))
        for m in re.finditer(
            r"([A-Z_]+)\s*:\s*RETURN\s*\(\s*IfcDimensionalExponents\s*\(([^)]+)\)",
            si_fn_block,
        )
        if m.group(1) != "OTHERWISE"
    }
    assert parsed_si == SI_UNIT_DIMENSIONS

    rep_block = extract_block("FUNCTION", "IfcShapeRepresentationTypes")
    parsed_cases = set(re.findall(r"^\s*'([^']+)'\s*:", rep_block, re.M))
    expected_cases = set(_SIMPLE_REP_TYPES_BY_SCHEMA[schema_name]) | {
        "Curve2D",
        "Curve3D",
        "Surface2D",
        "Surface3D",
        "Annotation2D",
        "GeometricCurveSet",
        "SweptSolid",
        "BoundingBox",
    }
    assert parsed_cases == expected_cases, (parsed_cases ^ expected_cases)


def test_correct_dimensions(project, schema_name: str):
    # Map each 7-tuple to one matching UnitType for exhaustive SI unit testing.
    dims_to_unit_type = {}
    for utype, dims in UNIT_TYPE_DIMENSIONS.items():
        dims_to_unit_type.setdefault(dims, utype)

    # 1. All 30 IfcSIUnitName values: matching -> True, mismatched -> False, plus prefix/case tests.
    lines = []
    checks = []
    nid = 1
    for si_name, dims in sorted(SI_UNIT_DIMENSIONS.items()):
        good_ut = dims_to_unit_type[dims]
        bad_ut = "TIMEUNIT" if good_ut != "TIMEUNIT" else "LENGTHUNIT"
        prefix = ".MILLI." if si_name == "METRE" else ".KILO." if si_name == "GRAM" else "$"
        lines.append(f"#{nid}=IFCSIUNIT(*,.{good_ut}.,{prefix},.{si_name}.);".encode())
        checks.append((nid, True))
        nid += 1
        lines.append(f"#{nid}=IFCSIUNIT(*,.{bad_ut}.,$,.{si_name}.);".encode())
        checks.append((nid, False))
        nid += 1

    # Lowercase enum spelling and shared-dimension pairs (e.g. DEGREE_CELSIUS, BECQUEREL, LUMEN).
    lines.append(f"#{nid}=IFCSIUNIT(*,.lengthunit.,.milli.,.metre.);".encode())
    checks.append((nid, True))
    nid += 1
    lines.append(f"#{nid}=IFCSIUNIT(*,.THERMODYNAMICTEMPERATUREUNIT.,$,.DEGREE_CELSIUS.);".encode())
    checks.append((nid, True))
    nid += 1
    lines.append(f"#{nid}=IFCSIUNIT(*,.FREQUENCYUNIT.,$,.BECQUEREL.);".encode())
    checks.append((nid, True))
    nid += 1
    lines.append(f"#{nid}=IFCSIUNIT(*,.SOLIDANGLEUNIT.,$,.RADIAN.);".encode())
    checks.append((nid, True))
    nid += 1
    lines.append(f"#{nid}=IFCSIUNIT(*,.USERDEFINED.,$,.METRE.);".encode())
    checks.append((nid, None))
    nid += 1

    # 2. All 29 IfcUnitEnum values on IfcConversionBasedUnit (matching and perturbed).
    si_ref = 1
    mwu_id = nid
    lines.append(f"#{mwu_id}=IFCMEASUREWITHUNIT(IFCLENGTHMEASURE(0.3048),#{si_ref});".encode())
    nid += 1
    for utype, dims in sorted(UNIT_TYPE_DIMENSIONS.items()):
        dim_id = nid
        exp_str = ",".join(str(x) for x in dims)
        lines.append(f"#{dim_id}=IFCDIMENSIONALEXPONENTS({exp_str});".encode())
        nid += 1
        lines.append(f"#{nid}=IFCCONVERSIONBASEDUNIT(#{dim_id},.{utype}.,'u',#{mwu_id});".encode())
        checks.append((nid, True))
        nid += 1

        bad_dims = (dims[0] + 1, *dims[1:])
        bad_dim_id = nid
        bad_exp_str = ",".join(str(x) for x in bad_dims)
        lines.append(f"#{bad_dim_id}=IFCDIMENSIONALEXPONENTS({bad_exp_str});".encode())
        nid += 1
        lines.append(f"#{nid}=IFCCONVERSIONBASEDUNIT(#{bad_dim_id},.{utype}.,'bad',#{mwu_id});".encode())
        checks.append((nid, False))
        nid += 1

    # 3. IfcConversionBasedUnitWithOffset & IfcContextDependentUnit (incl. USERDEFINED).
    temp_dim = nid
    lines.append(f"#{temp_dim}=IFCDIMENSIONALEXPONENTS(0,0,0,0,1,0,0);".encode())
    nid += 1
    bad_temp_dim = nid
    lines.append(f"#{bad_temp_dim}=IFCDIMENSIONALEXPONENTS(0,0,0,0,0,0,0);".encode())
    nid += 1
    lines.append(
        f"#{nid}=IFCCONVERSIONBASEDUNITWITHOFFSET(#{temp_dim},.THERMODYNAMICTEMPERATUREUNIT.,'F',#{mwu_id},-459.67);".encode()
    )
    checks.append((nid, True))
    nid += 1
    lines.append(
        f"#{nid}=IFCCONVERSIONBASEDUNITWITHOFFSET(#{bad_temp_dim},.THERMODYNAMICTEMPERATUREUNIT.,'F',#{mwu_id},-459.67);".encode()
    )
    checks.append((nid, False))
    nid += 1
    lines.append(f"#{nid}=IFCCONTEXTDEPENDENTUNIT(#{temp_dim},.THERMODYNAMICTEMPERATUREUNIT.,'t');".encode())
    checks.append((nid, True))
    nid += 1
    lines.append(f"#{nid}=IFCCONTEXTDEPENDENTUNIT(#{bad_temp_dim},.THERMODYNAMICTEMPERATUREUNIT.,'t');".encode())
    checks.append((nid, False))
    nid += 1
    lines.append(f"#{nid}=IFCCONTEXTDEPENDENTUNIT(#{temp_dim},.USERDEFINED.,'custom');".encode())
    checks.append((nid, None))
    nid += 1

    graph = project(b"".join(lines))
    graph.validate()
    for uid, expected in checks:
        actual = correct_dimensions(graph, uid)
        assert actual is expected, f"{schema_name} #{uid}: expected {expected}, got {actual}"

    # 4. Unsupported / malformed cases MUST raise NotImplementedError.
    bad_graph = project(
        b"#1=IFCCARTESIANPOINT((0.,0.));"
        b"#2=IFCDIMENSIONALEXPONENTS(1,0,0,0,0,0,0);"
        b"#3=IFCSIUNIT(#2,.LENGTHUNIT.,$,.METRE.);"
        b"#4=IFCSIUNIT(*,.LENGTHUNIT.,$,.FURLONG.);"
        b"#5=IFCSIUNIT(*,.BOGUSUNIT.,$,.METRE.);"
        b"#6=IFCNAMEDUNIT(#2,.LENGTHUNIT.);"
        b"#7=IFCCONTEXTDEPENDENTUNIT($,.LENGTHUNIT.,'missing_dim');"
        b"#8=IFCCONTEXTDEPENDENTUNIT(#1,.LENGTHUNIT.,'wrong_dim_type');"
        b"#9=IFCDIMENSIONALEXPONENTS(1.,0,0,0,0,0,0);"
        b"#10=IFCCONTEXTDEPENDENTUNIT(#9,.LENGTHUNIT.,'float_exp');"
        b"#11=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);"
        b"#12=IFCDERIVEDUNITELEMENT(#11,2);"
        b"#13=IFCDERIVEDUNIT((#12),.USERDEFINED.,'sq');"
        b"#14=UNKNOWNUNIT(#2,.LENGTHUNIT.);"
        b"#15=IFCCONTEXTDEPENDENTUNIT(#2,$,'null_ut');"
        b"#16=IFCCONTEXTDEPENDENTUNIT($,.USERDEFINED.,'ud_bad_dim');"
    )
    for bad_id in (1, 3, 4, 5, 6, 7, 8, 10, 13, 14, 15, 16, 999):
        assert_raises_not_implemented(correct_dimensions, bad_graph, bad_id)

    bad_graph.schema = "IFC2X3"
    assert_raises_not_implemented(correct_dimensions, bad_graph, 11)


def test_shape_types(project, schema_name: str):
    is_4x3 = schema_name == "IFC4X3_DEV_923b0514"

    # Common synthetic geometry graph covering every RepType case and every IFC4 IfcCurveDim branch.
    body = (
        # Points & point lists
        b"#1=IFCCARTESIANPOINT((0.,0.));"
        b"#2=IFCCARTESIANPOINT((1.,0.));"
        b"#3=IFCCARTESIANPOINT((0.,0.,0.));"
        b"#4=IFCCARTESIANPOINT((1.,0.,0.));"
        + (
            b"#5=IFCCARTESIANPOINTLIST2D(((0.,0.),(1.,0.)),$);"
            b"#6=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(1.,0.,0.)),$);"
            if is_4x3
            else b"#5=IFCCARTESIANPOINTLIST2D(((0.,0.),(1.,0.)));"
            b"#6=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(1.,0.,0.)));"
        )
        # Directions, vectors, placements
        + b"#7=IFCDIRECTION((1.,0.));"
        b"#8=IFCDIRECTION((1.,0.,0.));"
        b"#9=IFCVECTOR(#7,1.);"
        b"#10=IFCVECTOR(#8,1.);"
        b"#11=IFCAXIS2PLACEMENT2D(#1,$);"
        b"#12=IFCAXIS2PLACEMENT3D(#3,$,$);"
        # Curves: 2D and 3D across all IfcCurveDim branches
        b"#20=IFCLINE(#1,#9);"
        b"#21=IFCLINE(#3,#10);"
        b"#22=IFCCIRCLE(#11,5.);"
        b"#23=IFCCIRCLE(#12,5.);"
        b"#24=IFCPOLYLINE((#1,#2));"
        b"#25=IFCPOLYLINE((#3,#4));"
        b"#26=IFCTRIMMEDCURVE(#22,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);"
        b"#27=IFCTRIMMEDCURVE(#23,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);"
        b"#28=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#24);"
        b"#29=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#25);"
        b"#30=IFCCOMPOSITECURVE((#28),.F.);"
        b"#31=IFCCOMPOSITECURVE((#29),.F.);"
        b"#32=IFCBSPLINECURVEWITHKNOTS(1,(#1,#2),.UNSPECIFIED.,.F.,.F.,(2,2),(0.,1.),.UNSPECIFIED.);"
        b"#33=IFCBSPLINECURVEWITHKNOTS(1,(#3,#4),.UNSPECIFIED.,.F.,.F.,(2,2),(0.,1.),.UNSPECIFIED.);"
        b"#34=IFCOFFSETCURVE2D(#24,1.,.F.);"
        b"#35=IFCOFFSETCURVE3D(#25,1.,.F.,#8);"
        b"#36=IFCPLANE(#12);"
        b"#37=IFCPCURVE(#36,#24);"
        b"#38=IFCINDEXEDPOLYCURVE(#5,$,$);"
        b"#39=IFCINDEXEDPOLYCURVE(#6,$,$);"
        b"#40=IFCSURFACECURVE(#25,(#37),.CURVE3D.);"
        # Surfaces, fill area, text, geometric sets
        b"#41=IFCBSPLINESURFACEWITHKNOTS(1,1,((#3,#4),(#3,#4)),.UNSPECIFIED.,.F.,.F.,.F.,(2,2),(2,2),(0.,1.),(0.,1.),.UNSPECIFIED.);"
        b"#42=IFCANNOTATIONFILLAREA(#24,$);"
        b"#43=IFCTEXTLITERAL('hi',#11,.LEFT.);"
        b"#44=IFCTEXTLITERALWITHEXTENT('hi',#11,.LEFT.,#45,'bottom-left');"
        b"#45=IFCPLANAREXTENT(1.,1.);"
        b"#46=IFCGEOMETRICSET((#1,#24));"
        b"#47=IFCGEOMETRICSET((#1,#36));"
        b"#48=IFCGEOMETRICCURVESET((#1,#24));"
        b"#49=IFCGEOMETRICCURVESET((#1,#36));"
        # Tessellation, surface models, solids, CSG, Brep, BoundingBox, SectionedSpine, LightSource, MappedItem
        b"#50=IFCTRIANGULATEDFACESET(#6,$,$,((1,2,1)),$);"
        b"#51=IFCOPENSHELL((#52));"
        b"#52=IFCFACE((#53));"
        b"#53=IFCFACEBOUND(#54,.T.);"
        b"#54=IFCPOLYLOOP((#3,#4,#3));"
        b"#55=IFCSHELLBASEDSURFACEMODEL((#51));"
        b"#56=IFCCONNECTEDFACESET((#52));"
        b"#57=IFCFACEBASEDSURFACEMODEL((#56));"
        b"#58=IFCRECTANGLEPROFILEDEF(.AREA.,$,#11,1.,1.);"
        b"#59=IFCEXTRUDEDAREASOLID(#58,#12,#8,2.);"
        b"#60=IFCREVOLVEDAREASOLID(#58,#12,#61,1.5);"
        b"#61=IFCAXIS1PLACEMENT(#3,#8);"
        b"#62=IFCEXTRUDEDAREASOLIDTAPERED(#58,#12,#8,2.,#58);"
        b"#63=IFCREVOLVEDAREASOLIDTAPERED(#58,#12,#61,1.5,#58);"
        b"#64=IFCSWEPTDISKSOLID(#25,0.5,$,$,$);"
        b"#65=IFCBLOCK(#12,1.,1.,1.);"
        b"#66=IFCCSGSOLID(#65);"
        b"#67=IFCBOOLEANRESULT(.UNION.,#59,#65);"
        b"#68=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#59,#65);"
        b"#69=IFCCLOSEDSHELL((#52));"
        b"#70=IFCFACETEDBREP(#69);"
        b"#71=IFCFACETEDBREPWITHVOIDS(#69,(#69));"
        b"#72=IFCADVANCEDBREP(#69);"
        b"#73=IFCBOUNDINGBOX(#3,1.,1.,1.);"
        b"#74=IFCBOUNDINGBOX(#3,2.,2.,2.);"
        b"#75=IFCSECTIONEDSPINE(#31,(#58,#58),(#12,#12));"
        b"#76=IFCCOLOURRGB($,1.,1.,1.);"
        b"#77=IFCLIGHTSOURCEAMBIENT($,#76,$,$);"
        b"#78=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#12,$);"
        b"#79=IFCSHAPEREPRESENTATION(#78,'Body','Brep',(#70));"
        b"#80=IFCREPRESENTATIONMAP(#12,#79);"
        b"#81=IFCCARTESIANTRANSFORMATIONOPERATOR3D($,$,#3,$,$);"
        b"#82=IFCMAPPEDITEM(#80,#81);"
        b"#83=IFCPOINTONCURVE(#24,0.5);"
        b"#84=IFCPOINTONCURVE(#25,0.5);"
        b"#85=IFCPOINTONSURFACE(#36,0.,0.);"
    )
    if is_4x3:
        # IFC4X3-only entities: Segment, SectionedSurface, SectionedSolidHorizontal,
        # GradientCurve, SegmentedReferenceCurve, OffsetCurveByDistances,
        # PolynomialCurve, Clothoid, PointByDistanceExpression + Axis2PlacementLinear.
        body += (
            b"#100=IFCCURVESEGMENT(.CONTINUOUS.,#11,IFCLENGTHMEASURE(0.),IFCLENGTHMEASURE(1.),#24);"
            b"#101=IFCCURVESEGMENT(.CONTINUOUS.,#12,IFCLENGTHMEASURE(0.),IFCLENGTHMEASURE(1.),#25);"
            b"#102=IFCCOMPOSITECURVE((#100),.F.);"
            b"#103=IFCCOMPOSITECURVE((#101),.F.);"
            b"#104=IFCGRADIENTCURVE((#100),.F.,#24,$);"
            b"#105=IFCSEGMENTEDREFERENCECURVE((#100),.F.,#24,$);"
            b"#106=IFCPOINTBYDISTANCEEXPRESSION(IFCLENGTHMEASURE(0.5),$,$,$,#24);"
            b"#107=IFCPOINTBYDISTANCEEXPRESSION(IFCLENGTHMEASURE(0.5),$,$,$,#25);"
            b"#108=IFCAXIS2PLACEMENTLINEAR(#106,$,$);"
            b"#109=IFCAXIS2PLACEMENTLINEAR(#107,$,$);"
            b"#111=IFCOFFSETCURVEBYDISTANCES(#24,(#106),$);"
            b"#112=IFCPOLYNOMIALCURVE(#11,(0.,1.),(0.,1.),$);"
            b"#113=IFCPOLYNOMIALCURVE(#12,(0.,1.),(0.,1.),$);"
            b"#114=IFCPOLYNOMIALCURVE(#11,(0.,1.),(0.,1.),(0.,1.));"
            b"#115=IFCPOLYNOMIALCURVE(#108,(0.,1.),(0.,1.),$);"
            b"#116=IFCPOLYNOMIALCURVE(#109,(0.,1.),(0.,1.),$);"
            b"#117=IFCCLOTHOID(#11,10.);"
            b"#118=IFCCLOTHOID(#12,10.);"
            b"#119=IFCSECTIONEDSURFACE(#25,(#109,#109),(#58,#58));"
            b"#120=IFCSECTIONEDSOLIDHORIZONTAL(#25,(#58,#58),(#109,#109));"
            b"#121=IFCAXIS2PLACEMENTLINEAR(#83,$,$);"
            b"#122=IFCAXIS2PLACEMENTLINEAR(#84,$,$);"
            b"#123=IFCAXIS2PLACEMENTLINEAR(#85,$,$);"
            b"#124=IFCPOLYNOMIALCURVE(#121,(0.,1.),(0.,1.),$);"
            b"#125=IFCPOLYNOMIALCURVE(#122,(0.,1.),(0.,1.),$);"
            b"#126=IFCPOLYNOMIALCURVE(#123,(0.,1.),(0.,1.),$);"
        )

    g = project(body)
    g.validate()

    # Point (IFC4 vs IFC4X3 difference: IfcCartesianPointList!)
    assert shape_types(g, "Point", [1, 3, 83, 85]) is True
    assert shape_types(g, "Point", [5]) is is_4x3
    assert shape_types(g, "Point", [6]) is is_4x3
    assert shape_types(g, "Point", [1, 5]) is is_4x3
    assert shape_types(g, "Point", [24]) is False

    # PointCloud
    assert shape_types(g, "PointCloud", [6]) is True
    assert shape_types(g, "PointCloud", [5]) is False
    assert shape_types(g, "PointCloud", [1]) is False

    # Curve, Curve2D, Curve3D
    curves_2d = [20, 22, 24, 26, 30, 32, 34, 38]
    curves_3d = [21, 23, 25, 27, 31, 33, 35, 37, 39]
    if is_4x3:
        curves_2d += [102, 112, 115, 117, 124]
        curves_3d += [103, 104, 105, 111, 113, 114, 116, 118, 125, 126]

    assert shape_types(g, "Curve", curves_2d + curves_3d + [40]) is True
    assert shape_types(g, "Curve", [1]) is False
    for cid in curves_2d:
        assert shape_types(g, "Curve2D", [cid]) is True, (schema_name, cid)
        assert shape_types(g, "Curve3D", [cid]) is False, (schema_name, cid)
    for cid in curves_3d:
        assert shape_types(g, "Curve3D", [cid]) is True, (schema_name, cid)
        assert shape_types(g, "Curve2D", [cid]) is False, (schema_name, cid)
    # Mixed 2D + 3D fails both Curve2D and Curve3D.
    assert shape_types(g, "Curve2D", [20, 21]) is False
    assert shape_types(g, "Curve3D", [20, 21]) is False
    # IfcSurfaceCurve falls through IfcCurveDim -> ? -> excluded from QUERY -> False.
    assert shape_types(g, "Curve2D", [40]) is False
    assert shape_types(g, "Curve3D", [40]) is False
    # Non-curve returns False, not NotImplementedError.
    assert shape_types(g, "Curve2D", [1]) is False
    assert shape_types(g, "Curve3D", [59]) is False

    # Surface, Surface2D, Surface3D, AdvancedSurface
    assert shape_types(g, "Surface", [36, 41]) is True
    assert shape_types(g, "Surface", [24]) is False
    assert shape_types(g, "Surface3D", [36, 41]) is True
    assert shape_types(g, "Surface3D", [24]) is False
    assert shape_types(g, "Surface2D", [36]) is False
    assert shape_types(g, "Surface2D", []) is True
    assert shape_types(g, "AdvancedSurface", [41]) is True
    assert shape_types(g, "AdvancedSurface", [36]) is False

    # Segment & SectionedSurface (IFC4X3-only cases; OTHERWISE -> None in IFC4)
    if is_4x3:
        assert shape_types(g, "Segment", [28, 100]) is True
        assert shape_types(g, "Segment", [24]) is False
        assert shape_types(g, "SectionedSurface", [119]) is True
        assert shape_types(g, "SectionedSurface", [36]) is False
    else:
        assert shape_types(g, "Segment", [24]) is None
        assert shape_types(g, "SectionedSurface", [36]) is None

    # FillArea, Text, Annotation2D
    assert shape_types(g, "FillArea", [42]) is True
    assert shape_types(g, "FillArea", [36]) is False
    assert shape_types(g, "Text", [43, 44]) is True
    assert shape_types(g, "Text", [1]) is False
    assert shape_types(g, "Annotation2D", [1, 24, 48, 42, 43, 44]) is True
    assert shape_types(g, "Annotation2D", [46]) is False  # IfcGeometricSet != IfcGeometricCurveSet
    assert shape_types(g, "Annotation2D", [36]) is False

    # GeometricSet & GeometricCurveSet (incl. surface element check)
    assert shape_types(g, "GeometricSet", [1, 24, 36, 46, 47, 48]) is True
    assert shape_types(g, "GeometricSet", [73]) is False
    assert shape_types(g, "GeometricCurveSet", [1, 24, 46, 48]) is True
    assert shape_types(g, "GeometricCurveSet", [36]) is False
    assert shape_types(g, "GeometricCurveSet", [47]) is False  # GeometricSet with Surface
    assert shape_types(g, "GeometricCurveSet", [49]) is False  # GeometricCurveSet with Surface

    # Tessellation, SurfaceModel, SurfaceOrSolidModel, SolidModel
    assert shape_types(g, "Tessellation", [50]) is True
    assert shape_types(g, "Tessellation", [55]) is False
    assert shape_types(g, "SurfaceModel", [50, 55, 57]) is True
    assert shape_types(g, "SurfaceModel", [59]) is False
    assert shape_types(g, "SurfaceOrSolidModel", [50, 55, 57, 59, 70]) is True
    assert shape_types(g, "SurfaceOrSolidModel", [36]) is False
    assert shape_types(g, "SolidModel", [59, 64, 66, 70, 72]) is True
    assert shape_types(g, "SolidModel", [50]) is False

    # SweptSolid vs AdvancedSweptSolid
    assert shape_types(g, "SweptSolid", [59, 60]) is True
    assert shape_types(g, "SweptSolid", [62]) is False  # tapered excluded
    assert shape_types(g, "SweptSolid", [63]) is False  # tapered excluded
    assert shape_types(g, "SweptSolid", [64]) is False
    assert shape_types(g, "AdvancedSweptSolid", [59, 60, 62, 63, 64]) is True
    assert shape_types(g, "AdvancedSweptSolid", [70]) is False
    if is_4x3:
        assert shape_types(g, "AdvancedSweptSolid", [120]) is True

    # CSG vs Clipping
    assert shape_types(g, "CSG", [65, 66, 67, 68]) is True
    assert shape_types(g, "CSG", [59]) is False
    assert shape_types(g, "Clipping", [66, 68]) is True
    assert shape_types(g, "Clipping", [67]) is False  # plain BooleanResult
    assert shape_types(g, "Clipping", [65]) is False  # CsgPrimitive3D

    # Brep vs AdvancedBrep
    assert shape_types(g, "Brep", [70, 71]) is True
    assert shape_types(g, "Brep", [72]) is False
    assert shape_types(g, "AdvancedBrep", [70, 71, 72]) is True
    assert shape_types(g, "AdvancedBrep", [59]) is False

    # BoundingBox (at most 1 item!)
    assert shape_types(g, "BoundingBox", [73]) is True
    assert shape_types(g, "BoundingBox", [73, 74]) is False
    assert shape_types(g, "BoundingBox", [1]) is False
    assert shape_types(g, "BoundingBox", []) is True

    # SectionedSpine, LightSource, MappedRepresentation
    assert shape_types(g, "SectionedSpine", [75]) is True
    assert shape_types(g, "SectionedSpine", [59]) is False
    assert shape_types(g, "LightSource", [77]) is True
    assert shape_types(g, "LightSource", [1]) is False
    assert shape_types(g, "MappedRepresentation", [82]) is True
    assert shape_types(g, "MappedRepresentation", [1]) is False

    # OTHERWISE -> UNKNOWN -> None, and case sensitivity
    assert shape_types(g, "CustomVendorType", [1, 59]) is None
    assert shape_types(g, "sweptsolid", [1]) is None  # case-sensitive: falls into OTHERWISE
    assert shape_types(g, "SweptSolid", [1]) is False

    # Unsupported / malformed cases MUST raise NotImplementedError
    bad_g = project(
        b"#1=IFCTRIMMEDCURVE(#2,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);"
        b"#2=IFCTRIMMEDCURVE(#1,(IFCPARAMETERVALUE(0.)),(IFCPARAMETERVALUE(1.)),.T.,.PARAMETER.);"
        b"#3=IFCLINE($,$);"
        b"#4=IFCGEOMETRICSET($);"
        b"#5=IFCCURVE();"
        b"#6=UNKNOWNENTITY();"
    )
    assert_raises_not_implemented(shape_types, bad_g, "Curve2D", [1])   # cycle
    assert_raises_not_implemented(shape_types, bad_g, "Curve2D", [3])   # null Pnt
    assert_raises_not_implemented(shape_types, bad_g, "GeometricCurveSet", [4])  # null Elements
    assert_raises_not_implemented(shape_types, bad_g, "Curve2D", [5])   # abstract IfcCurve
    assert_raises_not_implemented(shape_types, bad_g, "Point", [6])     # unknown entity
    assert_raises_not_implemented(shape_types, bad_g, "Point", [999])   # missing entity
    assert_raises_not_implemented(shape_types, bad_g, None, [1])        # non-string type_name

    bad_g.schema = "IFC2X3"
    assert_raises_not_implemented(shape_types, bad_g, "Point", [])


def run_schema(schemas_dir: Path, columns: Path, objects: Path, filename: str):
    schema_path = schemas_dir / filename

    def project(body: bytes):
        src, _ = build(body)
        return Graph._project(src, schema_path, columns, objects)

    probe = project(b"#1=IFCCARTESIANPOINT((0.,0.));")
    check_schema_tables(schema_path, probe.schema)
    test_correct_dimensions(project, probe.schema)
    test_shape_types(project, probe.schema)
    print(f"{filename} ({probe.schema}): schema_functions tests passed.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("schemas", type=Path)
    cli.add_argument("columns", type=Path)
    cli.add_argument("objects", type=Path)
    args = cli.parse_args()
    for filename in ("IFC4_ADD2_TC1.exp", "IFC4X3.exp"):
        run_schema(args.schemas, args.columns, args.objects, filename)


if __name__ == "__main__":
    main()
