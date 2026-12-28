"""Replay a canonical ledger and reject wrong, invented or omitted evidence."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from witnesses import witnesses

schema, columns, objects, bind = map(Path, sys.argv[1:])
fixtures = ROOT / "tests/examples"
source = (fixtures / "negative.ifc").read_bytes().replace(
    b"#7=", b"#2=IFCQUANTITYLENGTH('other',$,$,3.,$);\n#7=")
report = subprocess.run([bind], input=b"4\n" + source, check=True, capture_output=True).stdout
first, second = report.splitlines(keepends=True)
info = witnesses(source, schema, columns, objects, bind, report)
assert info["rows"] == 2 and info["fields"] == 10 and info["outcomes"] == {"ok": 9, "decimal_sign": 1}
bad, = info["witnesses"]
assert bad["id"] == 7 and bad["index"] == 3 and bad["token"] == "-1.E-9999"
for claim in (b"", first, second, second + first, first + second + first, report[:-1],
              report.replace(b"R 7 ", b"R 2 "), report.replace(b" 53 4 ", b" 53 0 "),
              report.replace(b" 53 4 ", b" 48 0 "), report.replace(b" 53 4 ", b" 49 4 "), report.replace(b" 53 0 ", b" 53 4 ")):
    assert claim != report
    try:
        witnesses(source, schema, columns, objects, bind, claim)
    except ValueError as e:
        assert "differs" in str(e)
    else:
        raise AssertionError("accepted a forged ledger")
changed = source.replace(b"-1.E-9999", b"-7.E-0001")
assert changed != source
assert witnesses(changed, schema, columns, objects, bind, report)["ledger_sha256"] == info["ledger_sha256"]
assert witnesses(source, schema, columns, objects, bind, report, info["source_sha256"]) == info
try:
    witnesses(changed, schema, columns, objects, bind, report, info["source_sha256"])
except ValueError as e:
    assert "source differs" in str(e)
else:
    raise AssertionError("accepted changed source with a matching ledger")
print("Ledger replay rejected 11 forged reports and a changed source with the same ledger.")

# A moved token can have the same outer field span and same verdict.
from typed_graph import Graph
from ledger import read
ratio = (fixtures / "ratio.ifc").read_bytes()
a = ratio.replace(b"MEASURE(0.)", b"MEASURE(  0.    )")
b = ratio.replace(b"MEASURE(0.)", b"MEASURE(/*5.*/0.)")
assert len(a) == len(b) and a != b
graph = Graph._project(a, schema, columns, objects)
try:
    read(b, graph, bind)
except ValueError as exc:
    assert "source bytes" in str(exc)
else:
    raise AssertionError("stale graph cited a number inside a comment")
assert read(b, Graph._project(b, schema, columns, objects), bind)["witnesses"][0]["token"] == "0."
