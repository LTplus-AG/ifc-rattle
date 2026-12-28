# Arithmetic on a common decimal grid

A signed finite decimal is represented by a negative flag, a little-endian
vector of base-ten digits, and an exponent. For a chosen common exponent
`e`, an input exponent of `e + x` gives shift `x`. The Rattle code takes the
nonnegative shifts directly. The caller chooses `e` and converts the tokens.

- [align](src/lib.rt) returns valid digits with value `value(a) × 10^x`.
  It writes the low zeros before copying the digits once.
- [combine](src/lib.rt) proves addition or subtraction of two independently
  shifted signed coefficients. [Sum](specs/Lib.antt) moves all negative
  terms to the opposite side of the equality. This avoids truncated natural
  subtraction and admits either representation of signed zero.
- [product](src/lib.rt) proves the sign and product of the two shifted
  magnitudes. The CLI uses zero shifts and the caller adds the two original
  exponents.

The public [shifted](src/lib.rt) function checks both shifts before
calling the private alignment kernels. It returns no coefficient exactly
when at least one shift exceeds 1,000,000 places.

The [batch adapter](../scalecli/src/main.rt) accepts ASCII
`OP SIGNED_A SHIFT_A SIGNED_B SHIFT_B` followed by LF. Each coefficient
uses decimal digits with an optional leading minus sign. Shifts are
nonnegative decimal integers up to 1,000,000, both zero for multiplication.
The arithmetic kernels operate on variable-length vectors subject to
machine resources. The digit checks are verified. Token decoding, selection
of powers, CLI limits, canonical formatting and I/O are outside these proofs.

```sh
bazel build //scalecli
printf '+ -12 2 3 0\n- 1 2 -1 0\n* -3 0 9 0\n' | bazel-bin/scalecli/scalecli
python3 tests/scale.py bazel-bin/scalecli/scalecli
```

The three outputs are `-1197`, `101` and `-27`. A malformed request rejects
the batch with exit status 1 and no standard output.

## Signed exponents

The same adapter accepts `A`, `S`, and `M` with **signed exponents** in
place of shifts. The output is `SIGNED_COEFFICIENT EXPONENT`. [sum_at](src/lib.rt)
chooses the minimum input exponent and proves that its returned shifts
reconstruct both original exponents. [product_at](src/lib.rt) proves that
the output exponent is their sum. The CLI accepts signed 32-bit exponents,
including both extremes. The sum of two exponents uses 64 bits. Addition
and subtraction reject exponent differences greater than 1,000,000 before
expanding the operands. The [Excessive](specs/Lib.antt) predicate specifies
this cutoff over mathematical integers. The library proves that refusal
implies an excessive gap and every excessive gap implies refusal. The
allocation helper requires a proved upper bound on the shift. A zero
coefficient follows the same exponent rule. These bounds limit expansion
due to exponents. Operand lengths and available memory still matter.

```sh
printf 'A -12 -1 3 -2\nS 100 0 1 2\nM -2 3 4 -8\n' | bazel-bin/scalecli/scalecli
```

Results are `-117 -2`, `0 0`, and `-8 -5`, representing −1.17, 0 and −0.00008.
