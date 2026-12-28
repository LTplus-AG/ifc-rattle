# Running the EXPRESS audit

Use the standalone package from the project root. The schema argument selects
a [pinned digest](typed.md#optional-express-projection). Both the adapter and the proved checker require one matching schema declaration.
An IFC4X3_ADD2 label is accepted for comparison against the pinned development
schema. This is not a certification against the released ADD2 schema.

```sh
export IFC_MODEL=/path/to/AC20-FZK-Haus.ifc
export IFC_SCHEMAS=/path/to/schemas
schema="$IFC_SCHEMAS/IFC4_ADD2_TC1.exp"
python3 tools/audit_ifc.py "$IFC_MODEL" --schema "$schema" --summary
python3 tools/audit_ifc.py "$IFC_MODEL" --schema "$schema" > report.json
python3 tools/compose_frames.py "$IFC_MODEL" --schema "$schema" > matrices.json
```

The audit prints JSON and returns 0 for a clean run of the implemented checks,
1 for findings, 2 for an execution or input error, and 3 for an unsupported
predicate or a run with only indeterminate results alongside passes.
A finding takes precedence over an indeterminate value. The full report
includes both counts. A clean run cannot certify general IFC conformance.

## Results on the pinned AC20 model

The [structural checks](exact.md#express) found five missing required links
and eight zero values of a strictly positive ratio type. The [entity
interpreter](../tools/entity_rules.py) visited 140 distinct inherited WHERE
clauses across 44,249 rows. It evaluated 39,799 instances of these clauses.

| Entity rule outcome | Applications |
| --- | ---: |
| True | 39,642 |
| False | 157 |
| Unknown | 0 |
| Unsupported | 0 |

Together these checks found **170 failures**. In the first audit we
propagated an absent argument through TYPEOF and reported eight unknowns.
With an empty type set, three styled items pass and five virtual boundaries
fail. Those five rows each violate two different constraints. The tally
counts rule applications, not unique rows. The [parity replay](review.md)
matches the cached reference by rule and instance ID.

| Failed entity rule | Count | Evidence |
| --- | ---: | --- |
| IfcShapeModel.WR11 | 140 | Each shape occurs in one product representation and one representation map. The exclusive disjunction evaluates to false. |
| IfcQuantityLength.WR22 | 9 | Negative LengthValue, distinct from signed zero |
| IfcRelSpaceBoundary.CorrectPhysOrVirt | 5 | Virtual boundary with no qualifying related building element |
| IfcTypeObject.NameRequired | 2 | Missing names on #35265 and #37671 |
| IfcOwnerHistory.CorrectChangeAction | 1 | #12 has ADDED and no LastModifiedDate |

The [independent replay](../tests/express_execution.py) counts incoming
references from physical source records for all 253 shape representations.
For example, #15016 is used by #15037 and #15244. The report contains
the owner IDs and the prefix expression `^^TTF`. To replay the Boolean
part alone, run `printf '^^TTF\n' | dist/ifc-logic`. It returns `F`.
[The whole-file checker](../wr11/README.md) derives the three counts
and the result directly. Python separately computes owner IDs, verifies
the counts and checks every verdict, including passes.

The inverse checks covered 119,769 slots with 7,672 links. Four entity UNIQUE
declarations applied to 1,306 key instances. Both checks and both global RULEs
passed. This says nothing about the validity of values outside those checks.

## Machine-checked contracts

- [ledger::render](../ledger/src/lib.rt) binds every row and field to the
  selected table. See [the complete contract](review.md).
- [project::certify](../project/src/lib.rt) excludes duplicate IDs and
  dangling links before accepting. Status 3 reports graph errors after a
  successful project count.
- [project::check](../project/src/lib.rt) proves three exclusive results
  from the entire byte sequence. Status 0 means a successful parse and no
  pair of project rows. Status 1 means a syntax error. Status 2 means a
  successful parse and two distinct row indices with exact case-folded
  IFCPROJECT keywords. The theorem works in both directions. The adapter
  checks that neither pinned schema has an IfcProject subtype.
- [negative::locate](../negative/src/lib.rt) proves the complete parse,
  requested entity keyword, row, field, minus sign and nonzero mantissa
  on success. It is complete for that predicate. Its request line is
  `ROW FIELD KEYWORD` followed by LF and the original bytes. All indices
  and offsets are zero-based. This older single-token predicate leaves the
  choice of row and field to the caller. The integrated witness report now
  uses the complete ledger instead.
- [logic::evaluate](../logic/README.md) proves soundness, completeness and
  termination for the lowered three-valued prefix language up to depth 128.
  The evaluator checks every completed WHERE and QUERY reduction against
  this executable and rejects mismatched, malformed or missing answers.
  Numeric order checks use the [integer comparisons](../bignat/README.md)
  on translated natural numbers.
- [scale](../scale/README.md) proves signed arithmetic and exponent alignment.
  [compose](../compose/README.md) proves each integer matrix entry and that
  acting with the product is equivalent to acting with the child then the
  parent on every homogeneous integer vector. The matrix audit matched 537
  rational placement steps and the four-step symbolic chain ending at #502.

## Open proof obligations

The [expression reader](../tools/express_ast.py) parses all 652 and 752
entity WHERE clauses and 62 and 60 DERIVE expressions in the IFC4 and IFC4X3
files respectively. Parsing alone gives no execution guarantee for
unexercised expressions. The [relation builder](../tools/relations.py)
reads all 153 and 165 inverse declarations and four UNIQUE declarations per
schema. Outside WR11, Python still constructs inverse edges, resolves inherited attributes,
chooses comparison operands and equality classes, and implements selected
functions. The checker has no general EXPRESS statement interpreter.

Closing the next proof gap requires connecting these source expressions and
model bindings to the verified reductions. Plain ASCII string widths count doubled
apostrophes once. Width checks defer non-ASCII and backslash-encoded strings.
STEP string escapes still use lexical equality. Frame normalization, symbolic basis calculations, rational
decomposition, raw arithmetic orchestration, unit conversion and coordinate
reference systems also lack an end-to-end theorem. See [the numeric
limits](exact.md) and [the build and mutation procedure](verification.md).
