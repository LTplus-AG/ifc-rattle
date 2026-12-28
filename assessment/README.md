# Field assessment

[assess](src/lib.rt) takes an immutable byte slice, one half-open field span
and one policy byte. Use a field span without surrounding trivia. The
[Verdict relation](specs/Lib.antt) uses the same slice and absolute bounds
for the marker check, [decimal classification](../signs/specs/Lib.antt)
and [GlobalId spelling](../globalid/specs/Lib.antt).
A result is forced in both directions by this relation.

| ASCII policy | Omitted with `$` | Derived with `*` | Supplied value |
| --- | --- | --- | --- |
| `0` | 1 | 2 | Ordinary |
| `1` | 0 | 2 | Ordinary |
| `2` | 2 | 0 | 2 |
| `3` | 1 | 2 | Strictly positive decimal |
| `4` | 0 | 2 | Strictly positive decimal |
| `5` | 1 | 2 | Nonnegative decimal |
| `6` | 0 | 2 | Nonnegative decimal |
| `7` | 1 | 2 | Quoted GlobalId |
| `8` | 0 | 2 | Quoted GlobalId |

Only a single byte can be a marker. Ordinary fields produce 3 for a
wrapped negative or zero IfcPositiveRatioMeasure and 0 otherwise. Decimal
policies produce 4 for a disallowed sign, 5 for anything other than a bare
decimal and 0 for a permitted decimal. An empty, reversed or out-of-bounds
span or unrecognized policy produces 6. For supplied GlobalIds, 7 means a
spelling violation and 0 means a correctly quoted 22-character identifier
beginning with a digit from 0 through 3.

This component assumes that the caller selects the field and policy.
A zero result establishes only the applicable checks above.
Syntax, schema selection, identifier uniqueness, type membership and additional constraints are
separate concerns.
