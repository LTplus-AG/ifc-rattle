"""Emit a versioned JSONL trace for a caller-selected IFC-SPF DATA body."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


DEFAULT_SCANNER = Path(__file__).resolve().parents[1] / "dist" / "ifc-scan"
ID = re.compile(rb"#([0-9]+)")
KEY = re.compile(rb"[A-Za-z][A-Za-z_0-9]*")
NUMBER = rb"(?:0|[1-9][0-9]{0,19})"
RECORD = re.compile(rb"R(?: " + NUMBER + rb"){5}\n")
ERROR = re.compile(rb"E " + NUMBER + rb"\n")


def skip_trivia(body, pos):
    """Only complete comments and spaces can fill gaps in a scanner trace."""
    while pos < len(body):
        if body[pos] in b" \t\n\r\v\f":
            pos += 1
        elif body.startswith(b"/*", pos):
            end = body.find(b"*/", pos + 2)
            if end < 0:
                break
            pos = end + 2
        else:
            break
    return pos


def validate_record(body, pos, line):
    _, identifier, ks, ke, start, end = line.split()
    ks, ke, start, end = map(int, (ks, ke, start, end))
    if not (pos == start < ks < ke < end <= len(body)) or body[end - 1] != ord(";"):
        raise ValueError(f"invalid record span at DATA byte {pos}")
    instance = ID.match(body, start, ks)
    if (not instance or (instance[1].lstrip(b"0") or b"0") != identifier
            or int(identifier) > 4294967295):
        raise ValueError(f"invalid instance id at DATA byte {pos}")
    eq = skip_trivia(body, instance.end())
    if (not body.startswith(b"=", eq) or skip_trivia(body, eq + 1) != ks
            or not KEY.fullmatch(body, ks, ke) or not body.startswith(b"(", skip_trivia(body, ke))):
        raise ValueError(f"invalid keyword span at DATA byte {pos}")
    return end


def validate(body, raw, base):
    count = 0
    pos = skip_trivia(body, 0)
    while line := raw.readline(128):
        if ERROR.fullmatch(line):
            if int(line[2:]) != pos or pos >= len(body) or raw.read(1):
                raise ValueError("invalid or nonterminal scanner refusal")
            return dict(kind="outcome", status="refused", records=count,
                        offset=base + pos, reason="strict framing refusal")
        if not RECORD.fullmatch(line):
            raise ValueError(f"invalid scanner protocol at line {count + 1}")
        pos = skip_trivia(body, validate_record(body, pos, line))
        count += 1
    if pos != len(body):
        raise ValueError(f"scanner output ended before DATA byte {pos} was accounted for")
    return dict(kind="outcome", status="accepted", records=count)


def emit(row):
    print(json.dumps(row, separators=(",", ":")))


def trace(source, start, end, scanner):
    if not 0 <= start <= end <= len(source):
        raise ValueError("expected 0 <= start <= end <= file size")
    body = source[start:end]
    # Spool the compact scanner output. No JSON leaves this process until
    # the scanner has exited successfully and its entire trace checks out.
    with tempfile.TemporaryFile() as raw:
        subprocess.run([scanner], input=body, stdout=raw, check=True)
        raw.seek(0)
        outcome = validate(body, raw, start)
        emit(dict(kind="header", format="rattle-ifc-trace", version=1,
                  profile="ifc-spf-data-v0", sha256=hashlib.sha256(source).hexdigest(),
                  bytes=len(source), interval=[start, end]))
        raw.seek(0)
        for _ in range(outcome["records"]):
            _, identifier, *spans = raw.readline().split()
            ks, ke, rs, re_ = (start + int(field) for field in spans)
            emit(dict(kind="record", id=identifier.decode("ascii"), type=source[ks:ke].decode("ascii"),
                      keyword=[ks, ke], record=[rs, re_]))
        emit(outcome)
        return int(outcome["status"] == "refused")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--start", type=int, default=0, help="first included byte, default 0")
    parser.add_argument("--end", type=int, help="first excluded byte, default file size")
    parser.add_argument("--scanner", type=Path, default=DEFAULT_SCANNER, help="default dist/ifc-scan")
    args = parser.parse_args()
    try:
        source = args.file.read_bytes()
        end = len(source) if args.end is None else args.end
        return trace(source, args.start, end, args.scanner.absolute())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
