"""Exercise the exact ASCII batch protocol of //layoutcli:layoutcli."""

import argparse
from itertools import product
from pathlib import Path
import subprocess
import re


def cases():
    # Cross all lengths, including empty and unequal lengths, and include
    # one invalid code to test its interaction with every legal slot type.
    words = [bytes(p) for n in range(4) for p in product(b"0123", repeat=n)]
    permitted = {b"00", b"10", b"11", b"22"}
    for slots, args in product(words, repeat=2):
        ok = len(slots) == len(args) and all(
            bytes(pair) in permitted for pair in zip(slots, args)
        )
        yield slots + b" " + args + b"\n", ok

    # Every unknown byte, including NUL, non-ASCII, and an extra separator.
    for code in range(256):
        if code not in b"012\n":
            b = bytes([code])
            yield b + b" 0\n", False
            yield b"0 " + b + b"\n", False

    for row in (b"\n", b"00\n", b"0\t0\n", b"0 0\r\n", b"0 0 0\n", b"  \n"):
        yield row, False
    yield b"012 002\n", True
    yield b"1" * 4096 + b" " + b"0" * 4096 + b"\n", True
    yield b"1" * 4096 + b" " + b"0" * 4095 + b"2\n", False
    yield b"2 2", False  # Unterminated final row.


def check(exe, rows):
    source = b"".join(row for row, _ in rows)
    expected = b"".join(b"0\n" if ok else b"1\n" for _, ok in rows)
    actual = subprocess.run(
        [exe], input=source, stdout=subprocess.PIPE, check=True, timeout=30
    ).stdout
    if actual != expected:
        for i, (row, _) in enumerate(rows):
            offset = i * 2
            want, got = expected[offset:offset + 2], actual[offset:offset + 2]
            if got != want:
                raise AssertionError(f"row {i}: {row[:80]!r} expected {want!r}, got {got!r}")
        raise AssertionError(f"unexpected output suffix {actual[len(expected):][:80]!r}")


def reject(exe, data):
    result = subprocess.run([exe], input=data, capture_output=True, timeout=10)
    assert result.returncode == 2 and not result.stdout, (data[:80], result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    exe = parser.parse_args().executable.resolve()
    rows = list(cases())
    check(exe, [])
    valid = [(row, ok) for row, ok in rows if re.fullmatch(rb"[012]* [012]*\n", row)]
    check(exe, valid)
    bad = [row for row, _ in rows if not re.fullmatch(rb"[012]* [012]*\n", row)]
    for row in bad:
        reject(exe, b"0 0\n" + row)
    print(f"layout protocol passed {len(rows)} cases and both EOF boundaries")


if __name__ == "__main__":
    main()
