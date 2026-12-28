#!/usr/bin/env python3
"""Write cases/**/*.ifc and manifest.json.

The expectations below are written by hand from ISO 10303-21, ISO 10303-11 and
the EXPRESS text of the schemas. None of them is copied from a validator.

@n in a record becomes a distinct valid GlobalId.
"""
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
CASES = []
P21 = "ISO 10303-21:2016"
P11 = "ISO 10303-11:2004"


def guid(n):
    return f"'0{'0' * 17}{n:04d}'"


def case(cid, title, body, findings=(), schema="IFC4", ref="", raw=None, level="schema", note="", **extra):
    cat, name = cid.split("/")
    if raw is None:
        body = re.sub(r"@(\d+)", lambda m: guid(int(m[1])), body.strip())
        raw = ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\n"
               f"FILE_NAME('{name}.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');\n"
               f"FILE_SCHEMA(('{schema}'));\nENDSEC;\nDATA;\n{body}\nENDSEC;\nEND-ISO-10303-21;\n")
    e = {"id": cid, "file": f"cases/{cat}/{name}.ifc", "schema": schema, "level": level, "title": title, "reference": ref}
    if level == "syntax":
        e["expect"] = {"syntax": findings}
    else:
        e["expect"] = {"valid": not findings,
                       "findings": [{"check": c, "rule": r, **({"instance": i} if i else {})} for c, r, i in findings]}
    e.update(extra)
    if "alternatives" in e:
        e["alternatives"] = [[f if isinstance(f, dict) else {"check": f[0], "rule": f[1], "instance": f[2]} for f in o] for o in e["alternatives"]]
    if note:
        e["note"] = note
    CASES.append((e, raw))


def where(rule, inst):
    return ("where", rule, inst)


WALL = "#1=IFCWALL(@1,$,{},$,$,$,$,$,.STANDARD.);"
PROXY = "#1=IFCBUILDINGELEMENTPROXY(@1,$,{},$,$,$,$,$,$);"

# ---------------------------------------------------------------- STEP-21 text
STR = f"{P21}, 6.4.3"
for cid, title, lit, text in [
    ("apostrophe-doubled", "'' is one apostrophe", "'O''Brien'", "O'Brien"),
    ("escape-x2", r"\X2\ holds 16-bit code units", r"'M\X2\00FC\X0\ller'", "Müller"),
    ("escape-x4", r"\X4\ holds 32-bit code points", r"'\X4\0001F600\X0\ ok'", "\U0001F600 ok"),
    ("escape-s", r"\S\ sets the high bit of the next character", r"'M\S\|ller'", "Müller"),
    ("escape-s-apostrophe", r"\S\' is the section sign and does not end the string", r"'Art. 5\S\' Abs. 2'", "Art. 5§ Abs. 2"),
    ("escape-page", r"\PB\ selects ISO 8859-2 for \S\ ", r"'\PB\\S\!'", "Ą"),
]:
    case(f"step21/{cid}", title, WALL.format(lit), ref=STR, strings=[{"instance": 1, "attribute": 2, "text": text}])
case("step21/comment-between-tokens", "A comment may stand between any two tokens and hides its text",
     "/* it's #99; */ #1 /**/ = IFCWALL /* ( */ ( @1 , $ , 'a' /* ' */ , $,$,$,$,$,.STANDARD.) ;", ref=f"{P21}, 5.6",
     strings=[{"instance": 1, "attribute": 2, "text": "a"}])
case("step21/duplicate-instance-name", "An instance name is defined twice", "#1=IFCCARTESIANPOINT((0.,0.));\n#1=IFCCARTESIANPOINT((1.,0.));",
     [("duplicate-id", None, None)], ref=f"{P21}, 6.4.4.2")
case("step21/dangling-reference", "A reference to an instance that does not exist", "#1=IFCAXIS2PLACEMENT3D(#99,$,$);",
     [("dangling-reference", None, None)], ref=f"{P21}, 6.4.4.2", alternatives=[[("dangling-reference", None, None), ("mandatory", "IfcPlacement.Location", 1)]])
case("step21/unterminated-string", "A string without its closing apostrophe", WALL.format("'open"), "reject", level="syntax", ref=STR)
case("step21/missing-end", "The file ends without END-ISO-10303-21", "", "reject", level="syntax", ref=f"{P21}, 5.4",
     raw="ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\nFILE_NAME('','2026-12-28T00:00:00',(''),(''),'','','');\n"
         "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n#1=IFCCARTESIANPOINT((0.,0.));\nENDSEC;\n")
case("step21/complex-instance", "External mapping: one instance with several partial records", "#1=(IFCREPRESENTATIONITEM()IFCPOINT()IFCCARTESIANPOINT((0.,0.)));",
     "accept", level="syntax", ref=f"{P21}, 5.4 and 12.2.5", requires="part21-extended", note="Syntax only. IFC exchanges use the internal mapping.")
case("step21/two-data-sections", "Two DATA sections with their parameter lists", "", "accept", level="syntax", ref=f"{P21}, 11.1",
     raw="ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'3;1');\nFILE_NAME('','2026-12-28T00:00:00',(''),(''),'','','');\n"
         "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA('A',('IFC4'));\n#1=IFCCARTESIANPOINT((0.,0.));\nENDSEC;\nDATA('B',('IFC4'));\n"
         "#2=IFCCARTESIANPOINT((1.,0.));\nENDSEC;\nEND-ISO-10303-21;\n",
     requires="part21-extended")

# ---------------------------------------------------------------- slots
S = "EXPRESS declaration of the entity; " + P21 + ", 12"
case("schema/valid-wall", "A wall with every optional attribute unset", WALL.format("$"), ref=S)
case("schema/mandatory-unset", "$ for a mandatory attribute", "#1=IFCWALL($,$,$,$,$,$,$,$,$);", [("mandatory", "IfcWall.GlobalId", 1)], ref=S)
case("schema/derived-supplied", "A value where a subtype derives the attribute", "#1=IFCDIMENSIONALEXPONENTS(1,0,0,0,0,0,0);\n#2=IFCSIUNIT(#1,.LENGTHUNIT.,$,.METRE.);",
     [("derived", "IfcSIUnit.Dimensions", 2)], ref=f"{P21}, 12.2.6")
case("schema/star-not-derived", "* for an attribute that nothing derives", "#1=IFCWALL(@1,$,*,$,$,$,$,$,$);", [("derived", "IfcWall.Name", 1)], ref=f"{P21}, 12.2.6", alternatives=[[("type", "IfcWall.Name", 1)]])
case("schema/arity-short", "One attribute too few", "#1=IFCWALL(@1,$,$,$,$,$,$,$);", [("arity", "IfcWall", 1)], ref=S)
case("schema/abstract-instance", "An ABSTRACT entity is instantiated", "#1=IFCPRODUCT(@1,$,$,$,$,$,$);", [("abstract", "IfcProduct", 1)], ref=f"{P11}, 9.2.5.1")
case("schema/unknown-entity", "A keyword that the schema does not declare", "#1=IFCNOSUCHTHING($);", [("unknown-entity", None, None)], ref=f"{P21}, 12.2")
case("schema/real-expected", "INTEGER tokens in LIST OF IfcLengthMeasure", "#1=IFCCARTESIANPOINT((1,2));", [("type", "IfcCartesianPoint.Coordinates", 1)],
     ref=f"{P21}, 6.4.2 and 12.1.1.2", note="A REAL token has a decimal point.")
case("schema/wrong-entity", "A point where IfcObjectPlacement is expected", "#1=IFCWALL(@1,$,$,$,$,#2,$,$,$);\n#2=IFCCARTESIANPOINT((0.,0.));",
     [("type", "IfcWall.ObjectPlacement", 1)], ref=S)
case("schema/enumeration-item", "An item that the enumeration does not have", "#1=IFCWALL(@1,$,$,$,$,$,$,$,.ROUND.);", [("type", "IfcWall.PredefinedType", 1)], ref=f"{P11}, 8.4.1", alternatives=[[("type", None, 1)]])
case("schema/set-duplicate", "The same instance twice in a SET", "#1=IFCPROPERTYSET(@1,$,'P',$,(#2,#2));\n#2=IFCPROPERTYSINGLEVALUE('a',$,$,$);",
     [("type", "IfcPropertySet.HasProperties", 1), where("IfcPropertySet.UniquePropertyNames", 1)], ref=f"{P11}, 8.2.4",
     alternatives=[[{"check": "type", "rule": "IfcPropertySet.HasProperties", "instance": 1}]],
     note="A SET has no duplicate elements. Whether the rule on names then sees one or two properties is open, so both answers pass.")
case("schema/select-untyped", "A SELECT of simple types needs the type name", "#1=IFCPROPERTYSINGLEVALUE('a',$,'text',$);",
     [("type", "IfcPropertySingleValue.NominalValue", 1)], ref=f"{P21}, 12.1.8")
RECT = "IFCRECTANGLEPROFILEDEF(.AREA.,$,$,{},{});"
case("schema/positive-zero", "Zero for IfcPositiveLengthMeasure", "#1=" + RECT.format("0.", "1."), [("type-where", "IfcPositiveLengthMeasure.WR1", 1)], ref="IfcPositiveLengthMeasure.WR1")
case("schema/positive-ratio-wrapped", "Zero in a typed IfcPositiveRatioMeasure", "#1=IFCPROPERTYSINGLEVALUE('a',$,IFCPOSITIVERATIOMEASURE(0.),$);",
     [("type-where", "IfcPositiveRatioMeasure.WR1", 1)], ref="IfcPositiveRatioMeasure.WR1")
case("schema/positive-tiny", "1.E-400 is greater than zero", "#1=" + RECT.format("1.E-400", "1."), ref="IfcPositiveLengthMeasure.WR1",
     note="EXPRESS reals have no smallest value. A binary64 reader rounds this to zero.")
case("schema/globalid-first-character", "The first GlobalId character encodes two bits", "#1=IFCWALL('4000000000000000000001',$,$,$,$,$,$,$,$);",
     [("globalid", "IfcWall.GlobalId", 1)], ref="IfcGloballyUniqueId (128 bits in 22 base-64 digits)")

# ---------------------------------------------------------------- relations
OPEN = "#1=IFCWALL(@1,$,$,$,$,$,$,$,$);\n#2=IFCOPENINGELEMENT(@2,$,$,$,$,$,$,$,$);\n"
VOID = "#{}=IFCRELVOIDSELEMENT(@{},$,$,$,#1,#2);\n"
INV = "IfcFeatureElementSubtraction.VoidsElements"
case("relations/inverse-missing", "An opening that voids nothing", OPEN, [("inverse", INV, 2)], ref=INV)
case("relations/unique-globalid", "Two roots with one GlobalId", "#1=IFCWALL(@1,$,$,$,$,$,$,$,$);\n#2=IFCSLAB(@1,$,$,$,$,$,$,$,$);", [("unique", "IfcRoot.UR1", 2)], ref="IfcRoot.UR1")
ENUM = "#1=IFCPROPERTYENUMERATION({},(IFCLABEL('a')),$);\n#2=IFCPROPERTYENUMERATION({},(IFCLABEL('a')),$);"
case("relations/unique-escaped-text", "Two spellings of one text collide", ENUM.format(r"'M\X\FCller'", r"'M\X2\00FC\X0\ller'"),
     [("unique", "IfcPropertyEnumeration.UR1", 2)], ref="IfcPropertyEnumeration.UR1; " + STR)
case("relations/unique-no-normalization", "A precomposed and a combining character are different strings", ENUM.format(r"'\X2\00FC\X0\'", r"'u\X2\0308\X0\'"),
     ref="IfcPropertyEnumeration.UR1", note="EXPRESS compares strings by code point. It has no Unicode normalization.")
APP = "#1=IFCORGANIZATION($,'o',$,$,$);\n#2=IFCAPPLICATION(#1,'1',{},{});\n#3=IFCAPPLICATION(#1,'1',{},{});"
case("relations/two-projects", "At most one IfcProject", "#1=IFCPROJECTLIBRARY(@1,$,'L',$,$,$,$,$,$);\n#2=IFCPROJECT(@2,$,'A',$,$,$,$,$,$);\n#3=IFCPROJECT(@3,$,'B',$,$,$,$,$,$);",
     [("global-rule", "IfcSingleProjectInstance", None)], ref="RULE IfcSingleProjectInstance")

# ---------------------------------------------------------------- placement
PL = "IfcBuildAxes, IfcFirstProjAxis and IfcLocalPlacement"
ORI = "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCDIRECTION((0.,0.,1.));\n"


def lp(n, parent, point, x=None, z="#2"):
    s = f"#{n}=IFCLOCALPLACEMENT({parent},#{n + 1});\n#{n + 1}=IFCAXIS2PLACEMENT3D(#{n + 2},{z if x else '$'},{f'#{n + 3}' if x else '$'});\n#{n + 2}=IFCCARTESIANPOINT(({point}));\n"
    return s + (f"#{n + 3}=IFCDIRECTION(({x}));\n" if x else "")


case("placement/translation-chain", "0.1 three times is exactly 3/10", ORI + lp(10, "$", "0.1,0.,0.") + lp(20, "#10", "0.1,0.,0.") + lp(30, "#20", "0.1,0.,0."), ref=PL,
     placements={"30": [["1", "0", "0", "3/10"], ["0", "1", "0", "0"], ["0", "0", "1", "0"]]}, note="Binary64 addition gives 0.30000000000000004.")
case("placement/rational-rotation", "RefDirection (3,4,0) gives the columns (3/5,4/5) and (-4/5,3/5)", ORI + lp(10, "$", "1.,2.,3.", "3.,4.,0."), ref=PL,
     placements={"10": [["3/5", "-4/5", "0", "1"], ["4/5", "3/5", "0", "2"], ["0", "0", "1", "3"]]})
case("placement/rational-chain", "Two 3-4-5 rotations compose to 7/25 and 24/25", ORI + lp(10, "$", "1.,0.,0.", "3.,4.,0.") + lp(20, "#10", "5.,0.,0.", "3.,4.,0."), ref=PL,
     placements={"20": [["-7/25", "-24/25", "0", "4"], ["24/25", "-7/25", "0", "4"], ["0", "0", "1", "0"]]})
case("placement/irrational", "RefDirection (1,1,0) needs the square root of 2", ORI + lp(10, "$", "0.,0.,0.", "1.,1.,0."), ref=PL, placements={"10": "irrational"},
     note="The file is valid. Its rotation has no rational matrix.")
case("placement/self-cycle", "A placement relative to itself", ORI + lp(10, "#10", "0.,0.,0."), [("placement-cycle", "IfcLocalPlacement.PlacementRelTo", 10)], ref=PL,
     note="No WHERE rule forbids a cycle, but such a placement has no meaning. A tool that checks EXPRESS only will miss it.", requires="placements")
A3 = "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCDIRECTION(({}));\n#3=IFCDIRECTION(({}));\n#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);"
case("placement/zero-direction", "A zero RefDirection", A3.format("0.,0.,1.", "0.,0.,0."),
     [where("IfcDirection.MagnitudeGreaterZero", 3), where("IfcAxis2Placement3D.AxisToRefDirPosition", 4)], ref=f"IfcCrossProduct returns a vector of magnitude 0; {P11}, 12.11")
case("placement/nearly-parallel", "The cross product has the magnitude 1.E-200, which is not zero", A3.format("0.,0.,1.", "1.E-200,0.,1."), ref="IfcAxis2Placement3D.AxisToRefDirPosition",
     note="Squaring 1.E-200 in binary64 underflows to zero.")
case("placement/3d-below-2d", "A 3D placement relative to a 2D placement", "#1=IFCCARTESIANPOINT((0.,0.));\n#2=IFCAXIS2PLACEMENT2D(#1,$);\n#3=IFCLOCALPLACEMENT($,#2);\n#4=IFCCARTESIANPOINT((0.,0.,0.));\n"
     "#5=IFCAXIS2PLACEMENT3D(#4,$,$);\n#6=IFCLOCALPLACEMENT(#3,#5);", [where("IfcLocalPlacement.WR21", 6)], ref="IfcLocalPlacement.WR21")

# ---------------------------------------------------------------- WHERE rules
W = []


def w(name, title, body, fails=(), schema="IFC4", note="", ref="", **extra):
    fails = [fails] if isinstance(fails, tuple) and fails else list(fails)
    case(f"where-{schema.lower().split('_')[0]}/{name}", title, body, [where(r, i) for r, i in fails], schema=schema,
         ref=ref or ", ".join(dict.fromkeys(r for r, _ in fails)) or title, note=note, **extra)


P3 = "IFCCARTESIANPOINT(({}));"
w("xor", "XOR: a document reference has a name or a document", "#1=IFCDOCUMENTREFERENCE('l','i',$,$,$);", ("IfcDocumentReference.WR1", 1))
w("typeof-reference", "TYPEOF of a referenced instance", "#1=IFCWALLTYPE(@1,$,'t',$,$,$,$,$,$,.STANDARD.);\n#2=IFCSLAB(@2,$,$,$,$,$,$,$,$);\n#3=IFCRELDEFINESBYTYPE(@3,$,$,$,(#2),#1);",
  ("IfcSlab.CorrectTypeAssigned", 2))
w("userdefined-without-type", "USERDEFINED needs ObjectType", "#1=IFCWALL(@1,$,$,$,$,$,$,$,.USERDEFINED.);", ("IfcWall.CorrectPredefinedType", 1))
w("string-membership", "A string in a list of strings, after decoding", '#1=IFCBLOBTEXTURE(.T.,.T.,$,$,$,\'\\X\\50NG\',"0FF");', note=r"'\X\50NG' is 'PNG'.", ref="IfcBlobTexture.SupportedRasterFormat")
w("exact-comparison", "0.1 + 0.2 < 0.3 is FALSE, and so is the rule at equality",
  "#1=IFCASYMMETRICISHAPEPROFILEDEF(.AREA.,$,$,1.,0.3,0.01,0.1,$,1.,0.2,$,$,$,$,$);", ("IfcAsymmetricIShapeProfileDef.ValidFlangeThickness", 1))
w("exact-comparison-true", "0.1 + 0.2 < 0.30000000000000001 is TRUE",
  "#1=IFCASYMMETRICISHAPEPROFILEDEF(.AREA.,$,$,1.,0.30000000000000001,0.01,0.1,$,1.,0.2,$,$,$,$,$);", ref="IfcAsymmetricIShapeProfileDef.ValidFlangeThickness",
  note="Both sides round to about the same binary64 number.")
w("list-length", "A point with one coordinate", "#1=IFCCARTESIANPOINT((1.));", ("IfcCartesianPoint.CP2Dor3D", 1))
w("unique-names", "Two properties with one name, in two spellings", r"#1=IFCPROPERTYSET(@1,$,'P',$,(#2,#3));" "\n" r"#2=IFCPROPERTYSINGLEVALUE('Gr\X\FCn',$,$,$);" "\n" r"#3=IFCPROPERTYSINGLEVALUE('Gr\X2\00FC\X0\n',$,$,$);",
  ("IfcPropertySet.UniquePropertyNames", 1))
w("unique-pset-names", "Two property sets with one name on one object",
  "#1=IFCWALL(@1,$,$,$,$,$,$,$,$);\n#2=IFCPROPERTYSINGLEVALUE('a',$,$,$);\n#3=IFCPROPERTYSET(@3,$,'P',$,(#2));\n#4=IFCPROPERTYSET(@4,$,'P',$,(#2));\n"
  "#5=IFCRELDEFINESBYPROPERTIES(@5,$,$,$,(#1),#3);\n#6=IFCRELDEFINESBYPROPERTIES(@6,$,$,$,(#1),#4);", ("IfcObject.UniquePropertySetNames", 1))
w("enumerated-value", "A value outside the referenced enumeration", "#1=IFCPROPERTYENUMERATION('E',(IFCLABEL('x'),IFCLABEL('y')),$);\n#2=IFCPROPERTYENUMERATEDVALUE('a',$,(IFCLABEL('z')),#1);", ("IfcPropertyEnumeratedValue.WR21", 2))
w("select-value-sign", "Font size zero through a SELECT", "#1=IFCTEXTSTYLEFONTMODEL('f',('Arial'),$,$,$,IFCLENGTHMEASURE(0.));", ("IfcTextStyleFontModel.MeasureOfFontSize", 1))
w("indexed-curve-gap", "Segments that do not meet", "#1=IFCCARTESIANPOINTLIST2D(((0.,0.),(1.,0.),(2.,0.),(3.,0.)));\n#2=IFCINDEXEDPOLYCURVE(#1,(IFCLINEINDEX((1,2)),IFCLINEINDEX((3,4))),$);", ("IfcIndexedPolyCurve.Consecutive", 2))
VX = "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCCARTESIANPOINT((1.,0.,0.));\n#3=IFCCARTESIANPOINT((0.,1.,0.));\n#4=IFCVERTEXPOINT(#1);\n#5=IFCVERTEXPOINT(#2);\n#6=IFCVERTEXPOINT(#3);\n"
w("edge-loop-open", "A loop that does not return to its start", VX + "#7=IFCEDGE(#4,#5);\n#8=IFCEDGE(#5,#6);\n#9=IFCORIENTEDEDGE(*,*,#7,.T.);\n#10=IFCORIENTEDEDGE(*,*,#8,.T.);\n#11=IFCEDGELOOP((#9,#10));", ("IfcEdgeLoop.IsClosed", 11))
w("edge-loop-orientation", "The derived ends of an oriented edge follow Orientation",
  VX + "#7=IFCEDGE(#4,#5);\n#8=IFCEDGE(#6,#5);\n#9=IFCEDGE(#6,#4);\n#10=IFCORIENTEDEDGE(*,*,#7,.T.);\n#11=IFCORIENTEDEDGE(*,*,#8,.F.);\n#12=IFCORIENTEDEDGE(*,*,#9,.T.);\n#13=IFCEDGELOOP((#10,#11,#12));",
  ref="IfcOrientedEdge.EdgeStart, IfcOrientedEdge.EdgeEnd, IfcEdgeLoop")
w("spline-knots", "Knot multiplicities that do not match degree and control points",
  "#1=IFCCARTESIANPOINT((0.,0.));\n#2=IFCCARTESIANPOINT((1.,0.));\n#3=IFCBSPLINECURVEWITHKNOTS(1,(#1,#2),.UNSPECIFIED.,.F.,.F.,(2,1),(0.,1.),.UNSPECIFIED.);", ("IfcBSplineCurveWithKnots.ConsistentBSpline", 3))
w("priority-range", "Connection priorities above 100", "#1=IFCWALL(@1,$,$,$,$,$,$,$,$);\n#2=IFCWALL(@2,$,$,$,$,$,$,$,$);\n#3=IFCRELCONNECTSPATHELEMENTS(@3,$,$,$,$,#1,#2,(101),(),.ATEND.,.ATSTART.);",
  ("IfcRelConnectsPathElements.NormalizedRelatingPriorities", 3))
w("advanced-brep-plain-face", "An advanced B-rep with a plain face", VX + "#7=IFCPOLYLOOP((#1,#2,#3));\n#8=IFCFACEOUTERBOUND(#7,.T.);\n#9=IFCFACE((#8));\n#10=IFCCLOSEDSHELL((#9));\n#11=IFCADVANCEDBREP(#10);", ("IfcAdvancedBrep.HasAdvancedFaces", 11))
w("zone-members", "A zone that groups a wall", "#1=IFCZONE(@1,$,$,$,$,$);\n#2=IFCWALL(@2,$,$,$,$,$,$,$,$);\n#3=IFCRELASSIGNSTOGROUP(@3,$,$,$,(#2),$,#1);", ("IfcZone.WR1", 1))

# Files with several independent violations, to cover more kinds of expression.
w("textures", "A string outside a list, BLENGTH, an integer minimum, a pixel count",
  '#1=IFCBLOBTEXTURE(.T.,.T.,$,$,$,\'TIF\',"0FF");\n#2=IFCBLOBTEXTURE(.T.,.T.,$,$,$,\'PNG\',"0F");\n#3=IFCPIXELTEXTURE(.T.,.T.,$,$,$,0,1,3,("0FFFFFF"));',
  [("IfcBlobTexture.SupportedRasterFormat", 1), ("IfcBlobTexture.RasterCodeByteStream", 2), ("IfcPixelTexture.MinPixelInS", 3), ("IfcPixelTexture.SizeOfPixelList", 3)])
w("profiles", "Profile types that differ, nested composites, a wall as thick as the radius",
  "#1=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,1.,1.);\n#2=IFCRECTANGLEPROFILEDEF(.CURVE.,$,$,1.,1.);\n#3=IFCCOMPOSITEPROFILEDEF(.AREA.,$,(#1,#2),$);\n#4=IFCCOMPOSITEPROFILEDEF(.AREA.,$,(#1,#3),$);\n"
  "#5=IFCCIRCLEHOLLOWPROFILEDEF(.AREA.,$,$,0.1,1.E-1);\n#6=IFCCARTESIANTRANSFORMATIONOPERATOR2D($,$,#7,$);\n#7=IFCCARTESIANPOINT((0.,0.));\n#8=IFCDERIVEDPROFILEDEF(.CURVE.,$,#1,#6,$);\n"
  "#9=IFCARBITRARYOPENPROFILEDEF(.AREA.,$,#10);\n#10=IFCPOLYLINE((#7,#11));\n#11=IFCCARTESIANPOINT((1.,0.));",
  [("IfcCompositeProfileDef.InvariantProfileType", 3), ("IfcCompositeProfileDef.NoRecursion", 4), ("IfcCircleHollowProfileDef.WR1", 5), ("IfcDerivedProfileDef.InvariantProfileType", 8),
   ("IfcArbitraryOpenProfileDef.WR11", 9)])
w("dimensions", "2D and 3D geometry in one curve",
  "#1=IFCCARTESIANPOINT((0.,0.));\n#2=IFCCARTESIANPOINT((1.,0.,0.));\n#3=IFCPOLYLINE((#1,#2));\n#4=IFCDIRECTION((1.,0.,0.));\n#5=IFCVECTOR(#4,1.);\n#6=IFCLINE(#1,#5);",
  [("IfcPolyline.SameDim", 3), ("IfcLine.SameDim", 6)])
w("self-references", "Instances related to themselves",
  "#1=IFCPROPERTYSINGLEVALUE('a',$,$,$);\n#2=IFCPROPERTYDEPENDENCYRELATIONSHIP($,$,#1,#1,$);\n#3=IFCWALL(@3,$,$,$,$,$,$,$,$);\n#4=IFCRELAGGREGATES(@4,$,$,$,#3,(#3));\n#5=IFCCOMPLEXPROPERTY('a',$,'u',(#5));",
  [("IfcPropertyDependencyRelationship.NoSelfReference", 2), ("IfcRelAggregates.NoSelfReference", 4), ("IfcComplexProperty.WR21", 5)])
w("units", "A unit with the wrong dimensions and two units of one type",
  "#1=IFCDIMENSIONALEXPONENTS(2,0,0,0,0,0,0);\n#2=IFCCONTEXTDEPENDENTUNIT(#1,.LENGTHUNIT.,'x');\n#3=IFCSIUNIT(*,.MASSUNIT.,$,.GRAM.);\n#4=IFCSIUNIT(*,.MASSUNIT.,.KILO.,.GRAM.);\n#5=IFCUNITASSIGNMENT((#3,#4));",
  [("IfcNamedUnit.WR1", 2), ("IfcUnitAssignment.WR01", 5)])
w("values", "A negative length, list values of two types, rows of different length",
  "#1=IFCQUANTITYLENGTH('l',$,$,-1.,$);\n#2=IFCPROPERTYLISTVALUE('a',$,(IFCLABEL('x'),IFCREAL(1.)),$);\n#3=IFCTABLE($,(#4,#5),$);\n#4=IFCTABLEROW((IFCLABEL('a')),$);\n#5=IFCTABLEROW((IFCLABEL('a'),IFCLABEL('b')),$);",
  [("IfcQuantityLength.WR22", 1), ("IfcPropertyListValue.WR31", 2), ("IfcTable.WR1", 3)])
w("sweeps", "A swept curve profile, a taper between two profile classes, a segmented directrix",
  "#1=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,1.,1.);\n#2=IFCRECTANGLEPROFILEDEF(.CURVE.,$,$,1.,1.);\n#3=IFCCIRCLEPROFILEDEF(.AREA.,$,$,1.);\n#4=IFCDIRECTION((0.,0.,1.));\n#5=IFCEXTRUDEDAREASOLID(#2,$,#4,1.);\n"
  "#6=IFCEXTRUDEDAREASOLIDTAPERED(#1,$,#4,1.,#3);\n#7=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(1.,0.,0.)));\n#8=IFCINDEXEDPOLYCURVE(#7,(IFCLINEINDEX((1,2))),$);\n#9=IFCSWEPTDISKSOLIDPOLYGONAL(#8,0.1,$,$,$,$);",
  [("IfcSweptAreaSolid.SweptAreaType", 5), ("IfcExtrudedAreaSolidTapered.CorrectProfileAssignment", 6), ("IfcSweptDiskSolidPolygonal.DirectrixIsPolyline", 9)])
w("sectioned-spine", "Two cross sections and three positions",
  "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCCARTESIANPOINT((0.,0.,1.));\n#3=IFCPOLYLINE((#1,#2));\n#4=IFCCOMPOSITECURVESEGMENT(.DISCONTINUOUS.,.T.,#3);\n#5=IFCCOMPOSITECURVE((#4),.F.);\n"
  "#6=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,1.,1.);\n#7=IFCAXIS2PLACEMENT3D(#1,$,$);\n#8=IFCSECTIONEDSPINE(#5,(#6,#6),(#7,#7,#7));", ("IfcSectionedSpine.CorrespondingSectionPositions", 8))
w("surface-weights", "Three rows of weights for two rows of control points",
  "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCCARTESIANPOINT((0.,1.,0.));\n#3=IFCCARTESIANPOINT((1.,0.,0.));\n#4=IFCCARTESIANPOINT((1.,1.,0.));\n"
  "#5=IFCRATIONALBSPLINESURFACEWITHKNOTS(1,1,((#1,#2),(#3,#4)),.UNSPECIFIED.,.F.,.F.,.F.,(2,2),(2,2),(0.,1.),(0.,1.),.UNSPECIFIED.,((1.,1.),(1.,1.),(1.,1.)));",
  ("IfcRationalBSplineSurfaceWithKnots.CorrespondingWeightsDataLists", 5))
w("shape-representation", "A 3D curve in a Curve2D representation, and true north with three components",
  "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n#3=IFCDIRECTION((0.,1.,0.));\n#4=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,$,#2,#3);\n#5=IFCLOCALPLACEMENT($,#2);\n"
  "#6=IFCCARTESIANPOINT((1.,0.,0.));\n#7=IFCPOLYLINE((#1,#6));\n#8=IFCSHAPEREPRESENTATION(#4,'Axis','Curve2D',(#7));\n#9=IFCPRODUCTDEFINITIONSHAPE($,$,(#8));\n#10=IFCWALL(@1,$,$,$,$,#5,#9,$,$);",
  [("IfcGeometricRepresentationContext.North2D", 4), ("IfcShapeRepresentation.CorrectItemsForType", 8)])
w("elements", "A standard beam without its profile set, and a storey referenced in a zone",
  "#1=IFCBEAMSTANDARDCASE(@1,$,$,$,$,$,$,$,.BEAM.);\n#2=IFCBUILDINGSTOREY(@2,$,$,$,$,$,$,$,$,$);\n#3=IFCRELREFERENCEDINSPATIALSTRUCTURE(@3,$,$,$,(#2),#4);\n#4=IFCSPATIALZONE(@4,$,$,$,$,$,$,$,$);",
  [("IfcBeamStandardCase.HasMaterialProfileSetUsage", 1), ("IfcSpatialStructureElement.WR41", 2), ("IfcRelReferencedInSpatialStructure.AllowedRelatedElements", 3)])
w("seam-curve", "A seam curve on a plane and a cylinder",
  "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n#3=IFCPLANE(#2);\n#4=IFCCYLINDRICALSURFACE(#2,1.);\n#5=IFCCARTESIANPOINT((0.,0.));\n#6=IFCCARTESIANPOINT((1.,0.));\n#7=IFCPOLYLINE((#5,#6));\n"
  "#8=IFCPCURVE(#3,#7);\n#9=IFCPCURVE(#4,#7);\n#10=IFCCARTESIANPOINT((1.,0.,0.));\n#11=IFCPOLYLINE((#1,#10));\n#12=IFCSEAMCURVE(#11,(#8,#9),.CURVE3D.);", ("IfcSeamCurve.SameSurface", 12))

# Schema errata. The expectation follows the published text, as written.
BOTH = "The listed finding is the literal reading. A tool that skips the rule or corrects the name reports nothing. Both answers pass."
TR = "#1=IFCTRANSFORMERTYPE(@1,$,'t',$,$,$,$,$,$,.CURRENT.);\n#2=IFCTRANSFORMER(@2,$,$,$,$,$,$,$,$);\n#3=IFCRELDEFINESBYTYPE(@3,$,$,$,(#2),#1);"
case("errata/transformer-type-ifc4", "A transformer with the right type fails, because the rule names IFCTRANFORMERTYPE", TR, [where("IfcTransformer.CorrectTypeAssigned", 2)],
     ref="IFC4 ADD2 TC1, IfcTransformer.CorrectTypeAssigned", alternatives=[[]], erratum="E2",
     note=BOTH)
case("errata/transformer-type-ifc4x3", "The corrected rule accepts the same model", TR, schema="IFC4X3_ADD2", ref="IFC4X3 ADD2, IfcTransformer.CorrectTypeAssigned", erratum="E2")
case("errata/swept-disk-clipping", "Clipping a swept disk solid fails, because the rule names IFCSWEPTDISCSOLID",
     "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCCARTESIANPOINT((0.,0.,1.));\n#3=IFCPOLYLINE((#1,#2));\n#4=IFCSWEPTDISKSOLID(#3,0.1,$,$,$);\n#5=IFCAXIS2PLACEMENT3D(#1,$,$);\n#6=IFCPLANE(#5);\n"
     "#7=IFCHALFSPACESOLID(#6,.F.);\n#8=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#4,#7);", [where("IfcBooleanClippingResult.FirstOperandType", 8)],
     schema="IFC4X3_ADD2", ref="IfcBooleanClippingResult.FirstOperandType", erratum="E1", alternatives=[[]], note=BOTH)
case("errata/layer-with-style", "Every styled layer fails, because the rule compares TYPEOF with mixed-case names",
     "#1=IFCCARTESIANPOINT((0.,0.));\n#2=IFCPRESENTATIONLAYERWITHSTYLE('L',$,(#1),$,.T.,.F.,.F.,());", [where("IfcPresentationLayerWithStyle.ApplicableOnlyToItems", 2)],
     schema="IFC4X3_ADD2", ref=f"{P11}, 15.25: TYPEOF returns names in upper case", erratum="E3", alternatives=[[]], note=BOTH)

# ---------------------------------------------------------------- IFC4X3 rules
X3 = "IFC4X3_ADD2"
w("linear-placement-location", "IfcAxis2PlacementLinear needs a point by distance expression", "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCAXIS2PLACEMENTLINEAR(#1,$,$);", ("IfcAxis2PlacementLinear.WR1", 2), schema=X3)
w("door-lining-unassigned", "Lining properties without a door type", "#1=IFCDOORLININGPROPERTIES(@1,$,$,$,$,$,$,$,$,$,$,$,$,$,$,$,$);", ("IfcDoorLiningProperties.WR35", 1), schema=X3)
SF = ("#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n#3=IFCPLANE(#2);\n#4=IFCCYLINDRICALSURFACE(#2,1.);\n#5=IFCCARTESIANPOINT((0.,0.));\n#6=IFCCARTESIANPOINT((1.,0.));\n"
      "#7=IFCPOLYLINE((#5,#6));\n#8=IFCPCURVE(#3,#7);\n#9=IFCPCURVE({},#7);\n#10=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#8);\n#11=IFCCOMPOSITECURVESEGMENT(.DISCONTINUOUS.,.T.,#9);\n"
      "#12=IFCCOMPOSITECURVEONSURFACE((#10,#11),.F.);")

w("shared-basis-surface", "Two segments on different surfaces", SF.format("#4"),
  [("IfcCompositeCurveOnSurface.SameSurface", 12), ("IfcCompositeCurveSegment.ParentIsBoundedCurve", 10), ("IfcCompositeCurveSegment.ParentIsBoundedCurve", 11)], schema=X3, ref="IfcGetBasisSurface intersects the surfaces of all segments",
  note="IfcPcurve is not a subtype of IfcBoundedCurve, so the segments fail a rule of their own.")
w("revolution-axis", "A revolution axis that starts above the profile plane",
  "#1=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,1.,1.);\n#2=IFCCARTESIANPOINT((0.,0.,1.));\n#3=IFCDIRECTION((0.,1.,0.));\n#4=IFCAXIS1PLACEMENT(#2,#3);\n#5=IFCREVOLVEDAREASOLID(#1,$,#4,1.);",
  ("IfcRevolvedAreaSolid.AxisStartInXY", 5), schema=X3)


def main():
    for e, raw in CASES:
        p = HERE / e["file"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(raw, encoding="ascii", newline="\n")
    ids = [e["id"] for e, _ in CASES]
    assert len(set(ids)) == len(ids)
    known = {e["file"] for e, _ in CASES}
    stale = [p for p in (HERE / "cases").rglob("*.ifc") if str(p.relative_to(HERE)) not in known]
    assert not stale, f"files without a case: {stale}"
    (HERE / "manifest.json").write_text(json.dumps({
        "format": 1, "name": "IFC open conformance vectors", "license": "Apache-2.0 OR MIT", "count": len(CASES),
        "checks": ["duplicate-id", "dangling-reference", "unknown-entity", "arity", "abstract", "mandatory", "derived", "type", "type-where",
                   "globalid", "inverse", "unique", "where", "global-rule", "placement-cycle"],
        "cases": [e for e, _ in CASES]}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(CASES), "cases")


if __name__ == "__main__":
    main()
