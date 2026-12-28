# EXPRESS positional layouts

The interpreter checks the physical attribute slots of one flattened entity declaration in exchange order. It consumes two byte slices of ASCII digits, one for the declaration and one for the parsed instance.

| Declaration code | Slot | Allowed instance codes |
| --- | --- | --- |
| `0` | Required explicit attribute | `0` present |
| `1` | Optional explicit attribute | `0` present or `1` for `$` |
| `2` | Inherited explicit attribute redeclared DERIVE | `2` for `*` |

An ordinary derived attribute that introduces no exchange slot must be left out, as must inverse attributes. A `$` inside a nested aggregate does not make the enclosing attribute absent. The producer must classify the entire top-level field.

## Contracts

- `valid` succeeds exactly when the arities agree and each indexed pair belongs to the table. Unknown codes fail. Two empty slices pass.
- `first_error` returns the least zero-based mismatch index or `None` on success. A missing or extra field is reported at the end of the shorter slice unless an earlier pair fails.
- `batch` maps bytes to verdict lines in source order. The `Rows` relation in [specs/Lib.antt](specs/Lib.antt) specifies the delimiters, the borrowed slices, the verdicts and the output bytes. The exactness contract requires every derivation to produce the same output.

## Batch protocol

Run `//layoutcli:layoutcli` with one pair per line on standard input. Each line has declaration digits, one ASCII space, instance digits and LF. Each side may be empty. The output is `0` and LF for a match, `1` and LF for a failure. An empty stream yields no output. The CLI rejects any malformed row with status 2 and no output. This additional framing check is in the Rust adapter. The verified library still defines a failure byte for malformed input. The process exits with status 1 on an I/O error.

```text
012 012
012 002
012 010
0 1
```

The first two pairs pass. The third supplies a value where the exchange slot requires `*`. The last supplies `$` for a required attribute.

## Scope

The contract begins with the supplied digit sequences. It assumes an upstream producer selected the correct schema and entity, resolved inheritance and redeclarations, supplied the exact physical slots and classified complete field spans. It does not establish any of those facts. A present field can still have the wrong EXPRESS type. Type constraints, WHERE and UNIQUE rules, and the values of derived expressions are outside this interpreter. The CLI's operating system I/O is outside the pure transformation.

Run `python3 tests/layout_protocol.py bazel-bin/layoutcli/layoutcli` to check all pairs of words of lengths zero through three over `0123`, every unsupported non-LF byte on each side and the framing edge cases.
