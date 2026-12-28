# Raw decimal operations

Build `//scalecli` and send one or more LF-terminated lines using single
ASCII spaces. Each `D LIMIT OP LEFT RIGHT` request takes two signed decimal
tokens and one of `+`, `-`, or `*`. The two older
[coefficient protocols](../scale/README.md) also work in the same batch.

```sh
printf 'D 10000 + 0.1 0.2\nD 10000 * -20e-3000000000 .5e-3000000000\n' | bazel-bin/scalecli/scalecli
python3 tests/raw_decimal.py bazel-bin/scalecli/scalecli
```

The answers are `3E-1` and `-1E-5999999999`. The canonical coefficient
is zero or a signed integer with no leading or trailing zeroes. A nonzero
power of ten follows an uppercase `E`. The raw protocol returns just
`0` for either sign of zero. A malformed request or exceeded limit rejects
the whole batch with status 1 and no answers.

The positive `LIMIT` is a per-operand digit budget. Zero costs one digit.
A nonzero mantissa is stripped of outside zeroes. Addition and subtraction
also count zeros appended to align the operands. There is a separate limit
of one million places between normalized exponents of two nonzero terms
for addition and subtraction. Multiplication and addition to zero require
no common-grid expansion. The limit does not bound the result, token length,
or the number of exponent digits. Available memory and runtime still matter.

[precision::parse](../precision/src/lib.rt) decomposes each complete decimal
token. [scale::shifted and scale::product_at](../scale/src/lib.rt) carry out
the signed coefficient arithmetic. The adapter also uses shifted arithmetic
on exponent digit vectors, so the powers themselves need no fixed-width
integer conversion. The [adapter](src/raw.rt) chooses the exponent,
converts the bounded gap to a shift, checks the operand budget and
normalizes results. These steps, the protocol and output formatting are
outside the kernel proofs. The Python `--scale` path forwards the original
tokens. The legacy `--big` path still splits and aligns numbers in Python.
