"""Construct whole-file traces from grammar fragments and inject one known fault."""

import argparse
from pathlib import Path
import random
import sys

from conformance import compare
from parser import build, DATA, OPEN
from unsupported import unsupported


FAULTS = (
    b"1,,2", b"3.4E-", b".A B.", b'"1"', b'"2"', b'"3"', b'"0G0"',
    b"X(1,2)", b"X(/**/)", b"#4294967296", b"(#,2)", b"#1/**/7",
    b"1.0.1", b"($,)", b".3E+", b"'a' 'b'",
)


def gap(rng):
    return rng.choice((b"", b" ", b"\n\t", b"/**/", b"/* ' ); #3=D(); DATA; */", b"\r\n"))


def literal(rng):
    raw = rng.choice((b"O'Neil", b"''", b"B\xc3\xbcro", b"\\X2\\00E4\\X0\\"))
    raw += b"; /* #99=H(); */ ENDSEC;DATA; (,'"
    return b"'" + raw.replace(b"'", b"''") + b"'"


def group(rng, *values):
    content = (gap(rng) + b"," + gap(rng)).join(values)
    return b"(" + gap(rng) + content + gap(rng) + b")"


def nest(rng, leaf, depth):
    # Each step takes exactly one supplied value, preserving any syntax fault.
    for _ in range(depth):
        if rng.randrange(2):
            leaf = rng.choice((b"TYPE_A", b"v2")) + gap(rng) + group(rng, leaf)
        else:
            leaf = group(rng, b".U.", leaf, group(rng, b"#7", b"$"))
    return leaf


def records(rng):
    shared = rng.choice((0, 7, 4294967295, rng.getrandbits(32)))
    for identifier in (shared, rng.getrandbits(32), shared):
        yield gap(rng)
        digits = b"0" * rng.randrange(4) + str(identifier).encode("ascii")
        lead = b"#" + digits + gap(rng) + b"=" + gap(rng)
        key = rng.choice((b"Part_3", b"IFCWALL", b"z"))
        number = rng.choice((b"-.50e-1", b"+1.E+20", b"4e-6", b"0.", b"-123"))
        bits = rng.choice((b'"0"', b'"0ff"', b'"1aE"', b'"2c"', b'"38"'))
        values = [literal(rng), number, bits, b"#" + digits, b"*", b".A_2.", group(rng)]
        rng.shuffle(values)
        tree = nest(rng, group(rng, *values), rng.randint(2, 10))
        yield identifier, lead, key, gap(rng) + group(rng, tree, number) + gap(rng) + b";"
    yield gap(rng)


def examples(rng, index):
    prefix = rng.choice((b"", b"\xef\xbb\xbf")) + OPEN + gap(rng)
    description = group(rng, group(rng, literal(rng)), b"'2;1'")
    head = prefix + b"FILE_DESCRIPTION" + gap(rng)
    tail = (b";" + gap(rng) + b"FILE_NAME" +
            group(rng, literal(rng), b"'2026-01-01T00:00:00'", b"('A')", b"('B')",
                  b"'writer'", b"'system'", b"''") + b";" + gap(rng) +
            b"FILE_SCHEMA" + group(rng, group(rng, rng.choice((b"'IFC4'", b"'IFC2X3'")))) +
            b";" + gap(rng) + DATA)
    header = head + description + tail
    parts = list(records(rng))
    yield "valid", build(*parts, prefix=header)

    # Each fault is balanced and survives the framing-only scanner. A DATA
    # failure keeps all three earlier records and suppresses the next one.
    fault = FAULTS[index % len(FAULTS)]
    invalid = group(rng, literal(rng), nest(rng, fault, index % 6), b"$")
    yield "data", build(*parts, prefix=header, bad=b"#8=FAILED" + invalid + b";")

    # A bad header invalidates the envelope before any records can be emitted.
    source, _ = build(*parts, prefix=head + invalid + tail)
    yield "header", (source, ["E 0"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--seed", type=int, default=20261227)
    parser.add_argument("--rounds", type=int, default=32)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    rng = random.Random(args.seed)
    index = rounds = 0
    # A round with an unsupported file is checked too, but doesn't count.
    while rounds < args.rounds:
        files = list(examples(rng, index))
        for name, (source, expected) in files:
            error = compare([args.executable.absolute()], source, expected)
            if error:
                sys.exit(f"seed {args.seed}, round {index}, {name}: {error}\ninput {source!r}")
        index += 1
        rounds += not any(unsupported(source) for _, (source, _) in files)
    print(f"Seed {args.seed}: {3 * args.rounds} whole files matched, "
          f"{args.rounds} each valid, invalid DATA and invalid HEADER. {index - rounds} more rounds had an unsupported file.")


if __name__ == "__main__":
    main()
