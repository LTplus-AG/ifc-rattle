"""Every byte inside quotes and comments, plus a deeply nested record."""

import subprocess
import sys


def build():
    data = bytearray()
    expected = bytearray()
    for value in range(256):
        raw = bytes([value])
        # Spaces on either side prevent a comment terminator across a join.
        # Two apostrophes stand for one literal apostrophe.
        start = len(data)
        data += b"#1=A(' " + raw.replace(b"'", b"''") + b" ;#99=X(); ',/* "
        data += raw + b" ');#2=B(); */(#7));"
        expected += f"R 1 {start+3} {start+4} {start} {len(data)}\n".encode("ascii")
    start = len(data)
    data += b"#2=Z" + b"(" * 100_000 + b"$" + b")" * 100_000 + b";"
    expected += f"R 2 {start+3} {start+4} {start} {len(data)}\n".encode("ascii")
    return bytes(data), bytes(expected)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 tests/shielding.py SCANNER")
    body, wanted = build()
    run = subprocess.run([sys.argv[1]], input=body, stdout=subprocess.PIPE, check=True, timeout=10)
    if run.stdout != wanted:
        offset = next((i for i, (x, y) in enumerate(zip(run.stdout, wanted)) if x != y),
                      min(len(run.stdout), len(wanted)))
        sys.exit(f"trace differs at output byte {offset}, expected {wanted[offset:offset+50]!r}, "
                 f"got {run.stdout[offset:offset+50]!r}")
    print("All 256 shielded bytes and depth 100,000 passed.")
