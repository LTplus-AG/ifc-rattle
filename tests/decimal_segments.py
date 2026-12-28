"""Cross-check variable precision arithmetic, signed exponents and provenance."""
import argparse
from fractions import Fraction
from pathlib import Path
import sys

from exact import expected, fixture
from real_model import data_body

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from decimal_segments import measure


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("columns", type=Path)
    cli.add_argument("objects", type=Path)
    cli.add_argument("kernel", type=Path)
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()

    def run(src, limit=10000):
        return measure(src, args.columns, args.objects, args.kernel, limit)

    def value(answer):
        return Fraction(int(answer["coefficient"])) * 10 ** answer["power"] if answer["power"] >= 0 else (
            Fraction(int(answer["coefficient"]), 10 ** -answer["power"]))

    for a, b in [(b"-1.2e+200,4.", b".3E-250,-0.1"),
                 (b"0.,0.,0.", b"1e-500,-1e-500,+1E-500"),
                 (b"0.,-0.", b"-0.000,0e9999"),
                 (b"-1234.56789,0.,-9999", b"1234.56789,7.,-9998")]:
        got, = run(fixture(a, b))
        want = sum((Fraction(x.decode()) - Fraction(y.decode()))**2
                   for x, y in zip(a.split(b","), b.split(b",")))
        assert value(got) == want
    # Common powers do not expand either coefficient.
    tiny, = run(fixture(b"0,0", b"1e-1000000,-2e-1000000"))
    assert (tiny["coefficient"], tiny["power"]) == ("5", -2000000)
    try:
        run(fixture(b"1,0", b"1e-1000000,0"))
    except ValueError as e:
        assert "budget" in str(e)
    else:
        raise AssertionError("unbounded expansion")
    print("Variable-length signed decimal arithmetic matched fractions and rejected excess expansion.")
    if args.model:
        data_body(args.model)
        src = args.model.read_bytes()
        rows = run(src)
        oracle = list(expected(src))
        assert len(rows) == len(oracle) == 1340
        for actual, line in zip(rows, oracle):
            fields = list(map(int, line.split()[1:]))
            assert (actual["line"], actual["index"]) == tuple(fields[:2])
            assert value(actual) * 10**36 == fields[2]
            spans = []
            for v in actual["vertices"]:
                spans.append(v["id"])
                spans.extend(i for pair in v["coordinates"] for i in pair)
                assert int(src[slice(*v["reference"])][1:]) == v["id"]
            assert spans == fields[3:]
        print("Variable-length coefficients and ordered endpoint spans matched all 1,340 AC20 segments.")


if __name__ == "__main__":
    main()
