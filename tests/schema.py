"""Exercise the optional EXPRESS projection through the built executables."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from parser import build
from real_model import SHA256

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from typed_graph import Graph, column_values, record, values


def check_columns(binary):
    # Measure original bytes at construction, independently of either parser.
    items = [b"'a,''b\xff'", b"IFCLABEL /*,)*/ ('x')", b"(#07,(),($,*))", b'"3A8"', b"-.5E+2"]
    args = b" /* ( */ ( " + b" /* , */ ,\r\n ".join(items) + b" ) /* ) */ ;"
    source, rows = build((7, b"#007=", b"TEST", args), (8, b"#8=", b"EMPTY", b"();"),
                         bad=b"#9=BAD(,);")
    offsets = []
    for item in items:
        start = source.index(item)
        offsets.extend([start, start + len(item)])
    row = rows[0] + " " + " ".join(map(str, offsets))
    output = subprocess.run([binary], input=source, capture_output=True, check=True, timeout=10).stdout
    assert output == ("\n".join([row, *rows[1:]]) + "\n").encode(), output
    assert len(column_values(source, row.encode())[-1]) == len(items)
    assert column_values(source, rows[1].encode())[-1] == []
    for changed in (offsets[:-2], offsets + offsets[:2], offsets[:-1] + [offsets[-1] - 1]):
        try:
            column_values(source, (rows[0] + " " + " ".join(map(str, changed))).encode())
        except ValueError as error:
            assert "field span disagreement" in str(error), error
        else:
            raise AssertionError("accepted an inconsistent field projection")
    print("Absolute columns, empty groups, refusal offsets and three span disagreements passed.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("schema_dir", type=Path)
    cli.add_argument("--columns", type=Path, default=ROOT / "bazel-bin/columns/columns")
    cli.add_argument("--objects", type=Path, default=ROOT / "bazel-bin/objects/objects")
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()
    schema = args.schema_dir / "IFC4_ADD2_TC1.exp"
    check_columns(args.columns)

    def read(body, profile=schema):
        return Graph.read(build(body)[0], profile, args.columns, args.objects)

    def report(path, expected_exit):
        result = subprocess.run(
            [sys.executable, ROOT / "tools/typed_graph.py", path, "--schema", schema, "--columns", args.columns,
             "--objects", args.objects, "--report"], capture_output=True, timeout=90,
        )
        assert result.returncode == expected_exit, (result.returncode, result.stderr[:400], result.stdout[:400])
        return json.loads(result.stdout)

    # Every field is checked, even for classes outside the geometry projection.
    point = b"#7=IfcCartesianPoint((+00.0E9,-.25));"
    line = b"#5=IfcPolyline((#7,#7));"
    placement = b"#8=IFCAXIS2PLACEMENT2D(#7,#11);"
    direction = b"#11=IFCDIRECTION((1.,0.));"
    label = b"#9=IFCPROPERTYSINGLEVALUE('A''s #7',$,IFCLABEL('two'),$);"
    owner = b"#15=IFCLOCALPLACEMENT($,#8);"
    good = line + placement + owner + point + label + direction
    for name, counts in [("IFC4_ADD2_TC1.exp", (776, 397)), ("IFC4X3.exp", (876, 436))]:
        graph = read(good, args.schema_dir / name)
        assert (len(graph.entities), len(graph.types)) == counts
        assert list(graph.nodes) == [5, 8, 15, 7, 9, 11]
        assert [t.id for _, t in graph.targets(5)] == [7, 7]
        assert [(key, t.id) for key, t in graph.targets(8)] == [("Location", 7), ("RefDirection", 11)]
        assert [t.id for _, t in graph.targets(15)] == [8]
        coords = record(graph, graph.nodes[7])["attributes"]["Coordinates"]
        assert [c["value"] for c in coords["value"]] == ["+00.0E9", "-.25"]
        assert graph.nodes[9].attributes["NominalValue"].data[0] == "IFCLABEL"
        source = build(good)[0]
        for c in coords["value"]:
            assert source[slice(*c["span"])] == c["value"].encode()
        print(f"{name} loaded {counts[0]} classes and {counts[1]} types, inherited fields and SELECT passed.")

    path = (b"#3=IFCPOLYLINE((#1,#2,#1,#4));#2=IFCCARTESIANPOINT((3.,4.));"
            b"#4=IFCCARTESIANPOINT((.5,-5E-1));#1=IFCCARTESIANPOINT((0.,0.));")
    graph = read(path)
    assert [graph.segment(3, i)["squared_local"] for i in range(3)] == ["25", "25", "1/2"]
    for vertex in graph.segment(3)["vertices"]:
        assert build(path)[0][slice(*vertex["reference"])] == f"#{vertex['point']}".encode()
    print("Local squared distances, forward references, reversed edges and exact decimals passed.")

    for fragment, message in [
        (b"#1=IFCROOT();", "abstract"),
        (b"#1=IFCBOGUS();", "unknown"),
        (b"#1=IFCAXIS2PLACEMENT2D(#7);", "expects 2"),
        (b"#1=IFCAXIS2PLACEMENT2D($,$);", "Location"),
        (b"#1=IFCAXIS2PLACEMENT2D(#7,#7);", "RefDirection"),
        (b"#1=IFCLOCALPLACEMENT($,#7);", "RelativePlacement"),
        (b"#1=IFCPROPERTYSINGLEVALUE('A',$,IFCLABEL(4),$);", "NominalValue"),
        (b"#1=IFCCOLOURRGB($,'red',1.,0.);", "Red"),
        (b"#1=IFCSIUNIT($,.LENGTHUNIT.,$,.METRE.);", "Dimensions"),
        (b"#1=IFCSIUNIT(*,.TYPO.,$,.METRE.);", "UnitType"),
        (b"#1=IFCCARTESIANPOINTLIST2D(((1.,2.,3.)));", "CoordList"),
    ]:
        try:
            read(point + fragment)
        except ValueError as error:
            assert message in str(error), (fragment, error)
        else:
            raise AssertionError(fragment)
    print("11 malformed schema projections rejected.")
    # A report retains bad slots and unknown entities for reference checks.
    mixed = (point + b"#1=IFCAXIS2PLACEMENT2D($,#7);#2=IFCBOGUS(#7);"
             b"#3=IFCROOT();#4=IFCAXIS2PLACEMENT2D(#7);#5=IFCAXIS2PLACEMENT2D(#2,$);")
    with TemporaryDirectory() as tmp:
        model = Path(tmp) / "fixture.ifc"
        model.write_bytes(build(good)[0])
        accepted = report(model, 0)
        assert accepted["findings"] == [] and accepted["violations"] == 0 and accepted["instances"] == 6
        model.write_bytes(build(mixed)[0])
        rejected = report(model, 1)
        assert (rejected["instances"], rejected["fields"], rejected["references"]) == (6, 7, 4)
        assert rejected["violations"] == 7
        assert [(f["id"], f["field"], f["code"]) for f in rejected["findings"]] == [
            (1, "Location", "required"), (1, "RefDirection", "type"), (2, None, "unknown_entity"),
            (3, None, "abstract_entity"), (3, None, "arity"), (4, None, "arity"), (5, "Location", "type"),
        ]
        assert rejected["findings"][-1]["actual"] == "#2 IFCBOGUS"
    print("JSON reports preserved counts, field order, structural diagnostics and failure status.")
    # Reduced AC20 #77426. Keep the virtual external boundary and its
    # space, omitting optional ownership and connection geometry.
    source = (ROOT / "tests/examples/boundary.ifc").read_bytes()
    offset = source.index(b"#33774,") + len(b"#33774,")
    reduced = Graph.report(source, schema, args.columns, args.objects)
    assert reduced["violations"] == 1, reduced
    finding = reduced["findings"][0]
    assert (finding["id"], finding["field"], finding["span"], finding["code"],
            finding["expected"], finding["actual"]) == (
                77426, "RelatedBuildingElement", [offset, offset + 1], "required", "IFCELEMENT", "$")
    element = b"#1=IFCVIRTUALELEMENT('0000000000000000000003',$,$,$,$,$,$,$);"
    repaired = source.replace(b"#33774,$", b"#33774,#1").replace(
        b"ENDSEC;\nEND-ISO", element + b"\nENDSEC;\nEND-ISO")
    fixed = Graph.read(repaired, schema, args.columns, args.objects)
    assert fixed.nodes[77426].attributes["RelatedBuildingElement"].data == 1
    print("Reduced AC20 #77426 isolated the missing element and accepted the repaired reference.")
    # Very long runs of leading zeroes must not hit Python's int digit limit.
    raw = b"(#" + b"0" * 5000 + b"7)"
    assert values(raw, 0, len(raw))[0].data == 7
    if args.model:
        source = args.model.read_bytes()
        assert hashlib.sha256(source).hexdigest() == SHA256
        result = report(args.model, 1)
        findings = result.pop("findings")
        assert result == {"schema": "IFC4_ADD2_TC1", "instances": 44249, "classes": 115,
                          "fields": 90166, "references": 68264, "violations": 5}, result
        expected = [(77426, 2477079), (77953, 2491630), (77981, 2492391), (78009, 2493154), (78592, 2509807)]
        assert len(findings) == len(expected), findings
        for finding, (ident, start) in zip(findings, expected):
            assert finding["id"] == ident and finding["entity"] == "IFCRELSPACEBOUNDARY", finding
            assert finding["field"] == "RelatedBuildingElement" and finding["code"] == "required", finding
            assert finding["expected"] == "IFCELEMENT" and finding["actual"] == "$", finding
            assert finding["span"] == [start, start + 1] and source[start:start + 1] == b"$", finding
        try:
            Graph.read(source, schema, args.columns, args.objects)
        except ValueError as error:
            assert str(error) == findings[0]["message"], error
        else:
            raise AssertionError("strict read accepted missing required boundary elements")
        print("Pinned IFC4 model checked 90,166 fields and 68,264 references. All five missing elements matched.")


if __name__ == "__main__":
    main()
