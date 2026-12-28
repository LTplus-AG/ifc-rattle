# IFC schema selection

[profile::matches](src/lib.rt) reads the start of the immutable file,
including an optional UTF-8 BOM, the ISO magic and the HEADER section.
The [Matches](specs/Lib.antt) contract proves acceptance and refusal
against that prefix grammar. The caller must still check the complete
file. Other header arguments are framed with the scanner's group grammar,
and the full parser checks their syntax.

A successful header contains exactly one FILE_SCHEMA statement. It has
a single argument group containing a single quoted label. Both layers
use [fields::split](../fields/src/lib.rt). Keywords and labels are
case-insensitive. STEP trivia can separate tokens. The two profile
choices accept the following exact spellings.

| x3 | Labels |
| --- | --- |
| false | `IFC4`, `IFC4_ADD2_TC1` |
| true | `IFC4X3`, `IFC4X3_ADD2`, `IFC4X3_DEV_923b0514` |

The header walk recognizes keywords only between complete statements.
A label in FILE_NAME, in a comment, or inside a nested argument cannot
select the profile. Missing, duplicate and multi-label declarations are
refused. The grouping of labels into two families is a policy decision.
It does not establish semantic equivalence of every schema revision.
