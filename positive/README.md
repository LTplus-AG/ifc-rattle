# Typed zero witness

`positive::locate(file, row_index, field, entity, wrapper)` returns a complete parsed table and the absolute start of a selected decimal token. Its soundness and completeness contracts use [Witness](specs/Lib.antt).

The file must parse successfully. The selected row must match the supplied entity name and its selected top-level field must consist of the named wrapper, one opening parenthesis, one decimal token and one closing parenthesis. Comments and whitespace are permitted between tokens. The field boundaries come from splitting that row's original argument slice. The wrapper and the decimal are checked directly at absolute offsets in the original file.

The decimal must have **no nonzero mantissa digit** under the verified decimal grammar. This includes `0.`, `-0.00`, `+.0` and `0E+42`. No conversion to binary floating point takes place. A nonzero mantissa with a very small exponent cannot qualify through underflow. The offset includes the leading sign, if any.

The `//positivecli:positivecli` adapter accepts an ASCII header `ROW FIELD ENTITY WRAPPER` followed by LF and the original file. Indices are zero-based unsigned decimal 32-bit integers. Supply uppercase ASCII schema names, which are matched against case-folded source tokens. The adapter emits the decimal offset and LF with exit status 0 for a witness. Otherwise it exits 1 with no output.

The caller establishes which entity, field, type and rule apply. The contract is lexical evidence for the zero case of a strictly positive measure. It does not identify negative violations, resolve schema types or interpret arbitrary WHERE expressions. Header decoding and system I/O are outside this theorem.
