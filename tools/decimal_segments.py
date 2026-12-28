"""Measure arbitrary finite decimal IFC segments using Rattle coefficient arithmetic.

Python aligns decimal scales, validates provenance against the geometry trace and
writes JSON. The Rattle kernel takes six signed variable-length coefficients.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from typed_graph import DIST, column_values


TOKEN = re.compile(r"([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[Ee]([+-]?[0-9]+))?")


def parts(text):
    match = TOKEN.fullmatch(text)
    if not match:
        raise ValueError("bad coordinate")
    sign, whole, fraction, exp = match.groups()
    fraction = fraction or ""
    if not whole and not fraction:
        raise ValueError("empty mantissa")
    coeff = (whole + fraction).lstrip("0")
    if not coeff:
        return "0", 0
    tail = coeff.rstrip("0")
    return ("-" if sign == "-" else "") + tail, int(exp or "0") - len(fraction) + len(coeff) - len(tail)


def aligned(coordinates, limit):
    entries = [parts(s) for s in coordinates]
    power = min((e for c, e in entries if c != "0"), default=0)
    if any(len(c.lstrip("-")) + e - power > limit for c, e in entries if c != "0"):
        raise ValueError("decimal expansion exceeds --digits budget")
    return " ".join(c + "0" * (e - power) if c != "0" else c for c, e in entries), power


def requests(source, columns, objects, limit):
    trace = subprocess.run([columns], input=source, stdout=subprocess.PIPE, check=True).stdout.splitlines()
    typed = subprocess.run([objects], input=source, stdout=subprocess.PIPE)
    nodes = typed.stdout.splitlines()
    if typed.returncode not in (0, 2) or len(trace) != len(nodes):
        raise ValueError("invalid model or inconsistent traces")
    points, lines = {}, []
    for row, node in zip(trace, nodes):
        tag, ident, *payload = node.split()
        if tag not in (b"P", b"L"):
            continue
        eid, start, stop, _, _, args = column_values(source, row)
        keyword = b"IFCCARTESIANPOINT" if tag == b"P" else b"IFCPOLYLINE"
        if eid != int(ident) or source[start:stop].upper() != keyword or len(args) != 1 or args[0].kind != "list":
            raise ValueError("inconsistent geometry traces")
        members = args[0].data
        if tag == b"P":
            points[eid] = members
            expected = [source[item.start:item.end] for item in members]
        else:
            lines.append((eid, members))
            expected = [str(item.data).encode() for item in members]
        if payload != expected:
            raise ValueError(f"trace disagreement at #{eid}")
    for line, refs in lines:
        for k, (a, b) in enumerate(zip(refs, refs[1:])):
            left, right = points[a.data], points[b.data]
            if len(left) != len(right) or len(left) not in (2, 3):
                raise ValueError("invalid dimensions")
            values = [v.data for pair in zip(left, right) for v in pair]
            if len(values) == 4:
                values += ["0", "0"]
            digits, power = aligned(values, limit)
            vertices = [{"id": ref.data, "reference": [ref.start, ref.end],
                         "coordinates": [[v.start, v.end] for v in coords]}
                        for ref, coords in ((a, left), (b, right))]
            yield digits, {"line": line, "index": k, "vertices": vertices, "power": 2 * power}


def measure(source, columns, objects, kernel, limit=10000):
    pending = list(requests(source, columns, objects, limit))
    data = "".join(line + "\n" for line, _ in pending).encode()
    out = subprocess.run([kernel], input=data, stdout=subprocess.PIPE, check=True).stdout
    rows = out.splitlines(keepends=True)
    if len(rows) != len(pending):
        raise ValueError("incomplete arithmetic response")
    answers = []
    for (_, meta), row in zip(pending, rows):
        if not re.fullmatch(rb"(0|[1-9][0-9]*)\n", row):
            raise ValueError("invalid coefficient")
        answers.append({**meta, "coefficient": row[:-1].decode()})
    return answers


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--columns", type=Path, default=DIST / "ifc-columns")
    cli.add_argument("--objects", type=Path, default=DIST / "ifc-objects")
    cli.add_argument("--kernel", type=Path, default=DIST / "ifc-decimal")
    cli.add_argument("--digits", type=int, default=10000)
    args = cli.parse_args()
    try:
        for row in measure(args.model.read_bytes(), args.columns, args.objects, args.kernel, args.digits):
            print(json.dumps(row))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
