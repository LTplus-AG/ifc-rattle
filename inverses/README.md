# EXPRESS INVERSE cardinalities from the original file

`inverses` checks a table of INVERSE rules on the raw bytes of an IFC file.
The [relcli](../relcli/src/main.rt) binary compiles in all 153 IFC4 ADD2 TC1
and 165 IFC4X3 declarations. It also runs [uniqueness](../uniqueness/README.md).

```sh
{ printf '4\n'; cat "$IFC_MODEL"; } | relcli
```

Use `4` for IFC4 and `3` for IFC4X3. The [file header](../profile/README.md)
must match. Exit code 0 means that the report is complete, even when rules
fail. Code 1 means a refused file, 2 a malformed request and 4 an I/O error.

There is one line per rule and owner instance, by rule and then in source
order. `I 12 4711 2 0` says that instance #4711 has two referring instances
under rule 12 and fails. Rules count from zero, and the comments in
[relations4.rt](../relcli/src/relations4.rt) name them.

## Rules

A rule holds the owner class, the referring class, the forward slot, both
bounds and a SET flag. Classes are one-based positions in the entity table.
Subtypes count on both sides. An unbounded `?` is `usize::MAX`.

All references in the slot count, at any depth, through lists and typed
values. Strings and comments hide their text, so `IFCLABEL('#10')` and
`/* #10 */` are no references. A SET counts each referring instance once. A BAG counts every
occurrence. A single-valued inverse is a SET with the bounds 1 and 1.

Neither schema declares a BAG. To evaluate other rules, start the input with
`T4` or `T3`, then one rule per line and an empty line. The report then
starts with the line `T`.

```text
I OWNER REF SLOT LOW HIGH SET
U OWNER SLOT...
```

`HIGH` 4294967295 is unbounded, and `SET` is 0 or 1. Slots count from zero.
The whole table is refused with code 1 if any rule names an unknown class, a
slot that the referring or keyed class does not declare, or `LOW` > `HIGH`.

## Contract

[`select`](specs/Lib.antt) returns a text exactly when `Selected` holds for it,
so the report is sound and complete. The contract ties together the header
family, the class table, the [whole parsed file](../binding/specs/Lib.antt),
the bytes of every forward slot, the counts, both bounds and each output byte.
`Lines` visits every instance and `Blocks` every rule. `unique_owners` shows
that instance IDs are distinct, so a SET count is a number of instances.

The crate is `#![total]`. For each rule, class membership is decided once per
class and the links are sorted once, so an owner needs one binary search.

## Trust boundary

`relcli` alone does not validate a file. It proves the relations of the file
as written, on top of the syntax, the header family, known entity names, unique
instance names and resolved references. It assumes that these checks have
passed elsewhere:

| Assumption | Checked by |
| --- | --- |
| Number of fields, abstract entities, `$` and `*` | [bindingcli](../bindingcli/src/main.rt) |
| The type of each value and the class of each referenced instance | [reftypes](../reftypes/README.md) |

Without them, exit code 0 with no failed line does not mean a valid model. A
record that is too short has no references in its missing slots, an abstract
instance counts like any other, and in a slot with a value of the wrong type
this engine counts references that `tools/relations.py` ignores.

## Scope

- `None` means that the file has no binding model, a slot does not scan, or
  the rule table is malformed. It does not say which.
- The proofs do not cover the lowering of EXPRESS to tables. For that,
  `tests/inverses_verified.py` compares the tables with `tools/relations.py`
  and with IFC-Lite's EXPRESS parser. `relcli/generate.py SCHEMAS --check`
  also fails if the entity tables differ from those of `bindingcli`.
- The parent table allows chains of up to 128 classes.
