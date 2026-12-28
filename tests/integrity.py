"""Check whole-file integrity exit codes, including precedence and shielding."""

import argparse
from collections import Counter
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

from parser import AXIS, POINT, build
import real_model


def examples():
    # The standard fixture header contains fake DATA declarations in a
    # comment and a quoted string. Neither contributes to the index.
    yield "empty", build()[0], 0
    yield "forward", build(AXIS, POINT)[0], 0
    yield "backward", build(POINT, AXIS)[0], 0
    yield "body-only", b"#1=A();", 1
    yield "empty-file", b"", 1
    for name, status, data in (
        ("self", 0, b"#1=A(#1);"),
        ("cycle", 0, b"#9=A(#3);#2=B(#9);#3=C(#2);"),
        ("repeated-edge", 0, b"#8=R((#7,#7),#7);#7=A();"),
        ("sparse-unsorted", 0, b"#4294967295=Z(#0);#6=M(#4294967295);#0=A(#6);"),
        ("zero-padded", 0, b"#0004=A(#00005);#5=B(#4);"),
        ("typed-list", 0, b"#1=R(X((#2,(#1,#2))));#2=T($);"),
        ("shielded", 0, b"#1=Q('A''s #4294967296; /* #88 */',/* ' #99 */#1);"),
        ("trivia", 0, b"#1/* #88 */=R/* #89 */(#2)/* #90 */;#2=Q();"),
        ("shield-ended", 3, b"#1=Q('A''s #2',/* #2 */#2);"),
        ("header-not-a-target", 3, b"#1=Q(#71,#72);"),
        ("fake-target", 3, b"#1=R('#2=Q();',#2);/* #2=Q(); */"),
        ("dangling-first", 3, b"#10=R(#0);#1=Q();"),
        ("dangling-middle", 3, b"#7=A();#3=R(#3,#4,#7);"),
        ("dangling-last", 3, b"#1=R(#1,#4294967295);"),
        ("cycle-with-missing", 3, b"#1=A(#2);#2=B(#1,#3);"),
        ("duplicate", 2, b"#2=A();#2=B();"),
        ("padded-duplicate", 2, b"#0001=A();#2=B();#1=C();"),
        ("duplicate-before-dangling", 2, b"#8=R(#99);#1=Q();#08=Y();"),
        ("syntax-before-duplicate", 1, b"#1=Q();#1=R(#99);#8=Y(,);"),
        ("overflow-reference", 1, b"#1=R(#4294967296);"),
        ("overflow-declaration", 1, b"#4294967296=A();"),
        ("bad-exponent-over-links", 1, b"#3=R(#2);#1=X(1.0E+);"),
    ):
        yield name, build(data)[0], status
    for target, expected in [(b"#2", 0), (b"#3", 3)]:
        nested = b"#1=R" + b"(" * 128 + target + b")" * 128 + b";#2=A();"
        yield f"depth-128 {target!r}", build(nested)[0], expected
    yield "bad-footer-over-duplicate", build(POINT, POINT, suffix=b"ENDSEC;")[0], 1


def pinned(path):
    source = path.read_bytes()
    if hashlib.sha256(source).hexdigest() != real_model.SHA256:
        raise ValueError(f"expected AC20-FZK-Haus.ifc SHA-256 {real_model.SHA256}")
    # Independent count for this pinned export only. Each declaration occupies
    # one line, so remove comments and strings before counting its references.
    ids = set()
    refs = []
    body = source[real_model.DATA_START:real_model.DATA_END]
    for line in body.splitlines(keepends=True)[1:]:
        row = real_model.ROW.fullmatch(line)
        if not row or int(row[1]) in ids:
            raise ValueError("unexpected row layout or duplicate ID in pinned model")
        ids.add(int(row[1]))
        args = re.sub(rb"/\*.*?\*/|'(?:[^']|'')*'", b"", line[row.end(2):])
        refs.extend(map(int, re.findall(rb"#([0-9]+)", args)))
    if (len(ids), len(refs), len(set(refs))) != (44249, 68264, 43109) or not set(refs) <= ids:
        raise ValueError("pinned declaration or reference inventory changed")
    return source


def check(executable, name, status, **stdin):
    run = subprocess.run([executable], **stdin, capture_output=True, timeout=60)
    if run.returncode != status or run.stdout:
        raise ValueError(f"{name}: expected exit {status} and empty stdout, got {run.returncode}, "
                         f"stdout {run.stdout[:160]!r}, stderr {run.stderr[:160]!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--model", type=Path, help="optional pinned AC20-FZK-Haus.ifc")
    args = parser.parse_args()
    executable = args.executable.absolute()
    counts = Counter()
    for name, data, expected in examples():
        check(executable, name, expected, input=data)
        counts[expected] += 1
    # Linux read(2) on a directory returns EISDIR. This distinguishes a
    # genuine input error from the successfully read empty file.
    fd = os.open(Path(__file__).parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        check(executable, "stdin read error", 4, stdin=fd)
    finally:
        os.close(fd)
    print(f"Integrity checks passed for {sum(counts.values())} synthetic files "
          f"(exit counts {dict(sorted(counts.items()))}) and one stdin error.")
    if args.model:
        check(executable, "AC20-FZK-Haus.ifc", 0, input=pinned(args.model))
        print("Pinned model accepted, 44,249 unique IDs and 68,264 resolved references.")
    else:
        print("Pinned integrity check skipped. Supply --model AC20-FZK-Haus.ifc to include it.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
