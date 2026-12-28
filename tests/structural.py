"""Exercise all ordered class pairs, typed leaves and aggregate semantics."""
import argparse
from pathlib import Path
import sys

from parser import build
from real_model import data_body

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from structural import Checks, Domains, decisions
from typed_graph import Graph


def all_pairs(schema, binary):
    graph = Graph(schema)
    program = Checks(graph)
    names = list(graph.entities)
    for offset in range(0, len(names), 32):
        rows, wanted = [], []
        for name in names[offset:offset+32]:
            for other in names:
                rows.append((program.names[name], program.names[other]))
                wanted.append(graph.subtype(name, other))
        assert decisions(binary, rows, program.parents) == wanted
    print(f"{graph.schema} checked all {len(names)**2:,} ordered class pairs.")


def main(args):
    for filename in ("IFC4_ADD2_TC1.exp", "IFC4X3.exp"):
        all_pairs(args.schema_dir / filename, args.conform)
    assert decisions(args.conform, [[2, 1], [2, 3, 1], [2, 2], [3, 2], [1, 0], [0, 1], [4, 4], [1]],
                     [0, 0, 1, 0, 4]) == [True, True, True, False, False, False, False, False]
    assert decisions(args.conform, [[128, 1], [129, 1]], [0, *range(129)]) == [True, False]
    assert decisions(args.aggregate, [[1, 3, 1, 1, 1], [1, 3, 0, 1, 1], [2, 2, 1, 2, 1]]) == [False, True, True]

    def check(source):
        g = Graph._project(source, args.schema_dir / "IFC4_ADD2_TC1.exp", args.columns, args.objects)
        return Checks(g, Domains(args.schema_dir / "IFC4_ADD2_TC1.exp")).evaluate(
            args.layout, args.conform, args.aggregate, args.big)

    a = b"#1=IFCCARTESIANPOINT((0.,0.));"
    b = b"#2=IFCAXIS2PLACEMENT2D(#1,$);"
    c = b"#3=IFCLOCALPLACEMENT($,#2);"
    d = b"#4=IFCPROPERTYSINGLEVALUE('a',$,IFCLABEL('ok'),$);"
    assert not check(build(a+b+c+d)[0])["findings"]
    for bad in (b.replace(b"$", b"#1"), c.replace(b"#2", b"#1"),
                d.replace(b"'ok'", b"3."), d.replace(b"IFCLABEL", b"IFCUNKNOWN")):
        issues = check(build(a+bad)[0])["findings"]
        assert issues and issues[0][0] == "type", issues
    ratio = (ROOT / "tests/examples/ratio.ifc").read_bytes()
    assert check(ratio)["findings"] == [
        ["where", 15065, "NominalValue", ratio.index(b"0."), ratio.index(b"0.") + 2, "IFCPOSITIVERATIOMEASURE", "WR1"]]
    assert not check(ratio.replace(b"(0.)", b"(1E-200)"))["findings"]
    for sets in (b"#5=IFCUNITASSIGNMENT(());", b"#5=IFCUNITASSIGNMENT((#6,#6));"):
        units = b"#6=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);"
        findings = check(build(sets+units)[0])["findings"]
        assert findings and findings[0][:3] == ["aggregate", 5, "Units"], findings
    print("SELECT, wrong targets, invalid wrappers, empty and duplicate SETs, cycles and depth limits passed.")
    if args.model:
        data_body(args.model)
        report = check(args.model.read_bytes())
        assert report["instances"] == 44249 and report["type_checks"] == 134971
        counts = report["counts"]
        assert counts["ref"] == 68264 and counts["aggregate"] == 28015 and counts["distinct"] == 15116
        assert counts["type_where"] == 654
        missing = [["layout", i] for i in (77426, 77953, 77981, 78009, 78592)]
        zeros = [(15065, 389808), (15066, 389890), (20397, 566138), (20398, 566220),
                 (34524, 1071320), (34525, 1071402), (59313, 1868654), (59314, 1868736)]
        ratios = [["where", i, "NominalValue", start, start+2, "IFCPOSITIVERATIOMEASURE", "WR1"]
                  for i, start in zeros]
        assert report["findings"] == missing + ratios, report
        print("AC20 structural batches matched", report)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("schema_dir", type=Path)
    for name in ("columns", "objects", "layout", "conform", "aggregate", "big"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--model", type=Path)
    main(cli.parse_args())
