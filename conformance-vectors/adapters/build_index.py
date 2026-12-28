#!/usr/bin/env python3
"""Write schema-index.json: the names that turn positions in rattle-ifc reports into EXPRESS names.

  build_index.py SCHEMA_DIR EXPRESS_FRONT_DIR
"""
import json
from pathlib import Path
import re
import sys

schemas, front = map(Path, sys.argv[1:3])
sys.path.insert(0, str(front))
import express_front as x  # noqa: E402

out = {}
for key, name in (("IFC2X3", "IFC2X3_TC1"), ("IFC4", "IFC4_ADD2_TC1"), ("IFC4X1", "IFC4X1"), ("IFC4X2", "IFC4X2"), ("IFC4X3", "IFC4X3")):
    text = (schemas / f"{name}.exp").read_text(encoding="utf-8-sig")
    case = {}
    for m in re.finditer(r"\b(?:ENTITY|TYPE)\s+(\w+)|^\s*(\w+)\s*:", text, re.M):
        n = m[1] or m[2]
        case.setdefault(n.upper(), n)
    _, decls = x.parse(text)
    types = {d.name: d for d in decls if isinstance(d, x.TypeDecl)}

    def sign_rule(ty):
        """The label of a WHERE rule SELF > 0 or SELF >= 0 on a declared type or one it is based on."""
        while ty[0] == "named" and ty[1] in types:
            t = types[ty[1]]
            for label, e, _ in t.where:
                if e.op in (">", ">=") and e.args[0].op == "name" and e.args[0].args[0] == "SELF":
                    return f"{case[t.name]}.{label}"
            ty = t.type
        return ""

    def attr(a):
        r = sign_rule(a.type)
        return f"{case[a.name]}:{r}" if r else case[a.name]
    ents = {}
    for d in sorted((d for d in decls if isinstance(d, x.Entity)), key=lambda d: d.name):
        ents[case[d.name]] = [case[d.parents[0]] if d.parents else "", [attr(a) for a in d.explicit if not a.owner],
                              [case.get(a.name, a.name) for a in d.inverse], [u[0] for u in d.unique]]
    out[key] = ents
(Path(__file__).parent / "schema-index.json").write_text(json.dumps(out, separators=(",", ":")) + "\n")
print({k: len(v) for k, v in out.items()})
