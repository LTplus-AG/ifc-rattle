"""A matching byte elsewhere, on another row or in a broken file is insufficient."""
import argparse
from pathlib import Path
import subprocess
import sys

from real_model import data_body
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
# Keep the legacy per-token interfaces under adversarial test only.
import hashlib
import re
from layouts import slot_digits
from typed_graph import Graph


def witnesses(source, schema, columns, objects, required, positive, negative):
    graph = Graph._project(source, schema, columns, objects)
    return source_witnesses(source, graph, required, positive, negative)


def source_witnesses(source, graph, required, positive, negative):
    found = []
    for row, node in enumerate(graph.nodes.values()):
        fields = graph.entities[node.name]["fields"]
        slots = slot_digits(fields)
        for index, ((field, _, optional, derived), value) in enumerate(zip(fields, node.attributes.values())):
            if value.kind == "marker" and value.data == "$" and not optional and not derived:
                program, parameter, predicate = required, slots, "required"
                token = value
            elif (value.kind == "typed" and value.data[0] == "IFCPOSITIVERATIOMEASURE"
                  and value.data[1].kind == "number"
                  and not re.search("[1-9]", re.split("[eE]", value.data[1].data)[0])):
                program, parameter, predicate = positive, value.data[0], "IfcPositiveRatioMeasure.WR1"
                token = value.data[1]
            elif (node.name == "IFCQUANTITYLENGTH" and field == "LengthValue"
                  and value.kind == "number" and value.data.startswith("-")
                  and re.search("[1-9]", re.split("[eE]", value.data)[0])):
                program, parameter, predicate = negative, None, "IfcQuantityLength.WR22"
                token = value
            else:
                continue
            suffix = "" if parameter is None else " " + parameter
            request = f"{row} {index} {node.name}{suffix}\n"
            result = subprocess.run([program], input=request.encode() + source, stdout=subprocess.PIPE, check=True)
            if result.stdout != f"{token.start}\n".encode():
                raise ValueError(f"source witness disagreement at #{node.id}.{field}")
            found.append({"id": node.id, "entity": node.name, "field": field, "rule": predicate,
                          "span": [token.start, token.end], "token": token.data, "request": request})
    return {"source_sha256": hashlib.sha256(source).hexdigest(), "schema": graph.schema, "witnesses": found}


def main(args):
    def run(src):
        return witnesses(src, args.schema, args.columns, args.objects, args.required, args.positive, args.negative)["witnesses"]
    for name, binary, token, fixed in [("boundary", args.required, b"$", b"#33774"),
                                       ("ratio", args.positive, b"0.", b"1.")]:
        source = (ROOT / "tests/examples" / (name + ".ifc")).read_bytes()
        row, = run(source)
        a, b = row["span"]
        assert source[a:b] == token
        request = row["request"].encode()
        if name == "ratio":
            zero, = run(source.replace(b"(0.)", b"(/* decoy 1 */ -00.00E+17)"))
            assert zero["token"] == "-00.00E+17"
            nonzero = source.replace(b"(0.)", b"(1E-5000)")
            attempt = subprocess.run([binary], input=request + nonzero, capture_output=True)
            assert attempt.returncode == 1 and not attempt.stdout
        fields = request.split()
        for query, src in [
            (request, source[:a] + fixed + source[b:]),
            (request, source + b"garbage"),
            (request.replace(fields[2], b"IFCDUMMY"), source),
            (b"999 " + request.split(b" ", 1)[1], source),
            (b" ".join([fields[0], b"0", *fields[2:]]) + b"\n", source),
            (request.replace(fields[3], b"1" * len(fields[3]) if name == "boundary" else b"IFCREAL"), source)
        ]:
            result = subprocess.run([binary], input=query + src, capture_output=True)
            assert result.returncode == 1 and not result.stdout, (query, result)
    negative = (ROOT / "tests/examples/negative.ifc").read_bytes()
    entry, = run(negative)
    assert entry["rule"] == "IfcQuantityLength.WR22" and entry["token"] == "-1.E-9999"
    for other in (b"-0.", b"-0.00E+12", b"1.E-9999", b"+1", b"'-1.'", b"IFCREAL(-1.)", b"(-1.)"):
        changed = negative.replace(b"-1.E-9999", other)
        attempt = subprocess.run([args.negative], input=entry["request"].encode() + changed, capture_output=True)
        assert attempt.returncode == 1 and not attempt.stdout, other
    print("Three file-level witness classes and 19 false claims checked.")
    if args.model:
        data_body(args.model)
        source = args.model.read_bytes()
        rows = run(source)
        assert {v["id"] for v in rows if v["token"] == "$"} == {77426, 77953, 77981, 78009, 78592}
        assert {v["id"] for v in rows if v["token"] == "0."} == {
            15065, 15066, 20397, 20398, 34524, 34525, 59313, 59314}
        assert {v["id"] for v in rows if v["rule"] == "IfcQuantityLength.WR22"} == {
            34642, 67406, 67408, 67413, 67415, 75227, 75229, 75234, 75236}
        assert len(rows) == 22
        for v in rows:
            assert source[slice(*v["span"])] == v["token"].encode()
        print("AC20 source witnesses matched 5 missing required fields, 8 zero positive ratios and 9 negative lengths.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("schema", "columns", "objects", "required", "positive", "negative"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--model", type=Path)
    main(cli.parse_args())
