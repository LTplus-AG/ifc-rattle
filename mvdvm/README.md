# mvdvm: a verified checker for Model View Definitions

`mvdvm::run` takes a compiled profile followed by an IFC file. It reads the
`ViewDefinition [...]` claim from the STEP header, checks the model against the profile,
and returns a report and an exit status. `mvdcli` puts it behind standard input.

```
python3 mvdcli/profiles.py SCHEMA_DIRECTORY OUTPUT_DIRECTORY
cat IFC4_RV_1_2.mvdbin model.ifc | mvdcli
```

| Line | Meaning |
|---|---|
| `H claim` | Text between the brackets, or `NONE`. A character outside printable ASCII, or `\`, is written `\ 233;`. A claim that reads `NONE` is written `\;NONE`. |
| `M profile 0\|1` | 1 if the claim names a view that selects this profile |
| `X entity class` | An instance of a class that the profile excludes or doesn't allow |
| `C concept entity verdict` | 0 fail, 1 pass, 2 unknown, 3 not applicable. Entity 0 is the file: the number of applicable roots. |
| `S rows excluded checks failures unknown` | Totals |

Exit status 0 means no violation and no failed check, 1 at least one, and 2 no report. An
unknown verdict (2) alone doesn't change the status; read the last number of `S`. Neither
does `M 0`. A model can pass a profile that it doesn't claim.

## What is proved

`mvdvm` and `mvdcli` are total, without `unsafe`, axioms or open goals. `Ran` in
[specs/Lib.antt](specs/Lib.antt) defines the answer for every input, and `run` returns
exactly that answer:

- **Input.** `BundleAt` defines the binary format. `read_bundle` is sound and complete for it.
- **Header.** `HeaderStrings` finds the first `FILE_DESCRIPTION` of the header section by the
  STEP grammar, so comments and quoted text can't fake or hide it. Its strings are decoded by
  `stepstr`. The claim is the first `ViewDefinition`, optional spaces, `[`, text, `]` in them.
- **Validation.** `ValidBundle` requires a table of parents without cycles, classes in range,
  operands that come before their use, slots that exist on relations, and valid usages.
  `valid_bundle` decides it, and an invalid profile gives status 2.
- **Graph.** Every reference resolves to exactly one row. `binding::load` proves the rows.
- **Verdicts.** Each instruction gives an interval of match counts for each row: at least
  *lo*, at most *hi*. The specification states what the instruction computes from the rows.
  Inverse attributes are specified from the target's end and computed from the relation's.

## Instructions

| Opcode | Name | Result for a row |
|---:|---|---|
| 0 | Const | false, true or unknown |
| 1–4 | Not, And, Or, Implies | Kleene's three-valued logic |
| 5 | FollowAttr | matches behind the references of one attribute |
| 6 | FollowInverse | matching rows of a relation class that refer to this row |
| 7 | FilterClass | matches if the row is of this class or a subtype |
| 8 | Where | matches if a condition holds |
| 9 | CountCmp | compares a number of matches: =, ≥, ≤, >, <, ≠ |
| 10 | AttrExists | the attribute isn't `$` or `*` |
| 11, 12 | AttrStrEq, AttrStrNonEmpty | compare decoded text |
| 13 | AttrTypeOf | one reference, to a row of this class |
| 14 | AttrTokenEq | compare the bytes of an enumeration item, number or typed value |

A concept has a root class, an applicability, a requirement, a usage (mandatory, excluded,
optional, not applicable) and limits for the number of applicable roots. These are the parts
that an IDS 1.0 specification needs too, with its occurrence limits. An IDS compiler doesn't
exist yet. It would also need patterns, numeric bounds and units, which have no instruction.

## Profiles

`mvdcli/profiles.py` is **not verified**. It reads pinned EXPRESS schemas and turns the
rules below into a profile. The proof says that the verdict follows the profile. It doesn't
say that the profile states the official view.

None of the 14 profiles is a buildingSMART certification, and none covers its whole view.
The sources of the five general ones, as of 2026-12-28:

- **IFC4 Reference View 1.2:** buildingSMART's
  [published documentation](https://standards.buildingsmart.org/MVD/RELEASE/IFC4/ADD2_TC1/RV1_2/HTML/schema/views/reference-view/index.htm).
- **IFC4 Design Transfer View 1.1, IFC4X3 Reference View:** no published documentation was
  found; the addresses that were tried return 404. **Coordination View 2.0:** not looked up.
  All rules of these three profiles are this project's reading, and mostly those of the
  Reference View that also make sense there.

In this table, *all* means these five. The discipline profiles inherit the rules of their base.

| Concept | Profiles | Source |
|---|---|---|
| 10 exactly one IfcProject | all | official text of RV |
| 11 project units | all | official template, marked mandatory for one of three exchanges |
| 12 3D context of type `Model` | all | official template; the exact values are our reading |
| 13 spatial element below the project | all | official template, marked mandatory for one exchange |
| 20 element contained, aggregated or nested | all | our reading |
| 21 spatial structure element aggregated | all | our reading |
| 22 ramp flight without a containment of its own | RV | official text |
| 23 top building without `PlacementRelTo` | RV | official text |
| 30, 31 property and quantity sets have a name and content | all | our reading of official templates |
| 40 product with a shape has a placement | all | our reading |
| 41 kind of placement | all | RV: official template (IfcLocalPlacement); others: our reading |
| 42 representation has a context, an identifier and a type | all | our reading |
| 43 type of `Body` geometry | RV | official templates |
| 50, 60 object typing, material association | all | official templates, compiled as optional: they never fail |
| 51, 61, 62 names of types and materials, layers of a set | all | our reading |
| 70, 71 facilities and their parts | IFC4X3 | our reading |
| 80–85 alignment, layouts and segments | IFC4X3 | our reading |

### Profiles for one discipline

Nine more profiles add rules for a discipline to a base. Their own concepts have numbers from
100. They use the same 15 instructions. **buildingSMART publishes none of these nine profiles.**
The names say which view or topic a profile starts from, and the choice and strictness of the
rules is this project's.

| Profile | Base | Concepts | Own: mandatory + optional |
|---|---|---:|---:|
| `IFC4_RV_1_2_MEP` | `IFC4_RV_1_2` with its excluded classes | 35 | 14 + 2 |
| `IFC2X3_CV_2_0_MEP` | `IFC2X3_CV_2_0` | 28 | 10 + 2 |
| `IFC4_RV_1_2_STRUCT` | `IFC4_RV_1_2` with its excluded classes | 35 | 15 + 1 |
| `IFC4_RV_1_2_ARCH` | `IFC4_RV_1_2` with its excluded classes | 32 | 11 + 2 |
| `IFC4_SAV` | 10–12, 30, 31, 40–42; no spatial structure | 20 | 12 + 0 |
| `IFC4_SPACE_BOUNDARY` | the rules of `IFC4_DTV_1_1` | 26 | 8 + 2 |
| `IFC4_QTO` | the rules of `IFC4_DTV_1_1` | 22 | 5 + 1 |
| `IFC4_FM_HANDOVER` | the rules of `IFC4_DTV_1_1` | 28 | 11 + 1 |
| `IFC4X3_INFRA` | `IFC4X3_RV` with its excluded classes | 30 | 5 + 1 |

*Template* below means that the Reference View 1.2 documents a concept template for the
relation or attribute. It doesn't mean that the view makes it mandatory: that is our choice
everywhere in this table. *Schema* means the text or a WHERE rule of the pinned EXPRESS schema.
*Reading* means this project's reading of what the discipline needs.

| Concept | Source |
|---|---|
| **MEP** 100, 101 a system exists, has a name and members | template Group Assignment; the duty to have one is our reading |
| 102, 105 type of a distribution or building system | the items are those of the schema; the duty is our reading |
| 103, 104 building systems have a name and members | template Group Assignment; reading |
| 110 port nested in an element (IFC4), attached to one (IFC2X3) | template Port Nesting; IFC2X3: schema, `IfcRelConnectsPortToElement` |
| 111 flow direction is SOURCE, SINK or SOURCEANDSINK | the items are those of the schema; the duty is our reading |
| 112 an element with ports has a connected one; 114 a connection has two ports | template Port Connectivity; reading |
| 113 each port is connected; 124 element in a system | optional; templates Port Connectivity, Component to Distribution System |
| 120 placement, and a shape or parts | reading |
| 121, 122 distribution type, predefined type known | templates Object Typing, Object Type Predefined Type; the duty is our reading |
| 123 a property set with properties, on the element or its type | template Property Sets for Objects; the duty is our reading |
| **STRUCT** 200–202 a member exists, with placement, shape, material and type | templates Material Association, Object Typing; the duty is our reading |
| 203, 204 profile and constituent sets have content | reading |
| 210–219 `Pset_BeamCommon` and nine others by name | the view documents these ten sets; the duty is our reading |
| 220 `LoadBearing` is true | optional; reading |
| **SAV** 300–334 analysis model, members, connections, load groups | reading of the IFC4 schema; 333 is the WHERE rule of IfcStructuralLoadCase |
| **ARCH** 400 opening voids an element | template Element Voiding |
| 401, 402 door or window fills an opening, is contained or is a part; 403, 404 fills an opening (optional) | reading |
| 410, 411 space in a storey, with a name and a long name | templates Spatial Composition, Spatial Element Attributes; stricter than the schema |
| 420–425 stairs, ramps, roofs, curtain walls and flights | reading |
| **SPACE_BOUNDARY** 500–503 space, kind, side and geometry of a boundary | reading of the schema, where the geometry is optional |
| 504, 505 element of a physical or virtual boundary | schema: WHERE rule CorrectPhysOrVirt |
| 506, 507 second level, space with a boundary | optional; reading |
| 510, 511 zone has a name and spaces, spatial zones or zones | template Group Assignment, schema: WR1 of IfcZone |
| **QTO** 600 set attached to an object or a type; 610, 611 names and values | template Quantity Sets; reading |
| 601 `MethodOfMeasurement` is `BaseQuantities` | optional; the template asks for it for the quantity sets of the specification |
| 620, 621 each building and flow element without parts has quantities | reading |
| **FM_HANDOVER** 700–704 site, building, storey and space, one below the other | reading of COBie; the Reference View itself calls site, storey and space optional |
| 710–713 zones and systems have names and members, if there are any | template Group Assignment |
| 720 a classification reference with an identification or a name | template Classification for Objects; the duty is our reading |
| 730, 731 asset has a name and a tag; a type (optional) | template Element Occurrence Attributes; the duty is our reading |
| **INFRA** 800, 801 projected CRS and map conversion | template Project Global Positioning (IFC4); the duty is our reading |
| 810, 811 an alignment exists and has a name; vertical layout (optional) | reading; 80–85 check the layouts |
| 820 referent nested in a linear positioning element | reading |
| 830 linear placement measures a distance along a curve | reading of the IFC4X3 schema |

Other sources that were looked for on 2026-12-28: buildingSMART's database of views lists a
Structural Analysis View for IFC2x3, and exporters write `SpaceBoundary2ndLevelAddOnView` and
`QuantityTakeOffAddOnView` next to a Coordination View. Their documentation was **not** read, and
no such view for IFC4 was found. `IFC4_SAV`, `IFC4_SPACE_BOUNDARY`, `IFC4_QTO` and
`IFC4_FM_HANDOVER` are therefore readings for IFC4 and no ports of those views. `FMHandOverView`,
the claim that selects the last one, is an assumption. The COBie standard wasn't read either.

What these profiles don't say:

- An instruction can compare a name but not its prefix, so nothing checks that a set is called
  `Pset_...` or `Qto_...`. Concept 123 accepts every property set with content.
- IFC4 has no system types `SANITARY` or `DOMESTICWATER`. Its items are `DRAINAGE`, `WASTEWATER`,
  `DOMESTICCOLDWATER` and `DOMESTICHOTWATER`, among others. An unknown item fails 102.
- An open port is legitimate, for example at the edge of a model, so 113 is optional. No rule
  finds a network in two halves, or two sources that face each other.
- A model without ports passes 110–114. Nothing demands ports.
- The generic IfcFlowSegment and its siblings have no `PredefinedType` in IFC4. If their type
  doesn't state one either, 122 is unknown.
- ARCH inherits concept 20. A door that only fills an opening passes 401 and fails 20.
- STRUCT treats every wall, slab, member and plate as structural, and so checks partitions too.
  IfcMaterialList, which IFC4 deprecates, isn't a material for it.
- SAV asks for an ObjectPlacement on each member and doesn't take `SharedPlacement` instead.
- Maintainable assets are distribution, furnishing and transport elements, doors and windows.
- The pinned IFC4X3 schema has no IfcTunnel. Tunnels are only checked as a general facility.

**Excluded classes.** The official text puts "all other geometric models" and Boolean
operations out of the Reference View, and excludes standard-case and elemented-case subtypes.
`IFC4_RV_1_2` excludes solids, Breps, CSG, half spaces and surface models that the published
documentation doesn't contain. That includes IfcFacetedBrep and the tapered solids.
`IFC4_RV_1_2_SUBSET` excludes all 364 entities that the documentation doesn't list. It is
stricter than the view itself: the text puts material layer sets in scope, but the list lacks
them, and it also lacks IfcPolyline and every parametric profile. Use it for information.
`IFC4X3_RV` reuses the first list without the shapes swept along a directrix. The profiles for
the Design Transfer View and the Coordination View exclude no class, because no source for a
list was available.

**Claims.** The discipline profiles on top of a general one answer to the same claims as that one:
a header can't name a discipline. A claim without a version (`ReferenceView`, `DesignTransferView`)
selects the profile too. `ReferenceView_V1.0` and `DesignTransferView_V1` don't.

Not compiled in the five general profiles: the property and quantity templates by name, quantity
sets as a duty of every element, classification, map conversion, ports and systems, and predefined
types. The discipline profiles cover parts of these. Not compiled in any profile: styles, the
content of tessellations, limits of swept shapes, and whether an item's class fits its
`RepresentationType`. The EXPRESS WHERE rules belong to `wherevm`.

## Limits of the checker

- One DATA section, without complex instances. Status 2 for anything else that `binding::load`
  refuses, for an unknown entity, for a row with a wrong number of attributes, for a reference
  to no instance, and for a schema name that isn't exactly one of the profile's.
- Status 2 doesn't say why there is no report.
- `IFC4X3_RV` uses the table of schema `IFC4X3_DEV_923b0514` for IFC4X3 and IFC4X3_ADD2.
- Counts stop at 2^32 − 1. A relation that names a row twice counts twice.
- An attribute that a row doesn't have gives unknown, and so does a string that `stepstr` can't
  decode. A string inside a list or a typed value is compared only as bytes (opcode 14).
- `mvdcli` proves nothing about the operating system's input and output.

## Tests

`python3 tests/mvdvm.py` runs both proof trials, 44 broken copies of the source that must each
leave a goal open, hand-written models and profiles, a second reader in Python, and an audit of
real models. Each discipline concept has to pass in a valid hand-written model, and each mandatory
one has to fail in a broken one. The parts can run side by side: `--part proofs --shard 1/4`,
`--part cases`, `--part corpus --audit result.json`. `corpus` is `views` and `disciplines`, which
are parts too. The runtime parts use a build without proofs.

Results of the discipline profiles on 2026-12-28, over the default corpus and with the build
without proofs. *Relevant* models hold an instance that one of the profile's own concepts checks.
A second reader in Python finds the same failures for a selection of these concepts in the 85
models below 2 MB. A failure means that a model doesn't meet these rules, most of which are our
reading. It doesn't mean that the model breaks an official view.

| Profile | Judged | Relevant | Meet all own concepts | Pass |
|---|---:|---:|---:|---:|
| `IFC4_RV_1_2_MEP` | 43 | 11 | 0 | 0 |
| `IFC2X3_CV_2_0_MEP` | 40 | 12 | 0 | 0 |
| `IFC4_RV_1_2_STRUCT` | 43 | 29 | 10 | 4 |
| `IFC4_SAV` | 43 | 4 | 1 | 0 |
| `IFC4_RV_1_2_ARCH` | 43 | 17 | 13 | 5 |
| `IFC4_SPACE_BOUNDARY` | 43 | 6 | 1 | 0 |
| `IFC4_QTO` | 43 | 40 | 5 | 3 |
| `IFC4_FM_HANDOVER` | 43 | 39 | 3 | 2 |
| `IFC4X3_INFRA` | 28 | 5 | 2 | 2 |
