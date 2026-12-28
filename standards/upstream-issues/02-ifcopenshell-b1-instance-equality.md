<!-- Notes for the person who files this. Everything below the ISSUE BODY line is the issue. -->

- **Repository:** `IfcOpenShell/IfcOpenShell`
- **Title:** validate --rules: EXPRESS :=: is evaluated as value equality
- **Status: do not file. Already fixed upstream.** [Pull request 10561](https://github.com/IfcOpenShell/IfcOpenShell/pull/10561), "Express rule equalities", was merged on 2026-12-26. The fix is not in 0.9.0.post1, the latest release on PyPI on 2026-12-28.
- **Checked:** with `validate.py` and `express/` of branch `v0.9.0` at `2c3c7dd9`, the example gives the two expected violations, and the real model gives the 40 that were missing.
- **Sources:** B1 in `scoreboard/discrepancies.md`, `scoreboard/reproducers/B1-instance-equality.ifc`

Only if a later release still shows the fault:

```sh
# gh issue create --repo IfcOpenShell/IfcOpenShell \
#   --title 'validate --rules: EXPRESS :=: is evaluated as value equality' \
#   --body-file <(sed '1,/^<!-- ISSUE BODY -->$/d' standards/upstream-issues/02-ifcopenshell-b1-instance-equality.md)
```

<!-- ISSUE BODY -->
With `--rules`, the EXPRESS operator `:=:` is evaluated as value equality. ISO 10303-11, 12.2.2 defines it as instance equality. `IfcEdgeLoop` rules therefore accept loops whose edges use different vertices with equal coordinates.

### Example

```
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('edge-loop-equal-vertices.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCCARTESIANPOINT((0.,0.,0.));
#3=IFCCARTESIANPOINT((1.,0.,0.));
#4=IFCCARTESIANPOINT((1.,0.,0.));
#5=IFCVERTEXPOINT(#1);
#6=IFCVERTEXPOINT(#2);
#7=IFCVERTEXPOINT(#3);
#8=IFCVERTEXPOINT(#4);
#9=IFCEDGE(#5,#7);
#10=IFCEDGE(#8,#6);
#11=IFCORIENTEDEDGE(*,*,#9,.T.);
#12=IFCORIENTEDEDGE(*,*,#10,.T.);
#13=IFCEDGELOOP((#11,#12));
ENDSEC;
END-ISO-10303-21;
```

```sh
python3.12 -m venv venv
venv/bin/pip install ifcopenshell==0.9.0.post1 pytest==9.2.0
venv/bin/python -m ifcopenshell.validate --rules edge-loop-equal-vertices.ifc
```

`#5` and `#6` are different instances with equal values, as are `#7` and `#8`. The IFC4 rules are:

```express
IsClosed : (EdgeList[1].EdgeStart) :=: (EdgeList[Ne].EdgeEnd);
IsContinuous : IfcLoopHeadToTail(SELF);
```

`IfcLoopHeadToTail` also compares with `:=:`.

- **Expected:** `IsClosed` and `IsContinuous` are violated on `#13`.
- **Actual (0.9.0.post1):** `No validation issues found.`

### Cause

`process_rel_op` in `express/rule_compiler.py` translates both `=` and `:=:` to `==`, with a `@todo` about the difference. `rule_executor.run` sets `compare_instances_by_value` to `True`, so `==` compares attribute values.

### In a real model

`ISSUE_171_IfcSurfaceCurveSweptAreaSolid.ifc` (SHA-256 `349e073189b4524dabef7a13b2a022ec6a170f0b4adad220145b6d317f722305`) has 20 edge loops that violate both rules, 40 violations in total. One of them is `#1154`. Release 0.9.0.post1 reports none of them.
