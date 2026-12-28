"""Adapter for ifcopenshell.validate. Also turns its log into neutral findings."""
import json
from pathlib import Path
import re
import subprocess

NAME = "ifcopenshell"
CAPABILITIES = {"syntax", "schema", "strings"}
WORKER = Path(__file__).with_name("ifcos_worker.py")
MESSAGE = [  # order matters
    ("header", r"header entity|^For instance:\s+FILE_"),
    ("unknown-entity", r"Entity with name .* not found in schema"), ("dangling-reference", r"Instance reference #\d+ used by .* not found"),
    ("arity", r"Expected \d+ attribute values, found \d+"), ("duplicate-id", r"(?i)duplicate|already|overwrit"),
    ("type", r"An enumeration literal|Unable to|not valid for type|Invalid attribute value"), ("abstract", r"^Entity (\w+) is abstract"),
    ("globalid", r"IfcGloballyUniqueId base64 validation"), ("unique", r"Rule (Ifc\w+\.UR\d+):"), ("mandatory", r"^Attribute not optional"),
    ("derived", r"^Attribute is derived in subtype"), ("inverse", r"^With inverse:"), ("type", r"^With attribute:"),
]
KEYWORD = re.compile(r"#\d+\s*=\s*(\w+)")


def findings(result):
    """[(check, rule, instance, exception)] from the worker's JSON document."""
    out = []
    if result.get("crash"):
        kind = "syntax" if "yntax error" in result["crash"] else "unsupported-schema" if "nsupported schema" in result["crash"] else "crash"
        out.append((kind, None, None, result["crash"]))
    for s in result["statements"]:
        if s["level"] not in ("error", "warning"):
            continue
        scope, rule, i, exc = s["scope"], s["attribute"], s["id"], s.get("exception")
        if scope == "global_rule":
            out.append(("global-rule", rule, None, exc))
        elif scope == "simpletype_rule" and rule:
            out.append(("type-where", rule, i, exc))
        elif scope == "entity_rule" and rule:
            out.append(("where", rule, i, exc))
        else:
            m = s["message"]
            if m.startswith("Unsupported schema"):
                out.append(("unsupported-schema", None, None, None))
                continue
            check, hit = next(((c, h) for c, p in MESSAGE if (h := re.search(p, m))), ("other", None))
            if check in ("abstract", "unique"):
                rule = hit[1]
            elif check == "globalid":
                rule = "IfcRoot.GlobalId"
            elif check in ("arity", "unknown-entity", "dangling-reference", "duplicate-id", "header"):
                rule = None
            elif check == "other":
                rule = m[:160]
            out.append((check, rule, i, exc))
    return list(dict.fromkeys(out))


class Validator:
    def __init__(self, python):
        self.python = python

    def worker(self, raw, *extra):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".ifc") as f:
            f.write(raw)
            f.flush()
            p = subprocess.run([str(self.python), str(WORKER), f.name, *extra], capture_output=True, timeout=120)
        try:
            return json.loads(p.stdout)
        except ValueError:
            return {"crash": f"exit {p.returncode}", "statements": [], "opened": False, "string": None}

    def syntax(self, raw):
        r = self.worker(raw)
        bad = r.get("crash") or any(s["scope"] == "schema" and s["attribute"] is None for s in r["statements"])
        return "reject" if bad else "accept"

    def validate(self, raw, schema):
        return [f[:3] for f in findings(self.worker(raw))]

    def string(self, raw, schema, instance, slot):
        return self.worker(raw, str(instance), str(slot)).get("string")
