"""Compare homogeneous frame products and their action with unbounded integers."""
import argparse
from pathlib import Path
import random
import subprocess


def line(row):
    return (" ".join(map(str, row)) + "\n").encode("ascii")


def act(matrix, p):
    return [sum(a * b for a, b in zip(matrix[i:i+4], p)) for i in (0, 4, 8)]


def check(binary):
    rng = random.Random(63790)
    x, y = -(1 << 31), (1 << 31) - 1
    lo, hi = -(1 << 63), (1 << 63) - 1
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
    outer = [0, -1, 0, 10, 1, 0, 0, 20, 0, 0, 1, 30]
    inner = [1, 0, 0, 2, 0, 1, 0, 3, 0, 0, 1, 4]
    requests = [outer + inner + [1], inner + outer + [1], identity + identity + [1],
                [x] * 12 + [lo] * 13, [y] * 12 + [hi] * 13,
                [x, y] * 6 + [hi, lo] * 6 + [0], outer + inner + [-1]]
    for _ in range(1000):
        requests.append([rng.randint(x, y) for _ in range(12)] +
                        [rng.randint(lo, hi) for _ in range(13)])
    batch = b"".join(map(line, requests))
    raw = subprocess.run([binary], input=batch, stdout=subprocess.PIPE, check=True).stdout
    rows = raw.splitlines(keepends=True)
    assert len(rows) == len(requests)
    for data, result in zip(requests, rows):
        a, b, w = data[:12], data[12:24], data[24]
        full = b + [0, 0, 0, w]
        expected = [sum(a[4 * i + k] * full[4 * k + j] for k in range(4))
                    for i in range(3) for j in range(4)]
        assert line(expected) == result
        point = [rng.randint(-10**40, 10**40) for _ in range(4)]
        assert act(expected, point) == act(a, act(b, point) + [w * point[-1]])
    assert list(map(int, rows[0].split()))[3::4] == [7, 22, 34]
    assert rows[0] != rows[1]
    assert list(map(int, rows[3].split()))[3] == 1 << 96
    assert not subprocess.run([binary], input=b"", stdout=subprocess.PIPE, check=True).stdout

    valid = line(requests[0])
    bad = [b"\n", valid[:-1], b" " + valid, valid.replace(b" ", b"  ", 1),
           valid.replace(b" ", b"\t", 1), valid.replace(b"0 ", b"- ", 1),
           line(requests[0][:-1]), line(requests[0] + [1]),
           line([x-1] + [0] * 24), line([0] * 11 + [y+1] + [0] * 13),
           line([0] * 12 + [lo-1] + [0] * 12), line([0] * 24 + [hi+1])]
    for malformed in bad:
        # An invalid trailing request must also suppress earlier answers.
        proc = subprocess.run([binary], input=valid + malformed, stdout=subprocess.PIPE)
        assert proc.returncode == 1 and not proc.stdout
    print(f"Composed {len(requests):,} frame pairs, checked their action and rejected {len(bad)} invalid batches.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    check(cli.parse_args().binary)
