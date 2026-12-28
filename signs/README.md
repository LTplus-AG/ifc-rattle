# Classify the sign of an IFC field

[signs::classify](src/lib.rt) takes the original bytes and an exact
half-open field span. Pass the offsets of the first and one past the
last token byte, excluding exterior trivia. It has no preconditions.

| Spelling | Negative | Zero | Positive |
| --- | ---: | ---: | ---: |
| Bare decimal | 1 | 2 | 3 |
| IfcPositiveRatioMeasure(decimal) | 4 | 5 | 6 |

Code 0 covers all other spans, including reversed or out-of-bounds
indices, incomplete numbers, other wrappers and trailing tokens. The
case-insensitive wrapper accepts internal STEP comments and spacing.
The [Class relation](specs/Lib.antt) gives both directions of recognition
and proves a unique code for each span. It uses the original maximal
decimal token and checks for nonzero digits before the exponent. For
example, `-0.000E9` yields 2 and `IfcPositiveRatioMeasure(-1E-9999)`
yields 4. No rounding, exponent expansion or conversion to a machine
number is needed.

The caller binds the span to the relevant field and selects its schema
rule. A positive-ratio wrapper containing a negative or zero value
still has a valid sign classification.
