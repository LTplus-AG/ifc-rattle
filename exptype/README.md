# EXPRESS to slot domains

`exptype` compiles the raw bytes of an EXPRESS schema to the tables that
[`reftypes`](../reftypes/README.md) checks a model against. It replaces
`lower` and `assemble` in `tests/reftypes.py`, whose output was trusted. The
library is `#![total]`, and its proofs use no axiom.

It takes its statements from `explex`, its declarations from `expdecl` (which
uses `expgrammar`), its classes, parents and policy codes from `expflat`, and
the comparison with `FILE_SCHEMA` from `expheader`. The types of the slots are
the part that is new here.

## Functions

| Function | Result |
|---|---|
| `compile(exp)` | `(classes, parents, domains, slot domains)` |
| `render_typebin(x3, tables)` | The schema prefix that `typecli` reads |
| `compile_typebin(exp)` | Both steps, with `x3` taken from the schema's name |
| `compile_and_check(exp, ifc)` | The report of `reftypes::check`, in the format of `typecli` |

## Lowering

- Aliases are followed to the first type that isn't a declared name.
- Slots are those of the root class first. `DERIVE SELF\X.y : T := ...;` in a
  subclass replaces the type of the inherited slot with that one type. Only this
  form is accepted. `expdecl` refuses a schema with an explicit redeclaration,
  `SELF\X.y : T;` among the attributes.
- `SET`, `LIST` and `BAG` keep their bounds, and `?` is 4294967295. An `ARRAY`
  has one length, so `ARRAY [lo:?]` is refused. A `SET` is unique, and so is any aggregate `OF UNIQUE`.
- A `SELECT` is flattened, sorted and freed of duplicates. One with entities
  only is opcode 1. Any other is opcode 3, with a wrapper for each member that
  isn't an entity.
- A numeric type keeps the bounds of its own `WHERE` rules and of every type that it is
  defined by. Two forms are read: `SELF > n`, with any of `>`, `>=`, `<` and `<=`, and
  `{ a <= SELF < b }`, with `<` or `<=` on each side. Limits are natural numbers, such as
  `3`, `60.` or `1.0`. The refl theorems after `bound` in the specs show some codes.
- A domain is stored after the domains that it uses, so every index points back.

Aliases, nested `SELECT`s, parents and domains can each be 128 deep. A deeper
or cyclic schema is refused. `expdecl` also limits one type to 32 nested aggregates.

## What is proved

| Contract | Statement |
|---|---|
| `compile`: `tables` | The result satisfies `reftypes::specs.Tables` |
| `compile`: `sound`, `complete`, `refused` | It returns `c` exactly if `Compiled exp c`, and `None` only if there is no such `c` |
| `compile`: `faithful` | Every slot's domain means the type that the schema declares for it (`Means`) |
| `compile_typebin` | The same three for `Typebin`, the exact bytes of the prefix |
| `compile_and_check`: `sound`, `complete`, `refused` | It returns `out` exactly if `Reported exp ifc out` |
| `compile_and_check`: `faithful` | `Means` also holds for the tables that this report used |

`Reported` binds one parse of the exact schema bytes to its tables, to
`SchemaMatches` on the exact model bytes, to `reftypes::specs.Checked` and to
the printed lines. `deterministic`, `malformed` and `schema_mismatch_refused`
in `specs/Lib.antt` are theorems about these relations.

`Compiled` is stated with functions such as `lower` and `flatten` in the specs,
which mirror the code. `Means` is the independent reading. It describes a type
by its structure and says nothing about the order or sharing of domains. It
still relies on `unwrap`, `gather`, `limits`, `limited` and `leaf`, so those are the
definitions to review against EXPRESS.

## Limits

- Other `WHERE` rules and string widths aren't part of a slot domain. A type's rule of
  another form is ignored without a message: the lists of strings (`SELF IN [...]`) of types
  such as `IfcBoxAlignment`, and the rules of `IfcCompoundPlaneAngleMeasure` on its elements.
  `tests/exptype.py` pins the bounded types of each schema.
- The prefix has one bit for the schema: 1 for `IFC4X3` and `IFC4X3_*`, else 0.
  `typecli` reads 0 as IFC4. It therefore refuses an IFC2X3, IFC4X1 or IFC4X2
  model, but it would check an IFC4 model against any prefix with a 0. **Use
  mode `C` for those three schemas.** It compares the schema's own name with
  the model's.

## Command line

`exptypecli` reads one request from its standard input.

```text
T\n<schema length>\n<schema>          write the prefix for typecli
C\n<schema length>\n<schema><model>   check the model
```

| Exit | Meaning |
|---:|---|
| 0 | The prefix or the report is on the standard output |
| 1 | The schema, the model or their combination is refused |
| 2 | The request's framing is wrong |
| 4 | Reading or writing failed |

No refusal writes any output. The program has no functional contract of its own:
splitting the request and mapping results to exit codes is outside the proof,
and the tests cover it.

## Tests

```sh
python3 -B tests/exptype.py --part proofs    # the trial and 20 broken copies of the source
python3 -B tests/exptype.py --part runtime   # tables, verdicts and refusals
```

Both need the built `//expschema` and `//reftypes`, and `runtime` also needs
`dist/`. The proofs rest on the contracts of this checkout's `reftypes`, not on the
built ones. By default `runtime` runs programs that were compiled without proofs.
Pass `--binary` and `--typecli` to check those that Bazel built.
