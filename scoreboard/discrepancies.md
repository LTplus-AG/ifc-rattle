# Where rattle-ifc and ifcopenshell disagree

Both validators ran on 654 open IFC files and 103 files written for this comparison, on 2026-12-28. The ifcopenshell version is 0.9.0.post1, with EXPRESS rules switched on. `run_differential.py analyze` writes this file and [`scoreboard-data.json`](scoreboard-data.json).

Many of the open files are small test fixtures of `ifc-lite`. They say little about typical project files.

## Agreement

|  | Open files | Written files |
| --- | ---: | ---: |
| Files | 654 | 103 |
| Checked by both | 634 | 103 |
| Same verdict, valid or invalid | 474 (74.76 %) | 81 (78.64 %) |
| Same verdict, without the HEADER check | 97.79 % | 79.61 % |
| Only rattle-ifc finds an error | 3 | 10 |
| Only ifcopenshell finds an error | 157 | 12 |
| Findings of both | 29644 | 74 |
| Findings of rattle-ifc only | 298 | 16 |
| Findings of ifcopenshell only | 3467 | 17 |
| WHERE verdicts of rattle-ifc | 2567172 | 618 |
| of these, different from ifcopenshell | 1019 (0.04 %) | 9 |

The written files target known weak points, so their agreement rate says nothing about normal use.

### Open files by schema

| Schema | Files | Checked by both | Same verdict | Findings of both | rattle-ifc only | ifcopenshell only |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| IFC2X3 | 88 | 81 | 87.65 % | 4701 | 192 | 2157 |
| IFC4 | 456 | 455 | 67.91 % | 24853 | 105 | 1301 |
| IFC4X1 | 3 | 0 | n/a | 0 | 0 | 0 |
| IFC4X2 | 4 | 0 | n/a | 0 | 0 | 0 |
| IFC4X3 | 103 | 98 | 95.92 % | 90 | 1 | 9 |

ifcopenshell stops with "Unsupported schema" for IFC4X1, IFC4X2, the release candidates of IFC4X3 and the schema name `IFC4X3` without `_ADD2`. Those files are not compared.

## Classes

| Class | Kinds | Findings |
| --- | ---: | ---: |
| A: Error in the published schema | 2 | 2 |
| B: Defect or limit of ifcopenshell | 9 | 335 |
| C: Known limit of rattle-ifc | 9 | 3458 |
| D: Left open by the standards | 1 | 3 |
| Unclassified | 0 | 0 |

## A: Error in the published schema

### A1: `IfcTransformer.CorrectTypeAssigned` names `IFCTRANFORMERTYPE`

The published IFC4 rule has a spelling mistake, so every transformer with a type fails. ifcopenshell applies the text. rattle-ifc has no compiled rule for it. See [E2](errata/E2-transformer-type.md).

1 finding in 0 open and 1 written files. Reproducer: [`A1-transformer-type.ifc`](reproducers/A1-transformer-type.ifc).

- `where IFCTRANSFORMER.CORRECTTYPEASSIGNED`: 1

Examples: `conformance-vectors/cases/errata/transformer-type-ifc4.ifc` #2

### A2: `IfcServiceLifeFactor.WR31` reads an attribute that the entity does not have

ifcopenshell treats the missing attribute as absent and reports a violation. rattle-ifc lists the rule as not compiled. See [E7](errata/E7-service-life-factor.md).

1 finding in 0 open and 1 written files. Reproducer: [`A2-service-life-factor.ifc`](reproducers/A2-service-life-factor.ifc).

- `where IFCSERVICELIFEFACTOR.WR31`: 1

Examples: `scoreboard/cases/errata/service-life-factor.ifc` #6


## B: Defect or limit of ifcopenshell

### B1: `:=:` compares values instead of instances

ISO 10303-11, 12.2.2 defines `:=:` as instance equality. ifcopenshell translates it to `==`, which compares the attribute values of two instances. Edge loops whose edges use separate but equal vertices pass.

42 findings in 1 open and 1 written files. Reproducer: [`B1-instance-equality.ifc`](reproducers/B1-instance-equality.ifc).

- `where IFCEDGELOOP.ISCLOSED`: 21
- `where IFCEDGELOOP.ISCONTINUOUS`: 21

Examples: `tests/models/ara3d/ISSUE_171_IfcSurfaceCurveSweptAreaSolid.ifc` #1154, `scoreboard/cases/extra/edge-loop-equal-vertices.ifc` #13

### B2: Binary floating point changes a verdict

The rule is evaluated in binary64. The file's decimal values give the opposite result: 0.1 + 0.2 < 0.30000000000000001 is true, and a cross product of size 1.E-200 is not zero.

2 findings in 0 open and 2 written files. Reproducer: [`B2-float-sum.ifc`](reproducers/B2-float-sum.ifc).

- `where IFCAXIS2PLACEMENT3D.AXISTOREFDIRPOSITION`: 1
- `where IFCASYMMETRICISHAPEPROFILEDEF.VALIDFLANGETHICKNESS`: 1

Examples: `conformance-vectors/cases/placement/nearly-parallel.ifc` #4, `conformance-vectors/cases/where-ifc4/exact-comparison-true.ifc` #1

### B3: A REAL outside the binary64 range makes the file unreadable

ISO 10303-21 sets no limit for a REAL. ifcopenshell stops with a syntax error for 1.E-400 and 1.E400.

3 findings in 1 open and 2 written files. Reproducer: [`B3-real-range.ifc`](reproducers/B3-real-range.ifc).

- `syntax`: 3

Examples: `rust/processing/tests/fixtures/c4_0_refusal_parity_7782.ifc`, `conformance-vectors/cases/schema/positive-tiny.ifc`, `scoreboard/cases/extra/positive-huge.ifc`

### B4: A value for a derived attribute is not reported

ISO 10303-21 requires `*` where a subtype derives an attribute. ifcopenshell accepts another value.

55 findings in 4 open and 1 written files. Reproducer: [`B4-derived-value.ifc`](reproducers/B4-derived-value.ifc).

- `derived EDGEEND`: 24
- `derived EDGESTART`: 24
- `derived COORDINATESPACEDIMENSION`: 3
- `derived PRECISION`: 1
- `derived TRUENORTH`: 1
- `derived WORLDCOORDINATESYSTEM`: 1
- 1 more

Examples: `packages/validate/parity/corpus/broken/subcontext-explicit-derived.ifc` #17, `packages/validate/parity/corpus/ifc4x3/broken/subcontext-explicit-derived.ifc` #17, `tests/models/ifcopenshell/advanced_brep.ifc` #105

### B5: A repeated member of a SET is not reported

A SET holds an instance once. ifcopenshell does not check this. In the reproducer it reports only that two properties have the same name.

203 findings in 3 open and 1 written files. Reproducer: [`B5-set-duplicate.ifc`](reproducers/B5-set-duplicate.ifc).

- `type`: 203

Examples: `tests/models/ara3d/ISSUE_102_M3D-CON.ifc` #101016, `tests/models/georeferencer/MiniBIM-3.1-DO_01_VORM.ifc` #203972, `tests/models/various/01_BIMcollab_Example_ARC.ifc` #280464

### B6: UNIQUE rules other than GlobalId and IfcApplication are not checked

`IfcPropertyEnumeration.UR1` is one of them. Two names that differ only in their escapes are equal after decoding.

1 finding in 0 open and 1 written files. Reproducer: [`B6-unique.ifc`](reproducers/B6-unique.ifc).

- `unique IFCPROPERTYENUMERATION.UR1`: 1

Examples: `conformance-vectors/cases/relations/unique-escaped-text.ifc`

### B7: `--rules --json` stops if a violated rule contains `%`

`json_logger.log` formats the message with `message % args`. The Python text of `RasterCodeByteStream` contains `%`, so a `TypeError` ends the run and later findings are lost. The text output is not affected.

4 findings in 0 open and 1 written files. Reproducer: [`B7-json-percent.ifc`](reproducers/B7-json-percent.ifc).

- `where IFCBLOBTEXTURE.RASTERCODEBYTESTREAM`: 1
- `where IFCPIXELTEXTURE.MINPIXELINS`: 1
- `where IFCPIXELTEXTURE.SIZEOFPIXELLIST`: 1
- `crash`: 1

Examples: `conformance-vectors/cases/where-ifc4/textures.ifc` #2

### B8: A translated rule stops with a Python exception

The exception is logged like a violated rule. In `IfcGetBasisSurface`, the EXPRESS set intersection becomes `list * list`. `IfcRationalBSplineSurfaceWithKnots.WeightValuesGreaterZero` fails with `list - int`, also for valid surfaces.

20 findings in 7 open and 2 written files. Reproducer: [`B8-rule-exception.ifc`](reproducers/B8-rule-exception.ifc).

- `where IFCRATIONALBSPLINESURFACEWITHKNOTS.WEIGHTVALUESGREATERZERO`: 13
- `where IFCGEOMETRICREPRESENTATIONCONTEXT.NORTH2D`: 4
- `where IFCSHAPEREPRESENTATION.CORRECTITEMSFORTYPE`: 2
- `where IFCCOMPOSITECURVEONSURFACE.SAMESURFACE`: 1

Examples: `packages/validate/parity/corpus/broken/placement-parallel-axes.ifc` #16, `packages/validate/parity/corpus/broken/shape-without-type.ifc` #85, `packages/validate/parity/corpus/ifc4x3/broken/placement-parallel-axes.ifc` #16

### B9: Broken exchange structure is accepted

ISO 10303-21 requires unique instance names, closed comments and the END-ISO-10303-21 token. ifcopenshell reports nothing for files that violate this.

5 findings in 2 open and 3 written files. Reproducer: [`B9-duplicate-name.ifc`](reproducers/B9-duplicate-name.ifc).

- `syntax`: 3
- `duplicate-id`: 2

Examples: `rust/export/tests/fixtures/c6_data_model_synthetic.ifc`, `rust/processing/tests/fixtures/issue_8276_two_openings_f32_identical.ifc`, `conformance-vectors/cases/step21/duplicate-instance-name.ifc`


## C: Known limit of rattle-ifc

### C1: The command-line tools take one DATA section and no complex instances

rattle-ifc rejects valid ISO 10303-21 files that use either. IFC files normally use neither.

2 findings in 0 open and 2 written files.

- `syntax`: 2

Examples: `conformance-vectors/cases/step21/complex-instance.ifc`, `conformance-vectors/cases/step21/two-data-sections.ifc`

### C2: INVERSE and UNIQUE rules are checked for IFC4 and IFC4X3 only

For the other schemas rattle-ifc reads the EXPRESS file at run time, and that path does not check these rules.

1592 findings in 31 open and 1 written files.

- `inverse STYLEDBYITEM`: 907
- `inverse CONNECTSSTRUCTURALMEMBERS`: 320
- `inverse SHAPEOFPRODUCT`: 207
- `inverse DEFINESTYPE`: 75
- `inverse PLACESOBJECT`: 64
- `inverse ISGROUPEDBY`: 7
- 4 more

Examples: `rust/export/tests/fixtures/schema_unrooted_legacy_optional.ifc` #30, `rust/geometry/tests/fixtures/issue_1155_halfspace_flyaway.ifc` #112405, `rust/processing/tests/fixtures/issue_2019_wall_two_overlapping_openings.ifc` #8

### C3: WHERE rules that the run-time compiler skips

`ifc-expwhere` compiles 280 of the 339 IFC2X3 clauses and lists the others in `K` lines.

555 findings in 13 open and 0 written files.

- `where IFCCURVESTYLE.WR11`: 251
- `where IFCSHAPEREPRESENTATION.WR24`: 206
- `where IFCPROPERTYSET.WR32`: 95
- `where IFCNAMEDUNIT.WR1`: 2
- `where IFCDERIVEDUNIT.WR1`: 1

Examples: `packages/georef-check/fixtures/clean-ifc2x3-epset.ifc` #19, `packages/georef-check/fixtures/ifc2x3-site-only.ifc` #18, `tests/models/ara3d/ISSUE_034_HouseZ.ifc` #27829

### C4: One malformed instance stops the WHERE check of the whole file

`ifc-where` and `ifc-expwhere` refuse a file in which an instance has the wrong number of attributes. The other checks still report that instance, but all WHERE violations in the file are missing.

93 findings in 6 open and 0 written files.

- `where IFCARBITRARYCLOSEDPROFILEDEF.WR1`: 38
- `where IFCSWEPTSURFACE.SWEPTCURVETYPE`: 38
- `where IFCDIRECTION.MAGNITUDEGREATERZERO`: 10
- `where IFCSHAPEREPRESENTATION.CORRECTITEMSFORTYPE`: 2
- `where IFCSPATIALSTRUCTUREELEMENT.WR41`: 2
- `mandatory COMPOSITIONTYPE`: 1
- 2 more

Examples: `packages/georef-check/fixtures/mixed-families-double.ifc` #301, `packages/georef-check/fixtures/mixed-families-zero-offset.ifc` #301, `packages/ids/src/__corpus__/buildingsmart-ids/partof/fail-the_container_predefined_type_must_match_exactly_1_2.ifc` #2

### C5: rattle-ifc answers UNKNOWN

A rule on an attribute with an invalid `*`, or one that compares instance values in depth, has no verdict in rattle-ifc. UNKNOWN is not a violation.

961 findings in 5 open and 0 written files.

- `where IFCSTRUCTURALCURVEACTION.HASOBJECTTYPE`: 481
- `where IFCSTRUCTURALSURFACEACTION.HASOBJECTTYPE`: 477
- `where IFCSHAPEREPRESENTATION.CORRECTITEMSFORTYPE`: 1
- `where IFCSTRUCTURALANALYSISMODEL.HASOBJECTTYPE`: 1
- `where IFCSTRUCTURALLOADGROUP.HASOBJECTTYPE`: 1

Examples: `tests/models/ifcopenshell/single-circle-compcurve.ifc` #21, `tests/models/structural/analysis-models/building_01.ifc` #1016, `tests/models/structural/analysis-models/building_02.ifc` #10010

### C6: HEADER attributes are not checked

ISO 10303-21 requires, for example, a non-empty author list, and all three of FILE_DESCRIPTION, FILE_NAME and FILE_SCHEMA. rattle-ifc reads the header only to find the schema.

227 findings in 226 open and 1 written files.

- `header`: 224
- `crash`: 3

Examples: `packages/ids/src/__corpus__/buildingsmart-ids/attribute/fail-a_prohibited_facet_returns_the_opposite_of_a_required_facet.ifc`, `packages/ids/src/__corpus__/buildingsmart-ids/attribute/fail-an_optional_attribute_fails_if_empty.ifc`, `packages/ids/src/__corpus__/buildingsmart-ids/attribute/fail-attributes_are_not_inherited_by_the_occurrence.ifc`

### C7: Nothing is checked after a refusal

rattle-ifc stops at the first structural error. ifcopenshell continues and reports more. Both reject the file.

20 findings in 3 open and 1 written files.

- `globalid GLOBALID`: 13
- `where IFCSPATIALSTRUCTUREELEMENT.WR41`: 3
- `syntax`: 1
- `inverse REPRESENTATIONMAP`: 1
- `unknown-entity`: 1
- `mandatory LOCATION`: 1

Examples: `rust/export/tests/fixtures/c6_data_model_synthetic.ifc`, `rust/processing/tests/fixtures/f2_omitted_type_record_8341.ifc` #100, `rust/processing/tests/fixtures/issue_8276_two_openings_f32_identical.ifc` #1

### C8: The contents of string escapes are not checked

ISO 10303-21 forbids a single backslash and lower-case digits in `\X2\`. ifcopenshell rejects the first and warns about the second. `ifc-certify` accepts both.

3 findings in 0 open and 2 written files.

- `syntax`: 1
- `other LOWERCASE HEXADECIMAL CHARACTER 'C' FOUND . IT IS RECOMMENDED TO USE UPPERCASE F`: 1
- `other LOWERCASE HEXADECIMAL CHARACTER 'F' FOUND . IT IS RECOMMENDED TO USE UPPERCASE F`: 1

Examples: `scoreboard/cases/ambiguous/backslash-single.ifc`, `scoreboard/cases/ambiguous/x2-lowercase-hex.ifc` #1

### C9: Most rules of defined types are not checked inside a SELECT

`IFCPOSITIVELENGTHMEASURE(0.)` as a property value violates `IfcPositiveLengthMeasure.WR1`, but rattle-ifc reports only `IfcPositiveRatioMeasure` there. Direct attributes are checked. rattle-ifc also has no check for rules such as `IfcCompoundPlaneAngleMeasure.MicrosecondsInRange`. File: [`positive-length-in-select.ifc`](cases/extra/positive-length-in-select.ifc).

5 findings in 2 open and 1 written files.

- `type-where IFCPOSITIVELENGTHMEASURE.WR1`: 4
- `type-where IFCCOMPOUNDPLANEANGLEMEASURE.MICROSECONDSINRANGE`: 1

Examples: `packages/georef-check/fixtures/site-contradicts-conversion.ifc` #14, `tests/models/various/01_BIMcollab_Example_ARC.ifc` #46, `scoreboard/cases/extra/positive-length-in-select.ifc` #1


## D: Left open by the standards

### D1: Placement cycles

No formal rule in the IFC schemas forbids an `IfcLocalPlacement` that is relative to itself. rattle-ifc reports it, because such a placement has no position. ifcopenshell does not.

3 findings in 0 open and 2 written files.

- `placement-cycle IFCLOCALPLACEMENT.PLACEMENTRELTO`: 3

Examples: `conformance-vectors/cases/placement/self-cycle.ifc` #10, `scoreboard/cases/extra/two-cycle.ifc` #10


## Cost

CPU seconds, one run per file, for the files that both tools checked to the end.

| File size | Files | rattle-ifc | ifcopenshell | Ratio of the sums | Median ratio | rattle-ifc slower |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 614 | 1405.03 | 3493.59 | 2.49 | 216.99 | 14 |
| below 10 kB | 512 | 16.49 | 2637.16 | 159.9 | 223.88 | 0 |
| 10 kB to 100 kB | 54 | 2.77 | 265.55 | 95.85 | 171.64 | 0 |
| 100 kB to 1 MB | 23 | 7.54 | 141.16 | 18.72 | 46.65 | 0 |
| 1 MB to 10 MB | 19 | 296.66 | 212.83 | 0.72 | 1.38 | 8 |
| 10 MB and more | 6 | 1081.56 | 236.89 | 0.22 | 0.22 | 6 |

A ratio above 1 means that rattle-ifc needs less CPU time. Two things explain the numbers:

- ifcopenshell spends a few seconds per run on starting Python and loading the rules. For small files that is nearly all of its time.
- The time of `ifc-where` and `ifc-expwhere` grows faster than the file size. For most files above 3 MB, rattle-ifc is slower.

The table leaves out 9 files, for which at least one program ran into the time limit:

| File | MB | Limit | rattle-ifc | ifcopenshell |
| --- | ---: | ---: | ---: | ---: |
| `tests/models/ara3d/ISSUE_102_M3D-CON-CD.ifc` | 26.9 | 120 s | ifc-expwhere stopped | stopped |
| `tests/models/ara3d/S_Office_Integrated Design Archi.ifc` | 31.1 | 120 s | ifc-expwhere stopped | stopped |
| `tests/models/buildingsmart/Viadotto_Acerno.ifc` | 33.0 | 120 s | ifc-where stopped | stopped |
| `tests/models/ara3d/advanced_model.ifc` | 35.3 | 120 s | ifc-certify, ifc-expwhere stopped | stopped |
| `tests/models/ara3d/schependomlaan.ifc` | 49.3 | 120 s | ifc-expwhere stopped | stopped |
| `tests/models/ara3d/ISSUE_068_ARK_NUS_skolebygg.ifc` | 56.4 | 120 s | ifc-certify, ifc-expwhere stopped | stopped |
| `tests/models/ara3d/ISSUE_098_R8_F1_MAB_AR_M3_XX_XXX_MO_7000.IFC` | 71.7 | 120 s | ifc-certify, ifc-expwhere stopped | stopped |
| `tests/models/ara3d/ISSUE_053_20181220Holter_Tower_10.ifc` | 177.5 | 120 s | ifc-certify, ifc-where stopped | stopped |
| `tests/models/various/O-S1-BWK-BIM architectural - BIM bouwkundig.ifc` | 342.7 | 120 s | ifc-expwhere stopped | stopped |

Median of 5 runs, two programs at a time:

| File | rattle-ifc CPU s | ifcopenshell CPU s | Ratio | rattle-ifc peak MiB | ifcopenshell peak MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| `AC20-FZK-Haus.ifc` | 2.7 | 6.0 | 2.2 | 24 | 219 |
| `duplex.ifc` | 2.16 | 4.9 | 2.3 | 24 | 142 |
| `Building-Landscaping.ifc` | 0.11 | 4.04 | 37.6 | 2 | 209 |
| `Infra-Landscaping.ifc` | 0.26 | 4.62 | 17.8 | 5 | 211 |
| `Office_A_20110811.ifc` | 7.52 | 6.53 | 0.9 | 36 | 158 |
| `rvt01.ifc` | 9.36 | 7.79 | 0.8 | 31 | 223 |

The machine was shared. The load during each run is in `runs` and `repeatedTiming` in the data file.
