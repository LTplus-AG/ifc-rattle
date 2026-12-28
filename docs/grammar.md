# Strict DATA body scanner, v0

This is the target contract. Each proof must identify which part it establishes.
The input `b` is an immutable sequence of `n` bytes **between** the opening
`DATA;` and closing `ENDSEC;` of one section. Offsets start at zero in that
sequence. A caller slicing a file is responsible for identifying those markers
and translating the offsets. Passing `DATA;` itself yields `E 0`.

## Framing grammar

Quoted terminals are exact ASCII bytes. Repetition is greedy. Whitespace in the
grammar separates symbols and consumes no input.

```ebnf
body    = trivia (record trivia)*
record  = "#" digit+ trivia "=" trivia key trivia group trivia ";"
key     = letter (letter | digit | "_")*
group   = "(" (group | literal | comment | plain)* ")"
trivia  = (space | comment)*
digit   = [0-9]
letter  = [A-Za-z]
space   = [09-0D,20]                         (* hexadecimal byte values *)
```

- A **comment** starts with `/*` and ends at the first `*/` beginning after
  both opening bytes. Comments do not nest. `/**/` closes and `/*/` does not.
- A **literal** opens with an apostrophe. Inside it a pair of consecutive
  apostrophes consumes both as content. The first unpaired apostrophe closes
  the literal. Backslashes have no special meaning in v0.
- Each form shields its entire contents from the other form and from structural
  punctuation. An unclosed opener fails. It cannot be reinterpreted as text.
- **Plain** consumes one byte other than `(`, `)`, `'`, `;` or `=`, provided
  the byte does not start `/*`. This includes a lone slash, a reference such as
  the bytes of `#42`, and arbitrary non-ASCII bytes. No UTF-8 decoding is needed.
- The mathematical base-ten value of the full digit run must lie in
  `0..4294967295` inclusive. Leading zeros of any length are legal. Duplicate
  IDs are retained in source order. Keywords retain their original case.

This grammar checks record boundaries. For example, `#1=A(,,);` has a valid
frame. A later parser must check argument syntax, references and schema rules.
Complex instances, user-defined keywords and exchange file headers are outside
this grammar.

## Observable result

The trace consists of ASCII lines. Fields are separated by one space. Numbers
are unsigned decimal integers. Every range is half-open, in bytes.

```text
R id keyword_start keyword_end record_start record_end
E offset
```

Take the longest initial sequence of whole records separated by trivia,
including any complete leading and trailing trivia. Emit one `R` per record,
with the exact keyword span and the record span from its `#` through its `;`.
If bytes remain, append **one** terminal `E` at the first unconsumed byte.
This is the `#` for any failed declaration, even if failure occurs at EOF or
inside a comment in that declaration. An unclosed comment between records
points to its opening slash. Empty and trivia-only bodies produce no lines.

For this input with one leading space,

```text
 /*a*/#007=IfcWall('O''Brien; #4=B()',(#2));#0=A();
```

the trace is

```text
R 7 11 18 6 44
R 0 47 48 44 51
```

Both `#1=A(); /*` and `#1=A(); #2=B(=); #3=C();` yield `R 1 3 4 0 7`
followed by `E 8`. No later declaration can erase the error.

## Proof obligations

Define the expected trace from a decomposition of the input by the grammar
above, independently of the scanner's state transitions. Prove these claims
separately so that evidence for one cannot mask a gap in another.

| Claim | Required evidence |
| --- | --- |
| Determinism | The longest complete prefix and all keyword and record spans are unique. The comment, apostrophe and digit rules determine their ends. |
| Totality | On every representable input, all reads and arithmetic stay in bounds and scanning terminates without panic. Show that nesting depth never exceeds consumed bytes and check the decimal bound before each multiplication and addition. |
| Soundness | Every emitted record satisfies the grammar at its reported offsets, with the exact numeric ID. For every record, `0 ≤ start < key_start < key_end < end ≤ n`. Consecutive records satisfy `end ≤ next_start`. |
| Completeness | Every record of the maximal prefix appears exactly once. The trace has an error iff the prefix is shorter than the input. Its offset equals that prefix length. |
| Work bound | Give a bound `a·n + b` on input probes for fixed constants, including failures. Termination alone permits quadratic rescans. Account for extra storage separately from output. |

Independent checks can insert closed comments at trivia positions, add leading
zeros, or put a fake declaration inside a string. Predict the resulting shifts
in byte offsets before comparing the trace. Split a valid body just after any
record terminator and scan the pieces independently. The concatenated traces,
after shifting the second by the split offset, must equal the original.
Agreement on examples does not discharge a proof obligation.

## Extensions need their own contracts

**PAGE operands.** IFC-Lite treats the apostrophe after `\S\` inside a
literal as an operand before testing for a doubled quote. For example,
`#1=A('5\S\'');` closes under that rule and yields `E 0` under v0.
Keep these cases outside the shared comparison corpus until that extension
has a grammar and tests. Full string decoding is a separate concern.

**Recovery.** A permissive reader might continue after a malformed record.
Specify its diagnostics and resumption point separately. Require evidence that
the restart is outside every closed literal and comment, and that an unclosed
one cannot expose a false declaration. Preserve the strict trace on valid
inputs and bound the total work over all restarts. A differential test against
a recovering reader should compare only the common profile.
