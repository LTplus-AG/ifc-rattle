"""Reject changes to the WR11 report, the model and the independent role index."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import subprocess
import sys

from parser import build
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from typed_graph import Graph
from ledger import shapes
from relations import Relations

schema, columns, objects, bind = map(Path, sys.argv[1:])
src = build(b"#7=IFCSHAPEREPRESENTATION($,$,$,());"
            b"#1=IFCTOPOLOGYREPRESENTATION($,$,$,());"
            b"#9=IFCPRODUCTDEFINITIONSHAPE($,$,(#7,#7,#1));"
            b"#2=IFCREPRESENTATIONMAP(#1,#7);")[0]
graph = Graph._project(src, schema, columns, objects)
inv = Relations(graph, schema).inverse
data = subprocess.run([bind], input=b"W4\n" + src, capture_output=True, check=True).stdout
assert data == b"W 7 1 1 0 0\nW 1 1 0 0 1\n", data
report = shapes(src, graph, bind, inv)
assert report["targets"] == 2 and report["failed"] == 1
assert report["rows"] == {7: [1, 1, 0, False], 1: [1, 0, 0, True]}


def reject(source, inverse):
    try:
        shapes(source, graph, bind, inverse)
    except ValueError:
        return
    raise AssertionError("accepted changed WR11 evidence")


first, second = data.splitlines(keepends=True)
for fake in (b"", second, first, first + first, second + first, data + first, data[:-1],
             data.replace(b" 7 ", b" 07 "), data.replace(b" 7 ", b" 1 "),
             data.replace(b" 1 1 0 0", b" 1 0 1 0"), data.replace(b" 0\n", b" 1\n")):
    assert fake != data
    with patch("ledger.subprocess.run", return_value=SimpleNamespace(stdout=fake)):
        reject(src, inv)
reject(src.replace(b"MAP(#1,#7)", b"MAP(#7,#1)"), inv)
reject(src, {**inv, (7, "REPRESENTATIONMAP"): []})
print("WR11 replay rejected 11 forged reports, swapped source and a changed inverse count.")

for invalid in (b"IFCLABEL(#7)", b"(#7)", b"$", b"()"):
    malformed = src.replace(b"MAP(#1,#7)", b"MAP(#1," + invalid + b")")
    projected = Graph._project(malformed, schema, columns, objects)
    assert Relations(projected, schema).inverse[7, "REPRESENTATIONMAP"] == []
    result = subprocess.run([bind], input=b"W4\n" + malformed, capture_output=True)
    assert result.returncode == 1 and result.stdout == b"", result
