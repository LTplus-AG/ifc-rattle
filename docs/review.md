# What the checker can establish from IFC bytes

The first review examined commit `a8c80fc`. It found that the Python
interpreter could choose a row, a slot, a policy and a predicate before
invoking Rattle. A correct result for those inputs could still describe the
wrong field or omit a violation. For example, a caller could label
`IfcWall.OwnerHistory` as mandatory. Verifying the dollar sign in that
position would then give a plausible but misleading diagnostic.

## Complete field evidence

[The checker](../bindingcli/src/main.rt) accepts a revision selector and an
entire IFC file. It accepts no caller-specified field index, entity name,
layout string, partial verdict or proposed list of failures. Use the same
source bytes for the run and replay.

```sh
{ printf '4\n'; cat "$IFC_MODEL"; } | dist/ifc-bind > model.ledger
python3 tools/witnesses.py "$IFC_MODEL" --schema "$IFC_SCHEMAS/IFC4_ADD2_TC1.exp" \
  --verify model.ledger > diagnostics.json
```

1. [Selection](../ledger/specs/Lib.antt) ties the revision byte to one of
   two table arguments. The [header proof](../profile/README.md) requires
   exactly one matching declaration, ignoring text in comments and strings.
   [Binding](../binding/specs/Lib.antt) requires an exact file parse, an
   index of those same rows, unique IDs and resolved DATA references. It
   rejects unknown entity keywords. [Dispatch](../dispatch/specs/Lib.antt)
   requires the first exact ASCII case-insensitive match in the table.
2. The argument parser recovers the actual fields for each row. The proof
   pairs both lists in order, once for rows and once for supplied fields.
   Each absolute byte span uses its own ordinal to retrieve the policy.
   The expected arity is reported separately, so a missing trailing
   argument cannot be confused with an explicit dollar sign. Compare the
   number of quadruples to the expected arity. Extra fields receive 255.
   Row status bit 0 marks an arity mismatch and bit 1 an abstract entity.
3. [Assessment](../assessment/README.md) checks omissions, derived markers,
   selected bare decimal sign constraints, top-level wrapped positive ratios
   and compressed identifier spelling. [Signs](../signs/specs/Lib.antt)
   distinguishes a strictly negative value from signed zero regardless of
   exponent. [GlobalId](../globalid/specs/Lib.antt) checks the quoted physical
   spelling. Identifier uniqueness is a separate constraint.
4. [Ledger](../ledger/specs/Lib.antt) relates the checked model to the
   exact output bytes. The proof covers every line and every numeric
   field, including passes. A successful result satisfies the relation
   and every derivation fixes the result. A refusal excludes a binding
   model for that input and table when the header matches. The [replay test](../tests/ledger_replay.py)
   changes eleven reports, including changing a failing verdict to a pass.
   It also tries to reuse a graph after moving a numeric token into a comment.

The theorem is **relative to two supplied tables**. The CLI embeds tables for IFC4
ADD2 TC1 and the IFC4X3 development snapshot. The [offline generator](../tools/generate_policies.py)
has a second check against the expression trees, inherited fields and type
domains. This is regression evidence for the 11,268 positions across both
tables. The generator, table contents and argument order, request framing,
operating system I/O and Python presentation are still trusted. A raw ledger binds
the modeled facts, not the identity of all input bytes. For example,
changing a comment without changing its length need not change the ledger.
The JSON report records separate SHA-256 digests for source and ledger.
Supply `--source-sha256` with an independently retained source digest to
require the same physical file on replay. Python graph consumers also check
the original bytes before using the graph for source diagnostics.

## Reproduce the comparisons

With a local IFC-Lite checkout that includes its external test models and
the matching cached reference, run the following commands. The scripts do
not download or redistribute these models.

```sh
python3 tools/generate_policies.py "$IFC_SCHEMAS" --check
python3 tests/corpus.py "$IFC_LITE/tests/models" > corpus.json
python3 tests/parity.py "$IFC_LITE" > parity.json
./scripts/verify-release.sh
```

- The corpus replay deduplicates by content and limits inputs to six MiB
  each. It checked 668,630 records in 102 files against an independent
  masking and framing implementation. All identifiers, keyword offsets
  and record spans agreed. This compares framing, not Rust throughput,
  EXPRESS support for IFC2X3 or the validity of every argument.
- The validation corpus has two baseline files and 115 mutations. Six
  mutations fail graph projection before rule evaluation. Four have
  findings and an unsupported calculation. The remaining 105 have findings.
  Each mutated input is checked against the digest in the reference cache.
  Detecting every mutation is weaker than matching every diagnostic.
  The test rejects unmatched reference entity failures. It separately
  checks six reference evaluation errors. Four collinear-axis cases give
  unsupported results and two absent representation types give unknowns. Two derived-marker
  cases produce layout findings even though the reference cache is empty.
- The cache uses a different AC20 header from the viewer fixture. The
  comparison uses the exact cached input and counts repeated rule and
  instance pairs. Its expected 170 failures include five rows with both a
  missing required link and a failed virtual-boundary rule. The cache is
  from IfcOpenShell 0.9.0.post1. It is not a normative EXPRESS specification.

## Review items still open

| Review finding | Disposition and next test |
| --- | --- |
| Caller-selected missing-field witnesses and unchecked graphs | Replaced in the integrated audit by the complete ledger. The legacy token probes remain predicate tests. Reject any attempt to use them as schema certificates. |
| Unknowns, typed membership and incorrect dispatch | The Python evaluator handles absent TYPEOF, guards unsupported operations and retains SELECT tags for membership. [wherevm](../wherevm/README.md) formally proves absent-`TYPEOF = False`, `stepstr` string escapes, exact arbitrary-precision decimal inequalities/linear combinations, list/deref `QUERY`+`TYPEOF`, geometric `.Dim` checks, and `BLENGTH` modulo — compiling **1,273/1,404 (90.7%)** of IFC4+IFC4X3 entity WHERE clauses (157/157 AC20 entity failures). Remaining ~9.3% (complex EXPRESS `FUNCTION` bodies like B-spline/loop/path topology helpers) and the Python bytecode lowering (`wherecli/compile_rules.py`) remain open. |
| Schema substitution & offline lowering | [expschema](../expschema/README.md) parses raw `.exp` bytes directly across all 5 IFC revisions (`IFC2X3_TC1`, `IFC4`, `IFC4X1`, `IFC4X2`, `IFC4X3`), proves `StrictlySorted`/`UniqueNames`/`ValidPolicies` and enforces `SCHEMA` ↔ `FILE_SCHEMA` via `expheader`. Complex EXPRESS syntax outside the IFC subset (multiple inheritance, arbitrary `DERIVE` expressions) remains open. |
| Disconnected rule evaluation | Closed across five verified engines directly over raw IFC bytes: [reftypes](../reftypes/README.md) (recursive soundness & completeness for scalars, entity refs, `SELECT` wrappers + payloads, and generic aggregates), [inverses](../inverses/README.md) (all 153 IFC4 / 165 IFC4X3 INVERSE rules), [uniqueness](../uniqueness/README.md) (all 4 UNIQUE rules with full ISO 10303-21 `stepstr` escape decoding), [wherevm](../wherevm/README.md) (1,273 compiled WHERE clauses with `stepstr`), and [certify](../certify/README.md) (single-process unified certification). |
| Protocol ambiguity | Aggregate, layout, `expcli`, `relcli`, `typecli`, `wherecli`, `placecli`, `certifycli`, and `strcli` validate malformed framing and schema/rule invariants (`lo <= hi`, well-founded parent chains, class bounds, `ValidArity`). |
| Numeric range and placements | [placement](../placement/README.md) proves end-to-end byte-to-matrix extraction (`DecimalVal`, `PointAt`, `DirAt`, `Axis3DInputs`, `WR21Chain`, `AxisAndRefDirProvision`), orthogonality/right-handedness, `ScaledActs` composition, and certified `NotSquare` irrational witnesses across all 127/127 AC20 placements. Multi-radical rotations, unit conversion, and `i128` overflow fallback to arbitrary-precision remain open. |
| Parser scope and performance | Untimed corpus parity verified 102/102 files (668,630 records) identically against IFC-Lite's Rust scanner and parser. [scanner](../scanner/src/lib.rt), [envelope](../envelope/src/lib.rt), and [parser](../parser/src/lib.rt) now prove ISO 10303-21 `\S\'` page-directive strings (matching IFC-Lite `#7589`), complex entity instances `#id=(A(...)B(...));` (`next_any`), and multiple `DATA;` sections (`locate_all`/`parse_multi`). Linear work bounds, streaming composition, and an exclusive timed Rust benchmark cohort remain open. |
| Release drift | The release check compares the build commit, bundle, all 26 binary names and recorded hashes. It checks consistency, not publisher authenticity. |
