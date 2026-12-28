# Inverse cardinality for IfcShapeModel.WR11

Both IFC-Lite schema snapshots used by this project declare the same rule.
Each of the three comparisons tests whether the corresponding inverse SET
has exactly one element. Two successive XORs combine those comparisons.

[evaluate](src/lib.rt) takes a list of owner events and a shape ID. Each
event holds the owner ID, a role number and the references in the selected
field. A row contributes one to a role's count when any of those references
equals the shape ID. Repeated references in a single field still contribute
one. A zero or unrecognized role contributes nothing.

| Role | Owner field | Inverse |
| --- | --- | --- |
| 1 | IfcProductRepresentation.Representations | OfProductRepresentation |
| 2 | IfcRepresentationMap.MappedRepresentation | RepresentationMap |
| 3 | IfcShapeAspect.ShapeRepresentations | OfShapeAspect |

The [Count relation](specs/Lib.antt) requires a decision at every row index
of the prefix. Its final index is the length of the complete list.
A count is unique because inclusion and exclusion use complementary
membership conditions at the same index. The result contains all three
counts in the order above, followed by the Boolean WR11 verdict.

For example, counts (1, 1, 0) fail. Counts (1, 1, 1) pass, as do (2, 0, 1).
The verdict only addresses WR11. Inverse upper bounds and aggregate validity
are separate constraints. To interpret row counts as SET cardinalities,
the caller must establish unique owner rows, correct role classification
and complete reference extraction from the corresponding source fields.
