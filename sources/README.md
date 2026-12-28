# Source references for IfcShapeModel.WR11

[The classifier](src/lib.rt) takes one parser row and the original STEP
bytes. It emits the source instance ID, a role number and all physical
reference IDs in that role, in order and with repetitions intact.
[Event](specs/Lib.antt) specifies the exact result in both directions.

| Role | Source family | Physical field | Zero-based index | Required shape |
| --- | --- | --- | ---: | --- |
| 1 | IfcProductRepresentation | Representations | 2 | Nonempty list of references |
| 2 | IfcRepresentationMap | MappedRepresentation | 1 | One reference |
| 3 | IfcShapeAspect | ShapeRepresentations | 0 | Nonempty list of references |
| 4 | IfcShapeModel | None | | Target row |
| 0 | Other | None | | Unrelated row |

Only a validated field beginning with `#` can be a direct reference.
The [field parser](../fields/src/lib.rt) strips trivia and returns the
bounds of complete values. For a list it runs again on the selected
field. Every element must begin with `#`. An empty list, nested list,
typed wrapper, dollar sign, quoted decoy or absent slot causes refusal.
[Reference collection](../refs/src/lib.rt) scans only that physical
field. Quoted text and comments cannot create owners.

The caller supplies parser rows from the same file and establishes
graph integrity. This library checks the physical role shape, without
deciding class compatibility, abstractness or overall row arity.
[The schema regression](check_schema.py) compares the EXPRESS XOR tree,
inverse declarations, subtype sets, field domains and slot indices against
the specialization for both pinned IFC-Lite schema files. This comparison
uses Python and is outside the Rattle theorem.

```sh
python3 sources/check_schema.py "$IFC_SCHEMAS"
```
