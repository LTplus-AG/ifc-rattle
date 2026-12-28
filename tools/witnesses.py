"""Inspect or verify an entire field ledger for the supplied IFC file."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from ledger import read
from typed_graph import Graph, DIST


def witnesses(source, schema, columns, objects, bind, claim=None, source_sha256=None):
    if source_sha256 is not None and hashlib.sha256(source).hexdigest() != source_sha256:
        raise ValueError("source differs from the expected SHA-256 digest")
    graph = Graph._project(source, schema, columns, objects)
    return read(source, graph, bind, claim)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--schema", type=Path, required=True)
    cli.add_argument("--source-sha256", help="require this exact lowercase SHA-256 of the input bytes")
    cli.add_argument("--verify", type=Path, help="compare a raw ifc-bind ledger with a fresh run")
    for name in ("columns", "objects", "bind"):
        cli.add_argument("--" + name, type=Path, default=DIST / ("ifc-" + name))
    args = cli.parse_args()
    try:
        claim = args.verify.read_bytes() if args.verify else None
        print(json.dumps(witnesses(args.model.read_bytes(), args.schema, args.columns,
                                   args.objects, args.bind, claim, args.source_sha256), indent=2))
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
