"""Check both global RULEs, including a version-specific WCS regression."""
import argparse
from pathlib import Path
import sys

from parser import build
from real_model import data_body

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from express_inventory import inventory
from global_rules import source_rules, load_graph


def test(args, filename):
    schema = args.schemas / filename
    counts = inventory(schema)["totals"]
    assert counts["RULE"] == 2 and counts["TYPE.WHERE"] == 25
    assert counts["ENTITY.WHERE"] == (652 if filename == "IFC4_ADD2_TC1.exp" else 752)

    def check(src):
        graph = load_graph(src, schema, args.columns, args.objects)
        return source_rules(src, graph, args.aggregate, args.big, args.project)

    def rules(body):
        return check(build(body)[0])["rules"]

    one = b"#100=IFCPROJECT('a',$,'A',$,$,$,$,$,$);"
    two = one.replace(b"#100", b"#200")
    assert rules(one)["IfcSingleProjectInstance"]
    assert not rules(one + two)["IfcSingleProjectInstance"]

    def same(body):
        return rules(body)["IfcRepresentationContextSameWCS"]

    base = (b"#1=IFCCARTESIANPOINT((0.,0.,0.));#2=IFCAXIS2PLACEMENT3D(#1,$,$);"
            b"#3=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#2,$);"
            b"#4=IFCCARTESIANPOINT((0.,0.,0.));#5=IFCAXIS2PLACEMENT3D(#4,$,$);"
            b"#6=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Plan',3,1.E-5,#5,$);")
    assert same(base)
    assert same(base.replace(b"1.E-5,#5", b"1.001E-5,#5"))
    assert not same(base.replace(b"1.E-5,#5", b"1.00101E-5,#5"))
    assert same(base.replace(b"1.E-5,#5", b"-1.,#2"))
    assert not same(base.replace(b"1.E-5,#5", b"-1.,#5"))
    assert same(base.replace(b"1.E-5", b"$"))
    assert same(base.replace(b"#4=IFCCARTESIANPOINT((0.", b"#4=IFCCARTESIANPOINT((0.000009"))
    shifted = base.replace(b"#4=IFCCARTESIANPOINT((0.", b"#4=IFCCARTESIANPOINT((0.00001")
    assert same(shifted) == (filename == "IFC4_ADD2_TC1.exp")
    rotated = base.replace(b"#4,$,$", b"#4,#7,#8") + (
        b"#7=IFCDIRECTION((0.,0.,1.));#8=IFCDIRECTION((0.,1.,0.));")
    assert not same(rotated)
    sub = b"#9=IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,#3,$,.MODEL_VIEW.,$);"
    assert same(sub + base)
    assert not same(sub + base.replace(b"1.E-5", b"$"))
    try:
        same(base + sub.replace(b"#3,", b"#9,"))
    except ValueError as exc:
        assert "subcontext parent" in str(exc)
    else:
        raise AssertionError("accepted cyclic subcontext")
    print(filename, "both global RULEs passed project, WCS, precision and derived-context controls.")
    if args.model and filename == "IFC4_ADD2_TC1.exp":
        data_body(args.model)
        report = check(args.model.read_bytes())
        assert report["projects"] == [66] and report["contexts_in_source_order"] == [62, 118, 374, 375, 15026, 15265, 20888], report
        assert report["comparisons"] == 39 and all(report["rules"].values()), report
        print("AC20 global RULEs matched", report)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("schemas", "columns", "objects", "aggregate", "big", "project"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()
    for filename in ("IFC4_ADD2_TC1.exp", "IFC4X3.exp"):
        test(args, filename)
