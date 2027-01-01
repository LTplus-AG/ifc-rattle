#!/usr/bin/env python3
"""Run the conformance vectors against a validator.

  python3 runner.py --rattle ../dist
  python3 runner.py --ifcopenshell /path/to/venv/bin/python
  python3 runner.py --command './my-adapter'      see "Test your own validator" in README.md

A case passes if the validator reports exactly the expected findings. A case that
needs a capability the adapter does not declare is skipped, and counted as such. A case
that the adapter lists in NOT_SUPPORTED with a reason is a known deviation, if the
validator says itself that it does not support the file. It never counts as passed.
Exit status 0 means that every case that ran passed.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from adapters import NotSupported


class Command:
    """An external program: a JSON request on stdin, a JSON answer on stdout."""
    NAME, CAPABILITIES = "command", {"syntax", "schema", "strings", "placements", "part21-extended"}

    def __init__(self, line):
        self.argv = shlex.split(line)

    def ask(self, raw, **request):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".ifc") as f:
            f.write(raw)
            f.flush()
            p = subprocess.run(self.argv, input=json.dumps({"file": f.name, **request}), capture_output=True, text=True, timeout=120)
        return json.loads(p.stdout)

    def syntax(self, raw):
        return self.ask(raw, request="syntax")

    def validate(self, raw, schema):
        return [(f["check"], f.get("rule"), f.get("instance")) for f in self.ask(raw, request="validate", schema=schema)]

    def string(self, raw, schema, instance, slot):
        return self.ask(raw, request="string", schema=schema, instance=instance, attribute=slot)

    def placement(self, raw, schema, instance):
        return self.ask(raw, request="placement", schema=schema, instance=instance)


def canon(findings):
    """Compare names without case. The attribute part is dropped where tools name different owners."""
    out = set()
    for check, rule, inst in findings:
        rule = (rule or "").upper()
        if check in ("arity", "abstract", "duplicate-id", "dangling-reference", "unknown-entity"):
            rule = ""
        if check in ("duplicate-id", "dangling-reference", "unknown-entity", "unique"):
            inst = None  # for UNIQUE, tools name different members of the pair
        if check in ("mandatory", "derived", "type", "globalid", "inverse"):
            rule = rule.rsplit(".", 1)[-1]
        out.add((check, rule, inst))
    return out


def run(case, v, caps):
    need = case.get("requires")
    if need and need not in caps:
        return "skip", [f"the validator does not offer {need}"]
    raw = (HERE / case["file"]).read_bytes()
    want, problems = case["expect"], []
    if case["level"] == "syntax":
        got = v.syntax(raw)
        return "pass" if got == want["syntax"] else "fail", [] if got == want["syntax"] else [f"expected {want['syntax']}, got {got}"]
    got = canon(v.validate(raw, case["schema"]))
    options = [want["findings"], *case.get("alternatives", [])]
    sets = [canon((f["check"], f["rule"], f.get("instance")) for f in o) for o in options]
    if got not in sets:
        problems += [f"missing {x}" for x in sorted(sets[0] - got, key=str)] + [f"unexpected {x}" for x in sorted(got - sets[0], key=str)]
    for s in case.get("strings", []) if "strings" in caps else []:
        text = v.string(raw, case["schema"], s["instance"], s["attribute"])
        if text != s["text"]:
            problems.append(f"string of #{s['instance']}: expected {s['text']!r}, got {text!r}")
    for inst, matrix in case.get("placements", {}).items() if "placements" in caps else ():
        m = v.placement(raw, case["schema"], int(inst))
        if m != matrix:
            problems.append(f"placement #{inst}: expected {matrix}, got {m}")
    return ("fail" if problems else "pass"), problems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--rattle", metavar="DIST")
    g.add_argument("--ifcopenshell", metavar="PYTHON")
    g.add_argument("--command", metavar="PROGRAM")
    ap.add_argument("--filter", default="", help="only cases whose id contains this text")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", type=Path, help="write the results to this file")
    args = ap.parse_args()
    if args.rattle:
        from adapters import rattle as mod
        v = mod.Validator(args.rattle)
    elif args.ifcopenshell:
        from adapters import ifcos as mod
        v = mod.Validator(args.ifcopenshell)
    else:
        mod, v = Command, Command(args.command)
    cases = [c for c in json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))["cases"] if args.filter in c["id"]]

    def safe(c):
        try:
            return run(c, v, mod.CAPABILITIES)
        except NotSupported:
            reason = getattr(mod, "NOT_SUPPORTED", {}).get(c["id"])
            return ("known", [reason]) if reason else ("fail", ["the validator unexpectedly does not support this file"])
        except Exception as e:  # an adapter failure is a failed case, never a pass
            return "fail", [f"{type(e).__name__}: {e}"]
    with ThreadPoolExecutor(args.jobs) as ex:
        results = list(ex.map(safe, cases))
    for c, (status, why) in zip(cases, results):
        if status != "pass":
            print(f"{status.upper():4} {c['id']}: {c['title']}")
            for w in why:
                print("       ", w)
    n = {s: sum(r[0] == s for r in results) for s in ("pass", "fail", "known", "skip")}
    print(f"{mod.NAME}: {n['pass']} passed, {n['fail']} failed, {n['known']} known deviations, {n['skip']} skipped of {len(cases)}")
    if args.json:
        args.json.write_text(json.dumps({"validator": mod.NAME, "counts": n, "results": [
            {"id": c["id"], "status": s, "problems": w} for c, (s, w) in zip(cases, results)]}, indent=1) + "\n")
    return 1 if n["fail"] or not cases else 0


if __name__ == "__main__":
    sys.exit(main())
