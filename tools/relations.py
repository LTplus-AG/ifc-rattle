"""Evaluate IFC4 and IFC4X3 EXPRESS INVERSE and entity UNIQUE constraints.

Operates on typed_graph.Graph._project output, pins the EXPRESS schema by
SHA-256 digest, builds the complete inverse relation index (including empty
lists), and checks all inverse cardinalities and entity UNIQUE rules through
the verified ifc-aggregate kernel via structural.decisions.
"""

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from express import _BLOCK, _SKIP
from structural import MAX, decisions, identity
from typed_graph import AGG, DIST, Graph, SCHEMAS, target_ids

_EXPECTED = {
    "IFC4_ADD2_TC1": (153, 4),
    "IFC4X3_DEV_923b0514": (165, 4),
}
_NAME = r"[A-Za-z][A-Za-z_0-9]*"
_INVERSE = re.compile(
    rf"^({_NAME})\s*:\s*(?:(SET|BAG)\s*\[\s*(\d+)\s*:\s*(\d+|\?)\s*\]\s*OF\s+)?"
    rf"({_NAME})\s+FOR\s+({_NAME})$",
    re.I,
)
_UNIQUE = re.compile(
    rf"^({_NAME})\s*:\s*({_NAME}(?:\s*,\s*{_NAME})*)$",
    re.I,
)
_SCHEMA_CACHE = {}


@dataclass(frozen=True)
class InverseSpec:
    owner: str
    field: str
    field_upper: str
    kind: str  # "SET", "BAG", or "ENTITY" (single-valued [1:1])
    lo: int
    hi: int | None  # None represents unbounded '?'
    ref_entity: str
    for_attr: str
    for_attr_upper: str
    distinct: bool


@dataclass(frozen=True)
class UniqueSpec:
    owner: str
    label: str
    fields: tuple[str, ...]


@dataclass(frozen=True)
class SchemaRelations:
    schema: str
    sha256: str
    inverse_specs: tuple[InverseSpec, ...]
    unique_specs: tuple[UniqueSpec, ...]
    entity_inverses: dict[str, tuple[InverseSpec, ...]]
    referrer_triggers: dict[str, tuple[tuple[str, str, tuple[InverseSpec, ...]], ...]]
    subtypes: dict[str, frozenset[str]]


def _is_subtype(entities, actual, expected):
    while actual:
        if actual == expected:
            return True
        actual = entities.get(actual, {}).get("parent")
    return False


def _canonical_field(entities, entity_name, attr_name):
    target = attr_name.upper()
    for field_name, _, _, _ in entities[entity_name]["fields"]:
        if field_name.upper() == target:
            return field_name
    raise ValueError(f"{entity_name}: unknown attribute {attr_name}")


def load_schema_relations(schema_path, entities, expected_schema=None) -> SchemaRelations:
    """Pin and parse all INVERSE and entity UNIQUE declarations from an EXPRESS file."""
    path = Path(schema_path)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest not in SCHEMAS:
        raise ValueError("unrecognized schema digest, see docs/typed.md")
    schema_name = SCHEMAS[digest]
    if expected_schema is not None and schema_name != expected_schema:
        raise ValueError(
            f"schema mismatch: graph uses {expected_schema}, schema_path is {schema_name}"
        )
    cached = _SCHEMA_CACHE.get(digest)
    if cached is not None:
        return cached

    text = _SKIP.sub(" ", raw.decode("utf-8-sig"))
    inverses = []
    uniques = []
    block_count = 0
    for block in _BLOCK.finditer(text):
        block_count += 1
        kind, owner_raw, body = block.groups()
        if kind.upper() != "ENTITY":
            continue
        owner = owner_raw.upper()
        if owner not in entities:
            raise ValueError(f"{path}: entity {owner_raw} absent from parsed graph schema")
        section = "EXPLICIT"
        for part in body.split(";"):
            part = part.strip()
            if not part:
                continue
            lead = re.match(r"(DERIVE|INVERSE|UNIQUE|WHERE)\b", part, re.I)
            if lead:
                section = lead[1].upper()
                part = part[lead.end():].strip()
            if not part:
                continue
            if section == "INVERSE":
                normalized = " ".join(part.split())
                match = _INVERSE.fullmatch(normalized)
                if not match:
                    raise ValueError(f"{owner_raw}: unsupported INVERSE declaration {normalized!r}")
                field, coll, lo_s, hi_s, ref_raw, for_raw = match.groups()
                ref_entity = ref_raw.upper()
                if ref_entity not in entities:
                    raise ValueError(f"{owner_raw}.{field}: unknown referring entity {ref_raw}")
                for_attr = _canonical_field(entities, ref_entity, for_raw)
                if coll is None:
                    inv_kind, lo, hi, distinct = "ENTITY", 1, 1, True
                else:
                    inv_kind = coll.upper()
                    lo = int(lo_s)
                    hi = None if hi_s == "?" else int(hi_s)
                    distinct = inv_kind == "SET"
                    if hi is not None and hi < lo:
                        raise ValueError(f"{owner_raw}.{field}: reversed INVERSE bounds [{lo}:{hi}]")
                inverses.append(InverseSpec(
                    owner=owner,
                    field=field,
                    field_upper=field.upper(),
                    kind=inv_kind,
                    lo=lo,
                    hi=hi,
                    ref_entity=ref_entity,
                    for_attr=for_attr,
                    for_attr_upper=for_attr.upper(),
                    distinct=distinct,
                ))
            elif section == "UNIQUE":
                normalized = " ".join(part.split())
                match = _UNIQUE.fullmatch(normalized)
                if not match:
                    raise ValueError(f"{owner_raw}: unsupported UNIQUE declaration {normalized!r}")
                label, cols_raw = match.groups()
                fields = tuple(_canonical_field(entities, owner, col.strip()) for col in cols_raw.split(","))
                uniques.append(UniqueSpec(owner=owner, label=label, fields=fields))

    expected_blocks = len(re.findall(r"\bEND_(?:ENTITY|FUNCTION|RULE|TYPE)\s*;", text, re.I))
    if block_count != expected_blocks:
        raise ValueError(f"{path}: missed declaration block ({block_count} != {expected_blocks})")

    expected_inv, expected_uniq = _EXPECTED[schema_name]
    if len(inverses) != expected_inv or len(uniques) != expected_uniq:
        raise ValueError(
            f"{schema_name}: expected ({expected_inv} INVERSE, {expected_uniq} UNIQUE), "
            f"got ({len(inverses)}, {len(uniques)})"
        )

    by_owner = {}
    for spec in inverses:
        by_owner.setdefault(spec.owner, []).append(spec)

    # Precompute inherited + own inverses for every entity (root-to-leaf order).
    entity_inverses = {}
    for ent in entities:
        chain = []
        cur = ent
        while cur:
            chain.append(cur)
            cur = entities[cur]["parent"]
        inherited = []
        seen_names = set()
        for anc in reversed(chain):
            for spec in by_owner.get(anc, ()):
                if spec.field_upper in seen_names:
                    raise ValueError(f"{ent}: duplicate inherited INVERSE {spec.field_upper}")
                seen_names.add(spec.field_upper)
                inherited.append(spec)
        entity_inverses[ent] = tuple(inherited)

    # Precompute subtype sets for every entity referenced as an INVERSE or UNIQUE owner.
    needed_owners = {spec.owner for spec in inverses} | {spec.owner for spec in uniques}
    subtypes = {
        owner: frozenset(ent for ent in entities if _is_subtype(entities, ent, owner))
        for owner in needed_owners
    }

    # Precompute triggers per referring entity type, grouped by canonical FOR attribute name.
    by_ref = {}
    for spec in inverses:
        by_ref.setdefault(spec.ref_entity, []).append(spec)

    referrer_triggers = {}
    for ent in entities:
        grouped = {}
        chain = []
        cur = ent
        while cur:
            chain.append(cur)
            cur = entities[cur]["parent"]
        for anc in reversed(chain):
            for spec in by_ref.get(anc, ()):
                grouped.setdefault(spec.for_attr, []).append(spec)
        if grouped:
            domains = {name: expr for name, expr, *_ in entities[ent]["fields"]}
            referrer_triggers[ent] = tuple((attr, domains[attr], tuple(specs)) for attr, specs in grouped.items())

    compiled = SchemaRelations(
        schema=schema_name,
        sha256=digest,
        inverse_specs=tuple(inverses),
        unique_specs=tuple(uniques),
        entity_inverses=entity_inverses,
        referrer_triggers=referrer_triggers,
        subtypes=subtypes,
    )
    _SCHEMA_CACHE[digest] = compiled
    return compiled


def _json_value(v):
    if v.kind == "list":
        return [_json_value(item) for item in v.data]
    if v.kind == "typed":
        return {"type": v.data[0], "value": _json_value(v.data[1])}
    return v.data


def _forward(graph, value, domain):
    """Follow only EXPRESS-declared wrappers. Structural errors are reported separately."""
    while domain in graph.types:
        domain = graph.types[domain]
    if domain in graph.entities:
        if value.kind == "ref":
            yield value.data
    elif domain.startswith("SELECT"):
        if graph.matches(value, domain):
            yield from target_ids(value)
    elif (group := AGG.fullmatch(domain)) and value.kind == "list":
        for item in value.data:
            yield from _forward(graph, item, group[4])


class Relations:
    """Materialize EXPRESS INVERSE slots and evaluate INVERSE + entity UNIQUE rules."""

    def __init__(self, graph, schema_path):
        self.graph = graph
        self.schema_path = Path(schema_path)
        compiled = load_schema_relations(self.schema_path, graph.entities, graph.schema)
        self.schema = compiled.schema
        self.sha256 = compiled.sha256
        self.inverse_specs = compiled.inverse_specs
        self.unique_specs = compiled.unique_specs
        self.entity_inverses = compiled.entity_inverses
        self._subtypes = compiled.subtypes

        nodes = graph.nodes
        inverse = {}
        for node in nodes.values():
            if node.name not in graph.entities:
                raise ValueError(f"unknown entity #{node.id} {node.name}")
            for spec in compiled.entity_inverses[node.name]:
                inverse[(node.id, spec.field_upper)] = []

        triggers = compiled.referrer_triggers
        subtypes = compiled.subtypes
        for node in nodes.values():
            node_triggers = triggers.get(node.name)
            if not node_triggers:
                continue
            rid = node.id
            attrs = node.attributes
            for for_attr, domain, specs in node_triggers:
                val = attrs.get(for_attr)
                if val is None or val.kind == "marker":
                    continue
                raw_targets = list(_forward(graph, val, domain))
                if not raw_targets:
                    continue
                unique_targets = None
                for spec in specs:
                    owner_subs = subtypes[spec.owner]
                    if spec.distinct:
                        if unique_targets is None:
                            unique_targets = (
                                raw_targets
                                if len(raw_targets) == 1
                                else list(dict.fromkeys(raw_targets))
                            )
                        targets = unique_targets
                    else:
                        targets = raw_targets
                    field_upper = spec.field_upper
                    for tid in targets:
                        target = nodes.get(tid)
                        if target is None:
                            raise ValueError(f"unresolved reference #{tid} from #{rid}")
                        if target.name in owner_subs:
                            inverse[(tid, field_upper)].append(rid)

        self.inverse = inverse

    def check(self, aggregate_binary=DIST / "ifc-aggregate"):
        """Check all INVERSE cardinalities and entity UNIQUE rules via ifc-aggregate."""
        rows = []
        inv_meta = []
        for node in self.graph.nodes.values():
            for spec in self.entity_inverses[node.name]:
                refs = self.inverse[(node.id, spec.field_upper)]
                if len(refs) > MAX:
                    raise ValueError(f"inverse aggregate exceeds u32 bound at #{node.id}.{spec.field}")
                hi = MAX if spec.hi is None else spec.hi
                if spec.distinct:
                    class_map = {}
                    classes = [class_map.setdefault(rid, len(class_map)) for rid in refs]
                    expected = spec.lo <= len(refs) <= hi and len(class_map) == len(refs)
                else:
                    classes = [0] * len(refs)
                    expected = spec.lo <= len(refs) <= hi
                rows.append([spec.lo, hi, int(spec.distinct), *classes])
                inv_meta.append((node, spec, refs, expected))

        uniq_meta = []
        total_unique_instances = 0
        total_unique_skipped = 0
        for spec in self.unique_specs:
            owner_subs = self._subtypes[spec.owner]
            groups = {}
            sample_vals = {}
            class_map = {}
            classes = []
            skipped = 0
            for node in self.graph.nodes.values():
                if node.name not in owner_subs:
                    continue
                vals = [node.attributes.get(field) for field in spec.fields]
                if any(v is None or v.kind == "marker" for v in vals):
                    skipped += 1
                    continue
                key = tuple(identity(v) for v in vals)
                if key not in groups:
                    groups[key] = [node.id]
                    sample_vals[key] = [_json_value(v) for v in vals]
                else:
                    groups[key].append(node.id)
                classes.append(class_map.setdefault(key, len(class_map)))
            if len(classes) > MAX:
                raise ValueError(f"unique extent exceeds u32 bound at {spec.owner}.{spec.label}")
            expected = len(class_map) == len(classes)
            rows.append([0, MAX, 1, *classes])
            uniq_meta.append((spec, groups, sample_vals, expected))
            total_unique_instances += len(classes)
            total_unique_skipped += skipped

        verdicts = decisions(aggregate_binary, rows)
        if len(verdicts) != len(rows):
            raise ValueError("incomplete aggregate decisions")

        findings = []
        inverse_violations = 0
        split = len(inv_meta)
        for verdict, (node, spec, refs, expected) in zip(verdicts[:split], inv_meta):
            if verdict != expected:
                raise ValueError(f"inverse aggregate disagreement at #{node.id} {node.name}.{spec.field}")
            if not verdict:
                inverse_violations += 1
                hi_label = "?" if spec.hi is None else str(spec.hi)
                findings.append({
                    "kind": "inverse",
                    "id": node.id,
                    "entity": node.name,
                    "owner": spec.owner,
                    "field": spec.field,
                    "field_upper": spec.field_upper,
                    "min": spec.lo,
                    "max": spec.hi,
                    "actual": len(refs),
                    "referrers": list(refs),
                    "span": [node.start, node.end],
                    "message": (
                        f"#{node.id} {node.name}.{spec.field} expected "
                        f"[{spec.lo}:{hi_label}], got {len(refs)}"
                    ),
                })

        unique_violations = 0
        for verdict, (spec, groups, sample_vals, expected) in zip(verdicts[split:], uniq_meta):
            if verdict != expected:
                raise ValueError(f"unique aggregate disagreement at {spec.owner}.{spec.label}")
            if not verdict:
                for key, ids in groups.items():
                    if len(ids) > 1:
                        unique_violations += 1
                        findings.append({
                            "kind": "unique",
                            "entity": spec.owner,
                            "rule": spec.label,
                            "fields": list(spec.fields),
                            "ids": list(ids),
                            "values": sample_vals[key],
                            "message": (
                                f"{spec.owner}.{spec.label} ({', '.join(spec.fields)}) "
                                f"duplicate across {', '.join(f'#{i}' for i in ids)}"
                            ),
                        })

        return {
            "schema": self.schema,
            "instances": len(self.graph.nodes),
            "counts": {
                "inverse_declarations": len(self.inverse_specs),
                "unique_declarations": len(self.unique_specs),
                "inverse_slots": len(self.inverse),
                "inverse_nonempty": sum(1 for refs in self.inverse.values() if refs),
                "inverse_links": sum(len(refs) for refs in self.inverse.values()),
                "inverse_checks": len(inv_meta),
                "unique_checks": len(uniq_meta),
                "unique_instances": total_unique_instances,
                "unique_skipped": total_unique_skipped,
                "inverse_violations": inverse_violations,
                "unique_violations": unique_violations,
                "violations": len(findings),
            },
            "findings": findings,
        }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--schema", type=Path, required=True, help="pinned EXPRESS file to apply explicitly")
    for name in ("columns", "objects", "aggregate"):
        cli.add_argument("--" + name, type=Path, default=DIST / ("ifc-" + name))
    args = cli.parse_args()
    try:
        graph = Graph._project(args.model.read_bytes(), args.schema, args.columns, args.objects)
        report = Relations(graph, args.schema).check(args.aggregate)
        print(json.dumps(report))
        return int(bool(report["findings"]))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
