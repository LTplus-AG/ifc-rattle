"""Independently enumerate the pinned physical lines and audit every ALL result."""
import argparse
from collections import Counter
from decimal import Decimal
from fractions import Fraction
import hashlib
from pathlib import Path
import re
import subprocess

from real_model import SHA256


def exclusions(raw):
    if b"E" in raw.upper():
        yield "exponent"
    elif len(raw.partition(b".")[2]) > 6:
        yield "precision"
    if abs(Decimal(raw.decode())) > 1000:
        yield "range"


def check(binary, model):
    source = model.read_bytes()
    assert hashlib.sha256(source).hexdigest() == SHA256
    points = {}
    for m in re.finditer(rb"^#(\d+)= IFCCARTESIANPOINT\(\(([^)]+)\)\);$", source, re.M):
        points[int(m[1])] = [(v[0], v.start(), v.end()) for v in
                             re.compile(rb"[^,]+").finditer(source, m.start(2), m.end(2))]
    lines = {int(m[1]): list(map(int, re.findall(rb"#(\d+)", m[2])))
             for m in re.finditer(rb"^#(\d+)= IFCPOLYLINE\(\(([^)]+)\)\);$", source, re.M)}
    assert len(points) == 11359 and len(lines) == 355
    result = subprocess.run([binary], input=b"ALL\n" + source, stdout=subprocess.PIPE, timeout=60)
    assert result.returncode == 2
    answers = iter(result.stdout.splitlines(keepends=True))
    counts = Counter()
    for line, ids in lines.items():
        assert len(ids) >= 2
        for index, (a, b) in enumerate(zip(ids, ids[1:])):
            x, y = points[a], points[b]
            assert len(x) == len(y) in (2, 3)
            causes = tuple(sorted({why for raw, _, _ in x + y for why in exclusions(raw)}))
            counts[causes] += 1
            expected = ["U", line, index]
            if not causes:
                d = sum((Fraction(v.decode()) - Fraction(w.decode())) ** 2
                        for (v, _, _), (w, _, _) in zip(x, y)) * 10**12
                assert d.denominator == 1
                expected = ["S", line, index, d.numerator, a, *[i for _, *r in x for i in r],
                            b, *[i for _, *r in y for i in r]]
            actual = next(answers, None)
            assert (" ".join(map(str, expected)) + "\n").encode() == actual, (expected, actual)
    assert next(answers, None) is None
    assert counts == {(): 507, ("precision",): 822, ("exponent", "precision"): 11}, counts
    print("AC20 checked 1,340 segments from 355 polylines. Eligible 507, matched 507, invalid 0.")
    print("833 unsupported. 822 precision only, 11 precision and exponent, 0 range.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    cli.add_argument("model", type=Path)
    args = cli.parse_args()
    check(args.binary, args.model)
