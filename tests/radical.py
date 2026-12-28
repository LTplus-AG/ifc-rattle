"""Check exact single-radical placement transforms and the optional pinned export."""
import argparse
from fractions import Fraction as F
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
import placements
import radical


def decode(row):
    return tuple((F(v["rational"]), F(v["coefficient"])) for v in row)


def synthetic(args):
    body = (
        b"#1=IFCCARTESIANPOINT((10.,-2.,3.));#2=IFCDIRECTION((0.,0.,2.));"
        b"#3=IFCDIRECTION((0.,1.,0.));#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);"
        b"#5=IFCLOCALPLACEMENT($,#4);#6=IFCCARTESIANPOINT((2.,3.,4.));"
        b"#7=IFCDIRECTION((1.,1.,7.));#8=IFCAXIS2PLACEMENT3D(#6,#2,#7);"
        b"#9=IFCLOCALPLACEMENT(#5,#8);#10=IFCCARTESIANPOINT((3.,5.,-7.));"
        b"#11=IFCLOCALPLACEMENT(#9,#8);#12=IFCDIRECTION((1.,2.,0.));"
        b"#13=IFCAXIS2PLACEMENT3D(#6,#2,#12);#14=IFCLOCALPLACEMENT(#9,#13);"
        b"#15=IFCLOCALPLACEMENT(#15,#8);#16=IFCAXIS2PLACEMENT3D(#6,#7,#2);"
        b"#17=IFCLOCALPLACEMENT($,#16);"
    )
    source = build(body)[0]
    graph = placements.load_graph(source, args.schema, args.columns, args.objects, strict=True)
    with TemporaryDirectory() as tmp:
        model = Path(tmp) / "symbolic.ifc"
        model.write_bytes(source)
        raw = subprocess.check_output([
            sys.executable, "-B", ROOT / "tools/radical.py", model, "9", "10",
            "--schema", args.schema, "--columns", args.columns, "--objects", args.objects,
            "--frame", args.frame,
        ], timeout=20)
    result = json.loads(raw)
    assert result["radicand"] == "2"
    assert decode(result["origin"]) == ((7, 0), (0, 0), (7, 0))
    assert decode(result["world_coordinates"]) == ((7, -8), (0, -2), (0, 0))
    assert [source[slice(*s)] for s in result["coordinate_spans"]] == [b"3.", b"5.", b"-7."]
    axes = tuple(map(decode, result["axes"]))
    assert radical.orthonormal(axes, F(2))
    assert not radical.orthonormal((axes[1], axes[0], axes[2]), F(2))
    assert not radical.orthonormal(axes, F(3))
    # Two rotations by 45 degrees compose with the parent's 90-degree turn
    # to give a rational half turn. The origin still has a radical part.
    again = radical.transform(graph, args.frame, 11, 10)
    assert decode(again["world_coordinates"]) == ((4, -5), (-5, -1), (4, 0))
    for placement, reason in [(14, "second independent radical"), (15, "cycle"), (17, "rational unit Z")]:
        try:
            radical.evaluate(graph, placement)
        except ValueError as exc:
            assert reason in str(exc), exc
        else:
            raise AssertionError(placement)
    print("Exact symbolic rotations, translation, handedness, composition and refusal checks passed.")


def pinned(args):
    source = args.model.read_bytes()
    assert hashlib.sha256(source).hexdigest() == SHA256
    graph = placements.load_graph(source, args.schema, args.columns, args.objects)
    baseline = placements.audit_placements(graph)
    assert (baseline["total_object_placements"], baseline["resolved"]) == (127, 126)
    assert [(r["placement"], r["code"]) for r in baseline["refusals"]] == [(502, "irrational_normalization")]
    result = radical.transform(graph, args.frame, 502, 499)
    assert [step["placement"] for step in result["chain"]] == [115, 432, 477, 502]
    assert F(result["radicand"]) == F(1000000000000660211131501, 10**24)
    x, y = F("7.46000166218"), F("3.09660263014")
    a, b = F("-0.86602630139"), F("-0.499998445299")
    assert decode(result["origin"]) == ((x, 0), (y, 0), (0, 0))
    assert decode(result["world_coordinates"]) == ((x, a*x - b*y), (y, b*x + a*y), (0, 0))
    assert source[slice(*result["point_span"])].startswith(b"#499= IFCCARTESIANPOINT")
    print("All 127 AC20 placements resolved, including the exact symbolic placement #502.")
    print(json.dumps(result["world_coordinates"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", type=Path, required=True)
    parser.add_argument("--columns", type=Path, default=ROOT / "bazel-bin/columns/columns")
    parser.add_argument("--objects", type=Path, default=ROOT / "bazel-bin/objects/objects")
    parser.add_argument("--frame", type=Path, default=ROOT / "bazel-bin/framecli/framecli")
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    if args.schema.is_dir():
        args.schema /= "IFC4_ADD2_TC1.exp"
    synthetic(args)
    if args.model:
        pinned(args)


if __name__ == "__main__":
    main()
