"""Exercise the JSONL wrapper with a real scanner and broken protocol fixtures."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def run(path, scanner, data, *options, status=0):
    path.write_bytes(data)
    cmd = [sys.executable, ROOT / "tools/trace.py", "--scanner", scanner, path, *map(str, options)]
    result = subprocess.run(cmd, capture_output=True, timeout=10)
    if result.returncode != status:
        raise ValueError(f"expected exit {status}, got {result.returncode}: {result.stderr!r}")
    if status == 2:
        if result.stdout or not result.stderr:
            raise ValueError("a process or protocol failure must diagnose and emit no JSON")
        return
    if not result.stdout.endswith(b"\n"):
        raise ValueError("incomplete JSONL")
    return [json.loads(row) for row in result.stdout.splitlines()]


def check_real(path, scanner):
    source = b"\xffDATA;#007=IfcWall('\x80');/**/#7=A(); ENDSEC;"
    end = source.index(b"ENDSEC;")
    accepted = run(path, scanner, source, "--start", 6, "--end", end)
    expected = [
        dict(kind="header", format="rattle-ifc-trace", version=1, profile="ifc-spf-data-v0",
             sha256=hashlib.sha256(source).hexdigest(), bytes=len(source), interval=[6, end]),
        dict(kind="record", id="7", type="IfcWall", keyword=[11, 18], record=[6, 24]),
        dict(kind="record", id="7", type="A", keyword=[31, 32], record=[28, 35]),
        dict(kind="outcome", status="accepted", records=2),
    ]
    if accepted != expected:
        raise ValueError(f"wrong absolute trace: {accepted!r}")

    refused = run(path, scanner, source, "--start", 6, status=1)
    if refused[1:-1] != expected[1:-1] or refused[-1] != dict(
        kind="outcome", status="refused", records=2, offset=end, reason="strict framing refusal"
    ):
        raise ValueError(f"wrong refusal: {refused!r}")

    for data, refusal in [
        (b"", None), (b"/**/\t", None), (b"#1=A(); /*", 8), (b"#4294967296=Q();", 0),
        (b"#1/**/= /*gap*/Q /*gap*/ (';');\n#2=Y(", 32),
    ]:
        rows = run(path, scanner, data, status=int(refusal is not None))
        if rows[0]["interval"] != [0, len(data)] or rows[-1].get("offset") != refusal:
            raise ValueError(f"wrong default interval or terminal offset: {rows!r}")

    for start, finish in [(-1, 0), (1, 0), (0, len(source) + 1)]:
        run(path, scanner, source, "--start", start, "--end", finish, status=2)


def check_broken(path):
    fake = path.with_name("stub")
    first = b"R 1 3 4 0 7\n"
    second = b"R 2 10 11 7 14\n"
    for output, status in [
        (b"", 0), (first, 0), (second, 0), (first + first, 0),
        (first + second[:-1], 0), (first + second, 1),
        (b"R 9 3 4 0 7\n" + second, 0), (b"R 1 3 5 0 7\n" + second, 0),
        (b"R 1 3 4 0 15\n", 0), (b"R 1 -1 4 0 7\n" + second, 0),
        (first + b"E 8\n", 0), (first + second + b"E 14\n", 0),
        (b"E 0\n" + first, 0), (first + second + b"\xff\n", 0),
    ]:
        fake.write_text(f"#!{sys.executable}\nimport sys\nsys.stdin.buffer.read()\n"
                        f"sys.stdout.buffer.write({output!r})\nsys.exit({status})\n")
        fake.chmod(0o700)
        run(path, fake, b"#1=A();#2=B();", status=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scanner", type=Path, default=ROOT / "dist/ifc-scan")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "body"
        check_real(path, args.scanner)
        check_broken(path)
    print("JSONL identity, spans, outcomes, interval bounds and scanner failures passed.")
