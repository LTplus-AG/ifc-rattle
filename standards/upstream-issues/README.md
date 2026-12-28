# Upstream issue drafts

Nothing here has been filed. Each draft starts with notes for the person who files it. The issue itself is everything below the line `<!-- ISSUE BODY -->`, and the command in the notes sends only that part.

| Draft | Repository | Title | Status on 2026-12-28 |
| --- | --- | --- | --- |
| [01](01-buildingsmart-ifc2x3-e7-service-life-factor.md) | `buildingSMART/IFC4.x-development` | IFC2X3 TC1: IfcServiceLifeFactor.WR31 reads ObjectType, which the entity does not have | ready |
| [02](02-ifcopenshell-b1-instance-equality.md) | `IfcOpenShell/IfcOpenShell` | validate --rules: EXPRESS :=: is evaluated as value equality | **do not file**, fixed by [10561](https://github.com/IfcOpenShell/IfcOpenShell/pull/10561), not released yet |
| [03](03-ifcopenshell-b2-binary64-decimal-drift.md) | `IfcOpenShell/IfcOpenShell` | validate --rules: rounding to double changes the result of two WHERE rules | ready, low priority |
| [04](04-ifcopenshell-b5-set-duplicate-members.md) | `IfcOpenShell/IfcOpenShell` | validate: repeated instances in a SET or LIST OF UNIQUE are not reported | ready, or comment on [4499](https://github.com/IfcOpenShell/IfcOpenShell/issues/4499) |
| [05](05-ifcopenshell-b7-b8-json-percent-and-rule-exceptions.md) | `IfcOpenShell/IfcOpenShell` | validate --rules: a Python exception in a translated rule is reported as a violation | ready, two of its three faults have open pull requests |

## Before you file

1. **Search again for duplicates.** The searches here were made on 2026-12-28, and upstream changes quickly.

   ```sh
   gh search issues --repo IfcOpenShell/IfcOpenShell --include-prs "validate SET"
   gh search issues --repo buildingSMART/IFC4.x-development --include-prs "IfcServiceLifeFactor"
   ```

2. Check that pull requests [9037](https://github.com/IfcOpenShell/IfcOpenShell/pull/9037) and [9458](https://github.com/IfcOpenShell/IfcOpenShell/pull/9458) are still open. Draft 05 depends on it.
3. Read the issue as it will appear: `sed '1,/^<!-- ISSUE BODY -->$/d' <draft>`
4. Run the command from the notes in the draft. It needs bash and the root of this repository as the current directory.

The IfcOpenShell guidelines ask contributors to mark code written with AI tools. They do not mention issues, but these drafts were written with one, so consider saying so.

## Reproduce the results

```sh
uv venv --python 3.12 venv
uv pip install --python venv/bin/python ifcopenshell==0.9.0.post1 pytest==9.2.0
```

Each command below was run with Python 3.12.14 on 2026-12-28, from the root of this repository. `validate` stands for `venv/bin/python -m ifcopenshell.validate`, and the files are in `scoreboard/reproducers/`.

| Draft | Command | Result with 0.9.0.post1 | Branch `v0.9.0` at `2c3c7dd9` |
| --- | --- | --- | --- |
| 01 | `validate --rules A2-service-life-factor.ifc` | 1 error, `WR31` | same |
| 02 | `validate --rules B1-instance-equality.ifc` | 0 errors, 2 expected | 2 errors, correct |
| 03 | `validate --rules B2-float-sum.ifc` | 1 error, 0 expected | same |
| 03 | `validate --rules B2-float-underflow.ifc` | 1 error, 0 expected | same |
| 04 | `validate B5-set-duplicate.ifc` | 0 errors, 1 expected | same |
| 04 | `validate --rules B5-set-duplicate.ifc` | 1 error, about the names only | same |
| 05 | `validate --rules --json B7-json-percent.ifc` | stops with an exception | same |
| 05 | `validate --rules B8-rational-weights.ifc` | 1 error from an exception, 0 expected | same |
| 05 | `validate --rules B8-rule-exception.ifc` | 3 errors, 1 from an exception | same |

For the last column, `validate.py` and `express/` of the branch were copied over the installed release. The compiled part was still that of 0.9.0.post1.
