"""Check signed decimal operation dispatch with an independent rational oracle."""
from fractions import Fraction
from itertools import product
import operator
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from arithmetic import arithmetic, scaled


if __name__ == "__main__":
    binary = Path(sys.argv[1])
    numbers = ["0", "-0.00", "12.", "+.75", "-123.000000000000000000001",
               "2.344E-137", "-1e144", "9" * 78, "-0." + "0" * 53 + "7"]
    ops = {"+": operator.add, "-": operator.sub, "*": operator.mul}
    lines, expected = [], []
    for op, a, b in product(ops, numbers, numbers):
        lines.append(f"{op} {a} {b}")
        expected.append(ops[op](Fraction(a), Fraction(b)))
    assert list(map(Fraction, arithmetic(binary, lines))) == expected
    assert list(arithmetic(binary, ["* 2e-999999 -3e-1000000"])) == ["-6E-1999999"]
    print(f"Signed decimal arithmetic matched {len(lines)} rational results and a large symbolic exponent.")

    if len(sys.argv) >= 3:
        scale = Path(sys.argv[2])
        assert list(map(Fraction, scaled(scale, lines))) == expected
        assert list(scaled(scale, ["+ 0 1E-5000000000", "- 5e3000000000 1e3000000001",
                                   "* -20e-3000000000 0.5e-3000000000"])) == [
            "1E-5000000000", "-5E3000000000", "-1E-5999999999"]
        try:
            list(scaled(scale, ["+ 1. 1e-100000000"]))
        except ValueError:
            pass
        else:
            raise AssertionError("accepted excessive expansion")
        print("Scale kernel matched every signed rational and translated exponent case.")
