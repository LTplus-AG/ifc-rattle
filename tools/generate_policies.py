"""Compile physical IFC fields and direct decimal sign rules into Rattle modules.

The two schema digests are fixed. Rattle consumes generated tables without
loading EXPRESS or invoking Python at runtime. This offline lowering is outside
the dispatch proof. Tables include abstractness, presence, derived markers,
GlobalId spelling and necessary sign conditions for numeric fields. INTEGER
syntax and interval upper bounds still need separate checks. The Python
domain evaluator handles both ends of bounded predicates.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
from pathlib import Path
import re

import express
from typed_graph import SCHEMAS


OUTPUT = Path(__file__).resolve().parents[1] / "bindingcli" / "src"
REVISIONS = {
    "ifc4": ("IFC4_ADD2_TC1.exp", "IFC4_ADD2_TC1"),
    "ifc4x3": ("IFC4X3.exp", "IFC4X3_DEV_923b0514"),
}
SIGN = re.compile(r"([A-Z][A-Z0-9_]*)\s*(>=|>)\s*0(?:\.0*)?")


INTERVAL = re.compile(r"\{\s*([01])(?:\.0)?\s*(<=?)\s*SELF\s*<=\s*\d+(?:\.0)?\s*\}")
GUARDED = re.compile(r"\(NOT EXISTS\((\w+)\)\) OR \(\1 (>=|>) 0(?:\.0*)?\)")
# For the optional operator scales, missing Scale defaults to one and
# missing Scale2/Scale3 default to the already-positive parent scale.
SCALE = re.compile(r"\b(SCL[23]?)\s*:\s*IFCREAL\s*:=\s*NVL\(\s*(SCALE[23]?)\s*,\s*"
                   r"(1\.0|SELF\\IFCCARTESIANTRANSFORMATIONOPERATOR\.SCL)\s*\)\s*;")


def _restrictions(raw):
    """Keep only whole WHERE predicates. Ignore functions, RULEs and comments."""
    # A quoted token must not disappear and accidentally turn into a sign test.
    text = express._SKIP.sub(lambda m: " '' " if m[0].startswith("'") else " ",
                             raw.decode("utf-8-sig"))
    domains, fields = {}, defaultdict(dict)
    for block in express._BLOCK.finditer(text):
        kind, owner, body = block.groups()
        if kind not in ("TYPE", "ENTITY"):
            continue
        where = re.split(r"\bWHERE\b", body, maxsplit=1, flags=re.I)
        if len(where) == 1:
            continue
        predicates = [clause.partition(":")[2].strip().upper()
                      for clause in where[1].split(";") if clause.strip()]
        name = owner.upper()
        if kind == "TYPE":
            only = predicates[0] if len(predicates) == 1 else ""
            direct = SIGN.fullmatch(only)
            interval = INTERVAL.fullmatch(only)
            if direct and direct[1] == "SELF":
                domains[name] = direct[2]
            elif interval:
                domains[name] = ">" if interval[1] == "1" or interval[2] == "<" else ">="
        else:
            scales = {}
            for derived, attr, default in SCALE.findall(where[0].upper()):
                if derived[3:] != attr[5:] or (derived == "SCL") != (default == "1.0"):
                    raise ValueError(f"unexpected scale default on {name}.{derived}")
                scales[derived] = attr
            for predicate in predicates:
                match = SIGN.fullmatch(predicate) or GUARDED.fullmatch(" ".join(predicate.split()))
                if match:
                    field, op = match.groups()
                    field = scales.get(field, field)
                    if fields[name].setdefault(field, op) != op:
                        raise ValueError(f"conflicting entity rules on {name}.{field}")
    return domains, fields


def _required(entity, field, declared, entities, types, domains, restrictions):
    """Resolve named numeric aliases and the property's inherited constraints."""
    signs, visited = set(), set()
    while declared in types:
        if declared in visited:
            raise ValueError(f"cyclic alias at {declared}")
        visited.add(declared)
        if declared == "IFCGLOBALLYUNIQUEID":
            return 7
        if declared in domains:
            signs.add(domains[declared])
        declared = types[declared]
    if declared not in ("REAL", "NUMBER", "INTEGER"):
        return 0
    owner = entity
    while owner:
        if field in restrictions[owner]:
            signs.add(restrictions[owner][field])
        owner = entities[owner]["parent"]
    if len(signs) > 1:
        raise ValueError(f"conflicting sign rules on {entity}.{field}")
    return {None: 0, ">": 3, ">=": 5}[next(iter(signs), None)]


def _compile(raw, path):
    entities, types = express.parse(raw, path)
    domains, restrictions = _restrictions(raw)
    result = {}
    for name in sorted(entities):
        codes = []
        for field, declared, optional, derived in entities[name]["fields"]:
            if derived:
                codes.append("2")
                continue
            required = _required(name, field.upper(), declared, entities, types, domains, restrictions)
            codes.append(str(required + int(optional)))
        result[name] = "".join(codes)
    return result, {name for name in entities if entities[name]["abstract"]}


def policies(schema: Path) -> dict[str, str]:
    """Return uppercase entity names with their flattened ASCII slot codes."""
    raw = schema.read_bytes()
    if hashlib.sha256(raw).hexdigest() not in SCHEMAS:
        raise ValueError(f"{schema}: schema digest is not pinned")
    return _compile(raw, schema)[0]


def render(rows, abstract, revision, digest):
    # Keep the generated routines small. Each insertion pairs a literal name
    # and its literal field policy, so no secondary format parser is required.
    lines = [f"// Generated by tools/generate_policies.py from {revision}.",
             f"// SHA-256 {digest}",
             "// 0/1 mandatory/optional, 2 derived, 3/4 positive, 5/6 nonnegative, 7/8 GlobalId.",
             "",
             "fn add(out: &mut Vec<(Vec<u8>, Vec<u8>, bool)>, name: &[u8], codes: &[u8], is_abstract: bool) {",
             "    let mut key = Vec::new();",
             "    key.extend_from_slice(name);",
             "    let mut policy = Vec::new();",
             "    policy.extend_from_slice(codes);",
             "    out.push((key, policy, is_abstract));",
             "}", ""]
    names = sorted(rows)
    chunks = range(0, len(names), 24)
    for offset in chunks:
        lines.append(f"fn part_{offset}(out: &mut Vec<(Vec<u8>, Vec<u8>, bool)>) {{")
        for name in names[offset:offset + 24]:
            flag = "true" if name in abstract else "false"
            lines.append(f'    add(out, b"{name}", b"{rows[name]}", {flag});')
        lines.extend(["}", ""])
    lines.extend(["pub fn table() -> Vec<(Vec<u8>, Vec<u8>, bool)> {", "    let mut out = Vec::new();"])
    lines.extend(f"    part_{offset}(&mut out);" for offset in chunks)
    lines.extend(["    out", "}", ""])
    return "\n".join(lines).encode("ascii")


def _check_semantics(path, rows, abstract):
    """Cross-check sign codes independently with the expression-tree adapters."""
    from domains import Domains
    from express_ast import rules, zero_constraint
    from layouts import slot_digits
    from typed_graph import Graph

    graph = Graph(path)
    if set(rows) != set(graph.entities):
        raise ValueError(f"{path}: entity set mismatch")
    predicates = Domains(path).rules
    headers = express._SKIP.sub(" ", path.read_text(encoding="utf-8-sig"))
    expected = {key.upper() for key in re.findall(r"\bENTITY\s+(\w+)\s+ABSTRACT\b", headers, re.I)}
    if expected != abstract:
        raise ValueError(f"{path}: abstract declaration mismatch")
    entities, derived_attrs = rules(path, graph)
    erase_sign = str.maketrans("345678", "010101")
    for name, info in graph.entities.items():
        fields = info["fields"]
        if rows[name].translate(erase_sign) != slot_digits(fields):
            raise ValueError(f"{name}: layout mismatch")
        inherited = [(owner, tree) for owner, clauses in entities.items() if graph.subtype(name, owner)
                     for tree in clauses.values()]
        for (field, declared, _, derived), code in zip(fields, rows[name]):
            if derived:
                continue
            identifier = False
            signs = set()
            while declared in graph.types:
                identifier |= declared == "IFCGLOBALLYUNIQUEID"
                for _, kind, *bounds in predicates.get(declared, ()):
                    if kind == "range":
                        signs.add(bounds[0] != "0" or bounds[1])
                declared = graph.types[declared]
            if (code in "78") != identifier:
                raise ValueError(f"{name}.{field}: identifier mismatch")
            if declared in ("REAL", "NUMBER", "INTEGER"):
                for owner, tree in inherited:
                    constraint = zero_constraint(owner, tree, derived_attrs)
                    if constraint and constraint[0] == field.upper():
                        signs.add(constraint[1])
            else:
                signs.clear()
            actual = {True} if code in "34" else {False} if code in "56" else set()
            if actual != signs:
                raise ValueError(f"{name}.{field}: decimal sign mismatch")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("schemas", type=Path, help="directory containing both pinned EXPRESS files")
    cli.add_argument("--check", action="store_true", help="verify generated files without writing")
    args = cli.parse_args()
    generated = {}
    for module, (filename, revision) in REVISIONS.items():
        path = args.schemas / filename
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if SCHEMAS.get(digest) != revision:
            cli.error(f"{path}: expected the pinned {revision} schema")
        rows, abstract = _compile(raw, path)
        if args.check:
            _check_semantics(path, rows, abstract)
        generated[OUTPUT / f"{module}.rt"] = render(rows, abstract, revision, digest)
        counts = Counter("".join(rows.values()))
        print(f"{revision} {len(rows)} entities ({len(abstract)} abstract), {sum(counts.values())} slots, "
              f"{counts['3'] + counts['4']} positive and {counts['5'] + counts['6']} nonnegative")
    if args.check:
        stale = [str(path) for path, data in generated.items() if not path.is_file() or path.read_bytes() != data]
        if stale:
            cli.error("missing or stale generated policies in " + ", ".join(stale))
    else:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        for path, data in generated.items():
            path.write_bytes(data)


if __name__ == "__main__":
    main()
