"""Consume the complete Rattle field ledger. No per-instance requests are sent."""
from collections import Counter
import hashlib
import re
import subprocess

from layouts import slot_digits

PROFILE = {"IFC4_ADD2_TC1": b"4\n", "IFC4X3_DEV_923b0514": b"3\n"}
MARKER = "012010101"
RULES = ("ok", "required", "derived", "IfcPositiveRatioMeasure.WR1",
         "decimal_sign", "decimal_required", "extra_field", "global_id")


def read(source, graph, binary, claim=None):
    """Present only a complete, freshly checked result for the supplied bytes."""
    graph.require_source(source)
    request = PROFILE[graph.schema] + source
    output = subprocess.run([binary], input=request, stdout=subprocess.PIPE, check=True).stdout
    if claim is not None and output != claim:
        raise ValueError("ledger differs from the complete output for this file and schema")
    names = sorted(graph.entities)
    layouts = {name: slot_digits(entity["fields"]) for name, entity in graph.entities.items()}
    lines = output.splitlines(keepends=True)
    if len(lines) != len(graph.nodes):
        raise ValueError("wrong ledger row count")
    findings, arities, layout, abstract = [], [], set(), []
    outcomes = Counter()
    fields = 0
    for node, row in zip(graph.nodes.values(), lines):
        if not re.fullmatch(rb"R(?: (?:0|[1-9][0-9]{0,19}))+\n", row):
            raise ValueError("malformed ledger row")
        ident, index, arity, status, *data = map(int, row.split()[1:])
        attrs = node.attributes
        slots = layouts[node.name]
        if (ident != node.id or index >= len(names) or names[index] != node.name
                or arity != len(slots) or len(data) != 4 * len(attrs)):
            raise ValueError(f"ledger row disagreement at #{node.id}")
        expected = int(len(attrs) != arity) + 2 * int(graph.entities[node.name]["abstract"])
        if status != expected:
            raise ValueError(f"ledger row status disagreement at #{ident}")
        if status & 2:
            abstract.append(ident)
        if status & 1:
            layout.add(ident)
            arities.append([ident, arity, len(attrs)])
        for i, (field, value) in enumerate(attrs.items()):
            start, end, policy, result = data[4*i:4*i+4]
            if ((start, end) != (value.start, value.end) or not 0 <= result < len(RULES)
                    or (i >= arity and (policy, result) != (255, 6))
                    or (i < arity and (not 48 <= policy <= 56 or MARKER[policy-48] != slots[i] or result == 6))):
                raise ValueError(f"ledger field disagreement at #{ident}.{field}")
            fields += 1
            outcomes[RULES[result]] += 1
            if not result:
                continue
            if result in (1, 2, 6):
                layout.add(ident)
            rule = RULES[result]
            token = value
            if result == 3:
                if value.kind != "typed" or value.data[0] != "IFCPOSITIVERATIOMEASURE":
                    raise ValueError("ledger wrapper disagreement")
                token = value.data[1]
            if result == 4 and node.name == "IFCQUANTITYLENGTH" and field == "LengthValue":
                rule = "IfcQuantityLength.WR22"
            findings.append({"id": ident, "entity": node.name, "field": field, "index": i,
                             "policy": policy, "verdict": result, "rule": rule,
                             "field_span": [start, end], "span": [token.start, token.end],
                             "token": source[token.start:token.end].decode("latin1")})
    return {"source_sha256": hashlib.sha256(source).hexdigest(), "schema": graph.schema,
            "ledger_sha256": hashlib.sha256(output).hexdigest(), "rows": len(lines),
            "fields": fields, "outcomes": dict(outcomes), "layout_errors": sorted(layout),
            "arity_mismatches": arities, "abstract_instances": abstract, "witnesses": findings}


def shapes(source, graph, binary, inverse):
    """Compare the entire WR11 wire stream with independently derived inverse SETs."""
    graph.require_source(source)
    output = subprocess.run([binary], input=b"W" + PROFILE[graph.schema] + source,
                            stdout=subprocess.PIPE, check=True).stdout
    roles = ("OFPRODUCTREPRESENTATION", "REPRESENTATIONMAP", "OFSHAPEASPECT")
    rows = output.splitlines(keepends=True)
    targets = [node.id for node in graph.nodes.values() if graph.subtype(node.name, "IFCSHAPEMODEL")]
    if len(rows) != len(targets):
        raise ValueError("WR11 target count disagreement")
    results = {}
    for ident, line in zip(targets, rows):
        p, m, a = (len(set(inverse[ident, role])) for role in roles)
        ok = (p == 1) ^ (m == 1) ^ (a == 1)
        if line != f"W {ident} {p} {m} {a} {int(ok)}\n".encode():
            raise ValueError(f"WR11 counts or verdict disagree at #{ident}")
        results[ident] = [p, m, a, line.endswith(b" 1\n")]
    return {"ledger_sha256": hashlib.sha256(output).hexdigest(), "roles": roles,
            "targets": len(results), "failed": sum(not row[3] for row in results.values()),
            "rows": results}
