"""Compare scanner output with the line layout of one pinned IFC4 export."""

import argparse
import hashlib
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys


SHA256 = "ea6f04eaf92fac4d7ad0038bc3d2dfea4c094dd3f516ecc33c50bf1835ca108d"
DATA_START, DATA_END = 1966, 2526517
ROW = re.compile(rb"#([0-9]+)= ([A-Z][A-Z0-9_]*)\(.*\);\n")


def data_body(path):
    source = path.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    if digest != SHA256:
        raise ValueError(f"expected AC20-FZK-Haus.ifc SHA-256 {SHA256}, got {digest}")
    return source[DATA_START:DATA_END]


def compare(body, stdout):
    # The pinned export has an initial LF and one complete record per line.
    # Use physical lines alone for boundaries, independent of argument framing.
    if not body.startswith(b"\n"):
        raise ValueError("expected LF after DATA;")
    actual = BytesIO(stdout)
    keywords = set()
    pos = 1
    count = 0
    while pos < len(body):
        row = ROW.match(body, pos)
        if not row:
            raise ValueError(f"unexpected fixture layout at DATA byte {pos}")
        count += 1
        keywords.add(row[2])
        start, end = row.span(2)
        want = f"R {int(row[1])} {start} {end} {pos} {row.end() - 1}\n".encode("ascii")
        got = actual.readline(128)
        if got != want:
            raise ValueError(f"record {count} ({row[2].decode()}): expected {want!r}, got {got!r}")
        pos = row.end()

    if (count, len(keywords)) != (44249, 115):
        raise ValueError(f"unexpected fixture counts: {count} records, {len(keywords)} keywords")
    extra = actual.read(128)
    if extra:
        raise ValueError(f"extra scanner output after record {count}: {extra!r}")
    print(f"AC20-FZK-Haus.ifc passed: {count} records, {len(keywords)} keywords, {len(body)} DATA bytes.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- SCANNER [ARGS...]")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("supply -- SCANNER [ARGS...]")
    try:
        body = data_body(args.model)
        result = subprocess.run(command, input=body, capture_output=True, timeout=60)
        if result.returncode:
            raise ValueError(f"scanner exited {result.returncode}, stderr {result.stderr[:400]!r}")
        compare(body, result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
