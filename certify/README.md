# `certify`

Unified machine-checked IFC certification library (`#![total]`, zero axioms).

Composes the verified header (`profile`), field/policy ledger (`ledger`),
EXPRESS INVERSE (`inverses`), EXPRESS UNIQUE (`uniqueness`),
`IfcShapeRepresentation` WR11 (`wr11`), `IfcSingleProjectInstance` WR1
(`project`), exact local placement (`placement`), ISO 10303-21 string escapes
(`scanner`, `stepstr`), and dynamic raw `.exp`
compiler (`expschema`) engines over a single raw IFC byte slice and schema
table, emitting a canonical `CERTIFY 1` report with verified summary counts
and compact or full diagnostics.

## `CERTIFY 1` Report & WR11 Refusal Handling

- Header & summary line:
  ```
  CERTIFY 1
  S <rows> <ledger_findings> <abstract_rows> <arity_errors> <inverse_slots> <inverse_violations> <unique_keys> <unique_violations> <wr11_targets> <wr11_failures> <project_status> <placements_rational> <placements_irrational> <placements_error>
  ```
- **WR11 non-swallowing behavior (`certify_pinned`)**: When a file passes
  `profile::matches`, `ledger::select`, `inverses::select`, `uniqueness::select`,
  `project::certify`, and `placement::load`, but `wr11::select` returns `None`
  because a WR11 role entity has malformed/missing role attributes (for example,
  `#1=IFCREPRESENTATIONMAP($,$);` where slot 1 is `$` rather than a bare `#ref`),
  `certify_pinned` does **not** return `None` (exit 2) or discard findings from
  the other engines. Instead, it records `wr11_targets = 0`, `wr11_failures = 1`,
  emits a `WERR` diagnostic line (in both compact and full modes), sets
  `has_violations = true` (exit 1), and reports every ledger (`A`/`L`), inverse
  (`I`), unique (`U`), project (`J`), and placement (`P`/`Q`/`E`) finding.

## Strings that break ISO 10303-21

Every string in the DATA section is checked, also in lists, typed values and
complex instances. A compact report (`C4`, `C3` or `E`) has one line for each
malformed string, after all other lines:

```
X <id> <start> <end>
```

The offsets span the string with its quotes in the file. A string is malformed if

- `stepstr::decode` refuses it: a single backslash (`'a\b'`), an unknown or
  truncated directive, a surrogate, a code point above `10FFFF`, a position that
  ISO 8859 leaves unassigned, or a raw byte outside `0x20..0x7E`, or
- it has a lower-case hexadecimal digit in `\X\`, `\X2\` or `\X4\`.

The summary line keeps its 14 fields and does not count these strings.
`has_violations` includes them, so the exit status is 1.

**A full report (`F4`, `F3`) has no `X` lines.** The `ifc-lite` adapter reads that
report and refuses a line that it does not know. Only the exit status shows
malformed strings there, even if the summary has no violation.

Strings in the HEADER section are not checked.

## Verified Proof Boundaries (`specs/Lib.antt`, `proofs/Lib.antt`)

- `parse_space_uint` proves soundness (`SpaceUint`), refusal (`NoSpaceUint`),
  and completeness (`SpaceUint → Some (v, next)`).
- `LedgerRowScan` guards its skip branch with `NoRowHeader`, preventing valid
  `R <id> <idx> <arity> <status>` ledger rows from being skipped.
- `CellScan` requires `NoCellTuple` at loop termination, preventing early exit
  before every 4-tuple cell on a ledger row is consumed.
- `PlaceRowStep` guards its placement-error disjunct with `¬ UnitChain`
  (via `placement::evaluate_loaded`'s `complete_unit` contract and `UniqueRows`
  derived from `CheckedWith`), preventing error forging on valid unit chains.
- `Wr11Result` guards the `WERR` disjunct with `∀ out, ¬ Wr11Selected ...`,
  preventing `WERR` from being forged when `wr11::select` succeeds.
- `StrictString` is `stepstr`'s `Decoded` together with `UpperHex`. `strict_string`
  is proved in both directions, so no malformed string passes and no valid one is reported.
- `StringSteps` allows only trivia between two tokens and ends at the end of the
  record, and `StringsEval` covers every record. No string can be passed over.
- `CertifiedPinned` and `CertifiedDynamic` tie the `X` lines and the verdict to
  `StringsEval`.
