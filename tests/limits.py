"""Check segment protocol failures, representation boundaries and batch retention."""
from pathlib import Path
import subprocess
import sys

from parser import build


def check(binary):
    def run(request, source, status):
        result = subprocess.run([binary], input=request + source, capture_output=True, timeout=10)
        assert result.returncode == status, (request, result)
        if status == 1:
            assert not result.stdout
        return result.stdout

    def data(x, y):
        return build(b"#3=IFCPOLYLINE((#1,#2));#1=IFCCARTESIANPOINT((" + x +
                     b"));#2=IFCCARTESIANPOINT((" + y + b"));")[0]

    src = data(b"0.,0.", b".000001,-.000001")
    assert run(b"3 0\n", src, 0).startswith(b"S 3 0 2 1 ")
    for bad in (b"", b"ALL ", b"3\n", b"3 -1\n", b"3 4294967296\n", b"4294967296 0\n"):
        run(bad, src, 1)
    for request in (b"3 1\n", b"3 4294967295\n", b"1 0\n", b"888 0\n"):
        assert run(request, src, 2) == b"U " + request
    for bad in (data(b"0.,0.", b"3.,4.,0."), src.replace(b"#2=IFCCARTESIANPOINT", b"#2=IFCDIRECTION"),
                src.replace(b"#2=IFCCARTESIANPOINT", b"#2=OTHER"), src.replace(b"(#1,#2)", b"(#1,#4)")):
        for request in (b"3 0\n", b"ALL\n"):
            run(request, bad, 1)
    for token in (b"0.0000001", b"0.0000000", b"1e-9", b"-1000.000001", b"1001", b"9" * 64):
        assert run(b"3 0\n", data(b"0.,0.", token + b",0."), 2) == b"U 3 0\n"
    biggest = data(b"-1000,-1000.,-1000.000000", b"+1000.,1000,1000.000000")
    assert run(b"3 0\n", biggest, 0).startswith(b"S 3 0 12000000000000000000 1 ")
    multi = src.replace(b"(#1,#2)", b"(#1,#2,#4,#1,#2)").replace(
        b"#1=IFC", b"#4=IFCCARTESIANPOINT((1e-20,0.));#1=IFC")
    first = run(b"3 0\n", multi, 0)
    assert run(b"ALL\n", multi, 2) == first + b"U 3 1\nU 3 2\n" + first.replace(b"S 3 0 ", b"S 3 3 ")
    assert run(b"ALL\n", build()[0], 0) == b""
    print("Segment limits passed including one-millionth steps, maximal 3D distance and mixed batch refusals.")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
