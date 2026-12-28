# IFC validation scoreboard

Compare ifc-rattle with `ifcopenshell.validate` and inspect the IFC schema audit. Start with the [agreement table](discrepancies.md#agreement), then open a reproducer to isolate a difference.

The results describe the builds used in that run. See the [current rule engine](../wherevm/README.md) for the indexed implementation and the [release measurements](../README.md#performance) for its timings.

| File | Content |
| --- | --- |
| [`scoreboard-data.json`](scoreboard-data.json) | Agreement, cost, discrepancies and one row per file |
| [`discrepancies.md`](discrepancies.md) | Every kind of disagreement, with its cause |
| [`reproducers/`](reproducers) | Small files for the schema errors and ifcopenshell defects |
| [`schema-audit.json`](schema-audit.json) | Findings of the schema audit |
| [`errata/`](errata) | One report per schema error |

## Repeat the comparison

Run these commands from `scoreboard` with the standalone package in [`../dist`](../README.md#standalone-linux-x86-64). The runner looks for `bsmart-venv` in the standard Linux temporary directory. If your environment overrides it, pass `--python "$venv/bin/python"` to the `run` and `timing` commands.

```sh
venv="$(python3 -c 'import tempfile; print(tempfile.gettempdir())')/bsmart-venv"
uv venv --python 3.12 "$venv"
uv pip install --python "$venv/bin/python" ifcopenshell==0.9.0.post1 pytest==9.2.0
python3 crafted_cases.py
python3 run_differential.py run --only-crafted --name crafted
python3 run_differential.py run --no-crafted --max-mb 1 --name small --jobs 10
python3 run_differential.py run --no-crafted --min-mb 1 --name large --jobs 5
python3 run_differential.py run --no-crafted --min-mb 7 --max-mb 20 --name xlong --jobs 8 --timeout 600
python3 run_differential.py timing --timeout 300
python3 run_differential.py analyze
```

- `run` needs Linux and GNU time. It keeps its results in `bsmart-work` under the default Linux temporary directory and continues from there if you stop it.
- `analyze` exits with 1 if a difference has no explanation in `analyze.py`.
- The open files come from the `ifc-lite` repository and its fixtures. Set `IFC_FIXTURES` to the directory `tests/models` with the fixtures. A missing directory is skipped with a message.
- ifcopenshell needs pytest for `--rules`, but installs it only with its `dev` extra.
- [`Dockerfile.bsmart`](Dockerfile.bsmart) describes the same environment. It has not been built yet.

## Repeat the audit

Replace `<directory with the .exp files>` with the path to your schemas.

```sh
python3 audit_schemas.py --schemas <directory with the .exp files> --out schema-audit.json
```

Each run also makes 32 deliberate errors in the schemas and checks that the audit finds each of them.

## How the comparison works

For IFC4 and IFC4X3, the comparison runs `ifc-certify`, `ifc-where` and `ifc-type`. General WHERE checks run separately from `ifc-certify`. For IFC2X3, IFC4X1 and IFC4X2, the comparison uses `ifc-certify`, `ifc-expwhere` and `ifc-exptype` with the EXPRESS file.

A finding identifies a check, a rule and an instance. Both tools' findings are brought into this form by [the adapters](../conformance-vectors/adapters/), and `compare.py` pairs them. It treats a few pairs with different names as one finding, for example an undeclared type name. The comments in `compare.py` list them.

- UNIQUE violations are compared by rule only, because the tools name different members of a pair.
- A verdict of UNKNOWN in ifc-rattle is not a finding.
- If a rule of ifcopenshell stops with a Python exception, ifcopenshell logs a violation. Where ifc-rattle also finds the rule violated, this counts as agreement. `ruleExceptions` in each row counts such cases.

## Limits of the measurements

- The machine was shared and busy. Use the CPU times, and treat the wall times as rough.
- The ifcopenshell times include starting Python and loading the rules, a few seconds per run. For small files that is nearly the whole time.
- Files above 20 MB ran with a limit of 120 s wall time, and none of them finished on either side.
- The ifc-rattle time is the sum of its programs. The peak memory is the largest of them.
- Agreement does not prove that both are right.
