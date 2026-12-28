"""Source AST, concrete model, negative controls and Rattle response integrity."""
import argparse
from collections import Counter
from fractions import Fraction as F
from pathlib import Path
import re
import sys

from parser import build
from real_model import data_body

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from typed_graph import Graph
from express_ast import Parser, Unsupported, rules
from entity_rules import Evaluator, Ref, evaluate
from compose_frames import products, audit, IDENTITY


def replay_shape_model(src, report):
    """Independent physical-line oracle, valid only for the pinned AC20 digest."""
    shapes = set(map(int, re.findall(rb"^#(\d+)= IFCSHAPEREPRESENTATION\(", src, re.M)))
    products = re.findall(rb"^#(\d+)= IFC(?:PRODUCTDEFINITIONSHAPE|MATERIALDEFINITIONREPRESENTATION)"
                          rb"\(\$,\$,\((#[\d,#]+)\)(?:,#\d+)?\);", src, re.M)
    maps = re.findall(rb"^#(\d+)= IFCREPRESENTATIONMAP\(#\d+,#(\d+)\);", src, re.M)
    assert (len(shapes), len(products), len(maps)) == (253, 124, 145)
    assert not re.search(rb"^#\d+= IFCSHAPEASPECT\(", src, re.M)
    product_refs = Counter(int(x[1:]) for _, fields in products for x in set(fields.split(b",")))
    map_refs = Counter(int(target) for _, target in maps)
    actual = {eid for eid, label, value, _ in report["issues"]
              if label == "IFCSHAPEMODEL.WR11" and value == "fail"}
    expected = {i for i in shapes if (product_refs[i] == 1) == (map_refs[i] == 1)}
    assert len(actual) == 140 and actual == expected
    print("AC20 WR11 source replay matched all 253 shapes. Failing role counts",
          Counter((product_refs[i], map_refs[i]) for i in expected))


def test(args):
    for name, n, d in (("IFC4_ADD2_TC1.exp", 652, 62), ("IFC4X3.exp", 752, 60)):
        path = args.schemas / name
        g = Graph(path)
        where, derived = rules(path, g)
        trees = [tree for clauses in where.values() for tree in clauses.values()]
        assert len(trees) == n and len(derived) == d
        assert all(t[0] != "unsupported" for t in trees + list(derived.values()))
        print(f"{name} parsed {n} entity WHERE and {d} DERIVE expressions.")
    for expression in ("1 !", "UNKNOWN TRUE", "A[1", "QUERY(x <* t | )", "{}", "(A"):
        try:
            Parser(expression).parse()
        except Unsupported:
            continue
        raise AssertionError(expression)
    schema = args.schemas / "IFC4_ADD2_TC1.exp"

    def graph(src):
        return Graph._project(src, schema, args.columns, args.objects)

    def run(src):
        return evaluate(src, schema, args.columns, args.objects, args.aggregate, args.logic, args.big)

    placement = (ROOT / "tests/examples/placement.ifc").read_bytes()
    assert not run(placement)["issues"]
    broken = placement.replace(b"#102,#104,#103", b"#102,#104,$")
    assert [row[:3] for row in run(broken)["issues"]] == [
        [101, "IFCAXIS2PLACEMENT3D.AxisAndRefDirProvision", "fail"]]
    parallel = placement.replace(b"#102,#104,#103", b"#102,#104,#104")
    assert [row[:3] for row in run(parallel)["issues"]] == [
        [101, "IFCAXIS2PLACEMENT3D.AxisToRefDirPosition", "fail"]]
    loop = build(b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCCARTESIANPOINT((1.,2.,3.));"
                 b"#3=IFCCARTESIANPOINT((2.,3.));#4=IFCPOLYLOOP((#1,#2,#3));")[0]
    assert run(loop)["issues"] == [[4, "IFCPOLYLOOP.AllPointsSameDim", "fail", ""]]
    qty = build(b"#1=IFCQUANTITYLENGTH('len',$,$,-1.E-89,$);")[0]
    assert run(qty)["issues"] == [[1, "IFCQUANTITYLENGTH.WR22", "fail", ""]]
    assert not run(qty.replace(b"-1.E-89", b"-0."))["issues"]
    vm = Evaluator(graph(placement), schema, {})
    for text, expected in (("TRUE OR UNKNOWN", True), ("NOT UNKNOWN", None),
                           ("TRUE XOR FALSE", True), ("FALSE AND UNKNOWN", False),
                           ("EXISTS(?)", False), ("{0 <= 101 <= 100}", False)):
        assert vm.record(vm.eval(Parser(text).parse(), Ref(101), {})) is expected
    try:
        vm.audit("/bin/true", args.big)
    except ValueError as exc:
        assert "logical interpreter disagreement" in str(exc)
    else:
        raise AssertionError("accepted truncated logical proof response")
    check = audit(graph(placement), args.compose)
    assert check["chains"]["placements"] == 2
    assert check["placements"] == 2 and check["matrices"][200][3::4] == ["7", "22", "34"]
    a = tuple(F((-1)**i * (10**(27+i)+3), 11) for i in range(12))
    b = tuple(F(10**(18+i)+1, 13) for i in range(13))
    expected = tuple(sum(a[4*i+k]*b[4*k+j] for k in range(3)) +
                     (a[4*i+3]*b[12] if j == 3 else 0) for i in range(3) for j in range(4))
    assert products(args.compose, [(a, b), (a, (*IDENTITY, 1))]) == [expected, a]
    print("Checked source queries, UNKNOWN, negative near-zero, malformed responses and rational frame composition.")
    if args.model:
        data_body(args.model)
        src = args.model.read_bytes()
        report = run(src)
        counts = Counter(row[1] for row in report["issues"])
        print("AC20 entity WHERE", report["applications"], report["counts"], counts.most_common(12))
        assert report["declared"] == 652 and report["exercised"] == 140 and report["applications"] == 39799
        assert report["counts"] == {"pass": 39642, "fail": 157}
        assert len(report["issues"]) == len(report["evidence"]) == 157
        for entry in report["evidence"]:
            assert src[slice(*entry["row"])].startswith(f'#{entry["id"]}='.encode())
            if "owners" in entry:
                assert entry["logic"] == "^^TTF"
                assert [len(x) for x in entry["owners"].values()] == [1, 1, 0]
            if entry["rule"] == "IFCQUANTITYLENGTH.WR22":
                assert F(src[slice(*entry["fields"]["LengthValue"])].decode()) < 0
            if entry["rule"] == "IFCTYPEOBJECT.NameRequired":
                assert src[slice(*entry["fields"]["Name"])] == b"$"
        replay_shape_model(src, report)
        assert report["relations"]["counts"]["inverse_checks"] == 119769
        assert report["relations"]["counts"]["unique_instances"] == 1306
        assert not report["relations"]["findings"]
        matrices = audit(graph(src), args.compose)
        assert len(matrices["matrices"]) == 126 and matrices["placements"] == 127
        assert [x["placement"] for x in matrices["symbolic"]] == [502]
        print("Whole integral-basis chains", matrices["chains"])
        print("AC20 composed 127 placements using", matrices["rational_steps"], "rational steps and 4 symbolic steps.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    for name in ("schemas", "columns", "objects", "aggregate", "logic", "big", "compose"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--model", type=Path)
    test(cli.parse_args())
