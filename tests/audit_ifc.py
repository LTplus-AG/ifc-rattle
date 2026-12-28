"""Exercise the integrated report with an explicit binary directory."""
from pathlib import Path
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
schema, directory = sys.argv[1:3]


def run(name, expected, summary=False):
    command = [sys.executable, ROOT / "tools/audit_ifc.py", ROOT / "tests/examples" / (name + ".ifc"),
               "--schema", schema, "--bin", directory]
    result = subprocess.run(command + (["--summary"] if summary else []), stdout=subprocess.PIPE)
    assert result.returncode == expected, result
    return json.loads(result.stdout)


assert run("placement", 0, True)["findings"] == 0
quantity = run("negative", 1)
assert quantity["summary"]["entity_where"]["fail"] == 1
assert quantity["witnesses"]["witnesses"][0]["token"] == "-1.E-9999"
assert quantity["entity"]["evidence"][0]["fields"]["LengthValue"] == quantity["witnesses"]["witnesses"][0]["span"]
assert run("ratio", 1)["summary"]["structural"] == 1
print("Integrated command matched placement and both decimal witness fixtures.")

# Exercise the exchange profile without requiring the external parity corpus.
sys.path.insert(0, str(ROOT / "tools"))
from audit_ifc import audit
from parser import build


def issues(src):
    return audit(src, Path(schema), lambda n: Path(directory) / ("ifc-" + n))["structural"]["findings"]


point = b"#1=IFCCARTESIANPOINT((0.,1.,2.));"
src = build(point)[0]
assert issues(src) == []
for mismatch in (src.replace(b"FILE_SCHEMA", b"OTHER"), src.replace(b"'IFC4'", b"'IFC2X3'"),
                 src.replace(b"FILE_SCHEMA", b"FILE_SCHEMA(('IFC4')); FILE_SCHEMA")):
    try:
        issues(mismatch)
    except ValueError as exc:
        assert "FILE_SCHEMA" in str(exc)
    else:
        raise AssertionError("accepted an invalid revision binding")
assert issues(b"\xef\xbb\xbf" + src) == []
assert issues(src.replace(b"0.,1.", b"0,1."))[0][:3] == ["integer_for_real", 1, "Coordinates"]
assert issues(src.replace(b"('author')", b"'author'"))[0][2] == "FILE_NAME.author"
assert issues(src.replace(b"FILE_SCHEMA", b"/* FILE_SCHEMA(('IFC2X3')); */file_schema")) == []
assert issues(src.replace(b"'author'", b"'a;)''(;FILE_NAME(1);'")) == []
gid = b"3___________________$2"
wall = build(b"#2=IFCWALL('" + gid + b"',$,'Wall',$,$,$,$,$,.STANDARD.);")[0]
assert not issues(wall)
for bad in (b"4" + gid[1:], gid[:-1], gid + b"0", gid[:-1] + b"!"):
    assert issues(wall.replace(gid, bad))[0][:3] == ["global_id", 2, "GlobalId"]
print("Exchange profile checked header records, compressed IDs and REAL tokens.")

for pattern, count in ((b"-1.,1.", 1), (b"-1.,0.", 2), (b"0.,1.", 0)):
    source = build(b"#1=IFCCURVESTYLEFONTPATTERN(" + pattern + b");")[0]
    result = audit(source, Path(schema), lambda n: Path(directory) / ("ifc-" + n))
    assert result["summary"]["findings"] == count, result
    assert not result["witnesses"]["additional_findings"]
print("Matched repeated sign evidence by exact span and predicate.")
