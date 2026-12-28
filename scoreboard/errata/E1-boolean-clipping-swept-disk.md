# E1: `IfcBooleanClippingResult.FirstOperandType` names an undeclared entity

**Upstream status:** known. Issue [#927](https://github.com/buildingSMART/IFC4.x-development/issues/927) and pull request [#1107](https://github.com/buildingSMART/IFC4.x-development/pull/1107) were open when checked on 2026-12-28.

| Schema | Line |
| --- | ---: |
| IFC4 ADD2 TC1 | 3688 |
| IFC4X1 | 3785 |
| IFC4X2 | 3924 |
| IFC4X3 ADD2 | 4352 |

## Published text

```express
FirstOperandType : ('IFC4.IFCSWEPTAREASOLID' IN TYPEOF(FirstOperand)) OR
('IFC4.IFCSWEPTDISCSOLID' IN TYPEOF(FirstOperand)) OR
('IFC4.IFCBOOLEANCLIPPINGRESULT' IN TYPEOF(FirstOperand));
```

## Effect

The entity is `IfcSweptDiskSolid`, with a k. `IFCSWEPTDISCSOLID` is declared in none of the schemas, so that alternative is never TRUE. Clipping a swept disk solid, such as a railing or a reinforcing bar, always violates the rule.

## Suggested correction

Replace `IFCSWEPTDISCSOLID` with `IFCSWEPTDISKSOLID`.

## Witness

[`swept-disk-clipping.ifc`](../../conformance-vectors/cases/errata/swept-disk-clipping.ifc) (IFC4X3). rattle-ifc and ifcopenshell 0.9.0.post1 both report the violation on `#8`.
