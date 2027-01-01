#!/usr/bin/env python3
"""Compare the release binaries directly with cached IfcOpenShell findings.

The recorded reports in dist/ compare a Python program that uses some of the verified
binaries. This script takes only the output of dist/ifc-where and dist/ifc-schema-check.
The oracle is packages/validate/parity/oracle-cache.json of IFC-Lite, which holds the
findings of ifcopenshell.validate for each file, keyed by the SHA-256 of the file.

Entity WHERE rules are matched by rule name and instance. On AC20-FZK-Haus the other
findings, omitted attributes and positive ratios, are matched by kind and instance.

usage: compare_oracle.py IFC_LITE [--models DIR] [--jobs N]
Writes paper/data/oracle.json.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess

PAPER = Path(__file__).resolve().parents[1]
DIST = PAPER.parent / "dist"
SCHEMAS = {b"IFC4": ("ifc4", b"C4\n"), b"IFC4X3": ("ifc4x3", b"C3\n"), b"IFC4X3_ADD2": ("ifc4x3", b"C3\n")}
AC20 = "tests/models/ara3d/AC20-FZK-Haus.ifc"
# Messages with which IfcOpenShell says that it could not evaluate a rule. They are not verdicts.
UNDECIDED = ("Attribute not set", "'indeterminate_type' object is not callable")


def run(program, data):
    p = subprocess.run([str(DIST / program)], input=data, capture_output=True, timeout=120)
    return p.returncode, [line.split() for line in p.stdout.decode("ascii").splitlines()]


def compare(name, data, findings, bundles):
    declared = re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", data)
    if not declared or declared[1].upper() not in SCHEMAS:
        return name, dict(outcome="no tables")
    key, mode = SCHEMAS[declared[1].upper()]
    rules, bundle = bundles[key]
    code, lines = run("ifc-where", bundle + data)
    if code:
        return name, dict(outcome="refused", oracle=sum(f["type"] == "entity_rule" for f in findings))
    failed = {(rules[int(r)], int(i)) for _, r, i, v in lines if v == "0"}
    unknown = {(rules[int(r)], int(i)) for _, r, i, v in lines if v == "2"}
    oracle, undecided = set(), set()
    for f in findings:
        if f["type"] == "entity_rule":
            reason = f["message"].partition("Violated by:\n")[2].split("\n\nOn instance:")[0].strip()
            (undecided if reason in UNDECIDED else oracle).add((f["attribute"].upper(), f["instance"]))
    show = lambda s: sorted(f"{r} #{i}" for r, i in s)
    out = dict(outcome="compared", applications=len(lines), agree=len(failed & oracle), only_verified=show(failed - oracle),
               only_oracle=show(oracle - failed), oracle_undecided=len(undecided), unknown=len(unknown),
               undecided_but_failed=show(failed & undecided))
    if name == AC20:
        code, lines = run("ifc-schema-check", mode + data)
        ledger = Counter((int(x[1]), x[-1]) for x in lines if x[0] == "L")
        wanted = Counter()
        for f in findings:
            if f["type"] == "schema" and f["message"].startswith("Attribute not optional"):
                wanted[f["instance"], "1"] += 1
            elif f["type"] == "simpletype_rule" and f["attribute"] == "IfcPositiveRatioMeasure.WR1":
                wanted[f["instance"], "3"] += 1
        # Code 4 is a negative measure. It repeats IfcQuantityLength.WR22, which ifc-where reports.
        other = Counter({k: v for k, v in ledger.items() if k[1] != "4"})
        repeated = {i for (i, c) in ledger if c == "4"}
        assert repeated == {i for r, i in failed if r == "IFCQUANTITYLENGTH.WR22"}, repeated
        out["ac20"] = dict(where=len(failed & oracle), fields=sum((other & wanted).values()), only_verified=len(failed - oracle) + sum((other - wanted).values()),
                           oracle=len(findings), matched=len(failed & oracle) + sum((other & wanted).values()))
    return name, out


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("ifc_lite", type=Path)
    cli.add_argument("--models", type=Path, help="a directory with tests/models, if the checkout lacks the fixtures")
    cli.add_argument("--jobs", type=int, default=4)
    args = cli.parse_args()
    cache = json.loads((args.ifc_lite / "packages/validate/parity/oracle-cache.json").read_text(encoding="utf-8"))
    bundles = {}
    for key in ("ifc4", "ifc4x3"):
        listing = json.loads((DIST / f"{key}.where.json").read_text(encoding="utf-8"))["rules"]
        bundles[key] = ({r["id"]: r["name"].upper() for r in listing}, (DIST / f"{key}.wherebin").read_bytes())
    jobs, absent = [], []
    for name, entry in sorted(cache["files"].items()):
        for base in filter(None, (args.ifc_lite, args.models)):
            path = base / name
            if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]:
                jobs.append((name, path.read_bytes(), entry["findings"]))
                break
        else:
            absent.append(name)
    with ThreadPoolExecutor(args.jobs) as pool:
        files = dict(pool.map(lambda j: compare(*j, bundles), jobs))
    done = [f for f in files.values() if f["outcome"] == "compared"]
    total = dict(cached=len(cache["files"]), compared=len(done), refused=sum(f["outcome"] == "refused" for f in files.values()),
                 no_tables=sum(f["outcome"] == "no tables" for f in files.values()), absent=len(absent),
                 oracle_in_refused=sum(f.get("oracle", 0) for f in files.values() if f["outcome"] == "refused"),
                 **{k: sum(f[k] for f in done) for k in ("applications", "agree", "oracle_undecided", "unknown")},
                 **{k: sum(len(f[k]) for f in done) for k in ("only_verified", "only_oracle", "undecided_but_failed")})
    corpus = [f for n, f in files.items() if "/parity/corpus/" in n]
    total.update(corpus_files=len(corpus), corpus_compared=sum(f["outcome"] == "compared" for f in corpus),
                 corpus_agree=sum(f.get("agree", 0) for f in corpus), corpus_applications=sum(f.get("applications", 0) for f in corpus))
    binaries = {n: hashlib.sha256((DIST / n).read_bytes()).hexdigest() for n in ("ifc-where", "ifc-schema-check", "ifc4.wherebin", "ifc4x3.wherebin")}
    out = dict(oracle="IfcOpenShell " + cache["version"], binaries=binaries, total=total, ac20=files.get(AC20, {}).get("ac20"), absent=absent, files=files)
    (PAPER / "data/oracle.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(total), json.dumps(out["ac20"]))
    for name, f in files.items():
        if f["outcome"] != "compared" or f["only_verified"] or f["only_oracle"] or f["undecided_but_failed"]:
            print(name, {k: v for k, v in f.items() if v and k != "applications"})


if __name__ == "__main__":
    main()
