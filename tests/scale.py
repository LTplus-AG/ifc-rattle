"""Exercise shifted signed coefficients independently of Python decimal adapters."""
from fractions import Fraction
from itertools import product
from operator import add, mul, sub
from pathlib import Path
import random
import subprocess
import sys


def check(binary):
    def run(src, status=0):
        result = subprocess.run([binary], input=src, stdout=subprocess.PIPE, timeout=30)
        assert result.returncode == status, (result.returncode, src[:100])
        return result.stdout

    operations = {"+": add, "-": sub, "*": mul}
    rows, expected = [], []

    def case(op, a, x, b, y):
        rows.append(f"{op} {a} {x} {b} {y}\n")
        answer = operations[op](int(a) * 10**x, int(b) * 10**y)
        expected.append(f"{answer}\n")

    numbers = ["-000", "0", "1", "-1", "-0000010", "100", "9" * 32, "-" + "9" * 120]
    for op, a, b in product(operations, numbers, numbers):
        case(op, a, 0, b, 0)
        if op != "*":
            for x, y in ((0, 1), (1, 0), (33, 5), (99, 99)):
                case(op, a, x, b, y)
    rng = random.Random(325971)
    for _ in range(120):
        op = rng.choice(tuple(operations))
        a = rng.randrange(-10**70, 10**70)
        b = rng.randrange(-10**80, 10**80)
        case(op, a, 0 if op == "*" else rng.randrange(130),
             b, 0 if op == "*" else rng.randrange(130))
    assert run("".join(rows).encode()) == "".join(expected).encode()
    # Avoid both Python's integer string limit and any shared conversion path.
    assert run(b"- 1 10000 1 0\n") == b"9" * 10000 + b"\n"
    assert run(b"+ -1 0 1 10000\n") == b"9" * 10000 + b"\n"
    assert run(b"+ -1 0 -" + b"9" * 10000 + b" 0\n") == b"-1" + b"0" * 10000 + b"\n"
    # Check both the selected grid and the represented signed decimal.
    more, oracle = [], []
    for op, a, b in product(operations, numbers, numbers):
        x, y = rng.randrange(-90, 91), rng.randrange(-90, 91)
        letter = {"+": "A", "-": "S", "*": "M"}[op]
        more.append(f"{letter} {a} {x} {b} {y}\n")
        val = operations[op](int(a) * Fraction(10)**x, int(b) * Fraction(10)**y)
        e = x + y if op == "*" else min(x, y)
        coeff = val / Fraction(10)**e
        assert coeff.denominator == 1
        oracle.append(f"{coeff.numerator} {e}\n")
    assert run("".join(more).encode()) == "".join(oracle).encode()
    assert run(b"A 7 -2147483648 4 -2147483646\nS -1 2147483647 -10 2147483646\n"
               b"M -2 -2147483648 3 -2147483648\nM -3 2147483647 2 2147483647\n"
               b"A -0 10 -0 -20\nM 0 10 -1 7\n+ 2 1 -1 0\n") == (
               b"407 -2147483648\n0 2147483646\n-6 -4294967296\n-6 4294967294\n"
               b"0 -20\n0 17\n19\n")
    assert run(b"") == b""
    # Keep the boundary requests and response tiny. A zero operand still
    # requires exact alignment at the chosen common exponent.
    assert run(b"A 0 2147483647 1 2146483647\nS 3 -2147483648 0 -2146483648\n"
               b"+ 0 1000000 -1 0\n") == b"1 2146483647\n3 -2147483648\n-1\n"
    bad = (b"S 0 2147483647 1 2146483646\n", b"S 1 -2147483648 0 -2146483647\n",
           b"A 1 -2147483648 1 2147483647\n", b"A 1 0 0 1000001\n", b"A -1 2147483647 -3 -2147483648\n",
           b"M 1 2147483648 -1 2147483647\n", b"S 3 -2147483649 2 -2147483648\n",
           b"M 1 - 1 0\n", b"+", b"~ 1 0 1 0\n", b"* 1 1 3 0\n", b"+ - 0 1 0\n", b"+ 3 -1 4 0\n",
           b"+ 0 0 +2 0\n", b"- 1 0 2 1000001\n", b"+ 1 0 2 0", b"+ 1  2 0\n",
           b"- 4 0 5 0\r\n", b"+ 1 9999999999999999999999999999999999999999 1 0\n")
    for suffix in bad:
        assert run(b"+ 1 0 2 0\n" + suffix, 1) == b""
    print(f"Signed scale alignment matched {len(rows)} shifted and {len(more)} exponent cases and three long carries/borrows. "
          f"Rejected all {len(bad)} malformed batches.")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
