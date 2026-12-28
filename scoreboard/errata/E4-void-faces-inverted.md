# E4: `IfcAdvancedBrepWithVoids.VoidsHaveAdvancedFaces` is inverted

**Upstream status:** known. Issue [#1235](https://github.com/buildingSMART/IFC4.x-development/issues/1235) and pull request [#1268](https://github.com/buildingSMART/IFC4.x-development/pull/1268) were open when checked on 2026-12-28.

| Schema | Line |
| --- | ---: |
| IFC4 ADD2 TC1 | 3252 |
| IFC4X1 | 3275 |
| IFC4X2 | 3395 |
| IFC4X3 ADD2 | 3830 |

## Published text

```express
VoidsHaveAdvancedFaces : SIZEOF (QUERY (Vsh <* Voids |
  SIZEOF (QUERY (Afs <* Vsh.CfsFaces |
  (NOT ('IFC4.IFCADVANCEDFACE' IN TYPEOF(Afs)))
  )) = 0
)) = 0;
```

## Effect

The inner query selects a void if all its faces are advanced faces. The rule then requires that no void is selected. A correct model violates the rule, and a model whose voids each have at least one plain face passes.

## Suggested correction

Change the inner `= 0` to `> 0`, so that the outer query selects the voids that have a plain face.

## Witness

[`void-all-advanced.ifc`](../cases/errata/void-all-advanced.ifc) should be valid, but both tools report a violation on `#11`. [`void-plain-face.ifc`](../cases/errata/void-plain-face.ifc) should fail, but both tools accept it.
