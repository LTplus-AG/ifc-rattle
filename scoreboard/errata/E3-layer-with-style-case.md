# E3: `IfcPresentationLayerWithStyle.ApplicableOnlyToItems` compares TYPEOF with mixed-case names

**Upstream status:** known. Issue [#723](https://github.com/buildingSMART/IFC4.x-development/issues/723) and pull request [#1264](https://github.com/buildingSMART/IFC4.x-development/pull/1264) were open when checked on 2026-12-28.

| Schema | Line |
| --- | ---: |
| IFC4X1 | 7780 |
| IFC4X2 | 7985 |
| IFC4X3 ADD2 | 8792 |

## Published text

```express
ApplicableOnlyToItems : SIZEOF(QUERY(temp <* AssignedItems | (SIZEOF(TYPEOF(temp) *
  ['IFC4X3_ADD2.IfcGeometricRepresentationItem','IFC4X3_ADD2.IfcMappedItem']) >= 1))) = SIZEOF(AssignedItems);
```

## Effect

`TYPEOF` returns names in upper case (ISO 10303-11, 15.25), and string comparison is case-sensitive. The intersection is always empty, so every layer with a style violates the rule. IFC4 ADD2 TC1 has upper-case names and is correct.

## Suggested correction

Write `IFCGEOMETRICREPRESENTATIONITEM` and `IFCMAPPEDITEM` in upper case.

## Witness

[`layer-with-style.ifc`](../../conformance-vectors/cases/errata/layer-with-style.ifc). Neither tool reports the literal result: ifcopenshell compares lower-case names, and rattle-ifc converts the literals to upper case when it compiles the rule. Both therefore apply the intended rule.
