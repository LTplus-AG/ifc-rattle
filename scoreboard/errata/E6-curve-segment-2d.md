# E6: `IfcCurveDim` tests for an entity that IFC4X3 removed

**Upstream status:** known. Issue [#512](https://github.com/buildingSMART/IFC4.x-development/issues/512) and pull request [#1114](https://github.com/buildingSMART/IFC4.x-development/pull/1114) were open when checked on 2026-12-28.

| Schema | Line |
| --- | ---: |
| IFC4X3 ADD2 | 12816 |

## Published text

```express
IF ('IFC4X3_ADD2.IFCCURVESEGMENT2D' IN TYPEOF(Curve))
  THEN RETURN(2);
END_IF;
```

## Effect

`IfcCurveSegment2D` is not declared in IFC4X3. The branch can't be taken, and no valid model gives a different result because of it.

## Suggested correction

Delete the branch.

## Witness

None: no file can show it. The schema audit finds it.
