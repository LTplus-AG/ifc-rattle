#!/usr/bin/env python3
"""Write scoreboard/cases/**: files for the comparison that are no conformance vectors.

errata/     the literal schema text gives a result that its authors can't have meant
ambiguous/  the standards leave the result open, or validators commonly differ
extra/      further adversarial input
"""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "conformance-vectors"))
import build_cases as B  # noqa: E402

B.CASES.clear()
case = B.case
WALL, SF = B.WALL, B.SF

BREP = """#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCVERTEXPOINT(#1);
#3=IFCVERTEXLOOP(#2);
#4=IFCFACEOUTERBOUND(#3,.T.);
#5=IFCAXIS2PLACEMENT3D(#1,$,$);
#6=IFCPLANE(#5);
#7=IFCADVANCEDFACE((#4),#6,.T.);
#8=IFCFACE((#4));
#9=IFCCLOSEDSHELL((#7));
#10=IFCCLOSEDSHELL((#{}));
#11=IFCADVANCEDBREPWITHVOIDS(#9,(#10));"""
case("errata/void-all-advanced", "E4: every face of the void is an advanced face", BREP.format(7))
case("errata/void-plain-face", "E4: the void has a plain face", BREP.format(8))
case("errata/basis-surface-ifc4", "E5: two segments on different surfaces, IFC4", SF.format("#4"))
OWNER = """#1=IFCPERSON($,'a',$,$,$,$,$,$);
#2=IFCORGANIZATION($,'o',$,$,$);
#3=IFCPERSONANDORGANIZATION(#1,#2,$);
#4=IFCAPPLICATION(#2,'1','app','app');
#5=IFCOWNERHISTORY(#3,#4,$,.ADDED.,$,$,$,0);
"""
case("errata/service-life-factor", "E7: a user-defined service life factor, IFC2X3",
     OWNER + "#6=IFCSERVICELIFEFACTOR(@6,#5,$,$,.USERDEFINED.,$,IFCRATIOMEASURE(1.),$);", schema="IFC2X3")
case("errata/service-life-factor-predefined", "E7: a predefined service life factor, IFC2X3",
     OWNER + "#6=IFCSERVICELIFEFACTOR(@6,#5,$,$,.A_QUALITYOFCOMPONENTS.,$,IFCRATIOMEASURE(1.),$);", schema="IFC2X3")

case("ambiguous/lowercase-keyword", "An entity name in lower case", "#1=IfcCartesianPoint((0.,0.));")
case("ambiguous/leading-zero-name", "#01 is defined and #1 is referenced", "#01=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCAXIS2PLACEMENT3D(#1,$,$);")
case("ambiguous/real-lowercase-exponent", "A lower-case e in a REAL", "#1=IFCCARTESIANPOINT((1.e2,0.));")
case("ambiguous/real-without-point", "A REAL without a decimal point", "#1=IFCCARTESIANPOINT((1E2,0.));")
case("ambiguous/raw-utf8", "Raw UTF-8 in a string", WALL.format("'Müller'"))
case("ambiguous/x2-lowercase-hex", "Lower-case digits in \\X2\\", WALL.format(r"'\X2\00fc\X0\'"))
case("ambiguous/x2-lone-surrogate", "A lone surrogate in \\X2\\", WALL.format(r"'\X2\D800\X0\'"))
case("ambiguous/backslash-single", "A single backslash that starts no directive", WALL.format(r"'C:\temp'"))
case("ambiguous/string-newline", "A line break in a string", WALL.format("'a\nb'"))

case("extra/arity-long", "One attribute too many", "#1=IFCWALL(@1,$,$,$,$,$,$,$,$,$);")
case("extra/two-cycle", "Two placements relative to each other", B.ORI + B.lp(10, "#20", "0.,0.,0.") + B.lp(20, "#10", "0.,0.,0."))
case("extra/unterminated-comment", "A comment without its end", "#1=IFCCARTESIANPOINT((0.,0.)); /* open")
case("extra/unterminated-string", "A string without its end", WALL.format("'open"))
case("extra/positive-huge", "1.E400 for a positive length", "#1=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,1.E400,1.);")
case("extra/ifc2x3-relative-placement", "A 2D placement below a 3D placement, IFC2X3",
     "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n#3=IFCLOCALPLACEMENT($,#2);\n#4=IFCCARTESIANPOINT((0.,0.));\n#5=IFCAXIS2PLACEMENT2D(#4,$);\n#6=IFCLOCALPLACEMENT(#3,#5);", schema="IFC2X3")

case("extra/edge-loop-equal-vertices", "Edges that meet in separate vertices with equal coordinates",
     "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCCARTESIANPOINT((0.,0.,0.));\n#3=IFCCARTESIANPOINT((1.,0.,0.));\n#4=IFCCARTESIANPOINT((1.,0.,0.));\n"
     "#5=IFCVERTEXPOINT(#1);\n#6=IFCVERTEXPOINT(#2);\n#7=IFCVERTEXPOINT(#3);\n#8=IFCVERTEXPOINT(#4);\n#9=IFCEDGE(#5,#7);\n#10=IFCEDGE(#8,#6);\n"
     "#11=IFCORIENTEDEDGE(*,*,#9,.T.);\n#12=IFCORIENTEDEDGE(*,*,#10,.T.);\n#13=IFCEDGELOOP((#11,#12));")

case("extra/rational-surface-positive-weights", "A 2 x 2 rational surface with positive weights",
     "#1=IFCCARTESIANPOINT((0.,0.,0.));\n#2=IFCCARTESIANPOINT((0.,1.,0.));\n#3=IFCCARTESIANPOINT((1.,0.,0.));\n#4=IFCCARTESIANPOINT((1.,1.,0.));\n"
     "#5=IFCRATIONALBSPLINESURFACEWITHKNOTS(1,1,((#1,#2),(#3,#4)),.UNSPECIFIED.,.F.,.F.,.F.,(2,2),(2,2),(0.,1.),(0.,1.),.UNSPECIFIED.,((1.,1.),(1.,1.)));")
case("extra/positive-length-in-select", "Zero in a typed IfcPositiveLengthMeasure", "#1=IFCPROPERTYSINGLEVALUE('a',$,IFCPOSITIVELENGTHMEASURE(0.),$);")
case("extra/header-schema-only", "A HEADER with FILE_SCHEMA only", "", raw="ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n#1=IFCCARTESIANPOINT((0.,0.));\nENDSEC;\nEND-ISO-10303-21;\n")


V, S = "../conformance-vectors/cases/", "cases/"
REPRODUCERS = {  # name in reproducers/: source
    "A1-transformer-type": V + "errata/transformer-type-ifc4", "A2-service-life-factor": S + "errata/service-life-factor",
    "B1-instance-equality": S + "extra/edge-loop-equal-vertices", "B2-float-sum": V + "where-ifc4/exact-comparison-true", "B2-float-underflow": V + "placement/nearly-parallel",
    "B3-real-range": V + "schema/positive-tiny", "B3-real-range-large": S + "extra/positive-huge", "B4-derived-value": V + "schema/derived-supplied",
    "B5-set-duplicate": V + "schema/set-duplicate", "B6-unique": V + "relations/unique-escaped-text", "B7-json-percent": V + "where-ifc4/textures",
    "B8-rule-exception": S + "errata/basis-surface-ifc4", "B8-rational-weights": S + "extra/rational-surface-positive-weights", "B9-duplicate-name": V + "step21/duplicate-instance-name", "B9-missing-end": V + "step21/missing-end",
    "B9-unterminated-comment": S + "extra/unterminated-comment", "B10-lone-surrogate": S + "ambiguous/x2-lone-surrogate",
}


def main():
    for e, raw in B.CASES:
        p = HERE / e["file"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(raw, encoding="utf-8")
    (HERE / "reproducers").mkdir(exist_ok=True)
    for name, src in REPRODUCERS.items():
        (HERE / "reproducers" / f"{name}.ifc").write_bytes((HERE / f"{src}.ifc").read_bytes())
    print(f"{len(B.CASES)} cases, {len(REPRODUCERS)} reproducers")


if __name__ == "__main__":
    main()
