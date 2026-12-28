# E2: `IfcTransformer.CorrectTypeAssigned` names an undeclared entity

**Upstream status:** known and corrected in IFC4X3. Issue [#314](https://github.com/buildingSMART/IFC4.x-development/issues/314) is closed. The IFC4 schema that is in use still has the error.

| Schema | Line |
| --- | ---: |
| IFC4 ADD2 TC1 | 10311 |
| IFC4X1 | 10515 |
| IFC4X2 | 10751 |

## Published text

```express
CorrectTypeAssigned : (SIZEOF(IsTypedBy) = 0) OR
 ('IFC4.IFCTRANFORMERTYPE' IN TYPEOF(SELF\IfcObject.IsTypedBy[1].RelatingType));
```

## Effect

The S is missing from `IFCTRANSFORMERTYPE`. Every IFC4 `IfcTransformer` that has a type violates the rule, whatever its type is. A transformer without a type passes.

## Suggested correction

Replace `IFCTRANFORMERTYPE` with `IFCTRANSFORMERTYPE`, as in IFC4X3 ADD2. For IFC4, a note in the published errata would tell validators which reading to use.

## Witness

[`transformer-type-ifc4.ifc`](../../conformance-vectors/cases/errata/transformer-type-ifc4.ifc). ifcopenshell reports a violation on `#2`. rattle-ifc has no compiled rule for this clause and reports nothing. The same model passes as IFC4X3 in both: [`transformer-type-ifc4x3.ifc`](../../conformance-vectors/cases/errata/transformer-type-ifc4x3.ifc).
