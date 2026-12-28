"""Generate framed DATA bodies and check their scanner traces by construction."""

import argparse
from itertools import zip_longest
import random
import string
import subprocess
import sys

from conformance import check_spans


RECORDS = 128
SUFFIXES = (
    b"",  # One whole valid body.
    b"/*/",
    b"#0004294967296=TOO_BIG();#1=NEXT();",
    b"#2=Q('doubled''; #3=HIDDEN();",
    b"#3=R((1,2);#4=NEXT();",
    b"#4=Z((/* ) */'=',2=3));#5=NEXT();",
    b"#5=Z() /*unterminated #6=HIDDEN();",
    b"\xff#7=NEXT();",
)


def trivia(rng):
    # Guard the closing delimiter even when random bytes contain it.
    payload = rng.randbytes(9).replace(b"*/", b"* /")
    comment = b"/*#8=C();'((" + payload + b"*/"
    return rng.choice((b"", b"", b" ", b"\v\f\r\n\t", b"/**/", comment, comment + b"/**/"))


def group(rng, depth):
    # Escape every apostrophe, including runs at either end of the literal.
    raw = b"'#6=F();*/" + rng.randbytes(rng.randrange(24)) + b"/*;='"
    literal = b"'" + raw.replace(b"'", b"''") + b"'"
    parts = [literal, b"\x00/\x80\xff", b"$,*", b"/*' ); #9=F(); */", b"(#1,())"]
    rng.shuffle(parts)
    return b"(" * depth + (b"," + trivia(rng)).join(parts) + b")" * depth


def batch(seed, index):
    rng = random.Random(seed * len(SUFFIXES) + index)
    body = bytearray(trivia(rng))
    events = []
    for i in range(RECORDS):
        identifier = rng.choice((0, 1, 4294967295, rng.getrandbits(32)))
        start = len(body)
        body += b"#" + b"0" * rng.randrange(18) + str(identifier).encode("ascii")
        body += trivia(rng) + b"=" + trivia(rng)
        ks = len(body)
        body += rng.choice(string.ascii_letters).encode("ascii")
        alphabet = string.ascii_letters + string.digits + "_"
        body += "".join(rng.choices(alphabet, k=rng.randrange(22))).encode("ascii")
        ke = len(body)
        depth = 256 if i == 0 else rng.randrange(1, 13)
        body += trivia(rng) + group(rng, depth) + trivia(rng) + b";"
        events.append(f"R {identifier} {ks} {ke} {start} {len(body)}")
        body += trivia(rng)
    suffix = SUFFIXES[index]
    if suffix:
        events.append(f"E {len(body)}")
        body += suffix
    check_spans(body, events)
    return bytes(body), events


def check(command, body, events):
    result = subprocess.run(command, input=body, capture_output=True, timeout=5)
    if result.returncode:
        return f"exit {result.returncode}, stderr {result.stderr[:400]!r}"
    expected = [line.encode("ascii") + b"\n" for line in events]
    actual = result.stdout.splitlines(keepends=True)
    for n, (want, got) in enumerate(zip_longest(expected, actual), 1):
        if want != got:
            return f"line {n}: expected {want!r}, got {repr(got)[:200]}"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261227)
    parser.add_argument("--emit", type=int, choices=range(len(SUFFIXES)), help="write one raw batch to stdout")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- SCANNER [ARGS...]")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if args.emit is not None:
        if command:
            parser.error("--emit takes no scanner")
        sys.stdout.buffer.write(batch(args.seed, args.emit)[0])
        return 0
    if not command:
        parser.error("supply -- SCANNER [ARGS...] or --emit INDEX")
    for index in range(len(SUFFIXES)):
        body, events = batch(args.seed, index)
        try:
            failure = check(command, body, events)
        except (OSError, subprocess.TimeoutExpired) as exc:
            failure = str(exc)
        if failure:
            print(f"seed {args.seed}, batch {index}: {failure}", file=sys.stderr)
            return 1
    print(f"{len(SUFFIXES)} batches passed, {len(SUFFIXES) * RECORDS} records, "
          f"{len(SUFFIXES) - 1} terminal errors, seed {args.seed}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
