# Exact decimal tokens

[precision::parse](src/lib.rt) takes the complete token slice, with no
exterior trivia. Its return fields are the mantissa sign (true for minus),
little-endian coefficient, fractional digit count, exponent sign, and
little-endian exponent magnitude. Both vectors use numeric digits 0–9
suitable for [bignat](../bignat/README.md). Leading zeros are preserved
at the high end of each vector. No exponent gives an empty vector with
value zero. Signed zero retains the original minus flag.

For example, `-001.200E-03` gives `(true, [0, 0, 2, 1, 0, 0], 3, true, [3, 0])`.
The interpretation is −1200 × 10^(−3 − 3), or −0.0012.

The [Token contract](specs/Lib.antt) requires the same decimal grammar
used by the argument parser, spanning every input byte. It fixes the
first exponent marker and the decimal point before it, if present.
`Extract` records each digit copied in reverse source order. `Read` states
its mathematical value by processing those source bytes from left to
right. The proof of `read_exact` relates them for every initial accumulator.
No fixed-width integer conversion of either digit sequence is required.

The library returns a symbolic coefficient and exponent. Translating an
exponent into a bounded arithmetic request and formatting the result are
separate operations.
