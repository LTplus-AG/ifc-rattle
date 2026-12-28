"""Exercise the linked natural-number adapter against independent exact results."""
import argparse
from pathlib import Path
import random
import subprocess


def cases():
    yield "+ 000 0", "0"
    yield "- 00008 00000008", "0"
    yield "* 0 00001", "0"
    yield "+ 0001 0999", "1000"
    # No conversion of large decimal strings to Python integers is needed.
    width = 10000
    nines = "9" * width
    power = "1" + "0" * width
    yield f"+ {nines} 1", power
    yield f"- {power} 1", nines
    yield f"- 1 {power}", "-" + nines
    yield f"* {nines} 9", "8" + nines[:-1] + "1"
    yield f"* 9 {nines}", "8" + nines[:-1] + "1"
    for x, y, le, lt in (
        ("000", "0", "1", "0"),
        ("000123", "123", "1", "0"),
        ("00099", "100", "1", "1"),
        (power, nines, "0", "0"),
        (nines, power, "1", "1"),
    ):
        yield f"L {x} {y}", le
        yield f"T {x} {y}", lt

    rng = random.Random(7341)
    for left, right in [(1, 1), (32, 64), (127, 255), (256, 2048), (2048, 4096)]:
        for _ in range(4):
            x, y = rng.getrandbits(left), rng.getrandbits(right)
            yield f"+ {x} {y}", str(x + y)
            yield f"- {x} {y}", str(x - y)
            yield f"- {y} {x}", str(y - x)
            yield f"* {x} {y}", str(x * y)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    args = cli.parse_args()
    rows, expected = zip(*cases())
    data = ("\n".join(rows) + "\n").encode()
    result = subprocess.run([args.binary], input=data, capture_output=True, timeout=120, check=True)
    actual = result.stdout.decode("ascii").splitlines()
    assert len(actual) == len(expected), (len(actual), len(expected))
    for i, (found, want) in enumerate(zip(actual, expected)):
        assert found == want, (i, rows[i][:80], found[:80], want[:80])
    for bad in (b"? 1 2", b"* 1", b"+ 1 2x", b"+ 12 -34", b"- 1 .5", b"\n"):
        result = subprocess.run([args.binary], input=b"+ 7 8\n" + bad, capture_output=True, timeout=10)
        assert result.returncode == 1 and not result.stdout, bad
    print(f"{len(expected)} exact results including 10,000-digit carries, borrows and products. Six malformed batches rejected.")


if __name__ == "__main__":
    main()
