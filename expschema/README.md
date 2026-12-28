# Compiling EXPRESS bytes to field policies

`expschema::compile(exp_bytes)` returns a table of `binding::Entry` and a vector of parent IDs. Names are folded to uppercase ASCII and sorted in strictly increasing lexicographical order. The ledger uses zero-based row indices. The corresponding conformance ID is that index plus one. Parent ID zero denotes no parent, and the vector starts with a zero sentinel.

`expschema::compile_and_render(exp_bytes, ifc_bytes)` parses the EXPRESS schema, verifies that the EXPRESS `SCHEMA <name>` header matches the IFC file's unique `FILE_SCHEMA(('...'))` header via `expheader::matches`, compiles the policy table, and passes it directly to `ledger::render`. Neither API reads generated policy tables or runs Python. Schema compatibility requires an exact case-insensitive match for custom schemas, or membership in the same IFC revision family (`IFC2X3`, `IFC4`, `IFC4X1`, `IFC4X2`, `IFC4X3`, where `<family>` matches `<family>` and `<family>_*` but never a different revision such as `IFC4` vs `IFC4X3` or `IFC2X3`).

## What is checked

All library crates use `#![total]` on x86_64 Linux. Their AnTT specifications define the following stages.

* [lex](lex/specs/Lib.antt) folds the bytes into semicolon-delimited statements. It consumes an optional leading UTF-8 BOM, ASCII whitespace, ISO 10303-11 nested `(* (* ... *) *)` block comments (tracked via a nesting depth counter), and `--` line comments. A quoted literal with doubled quote escapes contributes one opaque token. Keywords and semicolons inside it have no structural effect.
* [grammar](grammar/specs/Lib.antt) checks single-inheritance headers, attribute and type syntax, rejects EXPRESS reserved keywords in type-reference positions and rejects both reserved keywords and builtin types in declaration-name positions, and extracts exact referenced type lists (skipping `ENUMERATION OF (...)` literals without bypassing type checking elsewhere). [sign](sign/specs/Lib.antt) recognizes whole direct sign predicates, guarded predicates, intervals and the IFC scale defaults.
* [decl](decl/specs/Lib.antt) reads one schema (retaining its uppercase `SCHEMA` identifier), checks declaration boundaries, combines sign rules across multi-`WHERE` `TYPE` blocks (refusing conflicting `>` vs `>=`), and collects fields, overrides and sign rules. A declaration is added only at its matching end statement.
* [header](header/specs/Lib.antt) verifies that the IFC file begins with `ISO-10303-21;` and `HEADER;`, contains exactly one `FILE_SCHEMA(('...'));` statement before `ENDSEC;`, and matches the EXPRESS `SCHEMA` identifier.
* [flat](flat/specs/Lib.antt) verifies strict entity name ordering, resolves every extracted type reference (with no keyword bypass), resolves named aliases (assigning GlobalId policy to `IFCGLOBALLYUNIQUEID` only when its underlying resolved type is `STRING`), constructs the parent pointer vector, verifies that every entity reaches zero via `conformance::accepts`, and walks each chain root first. Overrides must match a declaring owner and field already inherited. Sign rules follow inheritance and apply only to numeric slots.
* [The public specification](specs/Lib.antt) relates raw bytes to the unique compiled table and pointer vector, and composes compilation with `SchemaMatches` and `ledger::specs.Ledger`.

## Relational vs functional specification boundary

To be explicit about what the AnTT proofs establish independently of functional code replay:

* **Proved relational guarantees**:
  * **Strict ordering and name uniqueness** ([flat](flat/specs/Lib.antt), [expschema](specs/Lib.antt)): `compile` proves `StrictlySorted t` (entity names are strictly increasing under `text_cmp`) and `UniqueNames t` (no duplicate entity names in `Table`).
  * **Policy byte domain** ([flat](flat/specs/Lib.antt), [expschema](specs/Lib.antt)): `compile` proves `ValidPolicies t` — every policy byte in every entry lies in ASCII `'0'..'8'` (`48..=56`).
  * **Inheritance acyclicity and completeness** ([flat](flat/specs/Lib.antt)): `Valid ps` (`Forest`, `member`, `cycle_refused`, `unknown_parent`) proves every entity ID has a finite parent path reaching sentinel `0`, `length ps == length t + 1`, and any cycle or unresolved parent anywhere in the schema invalidates compilation.
  * **Header consistency and ledger composition** ([header](header/specs/Lib.antt), [expschema](specs/Lib.antt)): `SchemaMatches` is proved sound, complete, and refused over the raw IFC header grammar; `compile_and_render` proves soundness, completeness, and refusal against `Rendered`, which requires `SchemaMatches db.2 ifc_bytes` alongside `Compiled` and `ledger::specs.Ledger` (`schema_mismatch_refused`).
* **Functionally specified stages**:
  * The lexer state machine (`explex`), sign-clause recognizers (`expsign`), grammar/reference extraction (`expgrammar`), declaration parser (`expdecl`), and slot flattening (`expflat::resolve`, `extend`, `flatten`, `table`) are specified as total functional AnTT reference models. Rattle proves total termination, memory safety, and exact equivalence between the Rust implementation and those AnTT specifications. Agreement with ISO 10303-11 semantics and the independent Python compiler on the five IFC schemas is checked by differential and adversarial regression tests.

The layout uses one ASCII byte per physical slot.

| Mandatory | Optional | Meaning |
|---|---|---|
| 0 | 1 | Presence |
| 2 | 2 | Derived marker |
| 3 | 4 | Positive numeric |
| 5 | 6 | Nonnegative numeric |
| 7 | 8 | GlobalId |

## Scope

This is a layout and sign compiler for the IFC EXPRESS subset. It accepts single inheritance with optional ABSTRACT and SUPERTYPE OF (ONEOF ...), simple named redeclarations, scalar and sized string/binary types, enumerations, SELECT and bounded aggregate syntax. It limits aggregate nesting to 32 and alias and parent traversal to 128 steps, counting the final edge to zero. Malformed framing, unsupported declarations, keyword/builtin shadowing, duplicate declarations or fields, missing parents, invalid overrides, incompatible recognized sign rules, and `SCHEMA` / `FILE_SCHEMA` mismatches are refused.

FUNCTION and RULE bodies, INVERSE, UNIQUE, general derived expressions and unrecognized WHERE clauses do not generate checks. Opaque expressions are not syntax-checked as full EXPRESS. The compiler does not evaluate upper bounds, enforce integer syntax, validate UTF-8 in ignored content or implement general EXPRESS type checking.

## Running

Build `//expschema:expschema.dev` and `//expcli:expcli` with the repository's Rattle Bazel environment. The CLI follows the other I/O adapters and uses Rattle's Rust dialect. Its stdin request is a mode line, the decimal byte length of the EXPRESS input on its own line, then exactly that many bytes. Use LF line endings.

* `T` expects no more bytes and emits one line per declaration in the form `E NAME ABSTRACT PARENT_ID CODES`. An empty policy has a trailing space before LF.
* `L` consumes the remaining bytes as the IFC file and emits the canonical ledger (refusing if `SCHEMA` does not match `FILE_SCHEMA`).

Exit statuses are 0 for a report, 1 for refusal, 2 for invalid request framing and 4 for an I/O error. A report may contain failed field verdicts.

From the repository root run `python3 -B tests/expschema.py bazel-bin/expcli/expcli --ifc-lite /path/to/ifc-lite`. The test reads the five schemas, three IFC2X3 models, the AC20 viewer fixture, and adversarial regression cases. It uses `dist/ifc-bind` and `dist/ac20-witnesses.json` as independent AC20 checks. The similarly named AC20 file in the ara3d directory has different byte offsets.
