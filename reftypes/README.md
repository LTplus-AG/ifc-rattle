# Raw STEP slot domains

`typecli` reads a schema-only prefix followed by the original IFC-SPF bytes.
The checker derives every row, field span and declaration class from
`binding::load`. It sorts the instance IDs with their bound class indexes
and resolves each reference by binary search. Entity class IDs are one-based
and checked using `conformance::accepts`.

The domain table stores these operations.

| Opcode | Slot domain |
|---:|---|
| 0 | Any |
| 1 | Entity reference, with allowed class IDs |
| 2 | Aggregate, with a child domain, cardinality bounds and optional uniqueness |
| 3 | SELECT, with allowed target classes and a map from wrapper name to payload domain |
| 4 | Enumeration, with complete dotted spellings |
| 5 | BOOLEAN |
| 6 | LOGICAL |
| 7 | STRING |
| 8 | INTEGER |
| 9 | REAL |
| 10 | BINARY |
| 11 | NUMBER |

### Bounds of numeric types

A type such as `IfcPositiveLengthMeasure` narrows its base with a `WHERE` rule. For
opcodes 8, 9 and 11, the vector of an entry holds these bounds as codes `4 * n + relation`,
where `n` is a natural number below 2^30 and the relation is 0 for `>`, 1 for `>=`,
2 for `<` and 3 for `<=`. `SELF > 0.` is `[0]`, and `{0.0 <= SELF <= 1.0}` is `[1, 7]`.
A value has to meet every code. An empty vector is no bound.

The bound belongs to the type, so it holds inside a `SELECT` wrapper, for a direct
attribute and for each element of an aggregate. Values are compared as exact decimals,
with no limit on digits or exponents, and `-0.` is zero. A direct attribute that is out
of bounds may also have a sign code in the ledger, and so may a wrapped
`IfcPositiveRatioMeasure`, so a client has to join the two if it wants one finding for
each value.

A reference list is an aggregate whose child is an entity reference domain.
Its elements are checked individually and its uniqueness uses the decoded
instance IDs, so `#1` and `#001` collide. The generic aggregate path also
checks nested domains and compares numbers by exact decimal value when checking
uniqueness. Raw REAL rejects integer-only spelling. Top-level `$` and `*`
defer to the binding ledger's marker policy. The bound on domain recursion is
128. A SELECT without wrapper members is compiled to opcode 1, so aggregates of
it take the reference-list path too. [`exptype`](../exptype/README.md) is the proved compiler from EXPRESS to
these tables. The one in `tests/reftypes.py` is a second, unproved implementation to compare it with.

## Table invariants

`reftypes::valid` decides `specs.Tables`, and `check` returns `None` for any
other tables. `typecli` calls it before it looks at the model and exits with 2.

- `parents` has one entry per class after a zero sentinel. Every class reaches
  the sentinel within 128 steps, so there are no cycles.
- Each row has one existing domain index per policy byte, and each policy byte
  is between `'0'` and `'8'`.
- Class IDs in opcodes 1 and 3 are between 1 and the class count.
- An aggregate has exactly one child, and its lower bound is at most its upper.
- A domain only refers to domains with smaller indexes. Compilers must emit
  children first. This excludes cyclic domains.
- Only opcodes 8, 9 and 11 have bounds. The vector of any other scalar or an enumeration is empty.
- Class names, wrapper names and enumeration spellings have no lowercase ASCII
  letters. STEP keywords are folded to uppercase before they are compared.

## Protocol

All integers in the request are little-endian unsigned 32-bit unless stated
otherwise. Vectors and byte strings are length-prefixed. The request is a
length-prefixed schema followed by raw IFC-SPF bytes. The schema starts with
a one-byte family selector (0 for IFC4, 1 for IFC4X3), then the declaration
count. Each declaration gives a keyword string, a policy string, a one-byte
abstract flag, a parent ID and one domain index per policy byte. Parent zero
denotes a root. The domain vector follows. An entry consists of one opcode
byte, a vector of class IDs, the aggregate's single child domain index or the bounds of a number,
a vector of (keyword string, domain index) pairs, lower and upper bounds,
and a one-byte uniqueness flag. Unused fields are empty or zero.

A successful response has one line per DATA record, in source order.

```text
R id zero_based_class row_status [start end ledger_status domain_pass]...
```

The domain bit is 1 for an accepted or deferred field, 0 for a domain
violation or an extra supplied slot. Offsets are half-open intervals in the
original IFC file. Exit 1 rejects a failed header or binding model, exit 2
rejects malformed schema framing or tables that break an invariant above, and exit 4 reports I/O failure.

The compiler can emit reusable prefixes independently of any IFC file.

```sh
python3 -B tests/reftypes.py --emit-schema IFC4_ADD2_TC1.exp > ifc4.types
cat ifc4.types model.ifc | bazel-bin/typecli/typecli
```

## Machine-checked scope

The `check` contract ties the complete output to `binding::Model` and a
sorted permutation of its instance IDs and declaration indexes. A field's
domain bit is 1 exactly when its class declares the slot and the raw field is a
marker or satisfies `specs.Accepts`. Both directions are proved for all
opcodes.

`Accepts` recurses over the same 128 levels as the code. A SELECT wrapper
needs a permitted name and a payload that conforms to that name's domain. A
number has to meet every bound of its domain (`specs.Bounded`). An
aggregate needs its cardinality, a conforming domain for every element, and
distinct elements if the domain asks for them. Two elements are equal under
`specs.Same`, which compares numbers by exact decimal value, references by
decoded ID, keywords, enumerations and binaries without case, strings by
their raw bytes, and lists and wrappers by their contents.

The proof doesn't cover the EXPRESS compiler in `tests/reftypes.py`, or the
request decoding and response formatting in `typecli`.

## Validation

```sh
python3 -B tests/reftypes.py --part proofs     # the trial and 9 broken copies of the source
python3 -B tests/reftypes.py --part runtime    # a typecli compiled from this checkout without proofs
python3 -B tests/reftypes.py --typecli bazel-bin/typecli/typecli
```

The differential harness checks every AC20 field against the structural
oracle and runs both schema families against IFC-Lite's field-domain
mutations. It uses the policy codes of `tools/generate_policies.py`, including
the GlobalId ones, and predicts each ledger code independently. Hand-written
verdicts cover forms that no IFC slot uses, and a set of broken tables must
each exit with 2. `IfcWall.CorrectTypeAssigned` is an entity WHERE rule. The declared
`IfcRelDefinesByType.RelatingType` slot accepts both `IfcWallType` and
`IfcSlabType`. The mutation suite's
`wall-placement-wrong-entity` case exercises an incompatible declared target.

## Rust comparison

`tools/benchmark_ifclite.py --prepare-rust OUTPUT` builds a disposable native
release probe from the local IFC-Lite checkout using its pinned Rust toolchain.
The probe calls the public `EntityScanner` and, in parser mode, `parse_entity`.
The script records the Rust revision, profile and binary hash next to the
probe and takes the 102 fixtures listed in `dist/ifc-corpus.json` by default.

Run timed measurement under the machine's exclusive benchmark admission
with `--rust OUTPUT --json REPORT`. `--typecli` selects the binary of this
crate, and `--schemas` the directory of the EXPRESS files for its tables. Use `--count-only` for untimed parity
checks. Each timed result includes five wall-time and RSS samples. The
report names unsupported schema modes, records errors explicitly, and
separates acceptance and record-count parity. The verified Rattle CLIs emit
source traces or a full ledger where applicable. The Rust harness emits a
count, so the timing includes different output costs.
