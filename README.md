<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo/ifc-rattle-banner-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/logo/ifc-rattle-banner-light.svg">
  <img src="assets/logo/ifc-rattle-banner-light.svg" width="100%" alt="ifc-rattle — Formally verified IFC. Zero axioms. Zero Python in the IFC4 and IFC4X3 rule pipeline.">
</picture>

<p align="center">
  <a href="LICENSE"><img alt="License MPL-2.0" src="https://img.shields.io/badge/license-MPL--2.0-12695d?labelColor=112d40"></a>
  <a href="https://github.com/LTplus-AG/ifc-rattle/releases/tag/v0.3.0"><img alt="Release v0.3.0" src="https://img.shields.io/badge/release-v0.3.0-12695d?labelColor=112d40"></a>
  <a href="docs/verification.md"><img alt="Proved · 0 axioms" height="20" src="assets/logo/ifc-rattle-badge.svg"></a>
  <a href="#rule-coverage"><img alt="WHERE 1,403 / 1,404" src="https://img.shields.io/badge/WHERE-1%2C403%20%2F%201%2C404-12695d?labelColor=112d40"></a>
  <a href="mvdvm/README.md"><img alt="MVD 14 profiles" src="https://img.shields.io/badge/MVD-14%20profiles-12695d?labelColor=112d40"></a>
  <a href="#quickstart"><img alt="31 Linux x86-64 binaries" src="https://img.shields.io/badge/binaries-31%20Linux%20x86--64-12695d?labelColor=112d40"></a>
  <a href="https://certify.ifclite.dev"><img alt="Live certifier at certify.ifclite.dev" src="https://img.shields.io/badge/live-certify.ifclite.dev-12695d?labelColor=112d40"></a>
</p>

# ifc-rattle

**Check a building model against its IFC schema, down to the original bytes.** The parser preserves record order, repeated IDs and source offsets. The validators check references, attributes, rules and placements. Each verified library has a written contract and a machine-checked proof in [Rattle and AnTT](https://github.com/anthropics/rattle).

A rounding error can change a building model’s verdict. In [this one-record IFC file](conformance-vectors/cases/where-ifc4/exact-comparison-true.ifc), a rule asks whether `0.1 + 0.2 < 0.30000000000000001`. Exact decimals give **true**. Binary64 arithmetic gives **false**. You can [replay the disagreement](scoreboard/discrepancies.md#b2-binary-floating-point-changes-a-verdict) with either validator.

The total functions terminate without panicking under their contracts. The scanner cannot silently skip a record, and the EXPRESS compiler names every entity `WHERE` clause it skips. The IFC4 and IFC4X3 rule pipeline runs without Python. Use the binaries on their own, through [IFC-Lite](https://github.com/LTplus-AG/ifc-lite), or via [certify.ifclite.dev](https://certify.ifclite.dev) for a signed receipt.

[Quickstart](#quickstart) · [Coverage](#rule-coverage) · [Performance](#performance) · [Disagreements](#where-validators-disagree) · [Proof boundary](#proof-boundary) · [Paper](paper/README.md)

## Quickstart

The programs need Linux on an x86-64 processor with AVX2. Put an IFC4 model named `model.ifc` in your working directory. Download the [v0.3.0 binary package](https://github.com/LTplus-AG/ifc-rattle/releases/tag/v0.3.0) and check its contents before running the tools.

```sh
curl -fLO https://github.com/LTplus-AG/ifc-rattle/releases/download/v0.3.0/rattle-ifc-linux-x86_64.tar.gz
mkdir -p dist
tar -xzf rattle-ifc-linux-x86_64.tar.gz -C dist
(cd dist && sha256sum -c SHA256SUMS)
```

The programs read the same model. `ifc-schema-check` takes a revision selector; the others read a compiled schema or MVD profile bundle immediately before the IFC bytes.

```sh
{ printf 'C4\n'; cat model.ifc; } | dist/ifc-schema-check
cat dist/ifc4.wherebin model.ifc | dist/ifc-where > where.txt
cat dist/ifc4.typebin model.ifc | dist/ifc-type > types.txt
cat dist/mvd/IFC4_RV_1_2.mvdbin model.ifc | dist/ifc-mvd > mvd.txt
```

| Output | How to read it |
| --- | --- |
| [`ifc-schema-check`](certifycli/src/main.rt) | `CERTIFY 1` starts the report. Exit 0 means clean for these checks, 1 means findings, 2 means refusal, 3 means bad framing, 4 means an I/O error and 65 means not supported. |
| [`ifc-where`](wherecli/src/main.rt) | Each `V rule_id instance_id verdict` ends in `0` for false, `1` for true or `2` for unknown. |
| [`ifc-type`](typecli/src/main.rt) | Each `R` row gives an instance, class and status, followed by field spans, layouts and acceptance bits. |
| [`ifc-mvd`](mvdcli/src/main.rt) | Reports header `ViewDefinition` claim (`H`), profile match (`M`), excluded classes (`X`), concept verdicts (`C`), and totals (`S`) across 14 compiled MVD profiles (including HVAC/MEP, Structural, SAV, Arch, Space Boundary, QTO, COBie/FM, and IFC4X3 Infra). |

For the pinned IFC4X3 profile, use `C3` and the two `ifc4x3` bundles. Check all three exit codes. A successful VM run can still report failed or unknown rules.

Every program that reads an IFC file can also end with exit code 65 and the single line `NOT SUPPORTED`. The file then contains something that the programs [do not support](support/README.md), and they give no verdict on it. Such a file can be correct.

<details>
<summary>Compile your own bundles from an official EXPRESS schema</summary>

For IFC4 or IFC4X3, supply the mode, the byte length of the schema and the unmodified schema bytes.

```sh
schema=IFC4_ADD2_TC1.exp
n=$(wc -c < "$schema")
{ printf 'B\n%s\n' "$n"; cat "$schema"; } | dist/ifc-expwhere > model.wherebin
{ printf 'T\n%s\n' "$n"; cat "$schema"; } | dist/ifc-exptype > model.typebin
```

To check IFC2X3 directly, use a matching model and schema. Mode `E` prints coverage (`S`), named skips (`K`) and rule verdicts (`V`).

```sh
schema=IFC2X3_TC1.exp
n=$(wc -c < "$schema")
{ printf 'E\n%s\n' "$n"; cat "$schema" model.ifc; } | dist/ifc-expwhere
```

See the [rule compiler](expwherecli/src/main.rt) and [type compiler](exptypecli/src/main.rt) for the full protocols.

</details>

## From schema to report

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo/architecture-pipeline-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/logo/architecture-pipeline-light.svg">
  <img src="assets/logo/architecture-pipeline-light.svg" width="100%" alt="ifc-exptype and ifc-expwhere compile EXPRESS bundles. ifc-type, ifc-where and the structure checks read the IFC bytes. The web service signs the receipt.">
</picture>

Compile the schema once and reuse its bundles across models. `ifc-schema-check` checks the file structure, relationships and placements. `ifc-where` evaluates entity rules, and `ifc-type` checks attribute domains. The [certifier](https://certify.ifclite.dev/trust) signs the resulting `ifc-certify-receipt/v1` outside the verified libraries.

## Rule coverage

| EXPRESS schema | Entity `WHERE` clauses compiled | Scope |
| --- | ---: | --- |
| IFC4_ADD2_TC1 | **651 / 652** | One unresolved type name |
| IFC4X3 | **752 / 752** | 100% of the pinned profile |
| IFC2X3_TC1 | **316 / 339** | Mode `E` lists 23 skips by name |

The single skip across IFC4 and IFC4X3 is [`IfcTransformer.CorrectTypeAssigned`](standards/errata-ifctransformertype.md). The published IFC4 schema spells the type `IFCTRANFORMERTYPE`, so the compiler cannot resolve it. IFC4X3 corrects the spelling.

Coverage counts compiled clauses. An individual evaluation can still return `UNKNOWN`. The pinned [IFC4X3 development profile](profile/README.md) accepts an `IFC4X3_ADD2` header for comparison. It cannot certify the released ADD2 schema.

| Check | What the checker does |
| --- | --- |
| [`INVERSE`](inverses/README.md) and [`UNIQUE`](uniqueness/README.md) | Checks all 153 IFC4 and 165 IFC4X3 inverse cardinalities and all 4 entity uniqueness rules per schema. String keys compare decoded Unicode. |
| [`IfcLocalPlacement`](placement/README.md) | Composes 3D placements as exact rational matrices and reports irrational cases with a witness. |
| [Wrapped `SELECT`](reftypes/README.md) | Checks the wrapper, payload type and supported numeric bounds using exact decimals, including inside aggregates. |
| [STEP strings](certify/README.md) | Checks ISO 10303-21 escapes in DATA, including the [C8 case](scoreboard/discrepancies.md#c8-the-contents-of-string-escapes-are-not-checked). Compact reports identify malformed strings by ID and byte span. |
| [Model View Definitions (`ifc-mvd`)](mvdvm/README.md) | Proved 15-opcode graph-pattern VM + `FILE_DESCRIPTION` `ViewDefinition` claim extractor with **14 compiled profiles**: `IFC4_RV_1_2` (+ `_SUBSET`), `IFC4_DTV_1_1`, `IFC4X3_RV`, `IFC2X3_CV_2_0`, plus discipline profiles for **HVAC/MEP** (`IFC4_RV_1_2_MEP`, `IFC2X3_CV_2_0_MEP`), **Structural** (`IFC4_RV_1_2_STRUCT`, `IFC4_SAV`), **Architecture** (`IFC4_RV_1_2_ARCH`), **Energy Space Boundaries** (`IFC4_SPACE_BOUNDARY`), **QTO** (`IFC4_QTO`), **FM Handover / COBie** (`IFC4_FM_HANDOVER`), and **IFC4X3 Infrastructure** (`IFC4X3_INFRA`). |

## Performance

### Parsing and link checks

The [parser benchmark](paper/data/metrics.json) ran on an AMD Ryzen 9 9900X3D under WSL2. The Rust baseline used `--release` with LTO. Rates are aggregate MB/s. The programs produce different outputs, and the audit excludes one file.

| Program | Models | Records | MB/s | 13 files ≥ 1 MB, MB/s |
| --- | ---: | ---: | ---: | ---: |
| `ifc-audit` (packaged as `ifc-check`) | 101 | 668,162 | 214.3 | 292.0 |
| `ifc-parse` | 102 | 668,630 | **200.4** | 267.2 |
| IFC-Lite `rust-parse` | 102 | 668,630 | 193.4 | **289.4** |

The verified parser leads across the full corpus. Rust leads on the 13 larger files, which account for most of the bytes.

### Entity rules on real models

The [63-opcode VM](wherevm/README.md) builds its reference index in one **O(N)** pass. Its proofs establish that indexed lookups give the specified results. These are measured `ifc-where` wall times, separate from parsing throughput and the [earlier multi-program comparison](scoreboard/discrepancies.md#cost).

| Model | Size | Wall time |
| --- | ---: | ---: |
| `terrace.ifc` | 1.85 MB | 0.053 s |
| AC20 | 2.53 MB | 0.160 s |
| MiniBIM | 7.46 MB | 0.222 s |
| Viadotto | 32.99 MB | 0.539 s |
| Holter Tower | 177.47 MB | **4.71 s** |

Holter Tower required **3,330,760** rule evaluations. The timing covers the rule engine alone.

## Where validators disagree

[The scoreboard](scoreboard/discrepancies.md) compares the validators on 634 open files that both could check. Many are small test fixtures. With `ifcopenshell.validate 0.9.0.post1` and EXPRESS rules enabled, the two tools agreed on **97.8%** of file verdicts when STEP header checks were excluded, and **74.8%** with them included. Across **2,670,415** `WHERE` verdicts, agreement is **99.96%**. With the O(N) `wherevm` engine, **0 of 614 dual-completed models** are slower than `ifcopenshell.validate` (**23.4×** aggregate CPU ratio on 1–10 MB, **16.9×** on > 10 MB; note ~1.8× host-load delta vs cached baseline), and 7 of 9 previously timed-out mega-models now finish (including 343 MB `O-S1` in 58.6 s, while `ifcopenshell` finishes 0 of 9). C8 string escapes and C9 numeric bounds are closed.

The [conformance suite](conformance-vectors/README.md) uses hand-written expectations. **77 of 77 supported cases passed.** The adapter skipped two Part-21 cases outside the `certify` profile, complex instances and multiple DATA sections. One more case is a [known deviation](conformance-vectors/README.md): a file that is correct by our reading of the standard, but that the programs do not support.

| Upstream report | Reproducer |
| --- | --- |
| [buildingSMART/IFC4.x-development#1300](https://github.com/buildingSMART/IFC4.x-development/issues/1300) | [IFC2X3 rule reads a missing attribute](scoreboard/reproducers/A2-service-life-factor.ifc) |
| [IfcOpenShell/IfcOpenShell#10672](https://github.com/IfcOpenShell/IfcOpenShell/issues/10672) | [Rounding changes a rule verdict](scoreboard/reproducers/B2-float-sum.ifc) |
| [IfcOpenShell/IfcOpenShell#10673](https://github.com/IfcOpenShell/IfcOpenShell/issues/10673) | [Duplicate members in a set](scoreboard/reproducers/B5-set-duplicate.ifc) |
| [IfcOpenShell/IfcOpenShell#10674](https://github.com/IfcOpenShell/IfcOpenShell/issues/10674) | [A rule exception appears as a violation](scoreboard/reproducers/B8-rule-exception.ifc) |

## Proof boundary

The codebase contains **95 crates** with **63 `#![total]` libraries** and **31 static Linux x86-64 binaries**. The [v0.3.0 release](https://github.com/LTplus-AG/ifc-rattle/releases/tag/v0.3.0) has **0 axioms, 0 `sorry`, 0 `unsafe`**. Negative proof controls deliberately break a program to test whether its proof detects the change. Their results are in `verification.txt` of the release. The [paper artifact](paper/artifact/README.md) records 295 controls in the pre-MVD snapshot, and its [metrics](paper/data/metrics.json) describe that snapshot too.

- **Proved.** The [parser](docs/verification.md) matches its grammar, including the accepted prefix and error offset on refusal. The [VM](wherevm/README.md) implements its three-valued bytecode semantics. The [rule compiler](expwhere/README.md) accounts for each entity clause and proves lowering from its expression trees to bytecode.
- **Tested assumptions.** People must check the specifications against the standards. Complex EXPRESS patterns and schema functions rely on tested recognizers. A checksum identifies supported function bodies. It cannot establish their meaning.
- **Trusted components.** The Rattle compiler, AnTT kernel, Linux and x86-64 hardware, available memory, CLI I/O and receipt service sit outside these library guarantees.
- **Limits.** The [file grammar](docs/grammar.md) covers one DATA section and simple instances. Header checks bind the schema without validating every metadata field. General global `RULE` checking beyond `IfcSingleProjectInstance` and arbitrary type-level `WHERE` rules remain out of scope. [Type bounds](exptype/README.md) cover specific numeric forms. The dynamic schema path omits the pinned inverse and uniqueness tables.

## Repository map

| Area | Start here |
| --- | --- |
| Bytes and syntax | [`scanner`](scanner/) · [`parser`](parser/) · [`stepstr`](stepstr/) · [Trace format](docs/trace.md) |
| EXPRESS | [`expschema`](expschema/) · [`exptype`](exptype/) · [`expwhere`](expwhere/) |
| Rule & MVD evaluation | [`wherevm`](wherevm/) · [`mvdvm`](mvdvm/) · [`reftypes`](reftypes/) · [`inverses`](inverses/) · [`uniqueness`](uniqueness/) |
| Geometry and reports | [`placement`](placement/) · [`certify`](certify/) · [Exact geometry guide](docs/exact.md) · [Ledger format](ledger/README.md) |
| Independent checks | [Conformance vectors](conformance-vectors/) · [Scoreboard](scoreboard/) · [Standards and errata](standards/) |
| Research | [Paper and artifact](paper/) · [Proof review](docs/review.md) · [Research plan](docs/moonshot.md) |

<details>
<summary>Build from source and reproduce the checks</summary>

## Reproduce

Use x86-64 Linux with AVX2, Bazel 9.3.1 (or Bazelisk), GCC, Python 3.9+,
and enough memory for the Rattle library proofs. See the
[upstream prerequisites](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/README.md).
Keep the compiler and source at the same revision.

Choose one setup method.

* **Source bootstrap.** Check out `anthropics/rattle` at
  `3237c1496bb7566637d2bacf51c67d8c984d4e56`, run its documented bootstrap
  and `ln -s /absolute/path/to/that/checkout .rattle` here. The link points to
  the directory containing `antt/`, `rattle/` and `x86-model/`.
* **Community binary.** Run `./scripts/setup.sh`. This explicitly trusts
  [brianegge's compiler build](https://github.com/brianegge/rattle-json/releases/tag/rattle-3237c14).
  The script checks SHA-256 for both downloaded archives and the compiler, then
  links the checkout from your cache. A checksum identifies the artifact and
  does not prove its provenance. The script does not install Bazel.

From this repository's root, build the linked programs and check their behavior.

```sh
bazel build //cli //parse //audit //objects //columns //segments \
  //exactcli //bigcli //decimalcli //framecli //layoutcli //conformcli \
  //aggcli //requiredcli //positivecli //negativecli //projectcli //logiccli //scalecli //composecli //bindingcli \
  //expcli //relcli //typecli //wherecli //placecli //certifycli //strcli \
  //exptypecli //expwherecli //mvdcli
./scripts/check.sh
```

Set `IFC_SCHEMAS` to the [schema directory](docs/typed.md#optional-express-projection) for the optional EXPRESS checks. To check standalone copies, run
`./scripts/check.sh dist/ifc-scan dist/ifc-parse dist/ifc-check dist/ifc-objects dist/ifc-columns dist/ifc-segments`. Run `./scripts/check-advanced.sh dist` for the remaining standalone programs. With one argument the
script tests the scanner alone. With two it also tests the parser. Set `IFC_MODEL` to a local copy of the [pinned IFC4 export](docs/real-model.md)
to include the real-model check. The [fixture suite](tests/README.md) also
runs against any executable implementing the same trace protocol.
For faster proof iteration use `bazel run //scanner:scanner.dev`. Only
the regular build links the proofs and produces the executable verdict.

</details>

## License

[Mozilla Public License 2.0](LICENSE). The [conformance vectors](conformance-vectors/LICENSE) are available under Apache-2.0 or MIT, at your option.
