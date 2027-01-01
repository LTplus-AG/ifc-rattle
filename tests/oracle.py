"""Independent grammar oracle for bounded, mutated v0 DATA bodies."""

import argparse
import random
import re
import sys

import conformance
from unsupported import unsupported


# Match the leftmost opener. Inside a string literal, step atomically across
# escaped backslashes (\\), ISO 10303-21 page directives (\S\<printable>),
# doubled quotes (''), and ordinary non-quote bytes so an unclosed quote or
# page-directive apostrophe cannot backtrack into a false close.
SHIELD = re.compile(rb"/\*.*?\*/|'(?>(?:\\\\|\\S\\[\x20-\x7e]|''|[^'])*)'|/\*|'", re.DOTALL)
RECORD = re.compile(rb"#([0-9]+)\s*=\s*([A-Za-z][A-Za-z_0-9]*)\s*\(([^;=]*)\)\s*;")
SPACE = re.compile(rb"\s*")


def mask(body):
    """Preserve byte positions. Only comments may produce whitespace."""
    result = bytearray(body)
    for token in SHIELD.finditer(body):
        if token[0] in (b"/*", b"'"):
            # No record may finish at or after this opener. Keep one byte
            # so even a trailing unclosed comment produces a refusal.
            result[token.start():] = b"?"
            break
        fill = b" " if token[0].startswith(b"/*") else b"!"
        result[token.start():token.end()] = fill * len(token[0])
    return bytes(result)


def balanced(inner):
    # The Dyck language reduces to the empty word by cancelling adjacent
    # pairs. This deliberately slow rule is only for short test inputs.
    shape = re.sub(rb"[^()]", b"", inner)
    while b"()" in shape:
        shape = shape.replace(b"()", b"")
    return not shape


def oracle(body):
    text = mask(body)
    events = []
    pos = SPACE.match(text).end()
    while pos < len(text):
        match = RECORD.match(text, pos)
        if not match or not balanced(match[3]):
            break
        digits = match[1].lstrip(b"0") or b"0"
        if (len(digits), digits) > (10, b"4294967295"):
            break
        ks, ke = match.span(2)
        events.append(f"R {digits.decode('ascii')} {ks} {ke} {pos} {match.end()}")
        pos = SPACE.match(text, match.end()).end()
    if pos < len(text):
        events.append(f"E {pos}")
    return events


def check_fixtures():
    seeds = []
    for count, (name, body, expected) in enumerate(conformance.cases(), 1):
        got = oracle(body)
        if got != expected:
            raise ValueError(f"oracle disagrees on {name}: expected {expected}, got {got}")
        if expected and expected[-1].startswith("R "):
            seeds.append(body)
    print(f"Oracle matched {count} fixed traces.")
    return seeds


EDITS = (
    b"/*", b"*/", b"/**/", b"/*#1=H();*/", b"'", b"''", b"''''", b"(');')",
    b"(", b")", b")(", b";", b"#", b"=", b"\v", b"_", b"\x00", b"\xff", b"#1=A();",
)


def mutations(rng, seeds):
    while True:
        source = b"".join(rng.choices(seeds, k=rng.randint(1, 3)))
        if rng.randrange(4) == 0:
            # Place arbitrary bytes and near-limit IDs in plausible records.
            identifier = rng.choice((0, 4294967294, 4294967295, 4294967296, 4294967297))
            extra = f"#00{identifier}=Z(".encode("ascii") + rng.randbytes(rng.randint(1, 16)) + b");"
            yield source + extra if rng.randrange(2) else extra + source
            continue
        body = source
        for _ in range(rng.randint(1, 3)):
            at = rng.randrange(len(body) + 1)
            width = rng.randint(0, 4)
            insert = rng.choice((b"", rng.choice(EDITS), rng.randbytes(rng.randint(1, 5))))
            body = body[:at] + insert + body[at + width:]
        if body != source:
            yield body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261227)
    parser.add_argument("--cases", type=int, default=384)
    parser.add_argument("--check-fixtures", action="store_true", help="only check the oracle")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- SCANNER [ARGS...]")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if args.check_fixtures == bool(command) or args.cases < 1:
        parser.error("supply --check-fixtures or a scanner, and a positive --cases count")
    seeds = check_fixtures()
    if args.check_fixtures:
        return
    stream = mutations(random.Random(args.seed), seeds)
    refused = skipped = index = 0
    while index < args.cases:
        body = next(stream)
        # The programs refuse these whole, so they don't count as a case.
        if unsupported(body):
            error = conformance.compare(command, body, [])
            if error:
                raise ValueError(f"seed {args.seed}, unsupported input {body!r}: {error}")
            skipped += 1
            continue
        expected = oracle(body)
        if expected and expected[-1].startswith("E "):
            refused += 1
        error = conformance.compare(command, body, expected)
        if error:
            raise ValueError(f"seed {args.seed}, case {index}, input {body!r}: {error}")
        index += 1
    print(f"Seed {args.seed}: {args.cases - refused} accepted and {refused} refused traces matched, {skipped} unsupported bodies refused whole.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        sys.exit(str(error))
