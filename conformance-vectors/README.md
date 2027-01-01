# Open IFC conformance vectors

Test any IFC or STEP validator against **80 small IFC files**. Each [case](cases/) pairs one input with its expected findings.

The expectations are written by hand from ISO 10303-21, ISO 10303-11 and the EXPRESS text of the schemas. None is copied from the output of a tool. Every case in the [manifest](manifest.json) names the clause or schema rule it tests.

Choose either [Apache-2.0 or MIT](LICENSE).

## Run the suite

From the `conformance-vectors` directory, choose one adapter.

```sh
python3 runner.py --rattle ../dist                       # the rattle-ifc binaries
python3 runner.py --ifcopenshell /path/to/venv/bin/python  # needs ifcopenshell and pytest in that environment
python3 runner.py --command './my-adapter'               # your validator
```

The runner needs Python 3.9 or later and nothing else. The exit status is 0 if every case that ran passed.

## Results on 2026-12-28

| Validator | Passed | Failed | Known deviation | Skipped |
| --- | ---: | ---: | ---: | ---: |
| ifc-rattle `dist/` | 77 | 0 | 1 | 2 |
| ifcopenshell 0.9.0.post1 | 68 | 9 | 0 | 3 |

- ifc-rattle skips `step21/complex-instance` and `step21/two-data-sections`. Its command-line tools reject both files, although ISO 10303-21 allows them.
- The known deviation is `step21/escape-s-apostrophe`, which the programs [do not support](../support/README.md). By our reading of the standard, this file is correct. But other programs can read one of its characters differently, and then our "pass" would not fit what you see there. So from v0.3.0 on, the ifc-rattle programs that read IFC files refuse such a file until we have solved this. Any other refusal of this kind counts as a failure.
- ifcopenshell skips the same two cases, because the adapter does not claim that capability, and one case about placement cycles.
- A failure means the findings differ from the expectation. The cause may be in either the validator or the expectation. [`discrepancies.md`](../scoreboard/discrepancies.md) goes through the differences that matter.

The suite covers a subset of known differences. The [scoreboard](../scoreboard/discrepancies.md) records cases from the comparison run, including `IFCPOSITIVELENGTHMEASURE(0.)` as a property value. The [current range checker](../reftypes/README.md) also handles numeric bounds inside `SELECT` wrappers.

The authors of these vectors also work on ifc-rattle. If you think an expectation is wrong, the reference in the manifest is what decides.

## Coverage

| Directory | Topic |
| --- | --- |
| `step21` | Strings and their escapes, comments, duplicate and dangling instance names, complex instances, several DATA sections |
| `schema` | Attribute count, mandatory and derived attributes, types, SELECT, signs, GlobalId |
| `relations` | INVERSE cardinality, UNIQUE with differently spelled Unicode text, one project per file |
| `placement` | Exact rational and irrational placement chains, cycles, zero and nearly parallel directions |
| `where-ifc4`, `where-ifc4x3` | WHERE rules, chosen by the kind of expression they use |
| `errata` | Rules whose published text is wrong |

The WHERE cases exercise 62 of the 63 operations (0 to 62) of the ifc-rattle rule engine, each in at least one rule that a case violates. No rule of the shipped IFC4 and IFC4X3 bundles uses operation 7.

## The manifest

```json
{
  "id": "schema/mandatory-unset",
  "file": "cases/schema/mandatory-unset.ifc",
  "schema": "IFC4",
  "level": "schema",
  "reference": "...",
  "expect": {"valid": false, "findings": [{"check": "mandatory", "rule": "IfcWall.GlobalId", "instance": 1}]}
}
```

- `level` is `schema`, or `syntax` if only acceptance of the exchange structure is tested. `expect` is then `{"syntax": "accept"}` or `{"syntax": "reject"}`.
- `strings` and `placements` hold expected decoded strings and expected matrices. Matrix entries are exact fractions.
- `requires` names a capability. The runner skips the case for a validator that doesn't have it, and counts the skip.
- `alternatives` lists other complete sets of findings that also pass.
- `erratum` links a case to a report in [`scoreboard/errata`](../scoreboard/errata).

A case passes only if the reported findings are exactly the expected ones. The runner ignores the case of names. It also ignores which attribute a tool names for an arity, abstract or reference problem, and which member of a pair it names for a UNIQUE violation.

### Errata

The listed findings of an erratum case follow the published rule text as written. Many validators correct the text or leave the rule out, and then report nothing. Both answers pass, except where the same model is checked against a schema that has the correction.

## Test your own validator

`--command` starts your program once per question. It gets one JSON object on stdin and writes one JSON value to stdout.

| Request | Answer |
| --- | --- |
| `{"file": F, "request": "syntax"}` | `"accept"` or `"reject"` |
| `{"file": F, "request": "validate", "schema": S}` | `[{"check": "where", "rule": "IfcWall.CorrectPredefinedType", "instance": 1}, ...]` |
| `{"file": F, "request": "string", "schema": S, "instance": 1, "attribute": 2}` | the decoded string; attributes count from 0 |
| `{"file": F, "request": "placement", "schema": S, "instance": 10}` | three rows of four fractions, such as `["3/5", "-4/5", "0", "1"]`, or `"irrational"` |

`checks` in the manifest lists the names for `check`.

## Regenerate the cases

Edit `build_cases.py` and run it. It writes `cases/` and `manifest.json`. `adapters/build_index.py` makes `adapters/schema-index.json` from the EXPRESS files.
