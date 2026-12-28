# Schema cross-check against IFC-Lite

```sh
node tests/ifclite_binary.mjs dist/ifc-bind
node tools/ifclite_schema.mjs           # summary; --json prints the role table
node --test tests/ifclite_schema.mjs    # passing checks and refused mutations
```

The check imports IFC-Lite's built EXPRESS AST parser and schema registry from
`$IFC_LITE` (default `~/build-workers/ifc-lite`). It copies nothing and adds no
dependency. Both EXPRESS files are checked against their pinned SHA-256.

For IFC4 ADD2 TC1 and IFC4X3_DEV_923b0514 it checks the following concrete classes.

| WR11 role | Declared on | Source entities | Forward field (zero-based slot) |
| --- | --- | --- | --- |
| OfProductRepresentation | IfcRepresentation | IfcMaterialDefinitionRepresentation, IfcProductDefinitionShape | Representations (2) |
| RepresentationMap | IfcRepresentation | IfcRepresentationMap | MappedRepresentation (1) |
| OfShapeAspect | IfcShapeModel | IfcShapeAspect | ShapeRepresentations (0) |

The concrete targets are `IfcShapeRepresentation` and `IfcTopologyRepresentation`. The
rule is `(a XOR b) XOR c`, where each term is `SIZEOF(role) = 1`. This is
parity, so it also holds when all three terms are true.

The check also reads the actual Rattle dispatch and AnTT byte constants.
It includes the two abstract roots for diagnostics on invalid input.
The linked-binary test generates a field ledger covering every entry and
54 WR11 applications per schema, with counts of zero, one and two for
each role. The [specialized theorem](../wr11/README.md) covers execution.

For `bindingcli/src/ifc4*.rt` it checks the entity set, arity, abstractness,
derived and optional slots, and GlobalId codes. It does not check numeric sign
codes.

## Limits

- The registry and AST come from IFC-Lite code applied to the same EXPRESS
  files, so agreement does not show that the files themselves are right.
- `dist/` is a local build. The check does not rebuild it or confirm that it is
  current with IFC-Lite's sources.
- The schema comparison and generated test models are regression evidence. They cannot prove EXPRESS translation.
