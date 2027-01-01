"""Adapter for the rattle-ifc binaries. Also turns their reduced reports into neutral findings."""
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess

from . import NotSupported
from .names import names

NAME = "rattle-ifc"
# Cases that the programs answer with NOT SUPPORTED, and why. Any other case with that answer fails.
NOT_SUPPORTED = {
    "step21/escape-s-apostrophe": r"correct by our reading of the standard, but the programs do not support \S\' in a text",
}
CAPABILITIES = {"syntax", "schema", "strings", "placements"}  # no "part21-extended": see README.md
ROW = re.compile(r"R (\d+) (\d+) (\d+) (\d+) (\d+)")
PLACEMENT = {3: "placement-cycle", 4: "placement-depth"}  # codes 5 to 8 repeat WHERE rules and type errors


def findings(family, certify, where, rule_names, typed, keyword):
    """[(check, rule, instance)] from the finding lines of the binaries.

    certify: lines after the summary. where: [[rule, instance]] with verdict FALSE.
    typed: [[instance, slot, ...]] outside their domain. keyword: instance -> entity name.
    """
    n, out = names(family), []
    for line in certify:
        tag, *v = line.split()
        v = [int(q) for q in v if q.lstrip("-").isdigit()]
        if tag == "A":
            e = keyword(v[0])
            if v[3] & 1:
                out.append(("arity", e, v[0]))
            if v[3] & 2:
                out.append(("abstract", e, v[0]))
        elif tag == "L":
            ident, slot, _, _, policy, verdict = v
            e = keyword(ident)
            attr, sign = n.slot(e, slot)
            if verdict == 1:
                out.append(("mandatory", f"{e}.{attr}", ident))
            elif verdict == 2:
                out.append(("derived", f"{e}.{attr}", ident))
            elif verdict == 3:
                out.append(("type-where", "IfcPositiveRatioMeasure.WR1", ident))
            elif verdict == 4 and sign:  # otherwise it repeats IfcQuantityLength.WR22, which the WHERE engine reports
                out.append(("type-where", sign, ident))
            elif verdict == 7:
                out.append(("globalid", f"{e}.{attr}", ident))
        elif tag == "I":
            out.append(("inverse", n.inverses[v[0]], v[1]))
        elif tag == "U":
            out.append(("unique", n.uniques[v[0]], v[1]))
        elif tag == "J":
            out.append(("global-rule", "IfcSingleProjectInstance", None))
        elif tag == "E" and v[1] in PLACEMENT:
            out.append((PLACEMENT[v[1]], "IfcLocalPlacement.PlacementRelTo", v[0]))
        # W repeats IfcShapeModel.WR11, which the WHERE engine reports too.
    for rule, ident in where:
        e, label = rule_names[rule].split(".", 1)
        out.append(("where", f"{n.by_upper.get(e.upper(), e)}.{label}", ident))
    for ident, slot, *_ in typed:
        e = keyword(ident)
        attr = n.slot(e, slot)[0]
        if attr:
            out.append(("type", f"{e}.{attr}", ident))
    return list(dict.fromkeys(out))


class Validator:
    def __init__(self, dist):
        self.dist = Path(dist).resolve()
        self.rules = {}
        for k in ("ifc4", "ifc4x3"):
            self.rules[k] = {r["id"]: r["name"] for r in json.loads((self.dist / f"{k}.where.json").read_text())["rules"]}

    def call(self, tool, *parts):
        p = subprocess.run([str(self.dist / tool)], input=b"".join(parts), capture_output=True, timeout=60)
        if p.returncode == 65 and p.stdout == b"NOT SUPPORTED\n":
            raise NotSupported
        return p.returncode, p.stdout.decode("ascii")

    def syntax(self, raw):
        """accept or reject, for the exchange structure alone."""
        rc, out = self.call("ifc-parse", raw)
        return "accept" if rc == 0 and not re.search(r"^E ", out, re.M) else "reject"

    def validate(self, raw, schema):
        family = "IFC4X3" if schema.upper().startswith("IFC4X3") else "IFC4"
        key = family.lower()
        audit = self.call("ifc-check", raw)[0]
        if audit:
            return [({1: "syntax", 2: "duplicate-id", 3: "dangling-reference"}.get(audit, "refused"), None, None)]
        rows = {int(m[1]): raw[int(m[2]):int(m[3])].decode().upper() for m in ROW.finditer(self.call("ifc-parse", raw)[1])}
        n = names(family)
        if any(k not in n.by_upper for k in rows.values()):
            return [("unknown-entity", None, None)]
        rc, cert = self.call("ifc-schema-check", b"C4\n" if family == "IFC4" else b"C3\n", raw)
        if rc not in (0, 1):
            return [("refused", None, None)]
        rc_w, where = self.call("ifc-where", (self.dist / f"{key}.wherebin").read_bytes(), raw)
        rc_t, typed = self.call("ifc-type", (self.dist / f"{key}.typebin").read_bytes(), raw)
        false = [[int(a), int(b)] for a, b in re.findall(r"^V (\d+) (\d+) 0$", where, re.M)]
        bad = []
        for line in typed.splitlines():
            f = line.split()
            bad += [[int(f[1]), i // 4] for i in range(0, len(f) - 4, 4) if f[4 + i + 3] == "0" and f[4 + i + 2] == "0"]
        out = findings(family, [q for q in cert.splitlines()[2:] if not q.startswith("P ")], false, self.rules[key], bad,
                       lambda i: n.by_upper[rows[i]])
        # The WHERE engine needs the declared number of attributes in every row, and says nothing otherwise.
        if rc_w and not any(c == "arity" for c, _, _ in out) or rc_t:
            out.append(("refused", None, None))
        return out

    def string(self, raw, schema, instance, slot):
        rc, out = self.call("ifc-bind", b"4\n" if not schema.upper().startswith("IFC4X3") else b"3\n", raw)
        for line in out.splitlines():
            f = line.split()
            if rc == 0 and int(f[1]) == instance:
                a, b = map(int, f[5 + 4 * slot:7 + 4 * slot])
                rc, text = self.call("ifc-str", b"D\n", raw[a:b])
                return "".join(chr(int(c[2:], 16)) for c in text.split()[1:]) if rc == 0 else None
        return None

    def placement(self, raw, schema, instance):
        _, out = self.call("ifc-place", b"%d\n" % instance, raw)
        f = out.split()
        if f[0] == "I":
            return "irrational"
        if f[0] != "P":
            return "error"
        d, m = int(f[3]), list(map(int, f[4:16]))
        return [[str(Fraction(q, d)) for q in m[i:i + 4]] for i in (0, 4, 8)]
