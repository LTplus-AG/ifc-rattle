"""Reconstruct all segment answers independently, including ordered source spans."""
import argparse
from fractions import Fraction
from pathlib import Path
import subprocess
import sys

from parser import build
from real_model import data_body
from segments import index_ifc, synthetic_invalid_cases

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from replay import replay


def run(binary, source, query=b"ALL\n", status=0):
    result = subprocess.run([binary], input=query + source, capture_output=True, timeout=60)
    assert result.returncode == status, (query, result.returncode, result.stdout[:110], result.stderr[:110])
    return result.stdout


def expected(source):
    index = index_ifc(source)
    for line, refs in index["polylines"]:
        for j, (a, b) in enumerate(zip(refs, refs[1:])):
            x, y = index["points"][a], index["points"][b]
            assert len(x) == len(y) in (2, 3)
            d = sum((Fraction(u.decode()) - Fraction(v.decode())) ** 2
                    for (_, _, u), (_, _, v) in zip(x, y)) * 10**36
            assert d.denominator == 1 and 0 <= d < 2**128
            fields = ["X", line, j, d.numerator, a, *[i for lo, hi, _ in x for i in (lo, hi)],
                      b, *[i for lo, hi, _ in y for i in (lo, hi)]]
            yield (" ".join(map(str, fields)) + "\n").encode()


def fixture(a, b):
    return build(b"#3=IFCPOLYLINE((#1,#2));#1=IFCCARTESIANPOINT((" + a +
                 b"));#2=IFCCARTESIANPOINT((" + b + b"));")[0]


def check(binary, parser):
    for a, b in [(b"0.,0.", b"3.,4."), (b"-0.,0.", b".000000000000000001,-.000000000000000001"),
                 (b"0,0", b"-2.61644712118E-7,1.61379731063e-5"),
                 (b"-1000.,1000.,+0.", b"-999.999999999999999999,999.9,4."),
                 (b"0,0", b"18.446744073709551615,0"),
                 (b"0,0,0", b"10,10,10")]:
        src = fixture(a, b)
        output = run(binary, src)
        assert output == next(expected(src)) == run(binary, src, b"3 0\n")
        replay(src, 3, 0, output, parser)
    for b in (b"1.0E-10,0", b"0.0000000000000000001,0", b"0.0000000000000000000,0",
              b"1e+2,0", b"1000.000000000000000001,0", b"18.446744073709551616,0", b"14,14"):
        assert run(binary, fixture(b"0,0", b), status=2) == b"U 3 0\n"
    assert run(binary, fixture(b"0,0,0", b"11,11,11"), status=2) == b"U 3 0\n"
    for _, payload in synthetic_invalid_cases():
        assert run(binary, payload, b"", 1) == b""
    original = (Path(__file__).parent / "examples/segment.ifc").read_bytes()
    src = original.replace(b"ENDSEC;END-", b"#4=IFCCARTESIANPOINT((4.00,3.));ENDSEC;END-")
    changed = src.replace(b"(#1,#2)", b"(#1,#4)")
    first, second = run(binary, src), run(binary, changed)
    assert first.split()[3] == second.split()[3] and first != second
    for claim in (second, first.replace(b" 108 ", b" 109 "), first.replace(b"2500", b"2501")):
        try:
            replay(src, 3, 0, claim, parser)
        except ValueError:
            continue
        raise AssertionError("accepted wrong answer")
    assert run(binary, src, b"3 1\n", 2) == b"U 3 1\n"
    print("Exact profile passed exponent, 18th digit, overflow, invalid-input and same-distance attacks.")


def ac20(binary, legacy, path):
    data_body(path)  # Verify the pinned digest before applying fixture-specific counts.
    source = path.read_bytes()
    rows = list(expected(source))
    assert len(rows) == 1340
    actual = run(binary, source)
    assert actual == b"".join(rows)
    old = run(legacy, source, status=2).splitlines()
    assert len(old) == len(rows)
    matched = 0
    for before, after in zip(old, rows):
        a, b = before.split(), after.split()
        assert a[1:3] == b[1:3]
        if a[0] == b"S":
            assert int(a[3]) * 10**24 == int(b[3]) and a[4:] == b[4:]
            matched += 1
    assert matched == 507
    for row in (rows[0], rows[-1], next(r for r in rows if r.startswith(b"X 15693 0 "))):
        assert run(binary, source, b" ".join(row.split()[1:3]) + b"\n") == row
    print("AC20 exact answers 1340/1340, 507 preserved, 833 newly covered, 0 unsupported, 0 invalid.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    cli.add_argument("parser", type=Path)
    cli.add_argument("legacy", type=Path)
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()
    check(args.binary, args.parser)
    if args.model:
        ac20(args.binary, args.legacy, args.model)
