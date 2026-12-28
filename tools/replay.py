"""Recompute one successful local segment claim from the file and parser trace.

This checks the queried rows, order, offsets and exact arithmetic. The Rattle
file parser supplies the row table. No geometry executable or schema is used.
"""
import argparse
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import re
import subprocess
import sys

from typed_graph import DIST, values


def replay(source, line, index, claim, parser):
    if not (0 <= line <= 0xffffffff and 0 <= index <= 0xffffffff):
        raise ValueError("invalid query")
    rows = {}
    trace = subprocess.run([parser], input=source, stdout=subprocess.PIPE, check=True).stdout
    for row in trace.splitlines():
        fields = row.split()
        if len(fields) != 6 or fields[0] != b"R":
            raise ValueError("file parse failed")
        ident, k, h, _, end = map(int, fields[1:])
        if ident in rows:
            raise ValueError("ambiguous ID")
        rows[ident] = source[k:h].upper(), h, end - 1

    def members(ident, kind, item):
        if ident not in rows or rows[ident][0] != kind:
            raise ValueError(f"wrong or absent target #{ident}")
        _, start, stop = rows[ident]
        args = values(source, start, stop)
        if len(args) != 1 or args[0].kind != "list" or any(v.kind != item for v in args[0].data):
            raise ValueError(f"invalid arguments at #{ident}")
        return args[0].data

    targets = members(line, b"IFCPOLYLINE", "ref")
    if index + 1 >= len(targets):
        raise ValueError("segment out of range")
    wide = claim.startswith(b"X ")
    points, spans = [], []
    for ref in targets[index:index + 2]:
        coords = members(ref.data, b"IFCCARTESIANPOINT", "number")
        if len(coords) not in (2, 3):
            raise ValueError("invalid dimension")
        spans.append(ref.data)
        xyz = []
        for v in coords:
            if wide:
                if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE]-[0-9])?", v.data):
                    raise ValueError("unsupported coordinate spelling")
                if Decimal(v.data).as_tuple().exponent < -18:
                    raise ValueError("too many decimal places")
            elif not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]{0,6})?|\.[0-9]{1,6})", v.data):
                raise ValueError("unsupported coordinate spelling")
            x = Fraction(Decimal(v.data))
            if abs(x) > 1000:
                raise ValueError("coordinate outside profile")
            xyz.append(x)
            spans.extend((v.start, v.end))
        points.append(xyz)
    a, b = points
    if len(a) != len(b):
        raise ValueError("mixed dimensions")
    squared = sum((x - y) ** 2 for x, y in zip(a, b))
    numerator = squared * (10**36 if wide else 10**12)
    if wide and numerator >= 2**128:
        raise ValueError("squared length exceeds numerator range")
    expected = ["X" if wide else "S", line, index, numerator, *spans]
    if claim != (" ".join(map(str, expected)) + "\n").encode("ascii"):
        raise ValueError("claim disagrees with ordered source endpoints, coordinate spans or distance")
    return squared


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument("id", type=int)
    cli.add_argument("index", type=int)
    cli.add_argument("--parser", type=Path, default=DIST / "ifc-parse")
    args = cli.parse_args()
    try:
        answer = replay(args.file.read_bytes(), args.id, args.index, sys.stdin.buffer.read(), args.parser)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
    print(f"Matched ordered endpoints and spans for #{args.id}[{args.index}]. Squared length = {answer}.")


if __name__ == "__main__":
    main()
