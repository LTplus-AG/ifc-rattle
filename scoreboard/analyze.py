"""Compare the cached results, put every difference into class A, B, C or D, and write the reports.

A  error in the published EXPRESS schema       C  known limit of rattle-ifc
B  defect or limit of IfcOpenShell             D  the standards leave it open

A difference that no entry of TABLE explains is written as "unclassified".
"""
from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re
import statistics
import subprocess

import compare as C

HERE = Path(__file__).resolve().parent
REPO = "scoreboard/reproducers/"
FLOAT = {"IFCASYMMETRICISHAPEPROFILEDEF.VALIDFLANGETHICKNESS", "IFCAXIS2PLACEMENT3D.AXISTOREFDIRPOSITION"}
INSTANCE_EQ = {"IFCEDGELOOP.ISCLOSED", "IFCEDGELOOP.ISCONTINUOUS"}

# id: (class, title, explanation, reproducer or None)
TEXT = {
    "A1": ("A", "`IfcTransformer.CorrectTypeAssigned` names `IFCTRANFORMERTYPE`",
           "The published IFC4 rule has a spelling mistake, so every transformer with a type fails. ifcopenshell applies the text. rattle-ifc has no compiled rule for it. See [E2](errata/E2-transformer-type.md).", "A1-transformer-type.ifc"),
    "A2": ("A", "`IfcServiceLifeFactor.WR31` reads an attribute that the entity does not have",
           "ifcopenshell treats the missing attribute as absent and reports a violation. rattle-ifc lists the rule as not compiled. See [E7](errata/E7-service-life-factor.md).", "A2-service-life-factor.ifc"),
    "B1": ("B", "`:=:` compares values instead of instances",
           "ISO 10303-11, 12.2.2 defines `:=:` as instance equality. ifcopenshell translates it to `==`, which compares the attribute values of two instances. Edge loops whose edges use separate but equal vertices pass.", "B1-instance-equality.ifc"),
    "B2": ("B", "Binary floating point changes a verdict",
           "The rule is evaluated in binary64. The file's decimal values give the opposite result: 0.1 + 0.2 < 0.30000000000000001 is true, and a cross product of size 1.E-200 is not zero.", "B2-float-sum.ifc"),
    "B3": ("B", "A REAL outside the binary64 range makes the file unreadable",
           "ISO 10303-21 sets no limit for a REAL. ifcopenshell stops with a syntax error for 1.E-400 and 1.E400.", "B3-real-range.ifc"),
    "B4": ("B", "A value for a derived attribute is not reported",
           "ISO 10303-21 requires `*` where a subtype derives an attribute. ifcopenshell accepts another value.", "B4-derived-value.ifc"),
    "B5": ("B", "A repeated member of a SET is not reported", "A SET holds an instance once. ifcopenshell does not check this. In the reproducer it reports only that two properties have the same name.", "B5-set-duplicate.ifc"),
    "B6": ("B", "UNIQUE rules other than GlobalId and IfcApplication are not checked",
           "`IfcPropertyEnumeration.UR1` is one of them. Two names that differ only in their escapes are equal after decoding.", "B6-unique.ifc"),
    "B7": ("B", "`--rules --json` stops if a violated rule contains `%`",
           "`json_logger.log` formats the message with `message % args`. The Python text of `RasterCodeByteStream` contains `%`, so a `TypeError` ends the run and later findings are lost. The text output is not affected.", "B7-json-percent.ifc"),
    "B8": ("B", "A translated rule stops with a Python exception",
           "The exception is logged like a violated rule. In `IfcGetBasisSurface`, the EXPRESS set intersection becomes `list * list`. `IfcRationalBSplineSurfaceWithKnots.WeightValuesGreaterZero` fails with `list - int`, also for valid surfaces.", "B8-rule-exception.ifc"),
    "B9": ("B", "Broken exchange structure is accepted",
           "ISO 10303-21 requires unique instance names, closed comments and the END-ISO-10303-21 token. ifcopenshell reports nothing for files that violate this.", "B9-duplicate-name.ifc"),
    "C1": ("C", "The command-line tools take one DATA section and no complex instances", "rattle-ifc rejects valid ISO 10303-21 files that use either. IFC files normally use neither.", None),
    "C2": ("C", "INVERSE and UNIQUE rules are checked for IFC4 and IFC4X3 only", "For the other schemas rattle-ifc reads the EXPRESS file at run time, and that path does not check these rules.", None),
    "C3": ("C", "WHERE rules that the run-time compiler skips", "`ifc-expwhere` compiles 280 of the 339 IFC2X3 clauses and lists the others in `K` lines.", None),
    "C4": ("C", "One malformed instance stops the WHERE check of the whole file",
           "`ifc-where` and `ifc-expwhere` refuse a file in which an instance has the wrong number of attributes. The other checks still report that instance, but all WHERE violations in the file are missing.", None),
    "C5": ("C", "rattle-ifc answers UNKNOWN", "A rule on an attribute with an invalid `*`, or one that compares instance values in depth, has no verdict in rattle-ifc. UNKNOWN is not a violation.", None),
    "C6": ("C", "HEADER attributes are not checked", "ISO 10303-21 requires, for example, a non-empty author list, and all three of FILE_DESCRIPTION, FILE_NAME and FILE_SCHEMA. rattle-ifc reads the header only to find the schema.", None),
    "C7": ("C", "Nothing is checked after a refusal", "rattle-ifc stops at the first structural error. ifcopenshell continues and reports more. Both reject the file.", None),
    "C8": ("C", "The contents of string escapes are not checked",
           "ISO 10303-21 forbids a single backslash and lower-case digits in `\\X2\\`. ifcopenshell rejects the first and warns about the second. `ifc-certify` accepts both.", None),
    "C9": ("C", "Most rules of defined types are not checked inside a SELECT",
           "`IFCPOSITIVELENGTHMEASURE(0.)` as a property value violates `IfcPositiveLengthMeasure.WR1`, but rattle-ifc reports only `IfcPositiveRatioMeasure` there. Direct attributes are checked. rattle-ifc also has no check for rules such as `IfcCompoundPlaneAngleMeasure.MicrosecondsInRange`. File: [`positive-length-in-select.ifc`](cases/extra/positive-length-in-select.ifc).", None),
    "D1": ("D", "Placement cycles", "No formal rule in the IFC schemas forbids an `IfcLocalPlacement` that is relative to itself. rattle-ifc reports it, because such a placement has no position. ifcopenshell does not.", None),
}


@lru_cache(None)
def skipped(fam):
    exp = (C.SCHEMAS / f"{C.EXP.get(fam, fam)}.exp").read_bytes()
    p = subprocess.run([str(C.DIST / "ifc-expwhere")], input=b"M\n%d\n" % len(exp) + exp, capture_output=True, check=True)
    return {(x if isinstance(x, str) else x["name"]).upper() for x in json.loads(p.stdout)["skipped"]}


def classify(m, r, side, f, exc):
    check, rule, inst = f
    fam = m["family"]
    static = fam in ("IFC4", "IFC4X3")
    if side == "ifcos":
        if check == "crash":
            return "B7" if "format string" in (exc or "") else "C6" if "header" in (exc or "") else None
        if check == "header":
            return "C6"
        if r["rattle"] == "refused":
            return "C7"
        if check == "syntax":
            raw = C.model_path(m).read_bytes()
            return "B3" if re.search(rb"[(,]-?\d+\.\d*E[+-]?\d{3,}[,)]", raw) else "C8" if re.search(rb"'[A-Z]:\\[^\\XSPN]", raw) else None
        if check == "other" and "HEXADECIMAL" in rule:
            return "C8"
        if rule == "IFCTRANSFORMER.CORRECTTYPEASSIGNED" and fam != "IFC4X3":
            return "A1"
        if rule == "IFCSERVICELIFEFACTOR.WR31":
            return "A2"
        if check in ("where", "global-rule", "type-where") and exc not in (None, "AssertionError"):
            return "B8"
        if check in ("inverse", "unique") and not static:
            return "C2"
        if check == "where":
            if r["rattle"] == "partial":
                return "C4"
            if (rule, inst) in {(a.upper(), i) for a, i in r["unknown"]}:
                return "C5"
            if not static and rule in skipped(fam):
                return "C3"
            if rule in FLOAT:
                return "B2"
        if check == "mandatory" and r["rattle"] == "partial":
            return "C4"
        if check == "type-where":
            return "C9"
        return None
    if r["ifcos"] == "crash":
        return "B7"
    if check == "syntax":
        return "C1" if any(x in m["path"] for x in ("complex-instance", "two-data")) else "B9"
    if check == "duplicate-id":
        return "B9"
    if check == "derived":
        return "B4"
    if check == "unique":
        return "B6"
    if check == "placement-cycle":
        return "D1"
    if check == "where" and rule in INSTANCE_EQ:
        return "B1"
    if check == "type" and set_duplicate(m, inst):
        return "B5"
    return None


def set_duplicate(m, inst):
    """A rejected value of the instance is an aggregate that names one instance twice."""
    raw = C.model_path(m).read_bytes()
    t = m["tools"].get("ifc-type") or m["tools"]["ifc-exptype"]
    for i, _, a, b in t["result"]["bad"]:
        refs = re.findall(rb"#\d+", raw[a:b])
        if i == inst and raw[a:a + 1] == b"(" and len(refs) != len(set(refs)):
            return True
    return False


RATTLE = ("ifc-certify", "ifc-where", "ifc-type", "ifc-expwhere")


def cost(m):
    """CPU, wall and memory of both sides. The rattle-ifc side is the sum of its programs, run one after another."""
    t = m["tools"]
    names = [n for n in RATTLE if n in t] + ([] if "ifc-type" in t or "ifc-exptype" not in t else ["ifc-exptype"])
    mine, o = [t[n] for n in names], t["ifcopenshell"]
    row = {"ifcopenshell": {"cpu": None if o["timeout"] else o["cpuSeconds"], "wall": o["wallSeconds"], "rssMiB": mib(o["maxRssKiB"]), "timeout": o["timeout"]}}
    if mine:
        row["rattle"] = {"cpu": None if any(x["timeout"] for x in mine) else round(sum(x["cpuSeconds"] for x in mine), 4), "wall": round(sum(x["wallSeconds"] for x in mine), 4),
                         "rssMiB": mib(max((x["maxRssKiB"] or 0) for x in mine) or None), "timeout": any(x["timeout"] for x in mine),
                         "programs": {n: {"cpu": None if t[n]["timeout"] else t[n]["cpuSeconds"], "wall": t[n]["wallSeconds"], "rssMiB": mib(t[n]["maxRssKiB"]), "exit": t[n]["exit"],
                                          "timeout": t[n]["timeout"]} for n in names}}
    return row


def mib(k):
    return round(k / 1024, 1) if k else None


def rate(a, b):
    return round(a / b, 6) if b else None


def aggregate(rows):
    v = Counter(r["verdict"] for r in rows)
    c = Counter()
    for r in rows:
        for k in ("both", "rattleOnly", "ifcopenshellOnly", "whereEvaluated", "whereDiffer"):
            c[k] += r[k]
    done = [r for r in rows if r["verdict"] in ("both-valid", "both-invalid", "rattle-only-invalid", "ifcopenshell-only-invalid")]
    same = v["both-valid"] + v["both-invalid"]
    return {"files": len(rows), "compared": len(done), "sameVerdict": same, "verdictAgreement": rate(same, len(done)), "verdictAgreementWithoutHeader": rate(same + sum(r["onlyHeader"] for r in done), len(done)),
            "ifcopenshellRuleExceptions": sum(r["ruleExceptions"] for r in rows), "verdicts": dict(sorted(v.items())),
            "findingsInBoth": c["both"], "findingsRattleOnly": c["rattleOnly"], "findingsIfcopenshellOnly": c["ifcopenshellOnly"],
            "findingAgreement": rate(c["both"], c["both"] + c["rattleOnly"] + c["ifcopenshellOnly"]),
            "whereVerdicts": c["whereEvaluated"], "whereVerdictsThatDiffer": c["whereDiffer"], "whereAgreement": rate(c["whereEvaluated"] - c["whereDiffer"], c["whereEvaluated"])}


def analyze(work):
    meta, models = C.load(work)
    rows, groups = [], defaultdict(lambda: {"findings": 0, "models": set(), "rules": Counter(), "examples": []})
    for m in models:
        raw = C.model_path(m).read_bytes()
        r = C.compare(m, raw)
        comparable = r["ifcos"] in ("ok", "refused", "crash") and r["rattle"] in ("ok", "partial", "refused")
        classes, where_differ = Counter(), 0  # where_differ leaves out rules that rattle-ifc did not evaluate
        if comparable:
            for side, items in (("rattle", dict.fromkeys(r["rattleOnly"])), ("ifcos", r["ifcosOnly"])):
                for f, exc in sorted(items.items(), key=str):
                    k = classify(m, r, side, f, exc) or "unclassified"
                    classes[k] += 1
                    where_differ += f[0] == "where" and k not in ("A1", "A2", "C3", "C4", "C7")
                    g = groups[k]
                    g["findings"] += 1
                    g["models"].add(m["path"])
                    g["rules"][f"{f[0]} {f[1][:80]}".strip()] += 1
                    if len(g["examples"]) < 5 and m["path"] not in [e["file"] for e in g["examples"]]:
                        g["examples"].append({"file": m["path"], "reportedBy": "rattle-ifc" if side == "rattle" else "ifcopenshell", "check": f[0], "rule": f[1][:80], "instance": f[2]})
        if comparable:
            bad_r, bad_o = r["nRattle"] > 0, r["nIfcos"] > 0
            verdict = {(0, 0): "both-valid", (1, 1): "both-invalid", (1, 0): "rattle-only-invalid", (0, 1): "ifcopenshell-only-invalid"}[bad_r, bad_o]
        else:
            verdict = "timeout" if "timeout" in (r["rattle"], r["ifcos"]) else "not-comparable"
        t = m["tools"]
        said = (t["ifcopenshell"]["result"] or {}).get("statements", [])
        w = (t.get("ifc-where") or t.get("ifc-expwhere") or {}).get("result") or {}
        diff = where_differ
        rows.append({"file": m["path"], "sha256": m["sha256"], "corpus": m["corpus"], "schema": m["schema"], "family": m["family"], "bytes": m["bytes"],
                     "rattleStatus": r["rattle"], "ifcopenshellStatus": r["ifcos"], "verdict": verdict, "onlyHeader": verdict == "ifcopenshell-only-invalid" and set(classes) == {"C6"},
                     "ruleExceptions": sum("rule" in (x["scope"] or "") and x["exception"] not in (None, "AssertionError") for x in said), "rattleFindings": r["nRattle"], "ifcopenshellFindings": r["nIfcos"],
                     "both": r["both"] if comparable else 0, "rattleOnly": len(r["rattleOnly"]) if comparable else 0, "ifcopenshellOnly": len(r["ifcosOnly"]) if comparable else 0,
                     "whereEvaluated": w.get("evaluated", 0) if comparable else 0, "whereUnknown": len(w.get("unknown", [])), "whereDiffer": diff,
                     "differences": dict(sorted(classes.items())), "timeLimitSeconds": m["timeoutSeconds"], "cost": cost(m)})
    return meta, rows, groups


def speed(rows):
    """Only files on which no program ran into the limit and both sides gave a result."""
    ok = [r for r in rows if "rattle" in r["cost"] and not r["cost"]["rattle"]["timeout"] and not r["cost"]["ifcopenshell"]["timeout"]
          and r["rattleStatus"] in ("ok",) and r["ifcopenshellStatus"] == "ok"]
    out = {}
    for name, lo, hi in (("all", 0, 1e18), ("below 10 kB", 0, 1e4), ("10 kB to 100 kB", 1e4, 1e5), ("100 kB to 1 MB", 1e5, 1e6), ("1 MB to 10 MB", 1e6, 1e7), ("10 MB and more", 1e7, 1e18)):
        b = [r for r in ok if lo <= r["bytes"] < hi]
        if not b:
            continue
        ratio = sorted(r["cost"]["ifcopenshell"]["cpu"] / max(r["cost"]["rattle"]["cpu"], 1e-4) for r in b)
        a, o = sum(r["cost"]["rattle"]["cpu"] for r in b), sum(r["cost"]["ifcopenshell"]["cpu"] for r in b)
        out[name] = {"files": len(b), "rattleCpuSeconds": round(a, 2), "ifcopenshellCpuSeconds": round(o, 2), "totalCpuRatio": round(o / a, 2),
                     "medianCpuRatio": round(statistics.median(ratio), 2), "minCpuRatio": round(ratio[0], 2), "maxCpuRatio": round(ratio[-1], 2),
                     "rattleSlowerOn": sum(x < 1 for x in ratio),
                     "medianPeakMiB": {"rattle": statistics.median(r["cost"]["rattle"]["rssMiB"] for r in b), "ifcopenshell": statistics.median(r["cost"]["ifcopenshell"]["rssMiB"] for r in b)}}
    return out


def main(args):
    from report import write
    meta, rows, groups = analyze(args.work)
    return write(args, meta, rows, groups)


if __name__ == "__main__":
    import sys
    meta, rows, groups = analyze(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/bsmart-work"))
    for name, sel in (("corpus", [r for r in rows if r["corpus"] != "crafted"]), ("crafted", [r for r in rows if r["corpus"] == "crafted"])):
        print(name, json.dumps(aggregate(sel)))
    print(json.dumps(speed([r for r in rows if r["corpus"] != "crafted"]), indent=1))
    for k, g in sorted(groups.items()):
        print(k, g["findings"], len(g["models"]), g["rules"].most_common(9 if k != "unclassified" else 60))
        if k == "unclassified":
            print("   ", g["examples"], sorted(g["models"])[:30])
    print([(r["file"], r["schema"], r["rattleStatus"], r["ifcopenshellStatus"]) for r in rows if r["verdict"] in ("timeout", "not-comparable")][:20])
