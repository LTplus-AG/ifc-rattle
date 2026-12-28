# IfcShapeModel.WR11 from the original file

Run the checker from the repository root. Use `W4` for the pinned IFC4
schema or `W3` for the IFC4X3 development snapshot. The [file header](../profile/README.md)
must match the selected family.

```sh
{ printf 'W4\n'; cat "$IFC_MODEL"; } | dist/ifc-bind
```

One LF-terminated line per shape gives its ID, three inverse counts and the
Boolean result in source order. For example, `W 15016 1 1 0 0` says that
shape #15016 has one product representation, one representation map and no
shape aspect. It fails the rule. Three singleton sets pass. The formula
is the parity of three tests for equality to one.

| Inverse SET | Forward declaration | Physical position, from zero |
| --- | --- | ---: |
| OfProductRepresentation | IfcProductRepresentation.Representations | 2 |
| RepresentationMap | IfcRepresentationMap.MappedRepresentation | 1 |
| OfShapeAspect | IfcShapeAspect.ShapeRepresentations | 0 |

## Contract

[Selected](specs/Lib.antt) connects the request byte, header family,
[complete binding](../binding/specs/Lib.antt), all [source events](../sources/specs/Lib.antt),
[role counts](../roles/specs/Lib.antt) and exact canonical output bytes.
Every parsed row contributes an event. Each event carries the owner ID
of its original row. The `unique_owners` lemma transfers the sorted,
strictly increasing permutation witness to those IDs. Each owner therefore
contributes at most once to a given target and role, even when the target
occurs repeatedly in its list. Both forward and backward references work.
Both directions of the contract apply to the entire result. No application,
role, operand or outcome is supplied by Python.

The cost after binding is proportional to the number of shapes times
the size of the event list and the references it contains. This design
favors a direct proof over an optimized inverse index.

## Scope

Exit 0 means a complete report, including any failing rows. Exit 1 means
that no report was produced, including syntax errors, graph errors, schema
mismatches, unknown entity names or an unreadable role field. A map must
hold a direct reference and the two list roles require a nonempty flat
list of references. A single malformed role field refuses the whole WR11
report. Exit 2 means bad framing and 4 means an I/O failure.

A 1 in the last column only establishes WR11. Abstract roots are included
in the subtype closure for diagnostics, even on invalid instances. Use the
[ordinary field ledger](../ledger/README.md) for abstractness and arity.
Inverse upper bounds, value types and unrelated fields are separate checks
in the [integrated audit](../tools/audit_ifc.py). The integrated audit
requires agreement with the independently computed Python inverse sets
and EXPRESS expression results, including passes. Owner lists in JSON
are Python diagnostics. The wire theorem establishes the counts and verdict.

The semantics are specialized to the two pinned schema snapshots.
[IFC-Lite checks](../docs/ifclite-schema.md) compare the specialization to
its AST and generated registry. This remains a tested translation boundary.
The proof assumes the two compiled tables in the correct order. CLI framing,
the operating system and the Python comparison remain trusted.
