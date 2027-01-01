# Artifact: verified IFC parsing and conformance validation

This artifact accompanies the paper in [`paper/`](../main.tex). It contains the Rattle sources with their contracts and
proofs, the release binaries, the negative controls, the recorded measurements, and the scripts that write every table.

| Badge | What supports it |
|---|---|
| Available | Not yet: the archive needs a licence and a DOI. See [Before submission](#before-submission). |
| Functional | `reproduce.sh` checks the release binaries and recomputes the numbers. `--proofs` checks every proof. |
| Reusable | Each crate has a README and a separate `specs/` directory. The programs read standard input and write lines of text. The controls are data: one text replacement each. |

## Requirements

- x86-64 Linux with AVX2, Python 3.12 or later, and Git. The quick check needs nothing else and no network.
- For proofs: Bazel 9.3.1 or Bazelisk, GCC, and the pinned Rattle tools (`./scripts/setup.sh`, or a bootstrap from source, see the [main README](../../README.md)).
- WSL2 works. The binaries do not run on ARM.

## Kick the tires (5 minutes)

```sh
./paper/artifact/reproduce.sh
```

or in a container without network:

```sh
docker build -f paper/artifact/Dockerfile -t rattle-ifc-artifact .
docker run --rm --network=none rattle-ifc-artifact
```

The script prints one line per check and exits 1 at the first failure. It took 17 seconds on the authors' machine. Skipped steps
name the input that they need. To include the industrial model, download [AC20-FZK-Haus.ifc](https://github.com/LTplus-AG/ifc-lite/blob/8f3f0ce1288e312f7c5f45f25c56885ec9ebac4a/apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc)
(2,526,544 bytes, SHA-256 `ea6f04eaf92fac4d7ad0038bc3d2dfea4c094dd3f516ecc33c50bf1835ca108d`) and run:

```sh
AC20=/path/to/AC20-FZK-Haus.ifc ./paper/artifact/reproduce.sh
```

To check a file of your own, choose `C4` for IFC4 or `C3` for IFC4X3:

```sh
{ printf 'C4\n'; cat model.ifc; } | dist/ifc-schema-check; echo "status $?"
```

Status 0 means no finding, 1 at least one finding, 2 that the file was refused, 3 a bad request and 4 an I/O error.

## Full reproduction

Set these once. `IFC_LITE` is a checkout of [IFC-Lite](https://github.com/LTplus-AG/ifc-lite) that has `packages/validate/parity`.

```sh
export IFC_LITE=/path/to/ifc-lite AC20=/path/to/AC20-FZK-Haus.ifc
export IFC_SCHEMAS=$IFC_LITE/packages/codegen/schemas
```

| Claim | Where in the paper | Command | Kind |
|---|---|---|---|
| Lines, crates, clauses, lemmas; no axiom and no opt-out | Table 1, Sect. 1 | `python3 paper/scripts/collect_metrics.py --check` | recomputed from the commit |
| Every obligation is proved | Sect. 3 | `./paper/artifact/reproduce.sh --proofs` | full proof check |
| The binaries belong to the commit | Sect. 5 | `./scripts/verify-release.sh` in a clean checkout | checksums |
| 295 negative controls are rejected | Table 2 | `./paper/artifact/reproduce.sh --controls` | about 295 proof trials |
| 8 historical exploits are rejected, with the kind of evidence | Sect. 4.1, Table 3 | `python3 paper/artifact/review_mutants.py` | 10 proof trials |
| Throughput and memory | Table 4 | see [Benchmark](#benchmark) | recorded data |
| 170 of 170 findings agree on the model; the same 251 rule violations on 129 files | Sect. 5.2, 5.3 | `python3 paper/scripts/compare_oracle.py "$IFC_LITE" --models DIR`, where `DIR` holds the `tests/models` fixtures (`pnpm fixtures` in IFC-Lite) | recomputed against cached IfcOpenShell findings |
| 39,799 rule applications, 157 violations; 126 rational placements and 1 irrational one | Sect. 5.2 | `AC20=... ./paper/artifact/reproduce.sh` | recomputed |
| 821 hand-computed verdicts; agreement with the Python evaluator | Sect. 4.6, 5.3 | `python3 -B tests/wherevm.py --wherecli dist/ifc-where --ifc-lite "$IFC_LITE" --ac20 "$AC20" --dist dist` | recomputed |
| Larger differential comparison | Sect. 5.4 | `python3 paper/scripts/render_scoreboard_table.py --check` | rendered from recorded data, see `scoreboard/README.md` to measure again |
| Rule coverage per schema | Table 5 | `python3 paper/scripts/collect_metrics.py --schemas "$IFC_SCHEMAS" --check` | recomputed |
| The transformer rule | Sect. 5.6 | `./paper/artifact/reproduce.sh`; with IfcOpenShell: `python -m ifcopenshell.validate --rules standards/witness/ifctransformer-typed.ifc` | recomputed |

`make -C paper` rebuilds the tables and the PDF with Tectonic or a TeX Live that has `llncs`.

### Reading the contracts

The theorem behind a program is the set of `ensures` clauses of the function that it calls, with the definitions in the `specs/`
directories. Proofs in `proofs/` need no review, because the kernel checks them. Good places to start are
`parser/src/lib.rt` (`parse`), `certify/src/lib.rt` (`certify_pinned`) and `placement/specs/Lib.antt` (`OutcomeSpec`).

### Negative controls

A control replaces one unique piece of source text in a disposable copy and runs the crate's `.dev` program. It counts as
rejected only if the unchanged crate passes, the changed one fails, and the failure is a proof failure. A `.dev` run is a trial. The
verdict on the real sources always comes from the Bazel build. [`review_mutants.py`](review_mutants.py) replays the exploits V1 to V5 and C1a to C1c and
reports for each how it fails. [The recorded result](results/review-mutants.json) is part of the artifact. The other exploits are in `tests/expwhere.py` (W1 to W8) and `tests/certify.py` (C1, C2, H1, M1).

### Benchmark

Table 4 comes from [`benchmark.json`](../data/benchmark.json), which holds every timing sample, the hash of every input file and of every program, and the
machine's load. `collect_metrics.py` derives the table from it and names any release binary that differs from the
measured one. The runner and the 102 models are not in this repository. The models are the test fixtures of IFC-Lite, some of which may not be
redistributed. To measure one file:

```sh
/usr/bin/time -f '%e s, %M KiB' dist/ifc-parse < model.ifc > /dev/null
```

Absolute numbers depend on the machine. The recorded run used a virtualised and moderately loaded one.

### Two reports that are easy to misread

`dist/ifc-parity.json` and `dist/ac20-audit.json` come from `tools/audit_ifc.py`, a Python program that calls some verified binaries and evaluates rules
itself. They are not evidence about `ifc-where` or `ifc-schema-check`. The paper uses `compare_oracle.py`, which reads only the output of those two.

## Before submission

1. The repository has no licence file. Artifact badges and any reuse need one.
2. Archive the tagged commit, `dist/` and this directory, and add the DOI here and in the paper. `dist/` is ignored by Git, so a plain source export does not contain it.
3. The Dockerfile has not been built yet, because no container engine was available where it was written. `reproduce.sh` itself was run on the host.
4. `--proofs` and `--controls` of `reproduce.sh` have not been run end to end in this form. The release run that `dist/verification.txt` records used the same suites.
