"""Check closed aggregate bounds and unique equality classes in //aggcli."""

import argparse
from itertools import product
from pathlib import Path

from layout_protocol import check, reject


def cases():
    # Vary both bounds independently, including reversed bounds. An equality
    # class repeated far from its first occurrence is still a duplicate.
    for width in range(5):
        for values in product((0, 7, 4294967295), repeat=width):
            for low, high, unique in product(range(5), range(5), (0, 1)):
                ok = low <= width <= high and (not unique or len(set(values)) == width)
                fields = (low, high, unique, *values)
                yield (" ".join(map(str, fields)) + "\n").encode("ascii"), ok
    yield b"0 4294967295 1 01 1\n", False
    yield b"0 4294967295 0 01 1\n", True
    yield b"0 4294967295 1 123 12 1 0\n", True
    for row in (
        b"", b"0 1", b"0 1 2", b"0 1 0 ", b" 0 1 1", b"0 1 1  0",
        b"0 -1 1", b"0 4294967296 0", b"0 1 0 4294967296", b"0 1 1 0\r",
    ):
        yield row + b"\n", None
    yield b"0 0 0", None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    exe = parser.parse_args().executable.resolve()
    rows = list(cases())
    check(exe, [])
    check(exe, [(row, ok) for row, ok in rows if ok is not None])
    for row, ok in rows:
        if ok is None:
            reject(exe, b"0 1 0\n" + row)
    print(f"aggregate protocol passed {len(rows)} cases")


if __name__ == "__main__":
    main()
