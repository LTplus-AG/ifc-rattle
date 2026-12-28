<!-- Notes for the person who files this. Everything below the ISSUE BODY line is the issue. -->

- **Repository:** `IfcOpenShell/IfcOpenShell`
- **Title:** validate: repeated instances in a SET or LIST OF UNIQUE are not reported
- **Status:** ready to file. A search found no existing report. [Issue 4499](https://github.com/IfcOpenShell/IfcOpenShell/issues/4499) is related: it is about `UNIQUE` clauses, and a comment there mentions unique lists. Consider commenting there instead.
- **Checked:** still present on branch `v0.9.0` at `2c3c7dd9` (2026-12-28).
- **Count:** `scoreboard/discrepancies.md` says 203 findings. One of them is our own test file, so the public models have 202. A separate count with ifcopenshell gave the same 202, and showed that 56 of them are in a `LIST OF UNIQUE`, not in a `SET`.
- **Sources:** B5 in `scoreboard/discrepancies.md`, `scoreboard/reproducers/B5-set-duplicate.ifc`

Command, from the root of this repository (bash):

```sh
gh issue create --repo IfcOpenShell/IfcOpenShell \
  --title 'validate: repeated instances in a SET or LIST OF UNIQUE are not reported' \
  --body-file <(sed '1,/^<!-- ISSUE BODY -->$/d' standards/upstream-issues/04-ifcopenshell-b5-set-duplicate-members.md)
```

<!-- ISSUE BODY -->
`ifcopenshell.validate` accepts an aggregate that contains the same instance twice, although the schema declares it as a `SET` or as a `LIST OF UNIQUE`. A `SET` cannot hold the same element twice (ISO 10303-11, 8.2.4).

### Example

```
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('set-duplicate.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCPROPERTYSET('0000000000000000000001',$,'P',$,(#2,#2));
#2=IFCPROPERTYSINGLEVALUE('a',$,$,$);
ENDSEC;
END-ISO-10303-21;
```

`IfcPropertySet.HasProperties` is declared as `SET [1:?] OF IfcProperty`, but `#2` is listed twice.

```sh
python3.12 -m venv venv
venv/bin/pip install ifcopenshell==0.9.0.post1 pytest==9.2.0
venv/bin/python -m ifcopenshell.validate set-duplicate.ifc
venv/bin/python -m ifcopenshell.validate --rules set-duplicate.ifc
```

- **Expected:** an error that `HasProperties` on `#1` contains `#2` more than once.
- **Actual without `--rules`:** `No validation issues found.`
- **Actual with `--rules`:** only `IfcPropertySet.UniquePropertyNames`, because the two entries have the same name. Other attributes have no such rule, so nothing is reported for them.

### In real models

Three public models contain 202 attributes with a repeated instance:

| Model | Schema | Attribute | Declared as | Count | Example |
| --- | --- | --- | --- | ---: | --- |
| `ISSUE_102_M3D-CON.ifc` | IFC2X3 | `IfcPropertySet.HasProperties` | `SET` | 62 | `#101016` lists `#27037` twice |
| `MiniBIM-3.1-DO_01_VORM.ifc` | IFC4 | `IfcRelAssociates.RelatedObjects` | `SET` | 10 | `#203972` lists `#136859` twice |
| `01_BIMcollab_Example_ARC.ifc` | IFC2X3 | `IfcGeometricSet.Elements` | `SET` | 72 | `#342398` |
| | | `IfcShapeRepresentation.Items` | `SET` | 2 | `#341530` |
| | | `IfcPolyLoop.Polygon` | `LIST OF UNIQUE` | 56 | `#280464` is `IFCPOLYLOOP((#3974,#3974,#3975,#3975))` |

### Cause and possible fix

For an aggregate, `assert_valid` in `validate.py` checks the bounds and the type of each element, but not whether elements repeat. For a `SET` of entity instances, it could also compare the number of distinct instance ids with the length. `type_of_aggregation_string()` already tells a `SET` from a `LIST`.

I found no way to see `UNIQUE` on a `LIST` through the Python schema wrapper, so that part may need a change in the schema classes.
