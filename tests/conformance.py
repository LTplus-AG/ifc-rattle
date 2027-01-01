"""Independent DATA-body scanner fixtures. No parser or project dependencies."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from unsupported import answered, unsupported


def check_spans(body, events):
    """Check fixture coordinates independently of the program under test."""
    last = 0
    for i, event in enumerate(events):
        if re.fullmatch(r"E [0-9]+", event):
            at = int(event[2:])
            if i + 1 != len(events) or not last <= at < len(body):
                raise ValueError(f"invalid terminal error {event}")
            return
        if not re.fullmatch(r"R(?: [0-9]+){5}", event):
            raise ValueError(f"invalid record event {event}")
        identifier, ks, ke, start, end = map(int, event.split()[1:])
        if not last <= start < ks < ke < end <= len(body):
            raise ValueError(f"invalid or overlapping span {event}")
        prefix = re.match(rb"#([0-9]+)", body[start:ks])
        if not prefix or int(prefix[1]) != identifier or identifier > 0xFFFFFFFF:
            raise ValueError(f"wrong instance id {event}")
        if not re.fullmatch(rb"[A-Za-z][A-Za-z_0-9]*", body[ks:ke]) or body[end-1:end] != b";":
            raise ValueError(f"wrong keyword or terminator {event}")
        last = end


def cases():
    for row in json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8")):
        yield row["name"], row["body"].encode("utf-8"), row["events"]

    # Byte inputs need no text decoder. The comment and literal are opaque.
    yield "non-text", b"/*\xff*/#9=A('\x00\x80');", ["R 9 8 9 5 16"]
    yield "non-text-outside", b"#1=A();\xff", ["R 1 3 4 0 7", "E 7"]

    # Every nonempty proper prefix of this record is incomplete, even
    # after a semicolon inside a comment or string. Keep the prior result.
    record = b"#8/**/=Q_2('it''s;#4=Z();',(/*);*/1))/**/;"
    for cut in range(1, len(record)):
        yield f"cut-{cut}", b"#1=A(); " + record[:cut], ["R 1 3 4 0 7", "E 8"]
    yield "uncut", b"#1=A(); " + record, ["R 1 3 4 0 7", f"R 8 15 18 8 {8 + len(record)}"]


def compare(command, body, events):
    expected = "".join(line + "\n" for line in events).encode("ascii")
    try:
        run = subprocess.run(command, input=body, capture_output=True, timeout=5)
    except subprocess.TimeoutExpired:
        return "timed out after 5 seconds"
    if unsupported(body):
        return None if answered(run) else f"expected a refusal, got exit {run.returncode}, {run.stdout[:400]!r}, stderr {run.stderr[:400]!r}"
    if run.returncode:
        return f"exit {run.returncode}, stderr {run.stderr[:400]!r}"
    if run.stdout != expected:
        return f"expected {expected!r}, got {run.stdout[:400]!r}"
    return None


def self_test():
    # This is a test of the runner. No scanner is invoked.
    command = [sys.executable, "-c"]
    expected = ["R 1 3 4 0 7", "E 7"]
    for code, should_pass in [
        ("print('R 1 3 4 0 7'); print('E 7')", True),
        ("print('R 1 3 4 0 6'); print('E 7')", False),
        ("print('R 1 3 4 0 7')", False),
        ("print('R 1 3 4 0 7'); print('E 7'); print('R 2 3 4 0 7')", False),
        ("print('R 1 3 4 0 7'); print('E 7'); raise SystemExit(1)", False),
    ]:
        error = compare([*command, code], b"#1=A();!", expected)
        if (error is None) != should_pass:
            raise RuntimeError(f"runner self-test failed on {code!r}: {error}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-fixtures", action="store_true", help="test the fixtures and runner alone")
    parser.add_argument("--against", metavar="EXE", help="also run a second scanner on identical inputs")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- SCANNER [ARGS...]")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    fixtures = list(cases())
    names = set()
    for name, body, events in fixtures:
        if name in names:
            raise ValueError(f"duplicate fixture {name}")
        names.add(name)
        try:
            check_spans(body, events)
        except ValueError as err:
            raise ValueError(f"{name}: {err}") from err

    if args.check_fixtures:
        if command or args.against:
            parser.error("--check-fixtures takes no scanner")
        self_test()
        print(f"{len(fixtures)} fixture coordinate checks and runner self-test passed. No scanner run.")
        return 0
    if not command:
        parser.error("supply -- SCANNER [ARGS...] or --check-fixtures")
    commands = [command] + ([[args.against]] if args.against else [])
    for name, body, events in fixtures:
        for scanner in commands:
            try:
                error = compare(scanner, body, events)
            except OSError as exc:
                parser.error(str(exc))
            if error:
                print(f"{name} {scanner!r} on {body!r}: {error}", file=sys.stderr)
                return 1
    print(f"{len(fixtures)} cases passed for {len(commands)} scanner(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
