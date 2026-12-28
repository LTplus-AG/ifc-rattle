"""Compare whole-file traces with independently recovered DATA row boundaries.

Only read local files. A matching trace says nothing about schema validity.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess

from oracle import mask, oracle


def inspect(binary, src):
    trace = subprocess.run([binary], input=src, stdout=subprocess.PIPE, check=True).stdout
    lines = trace.decode("ascii").splitlines()
    head = re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", src[:65536], re.I)
    result = {"sha256": hashlib.sha256(src).hexdigest(), "bytes": len(src),
              "schema_hint": head[1].decode("ascii", "replace") if head else None}
    if lines and lines[-1].startswith("E "):
        result.update(outcome="refused", offset=int(lines[-1][2:]), rows=len(lines)-1)
        return result
    masked = mask(src)
    parts = list(re.finditer(rb"\bENDSEC\s*;\s*DATA\s*;", masked, re.I))
    assert len(parts) == 1, result
    start = parts[0].end()
    end = re.compile(rb"\bENDSEC\s*;", re.I).search(masked, start)
    assert end, result
    expected = oracle(src[start:end.start()])
    assert len(expected) == len(lines), (result, len(expected), len(lines))
    for index, (event, got) in enumerate(zip(expected, lines)):
        tag, ident, *spans = event.split()
        assert tag == "R", (result, event)
        row = " ".join([tag, ident, *(str(int(x) + start) for x in spans)])
        assert row == got, (result, index, row, got)
    result.update(outcome="matched", rows=len(lines))
    return result


def run(root, binary):
    files, seen = [], set()
    for path in sorted(root.rglob("*.ifc")):
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 6 * 1024**2:
            continue
        src = path.read_bytes()
        digest = hashlib.sha256(src).digest()
        if digest in seen:
            continue
        seen.add(digest)
        files.append({"path": str(path.relative_to(root)), **inspect(binary, src)})
    assert files, "empty corpus"
    return {"outcomes": Counter(x["outcome"] for x in files),
            "matched_rows": sum(x["rows"] for x in files if x["outcome"] == "matched"),
            "schema_hints": Counter(x["schema_hint"] or "missing" for x in files), "files": files}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--parser", type=Path, default=Path(__file__).resolve().parents[1] / "dist/ifc-parse")
    args = cli.parse_args()
    print(json.dumps(run(args.root, args.parser), indent=2))
