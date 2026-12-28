# Draft issue: `IfcTransformer.CorrectTypeAssigned` rejects every correctly typed transformer in IFC4 ADD2 TC1

> Status: draft, not filed. Checked against the published schema files on 28 December 2026.
> Suggested place: the buildingSMART issue tracker for the IFC specification.

## Summary

The rule `IfcTransformer.CorrectTypeAssigned` compares with the name `IFCTRANFORMERTYPE`. The entity is `IfcTransformerType`, so
an `S` is missing. No entity has the misspelt name, and the rule is therefore FALSE for every `IfcTransformer` that has a
type object, including a correct one.

## Affected files

| Release | File | Line | SHA-256 of the file | Status |
|---|---|---:|---|---|
| IFC4 ADD2 TC1 | [`IFC4.exp`](https://standards.buildingsmart.org/IFC/RELEASE/IFC4/ADD2_TC1/EXPRESS/IFC4.exp) | 10311 | `a3e46d39…3c9edb` | misspelt |
| IFC4.1 | [`IFC4x1.exp`](https://standards.buildingsmart.org/IFC/RELEASE/IFC4_1/FINAL/EXPRESS/IFC4x1.exp) (marked as retired) | 10517 | `29015743…4490f5` | misspelt |
| IFC4.2 | [`IFC4x2.exp`](https://standards.buildingsmart.org/IFC/RELEASE/IFC4_2/FINAL/EXPRESS/IFC4x2.exp) | 10751 | `b3d4ae9a…7ea6e6` | misspelt |
| IFC4.3 ADD2 | [`IFC4X3_ADD2.exp`](https://standards.buildingsmart.org/IFC/RELEASE/IFC4_3/HTML/IFC4X3_ADD2.exp) | 11778 | `f67c8762…675860` | correct |

IFC4 ADD2 TC1, lines 10303 to 10312:

```express
ENTITY IfcTransformer
 SUBTYPE OF (IfcEnergyConversionDevice);
	PredefinedType : OPTIONAL IfcTransformerTypeEnum;
 WHERE
	CorrectPredefinedType : NOT(EXISTS(PredefinedType)) OR 
 (PredefinedType <> IfcTransformerTypeEnum.USERDEFINED) OR 
 ((PredefinedType = IfcTransformerTypeEnum.USERDEFINED) AND EXISTS (SELF\IfcObject.ObjectType));
	CorrectTypeAssigned : (SIZEOF(IsTypedBy) = 0) OR 
  ('IFC4.IFCTRANFORMERTYPE' IN TYPEOF(SELF\IfcObject.IsTypedBy[1].RelatingType));
END_ENTITY;
```

## Analysis under ISO 10303-11

1. `TYPEOF` returns a set of strings: the names of the types of its argument, in upper case and qualified by the schema name. For an
   `IfcTransformerType` the set contains `'IFC4.IFCTRANSFORMERTYPE'` and the names of its supertypes.
2. `IN` tests membership by value. `'IFC4.IFCTRANFORMERTYPE'` is not a member of that set, nor of the set of any other
   entity, because the schema declares no such type.
3. If the transformer has a type, `SIZEOF(IsTypedBy) = 0` is FALSE as well. `FALSE OR FALSE` is FALSE, and a `WHERE` rule that is FALSE is violated.
4. Schema parsers do not report the error. The name is an ordinary string literal, so the text is valid EXPRESS.

The rule accepts only transformers without a type, which is not its purpose. The same rule for other elements, and the IFC4.3 version of this one, name the
matching type entity.

## Minimal example

[`witness/ifctransformer-typed.ifc`](witness/ifctransformer-typed.ifc) has nine instances. The last three matter:

```
#7=IFCTRANSFORMER('0000000000000000000002',$,'T1',$,$,$,$,$,.VOLTAGE.);
#8=IFCTRANSFORMERTYPE('0000000000000000000003',$,'TT1',$,$,$,$,$,$,.VOLTAGE.);
#9=IFCRELDEFINESBYTYPE('0000000000000000000004',$,$,$,(#7),#8);
```

Results with IfcOpenShell 0.9.0.post1 (`python -m ifcopenshell.validate --rules FILE`):

| File | Type object | Schema | Expected | Reported |
|---|---|---|---|---|
| [`ifctransformer-typed.ifc`](witness/ifctransformer-typed.ifc) | `IfcTransformerType` | IFC4 | valid | `IfcTransformer.CorrectTypeAssigned` violated |
| [`ifctransformer-typed-4x3.ifc`](witness/ifctransformer-typed-4x3.ifc) | `IfcTransformerType` | IFC4X3_ADD2 | valid | valid |
| [`ifctransformer-wrong-type.ifc`](witness/ifctransformer-wrong-type.ifc) | `IfcWallType` | IFC4 | violated | the same violation |

IfcOpenShell evaluates the rule as published. Its result is correct for the published text, and the defect is in the schema.

## Proposed fix

```diff
-  ('IFC4.IFCTRANFORMERTYPE' IN TYPEOF(SELF\IfcObject.IsTypedBy[1].RelatingType));
+  ('IFC4.IFCTRANSFORMERTYPE' IN TYPEOF(SELF\IfcObject.IsTypedBy[1].RelatingType));
```

The same edit applies to IFC4.1 and IFC4.2 with their schema names. Every file that violates the corrected rule also
violates the published one, so the change can only remove false violations. If the published files stay frozen, a
note in the errata list would let validators apply the correction consistently and say so.

## Related names in the same position

These have the same cause and could be handled in one step. Please check the intent of the last one.

| Rule or function | Literal | Lines | Effect |
|---|---|---|---|
| `IfcBooleanClippingResult.FirstOperandType` | `IFCSWEPTDISCSOLID`, for `IfcSweptDiskSolid` | IFC4 3688, IFC4.1 3787, IFC4.2 3924, **IFC4.3 ADD2 4352** | a swept disk solid as first operand is rejected |
| `IfcPresentationLayerWithStyle.ApplicableOnlyToItems` | `IfcGeometricRepresentationItem` and `IfcMappedItem` in mixed case | IFC4.3 ADD2 8792 | `TYPEOF` returns upper-case names, so a literal reading never matches |
| `IfcCurveDim` | `IFCCURVESEGMENT2D` | IFC4.3 ADD2 12816 | no such entity in IFC4.3, so the branch is dead |

## Prior knowledge

IfcOpenShell developers noted the transformer misspelling before us, see [pull request 9886](https://github.com/IfcOpenShell/IfcOpenShell/pull/9886).
A search of the issues in `buildingSMART/IFC` and `buildingSMART/validate` found no report. The search of the
IFC4.3.x development repository did not work, so **repeat the search there before filing**.

## How it was found

The [rattle-ifc](../README.md) rule compiler resolves each type name in a rule to an entity of the schema. It could not resolve this one, which is why its IFC4
bundle holds 651 of 652 entity `WHERE` rules. As a consequence that tool gives **no verdict** for this rule in
IFC4 and does not report the wrongly typed example above.
