"""Differential replay against IFC-Lite's local fixtures and cached IfcOpenShell diagnostics."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from audit_ifc import audit, status


def digest(src):
    return hashlib.sha256(src).hexdigest()


def run(root, binaries):
    parity = root / "packages/validate/parity"
    corpus = parity / "corpus"
    cache = json.loads((parity / "oracle-cache.json").read_bytes())
    entries = json.loads((corpus / "manifest.json").read_bytes())
    schemas = root / "packages/codegen/schemas"
    paths = {"IFC4": schemas / "IFC4_ADD2_TC1.exp", "IFC4X3_ADD2": schemas / "IFC4X3.exp"}

    def check(src, revision):
        return audit(src, paths[revision], lambda name: binaries / ("ifc-" + name))

    def cached(path, src):
        ref = cache["files"][str(path.relative_to(root))]
        assert digest(src) == ref["sha256"], path
        return ref["findings"]

    bases = {}
    for revision, name in (("IFC4", "base-ifc4.ifc"), ("IFC4X3_ADD2", "ifc4x3/base.ifc")):
        src = (corpus / name).read_bytes()
        summary = check(src, revision)["summary"]
        assert status(summary) == 0, summary
        bases[revision] = summary
    cases = []
    for entry in entries:
        path = corpus / entry["file"]
        src = path.read_bytes()
        expected = cached(path, src)
        case = {"file": entry["file"], "sha256": digest(src), "oracle_count": len(expected)}
        try:
            result = check(src, entry["schema"])
        except ValueError as exc:
            if (str(exc) != "graph or geometry check failed (status 1)" or path.stem not in
                    ("direction-zero", "point-one-coordinate", "polyline-mixed-dimensions")):
                raise
            case["outcome"] = "graph_refusal"
        else:
            s = result["summary"]
            assert s["findings"] > 0 and status(s) in (1, 3), (path, s)
            case.update(outcome="partial" if status(s) == 3 else "findings", findings=s["findings"])
            outcomes = {(i, label.lower()): (state, reason)
                        for i, label, state, reason in result["entity"]["issues"]}
            errors, unmatched = [], []
            for e in expected:
                if e["type"] != "entity_rule":
                    continue
                ident, label = e["instance"], e["attribute"]
                observed = outcomes.get((ident, label.lower()))
                reason = e["message"].partition("Violated by:\n")[2].split("\n\nOn instance:")[0].strip()
                if reason in ("Attribute not set", "'indeterminate_type' object is not callable"):
                    expected_issue = {"ifcgeometricrepresentationcontext.north2d": ("unsupported", "collinear_axes"),
                                      "ifcshaperepresentation.correctitemsfortype": ("unknown", "")}[label.lower()]
                    assert observed == expected_issue, (path, ident, observed, reason)
                    errors.append([ident, label, reason, *observed])
                elif observed is None or observed[0] != "fail":
                    unmatched.append([ident, label])
            case["oracle_evaluation_errors"] = errors
            case["unmatched_entity_rules"] = unmatched
            assert not unmatched, (path, unmatched)
            if not expected:
                assert path.stem == "subcontext-explicit-derived"
                assert any(issue[0] == "layout" for issue in result["structural"]["findings"])
        cases.append(case)
    assert sum(len(c.get("oracle_evaluation_errors", [])) for c in cases) == 6
    counts = Counter(x["outcome"] for x in cases)
    assert counts == {"findings": 105, "partial": 4, "graph_refusal": 6}, counts

    # Use the actual cache input here. The viewer sample has a different header.
    path = root / "tests/models/ara3d/AC20-FZK-Haus.ifc"
    src = path.read_bytes()
    expected = cached(path, src)
    result = check(src, "IFC4")
    def key(rule, eid):
        return rule.upper(), eid
    wanted = Counter(key(e["attribute"], e["instance"]) for e in expected)
    found = Counter(key(label, eid) for eid, label, state, _ in result["entity"]["issues"] if state == "fail")
    unknown = Counter(key(label, eid) for eid, label, state, _ in result["entity"]["issues"] if state == "unknown")
    for issue in result["structural"]["findings"]:
        kind, eid, *rest = issue
        if kind == "where":
            found[key(".".join(rest[-2:]), eid)] += 1
        else:
            assert kind == "layout"
            witness, = [v for v in result["witnesses"]["witnesses"] if v["id"] == eid and v["rule"] == "required"]
            found[key(witness["entity"] + "." + witness["field"], eid)] += 1
    assert not found - wanted and sum(found.values()) == result["summary"]["findings"] == 170
    diff = wanted - found
    assert not diff and not unknown, (diff, unknown)
    return {"oracle_version": cache["version"], "bases": bases, "mutations": counts, "cases": cases,
            "ac20": {"sha256": digest(src), "matched": sum(found.values()), "oracle": len(expected),
                     "oracle_fail_audit_unknown": sorted(diff.elements())}}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ifc_lite", type=Path)
    cli.add_argument("--bin", type=Path, default=ROOT / "dist")
    args = cli.parse_args()
    print(json.dumps(run(args.ifc_lite, args.bin), indent=2))
