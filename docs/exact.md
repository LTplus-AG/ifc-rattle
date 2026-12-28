# Exact geometry and EXPRESS checks

The [AC20 export](real-model.md) contains 355 polylines with 1,340
adjacent point pairs. Every pair returned an exact local squared length.
An independent [fraction replay](../tests/exact.py) matched the ordered
point IDs, coordinate byte ranges and values. The original six-place
query covered 507 of those pairs. The 18-place query added 833.

## Replay

Use the [build instructions](../README.md#reproduce). Set `IFC_MODEL` to
the pinned IFC file and `IFC_SCHEMAS` to the [schema directory](typed.md#optional-express-projection).
Run `./scripts/check.sh` with both variables set to include the full model
and both schemas. The examples here use Bazel outputs. The Python tools
default to the corresponding standalone binaries in `dist/`.

```sh
{ printf '3 0\n'; cat tests/examples/segment.ifc; } | bazel-bin/exactcli/exactcli > answer.txt
python3 tools/replay.py tests/examples/segment.ifc 3 0 --parser bazel-bin/parse/parse < answer.txt
{ printf 'ALL\n'; cat "$IFC_MODEL"; } | bazel-bin/exactcli/exactcli > ac20-exact.txt
head -1 ac20-exact.txt | python3 tools/replay.py "$IFC_MODEL" 14992 0 --parser bazel-bin/parse/parse
```

An `X` record uses the [segment format](segments.md) with a denominator
of 10³⁶. The first AC20 result gives 18.4041 squared model units. The
header is excluded from byte offsets. The index is zero-based.

On success, [exact::query](../exact/src/lib.rt) establishes the
[model and segment relations](../exact/specs/Lib.antt) over the same
file bytes, with the requested ID and index, both source rows in reference
order and the squared numerator. The [coordinate parser](../wide/src/lib.rt)
allows magnitudes up to 1,000 with up to 18 fractional places after
accounting for an optional single-digit negative exponent. Each scaled
difference must fit in 64 unsigned bits and the sum of squares in 128.
Unsupported inputs can be refused. Batch enumeration, request decoding,
record assembly and operating-system I/O remain outside this theorem.

## Variable-length arithmetic

```sh
printf '+ 0.1 0.2\n- 1e30 1\n* -2.5 0.4\n' | python3 tools/arithmetic.py --scale bazel-bin/scalecli/scalecli
python3 tools/decimal_segments.py "$IFC_MODEL" --columns bazel-bin/columns/columns \
  --objects bazel-bin/objects/objects --kernel bazel-bin/decimalcli/decimalcli > decimals.jsonl
```

[Digit arithmetic](../bignat/README.md) proves unsigned addition,
subtraction with underflow detection, multiplication and comparisons.
[Signed squared distance](../decimal/src/lib.rt) takes six variable-length
coefficients on a common grid, ordered ax, bx, ay, by, az, bz.
The decimal adapter returns a coefficient times ten to the reported power.
This path also matched all 1,340 distances. It supports larger coefficients
and exponent ranges than the 18-place query. For the distance batch, Python aligns powers and extracts signs.
For the arithmetic command, [scale](../scale/README.md) proves alignment,
signed addition, subtraction and multiplication, including exponent selection
for signed 32-bit input exponents. The raw arithmetic protocol forwards
the original numeric tokens to [precision](../precision/src/lib.rt). The Rust
adapter uses signed digit operations for large exponents. It still orchestrates
the operations and formats the output. The default expansion budget is 10,000 digits per
operand, adjustable via `--digits`. Runtime and memory limits still apply.
There is no general decimal division operation.

## EXPRESS

See the [integrated audit](execution.md) for entity rules, source diagnostics
and coverage limits. The structural checks below form one part of the audit.

```sh
schema="$IFC_SCHEMAS/IFC4_ADD2_TC1.exp"
python3 tools/witnesses.py "$IFC_MODEL" --schema "$schema" \
  --columns bazel-bin/columns/columns --objects bazel-bin/objects/objects \
  --bind bazel-bin/bindingcli/bindingcli
python3 tools/structural.py "$IFC_MODEL" --schema "$schema" \
  --columns bazel-bin/columns/columns --objects bazel-bin/objects/objects \
  --layout bazel-bin/layoutcli/layoutcli --conform bazel-bin/conformcli/conformcli \
  --aggregate bazel-bin/aggcli/aggcli --big bazel-bin/bigcli/bigcli
```

The structural command prints JSON and exits 1 on the pinned export
because it finds 13 issues. Check the JSON before interpreting status 1.
The run visits 44,249 rows and 90,166 slots, with 134,971 type checks,
68,264 references, 28,015 aggregates and 654 defined-type predicate applications.

| Finding under IFC4 ADD2 TC1 | Instance IDs |
| --- | --- |
| Required IfcRelSpaceBoundary.RelatedBuildingElement is `$` | 77426, 77953, 77981, 78009, 78592 |
| IfcPositiveRatioMeasure.WR1 requires a positive value and the mantissa is zero | 15065, 15066, 20397, 20398, 34524, 34525, 59313, 59314 |

The witness command uses one [complete Rattle ledger](../ledger/README.md).
It finds the 13 violations above and nine negative IfcQuantityLength values.
A raw ledger can be replayed using `--verify model.ledger`. The older
per-token commands remain low-level predicates on caller-selected positions.
They cannot establish schema binding or complete coverage.

The [layout](../layout/README.md), [ancestry](../conformance/src/lib.rt)
and [aggregate](../aggregate/README.md) proofs cover decisions on supplied
tables, bounds and equality classes. The ancestry traversal has a 128-edge
limit. Tests compare all ordered class pairs for 776 IFC4 and 876 IFC4X3
development entities. [Specialized handlers](../tools/domains.py) cover
the 25 TYPE-level WHERE predicates on 22 types in each pinned schema.
Python lowers the schemas, selects predicates and SELECT alternatives,
builds equality classes and handles lexical and compound values.

### Global rules and the remaining declarations

```sh
python3 tools/global_rules.py "$IFC_MODEL" --schema "$IFC_SCHEMAS/IFC4_ADD2_TC1.exp" \
  --columns bazel-bin/columns/columns --objects bazel-bin/objects/objects \
  --aggregate bazel-bin/aggcli/aggcli --big bazel-bin/bigcli/bigcli \
  --project bazel-bin/projectcli/projectcli
python3 tools/express_inventory.py "$IFC_SCHEMAS" > express-inventory.json
```

The [specialized global rule evaluator](../tools/global_rules.py) checks both
RULE declarations in each pinned file. AC20 passed IfcSingleProjectInstance
with one project (#66) and IfcRepresentationContextSameWCS with seven
contexts including subcontexts. It uses declaration order for the first
extent member. The Rattle kernels check the supplied cardinality and
integer comparisons. Python resolves derived context attributes, evaluates
rational axes, clears denominators and combines conditions. Unsupported
irrational bases in distinct WCS comparisons produce a refusal (status 2).
Status 1 denotes a rule violation and status 0 means both passed.

The IFC4 ADD2 TC1 definition of IfcSameAxis2Placement passes ap1.Location
twice to IfcSameCartesianPoint. The IFC4X3 development file passes both
locations. The [regression test](../tests/global_rules_check.py) moves the
second origin by exactly the tolerance and checks different results.

The source inventory includes line numbers for every listed member.
It counts 652 entity WHERE clauses in IFC4 and 752 in IFC4X3. Each has
four entity UNIQUE declarations. The counts describe source declarations,
not independent proof obligations.

A full EXPRESS theorem still needs a verified schema reader and interpreter
connecting source declarations to these decisions, including entity WHERE,
UNIQUE, inverse and derived attributes, functions, general RULE evaluation and STEP
string escapes. There are 22 source witnesses across three specific classes of findings. Other
violations may exist outside the implemented checks.

## Placement transformations

```sh
python3 tools/apply_frame.py tests/examples/placement.ifc 200 300 \
  --schema "$IFC_SCHEMAS/IFC4_ADD2_TC1.exp" --columns bazel-bin/columns/columns \
  --objects bazel-bin/objects/objects --frame bazel-bin/framecli/framecli
```

The example transforms point #300 to (7, 23, 34). Substitute
`"$IFC_MODEL" 502 499` for the file and IDs to replay the chain
#115 → #432 → #477 → #502. Of 127 placements, 126 resolve with rational
arithmetic. The last needs an exact [symbolic rotation](../tools/radical.py)
of the form a + b/√n. The tests check its result against an independent
formula from the original direction ratios.

[frame](../frame/src/lib.rt) proves signed integer 3×4 affine application
with 32-bit matrix entries, 64-bit inputs and 128-bit results.
[compose](../compose/README.md) proves integer matrix composition and equality
of its action to sequential application. The [matrix audit](../tools/compose_frames.py)
uses it on each step. The Python layer resolves references, normalizes bases,
decomposes rational inputs and recombines outputs. These steps and the
single-radical extension are outside the proof. Multiple independent
radicals, general unit conversion and map projections remain open.
