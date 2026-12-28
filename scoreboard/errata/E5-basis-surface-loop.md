# E5: `IfcGetBasisSurface` reads the first segment in every round

**Upstream status:** known and corrected in IFC4X3. Issue [#523](https://github.com/buildingSMART/IFC4.x-development/issues/523) is closed.

| Schema | Line |
| --- | ---: |
| IFC4 ADD2 TC1 | 11553 |
| IFC4X1 | 11784 |
| IFC4X2 | 12039 |

## Published text

```express
REPEAT i := 2 TO N;
  Surfs := Surfs * IfcGetBasisSurface(C\IfcCompositeCurve.Segments[1].ParentCurve);
END_REPEAT;
```

## Effect

The index should be `i`. The function returns the surfaces of the first segment and ignores the others, so `IfcCompositeCurveOnSurface.SameSurface` accepts segments on different surfaces.

## Suggested correction

Use `Segments[i]`, as in IFC4X3 ADD2.

## Witness

[`basis-surface-ifc4.ifc`](../cases/errata/basis-surface-ifc4.ifc). rattle-ifc follows the text and does not report `SameSurface`. ifcopenshell reports it, but only because its translated function stops with a `TypeError`. As IFC4X3 the same geometry violates the rule: [`shared-basis-surface.ifc`](../../conformance-vectors/cases/where-ifc4x3/shared-basis-surface.ifc).
