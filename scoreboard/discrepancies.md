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
| Only rattle-ifc finds an error | 4 | 13 |
| Only ifcopenshell finds an error | 156 | 9 |
| Findings of both | 29994 | 77 |
| Findings of rattle-ifc only | 299 | 19 |
| Findings of ifcopenshell only | 3117 | 13 |
| WHERE verdicts of rattle-ifc | 2670415 | 621 |
| of these, different from ifcopenshell | 1019 (0.04 %) | 9 |

The written files target known weak points, so their agreement rate says nothing about normal use.

### Open files by schema

| Schema | Files | Checked by both | Same verdict | Findings of both | rattle-ifc only | ifcopenshell only |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| IFC2X3 | 88 | 81 | 87.65 % | 5051 | 193 | 1807 |
| IFC4 | 456 | 455 | 67.91 % | 24853 | 105 | 1301 |
| IFC4X1 | 3 | 0 | n/a | 0 | 0 | 0 |
| IFC4X2 | 4 | 0 | n/a | 0 | 0 | 0 |
| IFC4X3 | 103 | 98 | 95.92 % | 90 | 1 | 9 |

ifcopenshell stops with "Unsupported schema" for IFC4X1, IFC4X2, the release candidates of IFC4X3 and the schema name `IFC4X3` without `_ADD2`. Those files are not compared.

## Classes

| Class | Kinds | Findings |
| --- | ---: | ---: |
| A: Error in the published schema | 2 | 2 |
| B: Defect or limit of ifcopenshell | 10 | 337 |
| C: Known limit of rattle-ifc | 8 | 3104 |
| D: Left open by the standards | 2 | 5 |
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

ISO 10303-11, 12.2.2 defines `:=:` as instance equality. ifcopenshell translates it to `==`, which compares the attribute values of two instances. Edge loops whose edges use separate but equal vertices pass. This is fixed upstream by [pull request 10561](https://github.com/IfcOpenShell/IfcOpenShell/pull/10561), merged on 2026-12-26, which came after 0.9.0.post1.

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

### B5: A repeated member of a SET or LIST OF UNIQUE is not reported

Both hold an instance once. ifcopenshell does not check this. Three public models have 202 such attributes, and 56 of these are a `LIST OF UNIQUE` (`IfcPolyLoop.Polygon`). It is still open on branch `v0.9.0` at `2c3c7dd9`. In the reproducer it reports only that two properties have the same name.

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

### B10: A string with an impossible character is accepted

A lone surrogate in `\X2\`, or a raw byte that is neither ASCII nor UTF-8, stands for no character in any edition of ISO 10303-21. ifcopenshell reports nothing, `ifc-certify` does.

2 findings in 1 open and 1 written files. Reproducer: [`B10-lone-surrogate.ifc`](reproducers/B10-lone-surrogate.ifc).

- `string-escape`: 2

Examples: `rust/export/tests/fixtures/schema_typed_properties_latin1.ifc` #3, `scoreboard/cases/ambiguous/x2-lone-surrogate.ifc` #1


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

`ifc-expwhere` compiles 316 of the 339 IFC2X3 clauses and lists the others in `K` lines.

208 findings in 8 open and 0 written files.

- `where IFCSHAPEREPRESENTATION.WR24`: 206
- `where IFCNAMEDUNIT.WR1`: 2

Examples: `packages/georef-check/fixtures/clean-ifc2x3-epset.ifc` #19, `packages/georef-check/fixtures/ifc2x3-site-only.ifc` #18, `tests/models/ifcopenshell/faceted_brep_csg.ifc` #28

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

### C9: Some rules of defined types are not checked

rattle-ifc checks the numeric ranges of defined types, also inside a SELECT. It has no check for other rules, such as `IfcCompoundPlaneAngleMeasure.MicrosecondsInRange` or the permitted strings of `IfcBoxAlignment`.

1 finding in 1 open and 0 written files.

- `type-where IFCCOMPOUNDPLANEANGLEMEASURE.MICROSECONDSINRANGE`: 1

Examples: `packages/georef-check/fixtures/site-contradicts-conversion.ifc` #14


## D: Left open by the standards

### D1: Placement cycles

No formal rule in the IFC schemas forbids an `IfcLocalPlacement` that is relative to itself. rattle-ifc reports it, because such a placement has no position. ifcopenshell does not.

3 findings in 0 open and 2 written files.

- `placement-cycle IFCLOCALPLACEMENT.PLACEMENTRELTO`: 3

Examples: `conformance-vectors/cases/placement/self-cycle.ifc` #10, `scoreboard/cases/extra/two-cycle.ifc` #10

### D2: Raw UTF-8 and line breaks in strings

ISO 10303-21:2016 allows UTF-8 in strings, and earlier editions do not. Most IFC files declare the implementation level 2;1, which is older than that. rattle-ifc accepts printable ASCII only, so it also reports a line break. ifcopenshell accepts both.

2 findings in 0 open and 2 written files.

- `string-escape`: 2

Examples: `scoreboard/cases/ambiguous/raw-utf8.ifc` #1, `scoreboard/cases/ambiguous/string-newline.ifc` #1


## Limits closed since the previous run

- **C8**: `ifc-certify` now checks the contents of string escapes. It reports each broken string as an `X` line.
- **C9**: `ifc-type` and `ifc-exptype` now check numeric ranges inside a SELECT, such as `IFCPOSITIVELENGTHMEASURE(0.)` as a property value. Rules that are no numeric range stay open, see C9 above.


## Cost

Since v0.3.0 the program `ifc-certify` in these tables is called `ifc-schema-check`. CPU seconds, one run per file, for the files that both tools checked to the end. The ifcopenshell times are those of the previous run, and only rattle-ifc ran again.

| File size | Files | rattle-ifc before | rattle-ifc now | ifcopenshell | Ratio before | Ratio now | Median ratio before | Median ratio now | rattle-ifc slower |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 614 | 1405.03 | 35.17 | 3493.59 | 2.49 | 99.32 | 216.99 | 376.92 | 0 |
| below 10 kB | 512 | 16.49 | 8.87 | 2637.16 | 159.9 | 297.43 | 223.88 | 391.97 | 0 |
| 10 kB to 100 kB | 54 | 2.77 | 1.65 | 265.55 | 95.85 | 160.75 | 171.64 | 300.74 | 0 |
| 100 kB to 1 MB | 23 | 7.54 | 1.52 | 141.16 | 18.72 | 92.87 | 46.65 | 123.01 | 0 |
| 1 MB to 10 MB | 19 | 296.66 | 9.09 | 212.83 | 0.72 | 23.4 | 1.38 | 32.07 | 0 |
| 10 MB and more | 6 | 1081.56 | 14.04 | 236.89 | 0.22 | 16.87 | 0.22 | 13.97 | 0 |

A ratio above 1 means that rattle-ifc needs less CPU time. The first ratio divides the sums of all files in the row.

- ifcopenshell spends a few seconds per run on starting Python and loading the rules. For small files that is nearly all of its time.
- `ifc-where` and `ifc-expwhere` took quadratic time in the previous run. They now find instances and references through a table.
- The machine was also less busy in this run. `ifc-exptype`, whose algorithm did not change, needed 85.1 s before and 47.0 s now for the same files, a factor of 1.81. That part of the change in the ratios is not an improvement of rattle-ifc.

The table leaves out 9 files, for which at least one program ran into the time limit in this run. rattle-ifc finishes 7 of them, ifcopenshell 0. Programs of rattle-ifc that still stop: `ifc-certify` on 2.

| File | MB | Limit | rattle-ifc before | rattle-ifc now | ifcopenshell |
| --- | ---: | ---: | ---: | ---: | ---: |
| `tests/models/ara3d/ISSUE_102_M3D-CON-CD.ifc` | 26.9 | 120 s | ifc-expwhere stopped | finished, 1.9 s CPU | stopped |
| `tests/models/ara3d/S_Office_Integrated Design Archi.ifc` | 31.1 | 120 s | ifc-expwhere stopped | finished, 2.1 s CPU | stopped |
| `tests/models/buildingsmart/Viadotto_Acerno.ifc` | 33.0 | 120 s | ifc-where stopped | finished, 8.8 s CPU | stopped |
| `tests/models/ara3d/advanced_model.ifc` | 35.3 | 120 s | ifc-certify, ifc-expwhere stopped | finished, 57.8 s CPU | stopped |
| `tests/models/ara3d/schependomlaan.ifc` | 49.3 | 120 s | ifc-expwhere stopped | finished, 4.8 s CPU | stopped |
| `tests/models/ara3d/ISSUE_068_ARK_NUS_skolebygg.ifc` | 56.4 | 120 s | ifc-certify, ifc-expwhere stopped | finished, 114.4 s CPU | stopped |
| `tests/models/ara3d/ISSUE_098_R8_F1_MAB_AR_M3_XX_XXX_MO_7000.IFC` | 71.7 | 120 s | ifc-certify, ifc-expwhere stopped | ifc-certify stopped | stopped |
| `tests/models/ara3d/ISSUE_053_20181220Holter_Tower_10.ifc` | 177.5 | 120 s | ifc-certify, ifc-where stopped | ifc-certify stopped | stopped |
| `tests/models/various/O-S1-BWK-BIM architectural - BIM bouwkundig.ifc` | 342.7 | 120 s | ifc-expwhere stopped | finished, 58.6 s CPU | stopped |

Median of 5 runs, two programs at a time:

| File | rattle-ifc before, CPU s | rattle-ifc now, CPU s | ifcopenshell CPU s | Ratio before | Ratio now | rattle-ifc peak MiB | ifcopenshell peak MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `AC20-FZK-Haus.ifc` | 2.7 | 0.62 | 6.0 | 2.2 | 9.7 | 24 | 219 |
| `duplex.ifc` | 2.16 | 0.35 | 4.9 | 2.3 | 14.1 | 24 | 142 |
| `Building-Landscaping.ifc` | 0.11 | 0.13 | 4.04 | 37.6 | 31.9 | 3 | 209 |
| `Infra-Landscaping.ifc` | 0.26 | 0.26 | 4.62 | 17.8 | 17.6 | 5 | 211 |
| `Office_A_20110811.ifc` | 7.52 | 0.44 | 6.53 | 0.9 | 14.9 | 36 | 158 |
| `rvt01.ifc` | 9.36 | 0.88 | 7.79 | 0.8 | 8.8 | 31 | 223 |

The machine was shared. The load during each run is in `runs` and `repeatedTiming` in the data file.
