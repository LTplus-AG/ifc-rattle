<!-- Notes for the person who files this. Everything below the ISSUE BODY line is the issue. -->

- **Repository:** `IfcOpenShell/IfcOpenShell`
- **Title:** validate --rules: a Python exception in a translated rule is reported as a violation
- **Status:** ready to file. The text concentrates on what is still open, because upstream pull requests already cover two of the three faults:
  - `--json` and `%`: [issue 2481](https://github.com/IfcOpenShell/IfcOpenShell/issues/2481), [pull request 9037](https://github.com/IfcOpenShell/IfcOpenShell/pull/9037) (open)
  - `list - int` in `WeightValuesGreaterZero`: [buildingSMART/validate issue 266](https://github.com/buildingSMART/validate/issues/266), [pull request 9458](https://github.com/IfcOpenShell/IfcOpenShell/pull/9458) (open)
- **New here:** the `list * list` fault, and exceptions that are reported as violations. A search found no report of either.
- **Before filing:** check whether the two pull requests have been merged, and adapt the table.
- **Checked:** on branch `v0.9.0` at `2c3c7dd9` (2026-12-28) all three faults are present. With both pull requests applied, the first two are gone and the third remains.
- **Sources:** B7 and B8 in `scoreboard/discrepancies.md`; `B7-json-percent.ifc`, `B8-rational-weights.ifc` and `B8-rule-exception.ifc` in `scoreboard/reproducers/`

Command, from the root of this repository (bash):

```sh
gh issue create --repo IfcOpenShell/IfcOpenShell \
  --title 'validate --rules: a Python exception in a translated rule is reported as a violation' \
  --body-file <(sed '1,/^<!-- ISSUE BODY -->$/d' standards/upstream-issues/05-ifcopenshell-b7-b8-json-percent-and-rule-exceptions.md)
```

<!-- ISSUE BODY -->
If the Python code of a translated rule raises an exception, `validate --rules` reports the instance as violating that rule. A valid model can therefore be reported as invalid.

I found two rules in which this happens because of the translation, and a related crash with `--json`. Two of the three already have a pull request:

| Fault | Status |
| --- | --- |
| 1. `IfcGetBasisSurface` raises `TypeError` (`list * list`) | no report found |
| 2. `WeightValuesGreaterZero` raises `TypeError` (`list - int`) | fixed by #9458, not merged yet |
| 3. `--rules --json` stops if the text of a violated rule contains `%` | fixed by #9037, not merged yet |

I applied both pull requests to the current `v0.9.0` branch. They fix faults 2 and 3 for the files below. Fault 1 remains, and so does the general problem that exceptions are reported as violations.

```sh
python3.12 -m venv venv
venv/bin/pip install ifcopenshell==0.9.0.post1 pytest==9.2.0
venv/bin/python -m ifcopenshell.validate --rules FILE
```

### Exceptions are reported as violations

`run` in `express/rule_executor.py` has one `except Exception` for each kind of rule. It handles an `AssertionError` (the rule is false) and any other exception (the rule could not be evaluated) in the same way. Only the text after `Violated by:` shows the difference.

In `FM_ARC_DigitalHub.ifc` (SHA-256 `7c4479096feaf8adebb3049dedf5bb126964baea76f9619236a410ad8f2e5b0f`), 8 reported violations are such exceptions, all from fault 2. One is on `#127106`.

**Suggestion:** report exceptions other than `AssertionError` separately, for example as "rule could not be evaluated". Faults in the translation would then be easy to tell from faults in the model.

### Fault 1: `list * list` in `IfcGetBasisSurface`

```
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('basis-surface-ifc4.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCAXIS2PLACEMENT3D(#1,$,$);
#3=IFCPLANE(#2);
#4=IFCCYLINDRICALSURFACE(#2,1.);
#5=IFCCARTESIANPOINT((0.,0.));
#6=IFCCARTESIANPOINT((1.,0.));
#7=IFCPOLYLINE((#5,#6));
#8=IFCPCURVE(#3,#7);
#9=IFCPCURVE(#4,#7);
#10=IFCCOMPOSITECURVESEGMENT(.CONTINUOUS.,.T.,#8);
#11=IFCCOMPOSITECURVESEGMENT(.DISCONTINUOUS.,.T.,#9);
#12=IFCCOMPOSITECURVEONSURFACE((#10,#11),.F.);
ENDSEC;
END-ISO-10303-21;
```

```
Rule IfcCompositeCurveOnSurface.SameSurface:
    basissurface = SELF.BasisSurface
Violated by:
    can't multiply sequence by non-int of type 'list'
```

- **Expected:** `SameSurface` is evaluated. In the published IFC4 text, `IfcGetBasisSurface` reads `Segments[1]` in every round of the loop, so the result for this file is one surface and the rule holds.
- **Actual:** a violation of `SameSurface` on `#12`, caused by the exception.

The file also has two correct findings, `IfcCompositeCurveSegment.ParentIsBoundedCurve` on `#10` and `#11`. They have nothing to do with this.

The EXPRESS function computes a set intersection:

```express
Surfs := Surfs * IfcGetBasisSurface(C\IfcCompositeCurve.Segments[1].ParentCurve);
```

`express_set` already implements `*` as intersection. However, `process_local_variable` in `rule_compiler.py` wraps only the initial value of a `SET` variable. Here the value comes from a later assignment, which becomes the plain list `surfs = [...]`. Wrapping assignments to variables declared as `SET` should fix it.

### Fault 2: `list - int` in `WeightValuesGreaterZero`

This file is valid, but it is reported as a violation on `#5`:

```
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('rational-surface-positive-weights.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCCARTESIANPOINT((0.,1.,0.));
#3=IFCCARTESIANPOINT((1.,0.,0.));
#4=IFCCARTESIANPOINT((1.,1.,0.));
#5=IFCRATIONALBSPLINESURFACEWITHKNOTS(1,1,((#1,#2),(#3,#4)),.UNSPECIFIED.,.F.,.F.,.F.,(2,2),(2,2),(0.,1.),(0.,1.),.UNSPECIFIED.,((1.,1.),(1.,1.)));
ENDSEC;
END-ISO-10303-21;
```

```
Rule IfcRationalBSplineSurfaceWithKnots.WeightValuesGreaterZero:
    IfcSurfaceWeightsPositive(SELF)
Violated by:
    unsupported operand type(s) for -: 'list' and 'int'
```

The cause is a missing pair of parentheses in `IfcMakeArrayOfArray`: `[...] * u1 - low1 + 1`. See #9458 and buildingSMART/validate#266.

### Fault 3: `--json` and `%`

```
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('textures.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCBLOBTEXTURE(.T.,.T.,$,$,$,'TIF',"0FF");
#2=IFCBLOBTEXTURE(.T.,.T.,$,$,$,'PNG',"0F");
#3=IFCPIXELTEXTURE(.T.,.T.,$,$,$,0,1,3,("0FFFFFF"));
ENDSEC;
END-ISO-10303-21;
```

With `--rules --json`, the run ends without any output of findings:

```
Unhandled exception: not enough arguments for format string
```

The exception is a `TypeError` from `message % args` in `json_logger.log` (`validate.py`, line 116).

The Python text of `IfcBlobTexture.RasterCodeByteStream` contains `blength(rastercode) % 8`. Without `--json`, all four violations are reported. In #2481 the `%` came from a value in the file. Here it comes from the rule itself, so this file could serve as another test for #9037.
