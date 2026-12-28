"""Independent truth tables, nested composition and failure modes of //logiccli."""
import argparse
from itertools import product
from pathlib import Path
import subprocess


# Each table is row-major in the order FALSE, UNKNOWN, TRUE.
TRUTHS = "FUT"
TABLES = {"&": "FFFFUUFUT", "|": "FUTUUTTTT", "^": "FUTUUUTUF"}


def formulae():
    leaves = [(x, x) for x in TRUTHS]
    unary = [("!" + x, v) for x, v in zip(TRUTHS, "TUF")]

    def binary(items):
        for (x, a), (y, b) in product(items, repeat=2):
            for op, table in TABLES.items():
                yield op + x + y, table[3 * TRUTHS.index(a) + TRUTHS.index(b)]

    small = leaves + unary + list(binary(leaves))
    yield from small
    yield from binary(small)
    for word, value in small:
        yield "!" + word, {"T": "F", "F": "T", "U": "U"}[value]
    yield "!" * 128 + "F", "F"
    yield "&T" * 128 + "U", "U"
    yield "|" * 128 + "F" * 128 + "U", "U"


def check(binary):
    def run(request, status=0):
        result = subprocess.run([binary], input=request, stdout=subprocess.PIPE, timeout=15)
        assert result.returncode == status, (request[:80], result.returncode)
        return result.stdout

    cases = list(formulae())
    request = "".join(word + "\n" for word, _ in cases).encode()
    expected = "".join(v + "\n" for _, v in cases).encode()
    assert run(request) == expected
    assert run(b"") == b""
    rejected = [b"\n", b"F", b"F\r\n", b"FF\n", b" F\n", b"!\n", b"&F\n", b"|TX\n",
                b"&FTT\n", b"^F!\n", b"TU\n", b"!\x00\n", b"\xff\n", b"u\n",
                b"!" * 129 + b"T\n", b"|T" * 129 + b"T\n", b"&" * 129 + b"F" * 130 + b"\n"]
    for bad in rejected:
        assert run(b"T\n|UF\n" + bad, 1) == b"", bad
    print(f"EXPRESS LOGICAL matched {len(cases):,} table and composition cases, "
          f"including depth 128. Rejected {len(rejected)} malformed batches.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    check(cli.parse_args().binary)
