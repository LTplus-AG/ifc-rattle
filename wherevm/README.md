# `wherevm` — Verified EXPRESS WHERE-Rule Bytecode VM

`wherevm` is a `#![total]`, `#![targets("x86_64-linux")]` Rattle crate that evaluates compiled EXPRESS entity `WHERE` rules directly over raw validated IFC-SPF bytes and the bound entity graph — without invoking Python for attribute access, `EXISTS`, `TYPEOF`, string/enum/decimal/sign/list/dimension/binary/inverse checks, or 3-valued Kleene logic.

## Coverage

`wherecli/compile_rules.py` compiles the entity `WHERE` rules of both schemas to this bytecode:

| Schema | Compiled | Not compiled |
| --- | --- | --- |
| IFC4 ADD2 TC1 | 651 / 652 | `IFCTRANSFORMER.CorrectTypeAssigned` |
| IFC4X3 ADD2 | 752 / 752 | none |
| Total | **1,403 / 1,404** | 1 |

`IFCTRANSFORMER.CorrectTypeAssigned` in IFC4 tests `TYPEOF` against `IFCTRANFORMERTYPE`. That is a misspelling of `IFCTRANSFORMERTYPE` in the published schema. The type does not exist, so the rule has no class ID to compile to. IFC4X3 spells it correctly and its rule is compiled.

Coverage counts rules that compile. The compiler itself is not proved. `tests/wherevm.py` checks its output against `tools/entity_rules.py` and against verdicts computed by hand from the EXPRESS text.

## Architecture

1. **Validated schema, rules, file & graph loading**: `evaluate_file` verifies:
   - `valid_parents(parents, table.len())`: `parents.len() == table.len() + 1`, `parents[0] == 0`, and every class `1..table.len()` has a well-founded acyclic inheritance chain reaching `0` within 128 hops via `conformance::accepts`.
   - `check_rules(parents, rules)`: every rule's `owner_class` and every leaf instruction's `target_class`/`ref_class`/packed class-list/dimension-table class IDs lie in `1..parents.len()`, and every bytecode program is a complete well-formed prefix tree with valid operand ranges.
   - `binding::load(bytes, table)` + `check_arity(&nodes)`: STEP framing, unique instance IDs, resolved `#ref` links, per-slot byte spans, and exact declared arity (`status == 0 || status == 2`) for every row.
   - `evaluate_checked` additionally binds the file's unique `FILE_SCHEMA` header family via `profile::matches`.
2. **Prefix bytecode with explicit depth bound (128)**:
   - 3-valued EXPRESS `LOGICAL` domain: `0 = False`, `1 = True`, `2 = Unknown`.
   - Combinators: `Not (1)`, `And (2)`, `Or (3)`, `Xor (4)` implementing exact Kleene 3-valued truth tables (checked by `refl` in `specs/Lib.antt`, along with `cmp_nat_table`, `cmp_sign_table`, and `cmp_ord_table`).
   - Core STEP byte predicates (Ops 0, 5–20): `Const (0)`, `Exists (5)`, `EnumEq (6)`, `StrNonEmpty (7)` (via `stepstr::char_len`), `StrEq (8)` (via `stepstr::equal`, handling STEP escape sequences such as `\X\..`, `\S\..`, `\X2\..\X0\`, `\X4\..\X0\`), `SignCheck (9)` (via `signs::classify`), `TypeOf (10)` (via `conformance::accepts`), `DerefExists (11)`, `DerefEnumEq (12)`, `DerefTypeOf (13)`, `ListLenCmp (14)` (via `fields::split`), `InvCountCmp (15)` (via `conformance::accepts` + `refs::collect`, supporting both `SET` distinct-owner and `BAG` multiplicity counting), `SelfTypeOf (16)`, `InvFirstTypeOf (17)`, `InvFirstDerefTypeOf (18)`, `SlotContainsSelf (19)`, and `RefEq (20)`.
   - Exact arbitrary-precision decimal comparisons (Ops 21–23, backed by proved `precision`, `bignat`, and `scale` with clean `Unknown` fallback when exponent magnitudes or exponent gaps exceed 10^6):
     - `DecCmpConst (21)`: exact decimal comparison of a numeric slot against a STEP literal constant.
     - `DecCmpScaled (22)`: exact comparison `ka * a <cmp> kb * b` (`(ka, kb) ∈ {(1,1), (2,1), (1,2)}`).
     - `DecLinear3 (23)`: exact 3-term linear comparison `ka * a + kb * b <cmp> c` (`(ka, kb) ∈ {(1,1), (2,1), (2,2)}`).
   - List, deref, and inverse `QUERY` + `TYPEOF` predicates (Ops 24–27, 39):
     - `ListQueryTypeOf (24)`: counts elements matching (or inverted-matching) a primary class or packed 2-byte extra class list in `lit`.
     - `DerefListQueryTypeOf (25)`: dereferences `#ref` in `slot`, then runs `ListQueryTypeOf` on `tslot`.
     - `InvDerefTypeOfCount (26)`: counts inverse referrers whose `tslot` dereferences to `target_class`.
     - `InvFirstListQueryTypeOf (27)`: follows the first inverse referrer and checks all elements of its `tslot` match the target class set.
     - `ListQueryTypeOfDiff (39)`: counts list elements matching `incl` (plus extra classes) while excluding `excl`.
   - Schema-agnostic geometric dimension checks (Ops 28–30):
     - Bounded-depth (`depth <= 8`) `entity_dim` driven by a validated 4-byte-per-entry `tbl` in `lit` (`[cls_hi, cls_lo, kind, arg]`, `kind ∈ 1..5`: constant, list-length, ref-follow, first-list-elem-follow, polynomial-curve 2D/3D fallback).
     - `DerefDimCmp (28)`, `DerefDimEqSlot (29)`, and `ListQueryDimNeq (30)` (`expected = 0` compares against the first element's dimension).
   - List, sign, binary, and enum comparisons (Ops 31–38):
     - `SlotContainsRef (31)`, `ListLenCmpSlot (32)` (with optional `offset_b`), `DerefListLenCmp (33)`, `ListQuerySign (34)`, `ListElemSign (35)`, `BlengthMod (36)` (STEP `"<0..3><hex>"` bit-length modulo check), `ListQueryEnum (37)` (constant or first-element uniformity), and `SlotEnumEqDeref (38)`.
   - Names, types and wrappers (Ops 40–45, 60):
     - `ListUniqueStr (40)`: the decoded names of the referenced rows are distinct. `InvUniqueDefNames (41)`: the same for the property sets that reach a row through inverse relationships.
     - `WrapperCheck (42)`: the defined-type name of a `SELECT` value, or its string. `SameTypeOfSlot (43)`, `ListUniformTypeOf (44)`: equal `TYPEOF` of two values, or of all values in a list. `WrappedSign (60)`: `SignCheck` through a defined-type wrapper.
     - `ListSubsetDerefList (45)`: every typed `SELECT` value of a list occurs in a referenced row's list. It gives `FALSE` only when some value is known to differ from every value of that list. Two values with different type names, or without a type name, give `UNKNOWN`.
   - Numbers, splines and nested lists (Ops 46–48, 50–52, 61):
     - `BSplineParamCheck (46)`: `IfcConstraintsParamBSpline`. The limits on degree, knots and control points come before the comparison of the list lengths. `NestedListCheck (47)`: row lengths of two nested lists, or all values positive. The second mode checks all row lengths before any sign. `ConsecutiveSegments (48)`: `IfcConsecutiveSegments`.
     - `PixelCheck (50)`, `ListDerefListLenUniform (51)`, `ListAllInRange (52)`.
     - `MinorNeq (61)`: `p[i] * q[j] <> p[j] * q[i]` in exact decimals. The compiler uses it for parallel directions instead of normalising them.
   - Topology, units and references (Ops 49, 53–55, 58, 59, 62):
     - `EdgeListChain (49)`: `IfcLoopHeadToTail`, `IfcPathHeadToTail` and loop closure, with oriented edges.
     - `CorrectDimensions (53)`, `CorrectUnitAssignment (54)`: the unit functions, with the exponent tables in `lit`.
     - `SlotRefEqDeref (55)`: the same instance through one reference. `PairRefEq (58)`: EXPRESS value equality (`=`) of the rows that two list elements refer to. The same row gives `TRUE`, rows of different classes give `FALSE`, and two rows of one class give `UNKNOWN`, because their attributes are not compared. `SelfDimCmp (59)`: the dimension of the row itself.
     - `BasisSurface (62)`: IFC4X3 `IfcGetBasisSurface`. A composite curve on surface keeps the surfaces that all its segments share.
   - Structural operators (Ops 56, 57), which let one rule read several rows:
     - `Sub (56)`: runs the next `c` instructions on the referenced row, or on the first, the last or all rows of a list. It then combines the verdicts by conjunction, or compares the number of `TRUE` verdicts with a constant.
     - `If (57)`: a guard and two branches. Only the selected branch runs.
   - **Absent & derived markers**: Both `$` and derived `*` are treated as absent (`IsAbsent`): `Exists` returns `0` (`False`), `TypeOf` / `DerefTypeOf` / `InvFirst*` return `0` (`False`, empty `TYPEOF` set — never `Unknown`), and value comparisons (`EnumEq`, `SignCheck`, `StrNonEmpty`, `StrEq`, `ListLenCmp`, `RefEq`, decimal/dim/binary/list-query ops) return `2` (`Unknown`).
3. **Link table and skip lists**: the run doesn't scan the file for each reference.
   - `build_table` goes through the rows once, from the last to the first, and files each row's instance ID and every reference in its slots in a hash table. The links of a bucket form a chain, which meets the rows in file order.
   - `find_node` and the inverse lookups (`inv_count`, `inv_first`, `count_inv_deref_typeof`, `collect_inv_defs`) follow one chain. Before, each of them read every row, so the time grew with the square of the file size.
   - `skips` lists, for each class, the next rule that applies. `eval_row` jumps along it. The lists are made once per class, when its first row comes.
   - `Chain`, `Indexed` and `Skips` in `specs/Lib.antt` say what the table and the lists hold. The contracts of the lookups are the same as those of the scans, so no public contract mentions the table.
   - The table takes memory in proportion to the number of rows and references.
4. **Canonical deterministic report**: For every `(row, rule)` in source order where `conformance::accepts(parents, row_class, &[owner_class])` holds, emits `V <rule_id> <row_id> <0|1|2>\n` via `wire::field`.

## Formal Guarantees (`specs/Lib.antt`, `proofs/Lib.antt`, `proofs/Invariants.antt`)

- **Total termination & memory safety**: `#![total]` with explicit recursion depth measures (`check_prefix-size`, `eval_prefix-size`, `entity_dim-size`, `edge_endpoints-size`, `basis_set-size`) and loop measures on every loop; zero axioms.
- **Soundness and completeness**: Both `eval_program` (against the independent inductive semantics `Eval` for Ops 0..62) and `evaluate_file` / `evaluate_checked` (against `Report` / `Checked`) are proved sound and complete, including full uniqueness/determinism lemmas for `stepstr`, `precision`/`scale` decimals, `EntityDim`, `StepBlength`, and every `CountList*` inductive.
- **Wire encoding determinism**: Proved via `verdict_line_unique` and loop-level uniqueness invariants across `eval_row` and `eval_all`.

The proofs relate the code to `specs/Lib.antt`. They do not show that a specification says what EXPRESS says. The hand-computed cases in `tests/wherevm.py` check that part.

## How the compiler reads unclear EXPRESS

- A schema rule is compiled as written, even where the text looks wrong. `IFCADVANCEDBREPWITHVOIDS.VoidsHaveAdvancedFaces` passes only if no void has advanced faces throughout. In IFC4, `IfcGetBasisSurface` reads `Segments[1]` in every round, so later segments do not matter.
- `IFCBOOLEANCLIPPINGRESULT.FirstOperandType` tests for `IFCSWEPTDISCSOLID`, a misspelling. That alternative is always `FALSE`, so an `IfcSweptDiskSolid` operand fails the rule.
- `TYPEOF` of an entity includes the `SELECT` types that contain it (ISO 10303-11, 15.25). `IFCFILLAREASTYLE.MaxOneColour` therefore counts every `IfcColour`. `tools/entity_rules.py` does not, and it gives a different verdict there.
- Strings are compared after STEP decoding. `tools/entity_rules.py` compares the encoded text.
- Missing mandatory data gives `UNKNOWN`. A placement whose parent has no known dimension also gives `UNKNOWN`.
- A weight grid whose size differs from the control points makes `Weights` indeterminate, and the rule for positive weights then passes, as `IfcSurfaceWeightsPositive` does. A grid with rows of different length does the same: `IfcMakeArrayOfArray` returns `?`, so the rule passes even if the grid holds a negative weight.
- `=` and `<>` between entity instances compare values, unlike `:=:` and `:<>:`. `IFCSEAMCURVE.SameSurface` and `IFCINTERSECTIONCURVE.DistinctSurfaces` therefore give `UNKNOWN` for two different surfaces of one class.
- `IFCTEXT('a')` and `IFCLABEL('a')`, or `IFCREAL(1.)` and `IFCINTEGER(1)`, have compatible types in EXPRESS. `IFCPROPERTYENUMERATEDVALUE.WR21` gives `UNKNOWN` when it depends on such a pair.
- `IfcCrossProduct` with a zero direction of three components returns `IfcVector(Arg1, 0.0)`, so `AxisToRefDirPosition` and `IFCAXIS2PLACEMENTLINEAR.WR2` are `FALSE`. The cross product in `tools/entity_rules.py` has no value there, but its geometry check refuses such a file before any rule runs. A direction without three components gives `UNKNOWN` in both.
- Recursive functions run to a fixed depth and then give `UNKNOWN`: 4 levels for nested geometric contexts, 8 levels for oriented edges and dimensions. In both schemas, 4 nested composite curves on surface over a pcurve are decided, and 5 are not. In IFC4X3 a surface curve takes one of these levels, so there only 3 composites over a surface curve are decided.

## Tests

```sh
python3 -B tests/wherevm.py --wherecli <wherecli> --wherevm-dev <wherevm.dev> \
  --ifc-lite <ifc-lite checkout> --ac20 <AC20-FZK-Haus.ifc> --dist dist
```

The negative controls change one line of `src/lib.rt` at a time and require that `wherevm.dev` rejects it for a failed proof, not for a renamed fact. There is at least one for each of Ops 40..62.
