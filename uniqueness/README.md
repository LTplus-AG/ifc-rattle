# EXPRESS entity UNIQUE rules from the original file

`uniqueness` checks a table of entity UNIQUE rules on the raw bytes of an IFC
file. [relcli](../inverses/README.md) compiles in all four rules of both
schemas: `IfcRoot.UR1`, `IfcApplication.UR1` and `UR2`, and
`IfcPropertyEnumeration.UR1`.

Every instance of the owner class or a subtype gets one line, by rule and then
in source order.

| Line | Meaning |
| --- | --- |
| `U 3 11 10 0` | Under rule 3, #11 has the key that #10 already holds. It fails. |
| `U 3 10 10 1` | #10 is the first holder of its key. It passes. |
| `N 3 12` | A field of the key of #12 is unset, so the rule does not apply. |

## Keys

A key is the tuple of the rule's slots. A slot that is `$`, `*` or absent makes
the whole key indeterminate. Fields compare in a canonical form:

| Field | Compared by |
| --- | --- |
| String | The Unicode text it spells, after [stepstr](../stepstr/README.md) decodes all ISO 10303-21 escapes |
| Enumeration or binary | Its bytes, ignoring case |
| Instance name | Its number, ignoring leading zeros |
| Anything else | Its exact bytes |

An enumeration has a dot on both ends. The real `.5e2` has only a leading one
and stays exact, so it differs from `.5E2`.

Decoding covers `''`, `\\`, `\N\`, `\F\`, `\PA\` to `\PI\`, `\S\`, `\X\`, `\X2\`
and `\X4\`. So `'M\X\FCller'`, `'M\X2\00FC\X0\ller'`, `'M\S\|ller'` and
`'M\N\\X\FCller'` are one key. `\N\` and `\F\` are print controls and add no
text. Every key slot of the four rules holds a string.

A decoded string becomes the byte 27 (hex) and four big-endian bytes for each
code point. A string with a malformed escape has no text. It keeps its raw bytes
after the byte 0, so it equals only a string with the same bytes and never a
well-formed one.

## Contract

[`select`](specs/Lib.antt) returns a text exactly when `Selected` holds for it.
These theorems state what the verdicts mean:

- `duplicate`: a failed verdict for instance i exhibits an instance j < i of
  the owner class with the same key, and both keys are fully set.
- `distinct`: if every keyed instance passes, any two of them have different
  keys.
- `duplicate_text`: behind a failed verdict, each well-formed string in one key
  stands against a string in the other key that spells the same text.
- `distinct_text`: if every keyed instance passes, no two of them have keys of
  well-formed strings that spell the same text in all slots.

`Canon` defines the canonical form with `Decoded`, the relation that specifies
`stepstr::decode`, and not with the decoder's code. `same_text` and `only_text`
show that a well-formed string shares its key exactly with the strings of the
same text. `canon_unique` shows that each field has one canonical form.

The crate is `#![total]`. Each rule sorts its keys once, and each instance then
needs one binary search.

## Trust boundary

Strings are equal when they have the same code points. There is no Unicode
normalization, so a precomposed `ü` and `u` with a combining diaeresis differ.
[stepstr](../stepstr/README.md) lists what counts as a well-formed escape.

The number of fields, abstract entities and value types are not checked here.
`bindingcli` and `reftypes` do that, as [inverses](../inverses/README.md)
explains. Without them, a missing field looks like an unset one and gives `N`.

## Tests

[uniqueness_stepstr.py](../tests/uniqueness_stepstr.py) runs a proof trial, which
must reject three broken variants, one of them without `stepstr::decode`. It then
runs an unproved build of `relcli` on equal and different strings. A trial is no
verdict. Only the full build gives one.

## Scope

- Numbers, lists and typed values also compare as written, so `1.` and `1.0`
  differ. No rule of either schema has such a key.
- A rule needs at least one slot, and its owner class must declare all of them.
  Otherwise the whole table is refused.
- The limits on tables and refusals in [inverses](../inverses/README.md) apply.
