# Natural numbers in base ten

The input and output slices contain digits 0 through 9, units first.
For example, `[4, 0, 2]` denotes 204. The empty vector denotes zero.
High zeroes are legal, so compare values instead of comparing digit arrays.
Every operation requires the caller to supply digit vectors.

| Function | Mathematical result |
| --- | --- |
| `add(a, b)` | a + b |
| `accumulate(a, d, b)` | a × d + b for one digit d |
| `mul(a, b)` | a × b |
| `sub(a, b)` | `Some(a − b)` if a ≥ b, otherwise `None` |
| `le(a, b)` | a ≤ b |
| `lt(a, b)` | a < b |

The [specification](specs/Lib.antt) defines a natural-number denotation
independent of machine integer width. Each fused multiply-add step computes
at most 9 × 9 + 9 + 9 = 99. The [loop invariant](proofs/Invariants.antt)
places the unprocessed high part above the emitted digits. Multiplication
uses Horner's rule. Subtraction tracks the debt owed by the remaining
digits and reconstructs the original minuend on success.

The implementation does not impose a precision limit. Actual vectors
must fit the address space and available memory. Decimal point placement,
signs and exponent notation belong to the caller.

## Batch adapter

Build `//bigcli`, then send lines of the form `+ 123 456`, `* 23 19`
or `- 2 5` to standard input. Each operand must be an unsigned decimal
integer. The adapter emits one canonical decimal result per line. If
subtraction underflows, the adapter swaps the operands and prefixes a minus
sign. Bad syntax rejects the batch with exit code 1 before any output.
The operators `L` (≤) and `T` (<) emit `1` for true and `0` for false.

The [adapter](../bigcli/src/main.rt) handles text and I/O outside the
arithmetic proof. Run `python3 bigcli/test.py bazel-bin/bigcli/bigcli`
to compare its results to exact integers and long carry cases.
