# `expwhere`: compile EXPRESS `WHERE` rules to `wherevm` bytecode

`expwhere` reads an EXPRESS schema (`.exp`), compiles the `WHERE` clauses of its entities to
`wherevm` bytecode (all opcodes, 0 to 62), and evaluates them on an IFC file. It is a total Rattle
library, and running it needs no Python.

| Schema | Clauses of entities | With a rule | Listed as skipped |
| --- | --- | --- | --- |
| IFC4 ADD2 TC1 | 652 | 651 | 1 |
| IFC4X3 | 752 | 752 | 0 |
| IFC2X3 TC1 | 339 | 316 | 23 |

A skipped clause is listed by name and is **not checked**. The one in IFC4 is
`IFCTRANSFORMER.CorrectTypeAssigned`: the schema misspells `IfcTransformerType` in it. `WHERE`
clauses of a `TYPE` and global `RULE`s are neither compiled nor counted.

## What is proved

AnTT checks all of this, with no open goals and no axioms. The specifications are
[Syntax](specs/Syntax.antt), [Meaning](specs/Meaning.antt), [Wire](specs/Wire.antt) and
[Lib](specs/Lib.antt).

- **Clauses.** The bundle covers exactly the clauses in the schema's text, by class and then by
  label. Each one becomes the next rule, with its id, owner and label, or the next skipped name.
  `total` is their number (`Split`, `counted`). A declaration ends only at a statement that is
  `END_ENTITY`, `END_TYPE` etc. and nothing else.
- **Parsing.** The expression tree of a compiled clause spells all of the clause's tokens, with
  EXPRESS precedence, and operators of one precedence group to the left (`Spells`).
- **Connectives and simple predicates.** `NOT`, `AND`, `OR` and `XOR` become themselves. So do
  constants, BOOLEAN attributes, `EXISTS(x)`, `TYPEOF`, comparisons of an attribute with a
  literal, `SIZEOF`/`HIINDEX` against a number, `:=:`, `:<>:`, and `=`/`<>` between a BOOLEAN
  attribute and a condition (`Means`, `core`). Also `TYPEOF(x) = TYPEOF(y)` (43), a SELECT value
  against a string (42) or zero (60), `SIZEOF(x) = y * z` (50), two lists of lists of the same
  shape (47), `IfcConsecutiveSegments(x)` (48), and FALSE for the type name `IFCSWEPTDISCSOLID`,
  which IFC4 and IFC4X3 misspell.
- **Calls of schema functions.** The root of the tree has the opcode that belongs to the function's
  name (`function_tag`). What is below the root and in the operands is not proved.
- **Bytecode.** It evaluates to the value of the tree that it was lowered from (`LowerAst`,
  `lower_eval_sound`), for every opcode. That includes `Sub` (56), which runs a tree on other
  instances, and `If` (57), with the lengths that they jump by. The VM's `ValidRules` and
  `ValidParents` hold.
- **`IfcGeometricRepresentationContext.North2D`** reads an attribute that a subtype derives. Its rule
  is an `If` on that subtype, whose ELSE branch says what the clause says (`Elsewhere`).
- **`compile`** returns a bundle whenever one meets the specification, and `None` only when none does.
- **Output bytes** of `encode_bundle`, `encode_metadata_json` and the coverage lines are exactly
  `wherebin`, `metadata` and `coverage`.
- **`compile_and_eval`** returns the coverage lines and then `wherevm`'s report for such a bundle,
  on a model whose header names the schema (`Evaluated`). `None` has one of four reasons
  (`Refused`): an unreadable schema, a model of another schema, a schema without a bundle, or a
  bundle for which the model has no report.

## What is not proved

- **The meaning of the more complex predicates**, such as `QUERY`, inverse attributes, chains of
  attributes, dimension tables, arithmetic and schema functions. A recognizer turns each of these into a
  tree. The proof says only that such a predicate is neither simple nor a connective, that its tree
  is not a constant, and for a schema function which opcode is at the root (`m_recognized`).
  Otherwise a recognizer that picks the wrong opcode or operand would still pass the proof.
- **What a schema function computes.** Its body isn't interpreted. A recognizer stands for one body,
  and a call compiles only if the tokens of the schema's body have the code that `variant` lists.
  The code is a 62-bit checksum. It catches a changed function, but not one built to have the same code.
- **The THEN branch of `North2D`**, for instances of the subtype.
- **Recursion through data.** `North2D`, and `SameSurface` in IFC4, follow four more instances and
  then answer unknown.
- **Which clauses are skipped.** A compiler that skipped everything, and said so, would satisfy
  the specification. The `S` and `K` lines show this to the user, and the tests fix the counts.
- **The reading of types, `DERIVE` and `INVERSE`** that the recognizers rely on.
- **`Refused` for a bad model** speaks of one bundle of the schema, not of all of them.
- **The specifications themselves**, which people wrote, and the command line around the library.

Tests cover these gaps. They are evidence and not proof:

- The bundles for IFC4 and IFC4X3 equal those of `compile_rules.py` and `dist/`, byte for byte.
- Verdicts equal the existing checker's on AC20 (39,799) and on a 117-file corpus (22,963). That
  shows agreement with the Python compiler, not that both are right.
- 821 verdicts on 137 IFC4 and IFC4X3 rules, which `tests/wherevm.py` has by hand from the EXPRESS
  text, and 180 on 36 IFC2X3 rules. The latter have no Python reference.
- 25 small schemas have verdicts written by hand. They cover subtypes that derive an attribute,
  ARRAY bounds, attributes that share a name with an enumeration item, redeclared inverses,
  `END_ENTITY junk`, backslashes in strings, paths over other instances and SELECT values.
- A token more in any of the 28 function bodies puts the clauses that call it among the skipped ones.

## Opcodes 40 to 62

The number of rules that use an opcode, in IFC4 and IFC4X3:

| Opcode | Name | Written for | IFC4 | IFC4X3 |
| --- | --- | --- | --- | --- |
| 40 | ListUniqueStr | `IfcUniquePropertyName` and three like it | 7 | 7 |
| 41 | InvUniqueDefNames | `IfcUniqueDefinitionNames` | 1 | 1 |
| 42 | WrapperCheck | the type name or the string of a SELECT value | 2 | 3 |
| 43 | SameTypeOfSlot | `TYPEOF(x) = TYPEOF(y)` | 5 | 5 |
| 44 | ListUniformTypeOf | `TYPEOF` of the elements against the first one | 6 | 8 |
| 45 | ListSubsetDerefList | every element is in a list of another instance | 1 | 1 |
| 46 | BSplineParamCheck | `IfcConstraintsParamBSpline` | 3 | 3 |
| 47 | NestedListCheck | lists of lists: the same shape, positive weights | 2 | 2 |
| 48 | ConsecutiveSegments | `IfcConsecutiveSegments` | 1 | 1 |
| 49 | EdgeListChain | `IfcLoopHeadToTail`, `IfcPathHeadToTail`, a closed loop | 3 | 3 |
| 50 | PixelCheck | `IfcPixelTexture` | 2 | 2 |
| 51 | ListDerefListLenUniform | rows of a table with the same number of cells | 1 | 1 |
| 52 | ListAllInRange | every element between two integers | 2 | 2 |
| 53 | CorrectDimensions | `IfcCorrectDimensions`, `IfcDimensionsForSiUnit` | 1 | 1 |
| 54 | CorrectUnitAssignment | `IfcCorrectUnitAssignment` | 1 | 1 |
| 55 | SlotRefEqDeref | the parent profile in `IfcTaperedSweptAreaProfiles` | 2 | 2 |
| 56 | Sub | a condition on the instances that an attribute names | 18 | 21 |
| 57 | If | a condition that decides between two others | 15 | 17 |
| 58 | PairRefEq | `IfcAssociatedSurface` of two pcurves | 2 | 2 |
| 59 | SelfDimCmp | `Dim` of an item of a shape representation | 1 | 1 |
| 60 | WrappedSign | the sign of a number in a SELECT value | 1 | 1 |
| 61 | MinorNeq | `IfcCrossProduct` is not zero | 1 | 2 |
| 62 | BasisSurface | `IfcGetBasisSurface` of IFC4X3 | 0 | 1 |

If two directions of a cross product have three components and one is zero, `IfcCrossProduct` returns a vector of
magnitude 0. The clause then fails and is not unknown.

## API

- `compile(exp_bytes: &[u8]) -> Option<WhereBundle>`
- `encode_bundle(bundle: &WhereBundle) -> Option<Vec<u8>>`: `None` unless the schema is IFC4 or IFC4X3
- `encode_metadata_json(bundle: &WhereBundle) -> Vec<u8>`
- `compile_and_eval(exp_bytes: &[u8], ifc_bytes: &[u8]) -> Option<Vec<u8>>`
- `lower_ast(plen: usize, arena: &[AstNode], root: usize) -> Option<Vec<Instr>>`

## Command line (`//expwherecli`)

| Input on stdin | Output |
| --- | --- |
| `B\n<exp_len>\n<exp_bytes>` | the bundle for `wherecli`, IFC4 and IFC4X3 only |
| `M\n<exp_len>\n<exp_bytes>` | JSON with `schema`, `compiled`, `total`, `rules` and `skipped` |
| `E\n<exp_len>\n<exp_bytes><ifc_bytes>` | the report on a model |

`B` refuses other schemas because `wherecli` can't tell them apart in a model's header. `M` and
`E` work for them, for example for IFC2X3.

A report has these lines:

- `S <compiled> <total>`: how many clauses have a rule. This line comes first.
- `K <ENTITY.Label>`: a clause without a rule, which was not checked.
- `V <rule> <row> <v>`: a verdict. 0 fails, 1 holds, 2 is unknown.

A report without a `V` line ending in 0 doesn't mean that a model is valid: look at the `K` lines
and the unknown verdicts too.

The exit code is 0 for output, 1 for refused input, 2 for bad framing and 4 for an IO error.

## Tests

```sh
python3 -B tests/expwhere.py                # everything, about ten minutes
python3 -B tests/expwhere.py --skip-proofs  # only the runtime tests, under a minute
```

The proof part also breaks the compiler in 53 ways, for example by returning no rules, by making
every rule TRUE, or by swapping AND and OR. Each must fail on an unproved goal of the
function that was broken; a syntax or name error doesn't count.
