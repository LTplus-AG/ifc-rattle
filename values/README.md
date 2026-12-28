# STEP argument syntax

`values::valid(bytes: &[u8]) -> bool` checks a single argument list. Give
it all bytes **after** the record keyword and **before** the semicolon,
including surrounding trivia. For example, the slice from
`#1=IfcCartesianPoint /*xy*/ ((1.,2.));` is ` /*xy*/ ((1.,2.))`.

`values::value(bytes, start, depth)` parses one value and returns its
exclusive end offset. Pass the first byte of the value after skipping
trivia, with `start <= bytes.len()`. The caller handles trailing trivia
and delimiters. A depth of 127 matches the budget inside the outer list.
At depth zero only scalar values are allowed.

## Accepted profile

```ebnf
arguments = trivia list trivia
list      = "(" trivia (value trivia ("," trivia value trivia)*)? ")"
value     = "$" | "*" | reference | string | binary | enum | number | list | typed
reference = "#" digit+
typed     = key trivia "(" trivia value trivia ")"
enum      = "." key "."
binary    = '"' ("0" | [0-3] [0-9a-fA-F]+) '"'
number    = [+-]? (digit+ ("." digit*)? | "." digit+) ([eE] [+-]? digit+)?
digit     = [0-9]
key       = [A-Za-z] [A-Za-z0-9_]*
```

The [scanner rules](../docs/grammar.md) define trivia and single-quoted
strings, including doubled apostrophes. Arbitrary bytes inside strings are
opaque. A comment or whitespace can appear between a typed name and its
argument group. It cannot split a keyword, reference, enumeration or number.

- The outer list counts as level 1. Aggregates and typed groups each add
  one level, up to 128 inclusive. Siblings consume no extra depth. The
  recognizer uses bounded recursion and allocates no argument tree.
- An empty list is legal. A typed group must contain exactly one value,
  which can itself be a list. Missing elements and trailing commas fail.
- Reference IDs must fit an unsigned 32-bit integer. Zero and leading zeros
  are allowed. Numbers are lexical tokens of unrestricted digit count.
  No machine integer or floating-point conversion is attempted for them.
- Binary literals start with a padding-count digit. Only `"0"` may have
  an empty payload. The parser does not check the value of padding bits.
- This layer checks syntax only. It does not resolve IDs, decode characters,
  look up schema types or check attribute counts.

## Proof scope

The [contracts](src/lib.rt) target totality and give the two outcomes of
`valid` distinct witnesses in the [AnTT grammar](specs/Grammar.antt).

- **Success** requires an ordinary list whose prefix and suffix are entirely
  trivia. The `pending` case represents a prefix that still needs a value.
  Only an ordinary list can have a comma or be empty.
- **Refusal** requires a nontrivial suffix after a complete list, or a path
  through parsed prefixes to a failure. The `Fault` constructors distinguish
  a bad scalar, missing opening parenthesis, invalid next item, missing
  separator and exhausted nesting budget. They follow the actual input bytes
  through trivia, typed names and nested lists. The evidence is logical.
  The API still returns just a boolean.

Digit and hex runs stop at the first excluded byte or at EOF. A missing sign
must actually be absent. An exponent marker consumes an optional sign and
at least one digit, or its refusal must witness the missing digit. A binary
payload may end immediately only when the padding count is zero.

Both relations start with 127 remaining descents inside the outer list.
Each typed or aggregate descent in the success grammar requires a positive
budget and spends one unit. A refusal can witness depth exhaustion.

The [disjointness theorem](specs/Lib.antt) proves that no input can
satisfy both `Arguments` and `Refusal`. It combines the
[numeric](specs/Numbers.antt), [scalar](specs/Scalars.antt) and
[nested-list](specs/Lists.antt) proofs. Consequently `valid` must accept
every argument sequence admitted within the depth budget. Physical stack
usage and a work bound remain separate questions.

For a single value, [atom completeness](specs/Lib.antt) proves that
every grammar derivation at the given depth yields the exact endpoint
returned by `value`. A refusal rules out every such derivation.

Both [header fields](../envelope/README.md) and DATA records use this
recognizer. The optional [graph check](../graph/src/lib.rt) subsequently
checks duplicate declarations and local reference resolution in DATA.
A syntactically valid reference can still point to a missing declaration.
