# Typed IFC objects

See [structural EXPRESS checks](exact.md#express) for the extended schema checks and source witnesses.

Two interfaces share the same input bytes. The Rattle library is the
verification target. The optional Python adapter uses the output of two
Rattle executables and a caller-selected EXPRESS file to name fields and
check a wider set of types.

## Geometry and reference graph

```sh
bazel build //objects //columns
bazel-bin/objects/objects < model.ifc
```

[Load](../model/src/lib.rt) returns an ordered row table and a parallel
array of nodes. The [model relation](../model/specs/Lib.antt) requires a
successful file parse, unique declarations, resolved DATA references, one
matching node per row and consistent polyline dimensions. Each node carries
its ID, tag, coordinate spans and ordered target IDs. Spans are half-open,
relative to the row's keyword end. Adding that offset recovers the exact
decimal bytes in the file without rounding. The graph represents cycles by
ID, so the reader never recursively expands a target.

| Output | Tag | Required shape |
| --- | --- | --- |
| `P id x y [z]` | 1 | One list of two or three decimal tokens |
| `L id a b ...` | 2 | One list of at least two point references, all 2D or all 3D |
| `D id x y [z]` | 3 | Two or three ratios with a nonzero digit in at least one mantissa |
| `U id keyword [targets...]` | 0 | Opaque record with the original keyword and every reference in occurrence order |

The CLI reports 0 for a fully covered geometry projection, 1 for rejection,
2 for a valid projection containing any opaque nodes, and 4 for I/O failure.
Status 2 still emits every row. A consumer requiring only supported
classes must require exit 0. Even exit 0 makes no claim about required
project metadata, units, placements or schema conformance of the document.

The rules follow buildingSMART's declarations for
[IfcCartesianPoint](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcCartesianPoint.htm),
[IfcPolyline](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcPolyline.htm) and
[IfcDirection](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcDirection.htm).
The [argument profile](../values/README.md) still applies. Numeric spellings
such as `.5` and IDs such as `#0` are part of this profile. A zero mantissa
with a nonzero exponent is zero. A nonzero mantissa with an extremely
negative exponent remains nonzero. See [classification](../kinds/specs/Lib.antt),
[lists](../shape/specs/Lib.antt), [mantissas](../magnitude/specs/Lib.antt)
and [target selection](../dimensions/specs/Lib.antt). The projection's
stdout formatting and operating system I/O are outside the model theorem.

## Optional EXPRESS projection

Use a local copy of the buildingSMART International Limited schemas
distributed in [IFC-Lite's codegen directory](https://github.com/LTplus-AG/ifc-lite/tree/7887af06f100ffed46f3fc912edba5f605e56bd0/packages/codegen/schemas).
The adapter pins the original file bytes by SHA-256. These schema texts
remain external. In particular, the supplied IFC4X3 file identifies a
development revision.

| Filename | Schema | Entities | Defined types |
| --- | --- | ---: | ---: |
| IFC4_ADD2_TC1.exp | IFC4_ADD2_TC1 | 776 | 397 |
| IFC4X3.exp | IFC4X3_DEV_923b0514 | 876 | 436 |

```sh
export IFC_SCHEMAS=/path/to/ifc-lite/packages/codegen/schemas
python3 tools/typed_graph.py model.ifc --schema "$IFC_SCHEMAS/IFC4_ADD2_TC1.exp" \
    --columns bazel-bin/columns/columns --objects bazel-bin/objects/objects --summary
```

Omit `--summary` to emit one JSON record per instance. Use `--id 3` to
inspect instance 3. Add `--segment 0` for the squared length of its first
polyline segment in local units. The query returns a rational string and
absolute byte ranges of the point references and coordinate tokens.
For coordinates (0, 0) and (3, 4) the squared length is 25. The query
limits each token to 512 bytes and the absolute base-ten exponent of
its stored coefficient to 512 to bound rational expansion.

[The adapter](../tools/typed_graph.py) retains source order and repeated
links, checks the supplied schema's explicit and inherited slots, distinguishes
optional and rederived values, and checks aggregate bounds, scalar kinds,
enumerations, SELECT alternatives and target subtypes. It cross-checks the
row count, every top-level field span and each geometry token or reference list against the Rattle
projection. Scalar spellings are preserved. The JSON strings for STEP
text use Latin-1 as a reversible byte mapping, including the quote marks.

The schema selection is explicit. The reader does not infer or verify
FILE_SCHEMA. Neither the [declaration reader](../tools/express.py) nor this
Python interpretation or rational arithmetic has a Rattle proof. Remaining
work includes STEP escape decoding, string widths, SET and UNIQUE constraints,
general WHERE rules, derived expressions, inverse cardinalities, global rules
and geometric interpretation. Schema declaration counts describe the
registry, not the number of classes with complete semantic validation.

## Reproduce the missing element

Run the following against the [two-record reduction](../tests/examples/boundary.ifc).
Its header is minimal and its identifiers are synthetic. It keeps the virtual,
external space boundary and the reference to its space.

```sh
python3 tools/typed_graph.py tests/examples/boundary.ifc \
  --schema "$IFC_SCHEMAS/IFC4_ADD2_TC1.exp" --columns bazel-bin/columns/columns \
  --objects bazel-bin/objects/objects --report
```

The expected exit is 1. At line 8678 in the pinned IFC4_ADD2_TC1 schema,
`IfcRelSpaceBoundary` declares `RelatedBuildingElement : IfcElement` without
`OPTIONAL`. Field six (including inherited fields) is `$` at bytes
`[187,188)` in the reduction and `[2477079,2477080)` in the [AC20 export](real-model.md).
The [test](../tests/schema.py) also supplies a reference to an
`IfcVirtualElement` and checks that the adapter accepts the repair.
The original export is unchanged.

On AC20 the Python report checks 90,166 fields and 68,264 references in
44,249 records of 115 classes. It reports the same missing field at #77426,
#77953, #77981, #78009 and #78592. These findings are specific to the
selected schema and the implemented checks. They do not invalidate local
point arithmetic or establish the full set of schema violations.
