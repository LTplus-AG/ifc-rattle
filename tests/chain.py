"""Independent checks of the ordered homogeneous chain and its narrowing boundary."""
import argparse
from pathlib import Path
import random
import subprocess


I = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
LO, HI = -(1 << 31), (1 << 31) - 1


def request(steps):
    return b"C " + b"".join(str(n).encode() + b" " for step in steps for n in step) + b"\n"


def line(values):
    return (" ".join(map(str, values)) + "\n").encode()


def act(m, p):
    return tuple(sum(x * y for x, y in zip(m[i:i+4], p)) for i in (0, 4, 8)) + (p[3],)


def sequential(steps, p):
    for m in steps:
        p = act(m, p)
    return p


def expected(steps):
    # Reconstruct the matrix from its action on the four homogeneous basis vectors.
    columns = [sequential(steps, tuple(int(i == j) for i in range(4))) for j in range(4)]
    return tuple(col[i] for i in range(3) for col in columns)


def scalar(n, t=0):
    return (n, 0, 0, t, 0, n, 0, t, 0, 0, n, t)


def check(binary):
    rng = random.Random(849103)
    child = (1, 0, 0, 2, 0, 1, 0, 3, 0, 0, 1, 4)
    parent = (0, -1, 0, 10, 1, 0, 0, 20, 0, 0, 1, 30)
    big = scalar(1 << 30)
    # Translation after two steps is 2^62. Separate the positive and negative
    # boundaries using the third step. The final matrix may exceed both bounds.
    edge = [scalar(0, LO), scalar(LO)]
    cases = [[], [child], [child, parent], [parent, child], [child] * 4096,
             [(LO, HI) * 6], [big] * 3, edge + [scalar(-2), I],
             edge + [scalar(2, -1), I], edge + [scalar(-2, -1)], edge + [scalar(2)]]
    for _ in range(512):
        cases.append([tuple(rng.randint(-8, 8) for _ in range(12))
                      for _ in range(rng.randrange(1, 13))])
    # Join two planes with common linear parts and independent translations.
    # Unbounded source translations can greatly exceed i32 after reconstruction.
    offset = len(cases)
    base = 10**9
    for _ in range(40):
        left = [tuple(rng.randint(-5, 5) for _ in range(12)) for _ in range(6)]
        right = [tuple(rng.randint(-base, base) if i % 4 == 3 else x
                       for i, x in enumerate(frame)) for frame in left]
        cases.extend((left, right))
    data = b"".join(request(steps) for steps in cases)
    pair = line(parent + child + (1,))
    raw = subprocess.run([binary], input=pair + data + pair, capture_output=True, check=True).stdout
    rows = raw.splitlines(keepends=True)
    assert len(rows) == len(cases) + 2 and rows[0] == rows[-1] == rows[3]
    assert rows[3] != rows[4]
    for index, (steps, row) in enumerate(zip(cases, rows[1:-1])):
        matrix = expected(steps)
        assert row == line(matrix), (index, matrix, row)
        p = tuple(rng.randint(-10**40, 10**40) for _ in range(3)) + (rng.choice([0, 1, -3]),)
        assert act(matrix, p) == sequential(steps, p)
    def reconstruct(a, b):
        return tuple(x + base * y if j % 4 == 3 else x
                     for j, (x, y) in enumerate(zip(a, b)))

    for i in range(offset, len(cases), 2):
        joined = [reconstruct(a, b) for a, b in zip(cases[i], cases[i+1])]
        actual = reconstruct(map(int, rows[i+1].split()), map(int, rows[i+2].split()))
        assert actual == expected(joined)
    assert expected(cases[2])[3::4] == (7, 22, 34)
    assert expected(cases[6])[0] == 1 << 90
    assert [expected(case)[3] for case in cases[7:11]] == [
        -(1 << 63), (1 << 63) - 1, -(1 << 63) - 1, 1 << 63]

    good = request([child])
    bad = [b"C", b"C\n", b"C ", b"C  \n", b"C \r\n", b"C \t\n", b"C 1 \n",
           good[:-1], good[:-2] + b"\n", good.replace(b" 1 ", b"  1 ", 1),
           request([I[:-1]]), request([I + (0,)]), request([(LO - 1,) + I[1:]]),
           request([I[:-1] + (HI + 1,)]), request([big] * 3 + [I]),
           request(cases[9] + [I]), request(cases[10] + [I])]
    # Each of the 12 possible overflowing positions must cause a refusal,
    # even when the following zero frame would erase the offending entry.
    for i in range(12):
        first = tuple((1 << 30) if j == i else 0 for j in range(12))
        bad.append(request([first, big, big, scalar(0)]))
    for malformed in bad:
        proc = subprocess.run([binary], input=good + pair + malformed, capture_output=True)
        assert proc.returncode == 1 and not proc.stdout, (malformed, proc.returncode, proc.stdout)
    print(f"Checked {len(cases)} affine chains through depth 4096 and {len(bad)} atomic refusals.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    check(parser.parse_args().binary)
