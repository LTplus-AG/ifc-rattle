<!-- Notes for the person who files this. Everything below the ISSUE BODY line is the issue. -->

- **Repository:** `IfcOpenShell/IfcOpenShell`
- **Title:** validate --rules: rounding to double changes the result of two WHERE rules
- **Status:** ready to file, low priority. Both examples were made for this purpose. The comparison of 634 open files found no real model with this problem, and the text says so. The maintainers may well decide that it is by design.
- **Checked:** still present on branch `v0.9.0` at `2c3c7dd9` (2026-12-28). A search found no existing report.
- **Sources:** B2 in `scoreboard/discrepancies.md`, `scoreboard/reproducers/B2-float-sum.ifc`, `scoreboard/reproducers/B2-float-underflow.ifc`

Command, from the root of this repository (bash):

```sh
gh issue create --repo IfcOpenShell/IfcOpenShell \
  --title 'validate --rules: rounding to double changes the result of two WHERE rules' \
  --body-file <(sed '1,/^<!-- ISSUE BODY -->$/d' standards/upstream-issues/03-ifcopenshell-b2-binary64-decimal-drift.md)
```

<!-- ISSUE BODY -->
`--rules` evaluates EXPRESS `REAL` expressions in double precision. For values close to a limit, this can report a violation that the decimal numbers in the file do not have. Two small examples follow.

Both were constructed. I have not seen this in a real model, so it is a question about the intended behaviour as much as a bug report.

```sh
python3.12 -m venv venv
venv/bin/pip install ifcopenshell==0.9.0.post1 pytest==9.2.0
venv/bin/python -m ifcopenshell.validate --rules FILE
```

### Example 1: a sum is rounded up

```
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('exact-comparison-true.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCASYMMETRICISHAPEPROFILEDEF(.AREA.,$,$,1.,0.30000000000000001,0.01,0.1,$,1.,0.2,$,$,$,$,$);
ENDSEC;
END-ISO-10303-21;
```

The rule is `IfcAsymmetricIShapeProfileDef.ValidFlangeThickness`:

```express
NOT(EXISTS(TopFlangeThickness)) OR ((BottomFlangeThickness + TopFlangeThickness) < OverallDepth)
```

- **Expected:** no violation, because 0.1 + 0.2 = 0.3 is less than 0.30000000000000001.
- **Actual:** the rule is violated. `OverallDepth` is read as the double nearest to 0.3, and `0.1 + 0.2` gives 0.30000000000000004.

```
Rule IfcAsymmetricIShapeProfileDef.ValidFlangeThickness:
    (not exists(topflangethickness) or bottomflangethickness + topflangethickness < overalldepth)
Violated by:
    ((not True or (0.1 + 0.2) < 0.3))
```

### Example 2: a square underflows to zero

```
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('nearly-parallel.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCDIRECTION((0.,0.,1.));
#3=IFCDIRECTION((1.E-200,0.,1.));
#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);
ENDSEC;
END-ISO-10303-21;
```

The rule is `IfcAxis2Placement3D.AxisToRefDirPosition`:

```express
(NOT (EXISTS (Axis))) OR (NOT (EXISTS (RefDirection))) OR (IfcCrossProduct(Axis,RefDirection).Magnitude > 0.0)
```

- **Expected:** no violation. The directions are nearly parallel, but the magnitude of their cross product is about 1.E-200, which is more than zero.
- **Actual:** the rule is violated. `IfcCrossProduct` adds the squares of the components, and the square of 1.E-200 is 0.0 as a double.

```
Violated by:
    ((not True or not True or 0.0 > 0.0))
```

A direction like this is of no practical use, so a warning would be reasonable. It does not violate the rule as written, though.

### Possible ways forward

- Document that rules on `REAL` values are evaluated in double precision, and that results very close to a limit can differ.
- Or evaluate the arithmetic with `decimal` or `fractions`. That needs the numbers as written in the file, because 0.30000000000000001 is already read as 0.3.

The first may be enough. Is the present behaviour intended?
