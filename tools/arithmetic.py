"""Exact signed finite decimals using Rattle natural-number operations.

Input lines contain a leading operator, then two operands separated by spaces.
The result uses a decimal coefficient and base-ten exponent.
"""
import argparse
from pathlib import Path
import re
import subprocess
import sys

from decimal_segments import aligned, parts
from typed_graph import DIST


def arithmetic(binary, lines, limit=10000):
    operations, metadata = [], []
    for line in lines:
        op, left, right = line.split()
        if op == "*":
            a, x = parts(left)
            b, y = parts(right)
            exponent = x + y
            if max(len(a.lstrip("-")), len(b.lstrip("-"))) > limit:
                raise ValueError("product exceeds input budget")
            negative = a.startswith("-") != b.startswith("-")
        elif op in ("+", "-"):
            pair, exponent = aligned([left, right], limit)
            a, b = pair.split()
            negative = a.startswith("-")
            op = "-" if negative != (b.startswith("-") ^ (op == "-")) else "+"
        else:
            raise ValueError("operator must be +, - or *")
        operations.append(f"{op} {a.lstrip('-')} {b.lstrip('-')}\n")
        metadata.append((negative, exponent))
    result = subprocess.run([binary], input="".join(operations).encode(), stdout=subprocess.PIPE, check=True)
    coeffs = result.stdout.splitlines(keepends=True)
    if len(coeffs) != len(metadata):
        raise ValueError("incomplete arithmetic response")
    for raw, (neg, power) in zip(coeffs, metadata):
        if not re.fullmatch(rb"(?:0|-?[1-9][0-9]*)\n", raw):
            raise ValueError("malformed coefficient")
        if raw == b"0\n":
            yield "0"
            continue
        negative = neg != raw.startswith(b"-")
        coeff = raw[:-1].lstrip(b"-").decode()
        significant = coeff.rstrip("0")
        exp = power + len(coeff) - len(significant)
        yield ("-" if negative else "") + significant + (f"E{exp}" if exp else "")


def scaled(binary, lines, limit=10000):
    """Forward verbatim operands to the raw-token adapter without evaluating them."""
    requests = []
    for line in lines:
        op, left, right = line.split()
        if op not in ("+", "-", "*"):
            raise ValueError("operator must be +, - or *")
        requests.append(f"D {limit} {op} {left} {right}\n")
    out = subprocess.run([binary], input="".join(requests).encode("ascii"), stdout=subprocess.PIPE)
    if out.returncode == 1:
        raise ValueError("invalid decimal request or expansion exceeds input budget")
    out.check_returncode()
    rows = out.stdout.splitlines(keepends=True)
    if len(rows) != len(requests):
        raise ValueError("incomplete scale response")
    for row in rows:
        if not re.fullmatch(rb"(?:0|-?[1-9](?:[0-9]*[1-9])?(?:E-?[1-9][0-9]*)?)\n", row):
            raise ValueError("noncanonical decimal result")
        yield row[:-1].decode("ascii")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    backend = cli.add_mutually_exclusive_group()
    backend.add_argument("--big", type=Path)
    backend.add_argument("--scale", type=Path, default=DIST / "ifc-scale")
    cli.add_argument("--digits", type=int, default=10000)
    args = cli.parse_args()
    try:
        evaluate = arithmetic if args.big else scaled
        for number in evaluate(args.big or args.scale, sys.stdin, args.digits):
            print(number)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
