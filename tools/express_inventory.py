"""Index the pinned EXPRESS declarations by their original one-based source lines."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from express import _BLOCK, _SKIP
from typed_graph import SCHEMAS


def inventory(path):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest not in SCHEMAS:
        raise ValueError("unrecognized schema digest")
    text = _SKIP.sub(lambda m: re.sub(r'[^\n]', ' ', m[0]), raw.decode('utf-8-sig'))
    declarations = []
    blocks = Counter()
    for block in _BLOCK.finditer(text):
        kind, owner, body = block.groups()
        blocks[kind] += 1
        if kind in ("FUNCTION", "RULE"):
            declarations.append([kind, owner, None, text.count("\n", 0, block.start()) + 1])
            continue
        section = None
        for part in re.finditer(r'[^;]+;', body):
            entry = part[0]
            lead = re.match(r'\s*(WHERE|DERIVE|INVERSE|UNIQUE)\b', entry)
            start = lead.end() if lead else 0
            if lead:
                section = lead[1]
            if not section:
                continue
            idx = part.start() + start + len(entry[start:]) - len(entry[start:].lstrip())
            lineno = text.count("\n", 0, block.start(3) + idx) + 1
            label = entry[start:].split(":", 1)[0].strip()
            if not re.fullmatch(r'(SELF\s*\\\s*\w+\s*\.\s*)?\w+', label):
                raise ValueError(f"unknown member in {owner} on line {lineno}")
            declarations.append([kind + "." + section, owner, label, lineno])
    count = Counter(item[0] for item in declarations)
    if sum(blocks.values()) != len(re.findall(r'\bEND_(?:ENTITY|FUNCTION|RULE|TYPE)\s*;', text, re.I)):
        raise ValueError("missed declaration")
    return {"sha256": digest, "blocks": dict(blocks), "totals": dict(count), "declarations": declarations}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("schemas", type=Path)
    args = cli.parse_args()
    names = ("IFC4_ADD2_TC1.exp", "IFC4X3.exp")
    print(json.dumps({
        "scope": "Declaration counts do not measure proof coverage. TYPE.WHERE and RULE have specialized adapters.",
        "columns": ["section", "declaration", "member", "line_1_based"],
        "schemas": {name: inventory(args.schemas / name) for name in names},
    }, indent=2))
