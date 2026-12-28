"""Exercise the original decimal token pipeline independently of extracted scales."""
from fractions import Fraction
from itertools import product
import operator
from pathlib import Path
import random
import subprocess
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from arithmetic import scaled


def check(binary):
    def run(data, status=0):
        result = subprocess.run([binary], input=data, stdout=subprocess.PIPE, timeout=30)
        assert result.returncode == status, (result.returncode, data[:100])
        return result.stdout

    # The Python path must not decompose, normalize or select scales.
    with patch("arithmetic.subprocess.run") as invoke:
        invoke.return_value = subprocess.CompletedProcess([], 0, stdout=b"1\n")
        assert list(scaled(binary, ["+ +0001.00E+00 -.0"], 7)) == ["1"]
        assert invoke.call_args.kwargs["input"] == b"D 7 + +0001.00E+00 -.0\n"
        for malformed in (b"", b"0\n0\n", b"-0\n", b"10\n", b"1E-0\n", b"1E+1\n", b"01\n", b"1"):
            invoke.return_value.stdout = malformed
            try:
                list(scaled(binary, ["+ 1 0"]))
            except ValueError:
                continue
            raise AssertionError(f"noncanonical wire response {malformed!r}")

    vectors = ["+000.0", "-.0e-10", "-0.E+5", "+.1e-003", "23.0", "1", "00100.00E-0",
               "-9.99e+015", "0.050000", "-1200", "7e-109", "2.000000000000000009"]
    ops = {"+": operator.add, "-": operator.sub, "*": operator.mul}
    cases = list(product(ops, vectors, vectors))
    rng = random.Random(71248)

    def token():
        return f"{rng.choice(['+', '-', ''])}{rng.randrange(10**45)}.{rng.randrange(10**15)}e{rng.randint(-100, 100):+d}"

    for _ in range(123):
        cases.append((rng.choice(tuple(ops)), token(), token()))
    expected = [ops[op](Fraction(a), Fraction(b)) for op, a, b in cases]
    actual = list(scaled(binary, (" ".join(row) for row in cases)))
    assert list(map(Fraction, actual)) == expected

    # Avoid Python's integer conversion limit and constructing powers of ten.
    huge = "9" * 5000
    next_power = "1" + "0" * 5000
    symbolic = [
        (f"+ .9e{next_power} 1e{huge}", f"1E{next_power}"),
        (f"+ 1e-{next_power} 1e-{huge}", f"11E-{next_power}"),
        (f"- -0e{huge} 10.e-{next_power}", f"-1E-{huge}"),
        (f"* -2e-{next_power} 5e{huge}", "-1"),
        (f"* +2e-{huge} -.50e{huge}", "-1"),
        (f"- .10e{next_power} 1.0e{huge}", "0"),
        (f"* 100e{huge} -0e-{next_power}", "0"),
    ]
    assert list(scaled(binary, [row for row, _ in symbolic])) == [answer for _, answer in symbolic]
    assert run(b"D 2 + 1e1 1\nD 1 - 000.010 +0.01\nD 2 * 99 99\n") == b"11\n0\n9801\n"
    assert run(b"A 1 1 1 0\nD 3 - 0 -10\n+ 1 0 1 0\n") == b"11 0\n1E1\n2\n"
    assert run(b"D 10001 - 1e10000 1\n") == b"9" * 10000 + b"\n"
    invalid = [
        "D 1 + 1e1 1", "D 1000002 + 1e1000001 1", "D 1 * 11 1", "D 2 + 00.1 12.",
        "D 1 + -0 1.1", "D 0 + 1 0", "D 18446744073709551616 + 1 0",
        f"D 10000 + 1e{huge} 1", f"D 10 - 1e-{huge} 1",
        "D 2 * 1e- 1", "D 3 + . 0", "D 3 + 1_0 1", "D 2 + 1  0", "D 2 + 1 1 ",
        "D 3 + 2.4.5 0", "D 3 + 1 --2", "D 1 / 1 2", "D -1 * 1 1", "D 9 - 1 0\r",
    ]
    for row in invalid:
        assert run(b"D 2 + 1 1\n" + row.encode() + b"\n", 1) == b""
    assert run(b"D 1 + 1 0", 1) == b""
    print(f"Raw decimal pipeline matched {len(cases)} rational and {len(symbolic)} huge-power cases, "
          f"including 5,000-digit exponents. Rejected {len(invalid)+1} malformed or excessive requests.")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
