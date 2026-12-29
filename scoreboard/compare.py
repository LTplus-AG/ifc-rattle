"""Turn the cached raw results of both tools into comparable sets of findings. Starts only ifc-check."""
from decimal import Decimal
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "conformance-vectors"))
from adapters import ifcos, rattle  # noqa: E402
from adapters.names import names  # noqa: E402

DIST = ROOT / "dist"
LITE = ROOT.parent / "ifc-lite-rattle"
SCHEMAS = LITE / "packages/codegen/schemas"
EXP = {"IFC4": "IFC4_ADD2_TC1", "IFC2X3": "IFC2X3_TC1"}
CHECK = {1: "syntax", 2: "duplicate-id", 3: "dangling-reference"}
ROW = re.compile(rb"#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\(")
FIXTURES = Path(os.environ.get("IFC_FIXTURES", Path.home() / "race-models/tests/models"))
CORPUS_DIRS = {"ifc-lite-fixtures": (FIXTURES, "tests/models/"), "ifc-lite-repository": (LITE, "")}


def model_path(m):
    if m["corpus"] == "crafted":
        return ROOT / m["path"]
    base, prefix = CORPUS_DIRS[m["corpus"]]
    return base / m["path"][len(prefix):]


@lru_cache(None)
def rule_names(fam):
    if fam in ("IFC4", "IFC4X3"):
        return {r["id"]: r["name"] for r in json.loads((DIST / f"{fam.lower()}.where.json").read_text())["rules"]}
    exp = (SCHEMAS / f"{EXP.get(fam, fam)}.exp").read_bytes()
    p = subprocess.run([str(DIST / "ifc-expwhere")], input=b"M\n%d\n" % len(exp) + exp, capture_output=True, check=True)
    meta = json.loads(p.stdout)
    return {r.get("id", i): r["name"] for i, r in enumerate(meta["rules"])}


@lru_cache(None)
def express(fam):
    """(numeric types with a range rule: NAME -> (rule, [(relation, bound)]), declared type of each attribute: ENTITY.ATTR -> NAME)."""
    text = (SCHEMAS / f"{EXP.get(fam, fam)}.exp").read_text(encoding="latin-1")
    ranges = {}
    for m in re.finditer(r"\bTYPE\s+(\w+)\s*=\s*\w+\s*;\s*WHERE\s+(\w+)\s*:([^;]*);\s*END_TYPE", text):
        b = re.fullmatch(r"\s*(?:\{\s*([\d.]+)\s*(<=?)\s*SELF\s*(<=?)\s*([\d.]+)\s*\}|SELF\s*(>=?)\s*([\d.]+))\s*", m[3])
        if b:
            ranges[m[1].upper()] = (f"{m[1]}.{m[2]}", [(b[5], Decimal(b[6]))] if b[5] else [(b[2].replace("<", ">"), Decimal(b[1])), (b[3], Decimal(b[4]))])
    attrs = {}
    for m in re.finditer(r"\bENTITY\s+(\w+)(.*?)END_ENTITY", text, re.S):
        head = re.split(r"\b(?:DERIVE|INVERSE|UNIQUE|WHERE)\b", m[2])[0]
        for a in re.finditer(r"(\w+)\s*:\s*([^;]*);", head):
            attrs[f"{m[1]}.{a[1]}".upper()] = a[2].split()[-1].upper()
    return ranges, attrs


HOLDS = {">": Decimal.__gt__, ">=": Decimal.__ge__, "<": Decimal.__lt__, "<=": Decimal.__le__}
WRAPPED = re.compile(r"([A-Z]\w*)\s*\(\s*([+-]?\d[\d.]*(?:E[+-]?\d+)?)\s*\)", re.I)
NUMBER = re.compile(r"[+-]?\d[\d.]*(?:E[+-]?\d+)?", re.I)


def range_rules(fam, declared, cell):
    """Range rules of defined types that a rejected cell violates. None of them: the cell has the wrong type."""
    ranges = express(fam)[0]
    values = WRAPPED.findall(cell) or [(declared, x) for x in NUMBER.findall(cell)] if "'" not in cell and "#" not in cell else []
    return {ranges[t.upper()][0] for t, x in values if t.upper() in ranges and not all(HOLDS[o](Decimal(x), b) for o, b in ranges[t.upper()][1])}


def typed_findings(fam, bad, raw, keyword):
    """Findings of ifc-type and ifc-exptype that ifc-certify does not have already.

    A cell with a ledger code is an `L` line of ifc-certify, so it is left out here.
    """
    n, out = names(fam), []
    for ident, slot, a, b, ledger in bad:
        e = keyword(ident)
        attr = n.slot(e, slot)[0]
        if ledger or not attr:
            continue
        owner = next((c for c in n.chain(e) if f"{c}.{attr}".upper() in express(fam)[1]), e)
        rules = range_rules(fam, express(fam)[1].get(f"{owner}.{attr}".upper(), ""), raw[a:b].decode("latin-1"))
        out += [("type-where", q, ident) for q in sorted(rules)] or [("type", f"{e}.{attr}", ident)]
    return out


def keywords(raw, wanted):
    """Entity name of the instances that a finding names."""
    out = {}
    if wanted:
        for m in ROW.finditer(raw):
            i = int(m[1])
            if i in wanted and i not in out:
                out[i] = m[2].decode().upper()
    return out


def rattle_findings(m, raw):
    """(status, findings, unknown WHERE verdicts). status: ok, partial, refused."""
    fam, t = m["family"], m["tools"]
    if not fam:
        return "unsupported-schema", set(), []
    cert, typed = t["ifc-certify"], t["ifc-type"] if fam in ("IFC4", "IFC4X3") else t["ifc-exptype"]
    where = t["ifc-where"] if fam in ("IFC4", "IFC4X3") else t["ifc-expwhere"]
    if any(x["timeout"] for x in (cert, typed, where)):
        return "timeout", set(), []
    if cert["exit"] not in (0, 1) or cert["result"] is None:
        rc = subprocess.run([str(DIST / "ifc-check")], input=raw, capture_output=True).returncode
        return "refused", {(CHECK.get(rc, "refused"), "", None)}, []
    lines = cert["result"]["lines"]
    false = where["result"]["false"] if where["result"] else []
    unknown = where["result"]["unknown"] if where["result"] else []
    bad = typed["result"]["bad"] if typed["result"] else []
    wanted = {int(x) for l in lines for x in l.split()[1:3] if x.isdigit()} | {i for _, i in false} | {b[0] for b in bad}
    kw = keywords(raw, wanted)
    n = names(fam)
    keyword = lambda i: n.by_upper.get(kw.get(i, ""), next(iter(n.ent)))
    out = rattle.findings(fam, lines, false, rule_names(fam), [], keyword) + typed_findings(fam, bad, raw, keyword)
    out += [("string-escape", "", int(x.split()[1])) for x in lines if x.startswith("X ")]
    ok = where["exit"] == 0 and typed["exit"] == 0
    return "ok" if ok else "partial", {f for f in map(canon, out)}, [(rule_names(fam)[r], i) for r, i in unknown]


def canon(f):
    """Names without case, and only the parts that both tools state."""
    check, rule, inst = f[:3]
    rule = (rule or "").upper()
    if check in ("arity", "abstract", "type", "syntax", "dangling-reference", "duplicate-id", "unknown-entity", "unsupported-schema", "header"):
        rule = ""  # a parse-time type message of ifcopenshell has no attribute name
    if check in ("mandatory", "derived", "globalid", "inverse"):
        rule = rule.rsplit(".", 1)[-1]
    if check in ("syntax", "dangling-reference", "duplicate-id", "unknown-entity", "unique", "global-rule"):
        inst = None  # the tools name different members of a colliding pair
    return check, rule, inst


def ifcos_findings(m):
    """(status, {finding: exception})."""
    t = m["tools"]["ifcopenshell"]
    if t["timeout"]:
        return "timeout", {}
    if t["result"] is None:
        return "died", {}
    fs = ifcos.findings(t["result"])
    out = {canon(f): f[3] for f in fs}
    crash = t["result"].get("crash")
    kinds = {f[0] for f in fs}
    status = ("unsupported-schema" if "unsupported-schema" in kinds else "refused" if "syntax" in kinds else "crash" if crash else "ok")
    return status, out


def compare(m, raw):
    """Pair the findings of one model. Two names for one defect are one finding."""
    a, fa, unknown = rattle_findings(m, raw)
    b, fb = ifcos_findings(m)
    left, right, both = set(fa) - set(fb), set(fb) - fa, len(fa & set(fb))
    # A GlobalId message is cut after 700 characters if the instance is long, before the part that names the check.
    for f in [f for f in right if f[0] == "other" and f[1].startswith("ON INSTANCE:")]:
        g = ("globalid", "GLOBALID", f[2])
        if g in left:
            left.discard(g), right.discard(f)
            both += 1
    typed = {f[2] for f in right if f[0] == "type"}
    # "*" for an attribute that is not derived: "derived" in rattle-ifc, "not valid for type" in IfcOpenShell.
    star = {f for f in left if f[0] == "derived" and f[2] in typed}
    both += len(star)
    left -= star
    right -= {("type", "", f[2]) for f in star}
    # A broken string escape: one finding per instance in rattle-ifc. ifcopenshell names each digit, or stops with a syntax error.
    for f in sorted(f for f in left if f[0] == "string-escape"):
        same = {g for g in right if g[0] == "other" and "HEXADECIMAL" in g[1] and g[2] == f[2]} or {g for g in right if g[0] == "syntax"}
        if same:
            both += 1
            left.discard(f)
            right -= same
    # An undeclared type name in a SELECT: a type error in rattle-ifc, an unknown entity in IfcOpenShell.
    ids = {s["id"] or int(q[1]) for s in (m["tools"]["ifcopenshell"]["result"] or {}).get("statements", []) if "not found in schema" in s["message"]
           and (q := re.search(r"#(\d+)\s*=", s["message"]) or s["id"])}
    hit = {f for f in left | {x for x in fa if x[0] == "type"} if f[0] == "type" and f[2] in ids}
    if hit:
        both += len(hit & left)
        left -= hit
        right.discard(("unknown-entity", "", None))
    if a == "refused" and ("refused", "", None) in left and ("unknown-entity", "", None) in right:
        both += 1
        left.discard(("refused", "", None)), right.discard(("unknown-entity", "", None))
    # An open string swallows the attributes after it: a syntax error in rattle-ifc, a wrong count in IfcOpenShell.
    if ("syntax", "", None) in left and (short := [f for f in right if f[0] == "arity"]):
        both += 1
        left.discard(("syntax", "", None)), right.discard(short[0])
    return {"rattle": a, "ifcos": b, "both": both, "rattleOnly": left, "ifcosOnly": {f: fb[f] for f in right}, "unknown": unknown,
            "nRattle": len(fa), "nIfcos": len(fb)}


def load(work):
    models, meta = {}, []
    for f in sorted(work.glob("index-*.json")):
        d = json.loads(f.read_text())
        meta.append({k: v for k, v in d.items() if k != "models"} | {"index": f.stem[6:]})
        for m in d["models"]:
            m["timeoutSeconds"] = d["timeoutSeconds"]
            if m["sha256"] in models and models[m["sha256"]]["timeoutSeconds"] > m["timeoutSeconds"]:
                continue
            models[m["sha256"]] = m
    return meta, sorted(models.values(), key=lambda m: (m["corpus"] == "crafted", m["path"]))
