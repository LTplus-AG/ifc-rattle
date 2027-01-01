# Scoreboard

A comparison of the rattle-ifc binaries with `ifcopenshell.validate`, and an audit of the IFC schemas.

| File | Content |
| --- | --- |
| [`scoreboard-data.json`](scoreboard-data.json) | All results: agreement, cost, discrepancies and one row per file |
| [`discrepancies.md`](discrepancies.md) | Every kind of disagreement, with its cause |
| [`speed-baseline.json`](speed-baseline.json) | Speed of rattle-ifc before its WHERE check took linear time |
| [`reproducers/`](reproducers) | Small files for the schema errors and ifcopenshell defects |
| [`schema-audit.json`](schema-audit.json) | Findings of the schema audit |
| [`errata/`](errata) | One report per schema error |

## Repeat the comparison

```sh
uv venv --python 3.12 /tmp/bsmart-venv
uv pip install --python /tmp/bsmart-venv/bin/python ifcopenshell==0.9.0.post1 pytest==9.2.0
python3 crafted_cases.py
python3 run_differential.py run --only-crafted --name crafted
python3 run_differential.py run --no-crafted --max-mb 1 --name small --jobs 10
python3 run_differential.py run --no-crafted --min-mb 1 --name large --jobs 5
python3 run_differential.py run --no-crafted --min-mb 7 --max-mb 20 --name xlong --jobs 8 --timeout 600
python3 run_differential.py timing --timeout 300
python3 run_differential.py analyze
```

- `run` needs Linux and GNU time. It keeps its results in `/tmp/bsmart-work` and continues from there if you stop it.
- `analyze` exits with 1 if a difference has no explanation in `analyze.py`.
- The open files come from the `ifc-lite` repository and its fixtures. Set `IFC_FIXTURES` to the directory `tests/models` with the fixtures. A missing directory is skipped with a message.
- ifcopenshell needs pytest for `--rules`, but installs it only with its `dev` extra.
- [`Dockerfile.bsmart`](Dockerfile.bsmart) describes the same environment. It has not been built yet.

To measure only rattle-ifc again after a change to its programs:

```sh
python3 run_differential.py refresh
python3 run_differential.py timing --timeout 300 --keep-ifcopenshell
python3 run_differential.py analyze
```

`refresh` keeps the models and the ifcopenshell results of the earlier runs, and never starts ifcopenshell.

## Repeat the audit

```sh
python3 audit_schemas.py --schemas <directory with the .exp files> --out schema-audit.json
```

Each run also makes 32 deliberate errors in the schemas and checks that the audit finds each of them.

## How the comparison works

`ifc-certify` does not check general WHERE rules, so the rattle-ifc side is three programs: `ifc-certify`, `ifc-where` and `ifc-type`. For IFC2X3, IFC4X1 and IFC4X2 it is `ifc-certify`, `ifc-expwhere` and `ifc-exptype`, which read the EXPRESS file. Since v0.3.0 the program `ifc-certify` named here is called `ifc-schema-check`.

A finding is a check, a rule and an instance. Both tools' findings are brought into this form by `conformance-vectors/adapters`, and `compare.py` pairs them. It treats a few pairs with different names as one finding, for example an undeclared type name. The comments in `compare.py` list them.

- `ifc-type` and `ifc-exptype` also reject fields that `ifc-certify` has already reported. Such a field has a ledger code other than 0 and counts once.
- A value out of range is a violation of the rule of its defined type, for example `IfcPositiveLengthMeasure.WR1`, and not a wrong type.
- A broken string escape is one finding for each instance.
- UNIQUE violations are compared by rule only, because the tools name different members of a pair.
- A verdict of UNKNOWN in rattle-ifc is not a finding.
- If a rule of ifcopenshell stops with a Python exception, ifcopenshell logs a violation. Where rattle-ifc also finds the rule violated, this counts as agreement. `ruleExceptions` in each row counts such cases.

## Limits of the measurements

- The machine was shared and busy. Use the CPU times, and treat the wall times as rough.
- The ifcopenshell times include starting Python and loading the rules, a few seconds per run. For small files that is nearly the whole time.
- Files above 20 MB ran with a limit of 120 s wall time. ifcopenshell finished none of them. `discrepancies.md` lists which of them rattle-ifc finished.
- The rattle-ifc time is the sum of its programs. The peak memory is the largest of them.
- Agreement does not prove that both are right.
