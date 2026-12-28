# Schema errata

Errors in the rules of the published IFC schemas, found by `../audit_schemas.py` in five EXPRESS files: IFC2X3 TC1, IFC4 ADD2 TC1, IFC4X1, IFC4X2 and IFC4X3 ADD2.

Six of the seven were already reported to buildingSMART by others. The reports here add line numbers, affected versions and test files. Nothing has been posted from here.

| Report | Rule | Result for users | Upstream |
| --- | --- | --- | --- |
| [E1](E1-boolean-clipping-swept-disk.md) | `IfcBooleanClippingResult.FirstOperandType` | Correct models fail | open |
| [E2](E2-transformer-type.md) | `IfcTransformer.CorrectTypeAssigned` | Correct models fail | corrected in IFC4X3 |
| [E3](E3-layer-with-style-case.md) | `IfcPresentationLayerWithStyle.ApplicableOnlyToItems` | Correct models fail | open |
| [E4](E4-void-faces-inverted.md) | `IfcAdvancedBrepWithVoids.VoidsHaveAdvancedFaces` | Correct models fail, wrong ones pass | open |
| [E5](E5-basis-surface-loop.md) | `IfcGetBasisSurface` | Wrong models pass | corrected in IFC4X3 |
| [E6](E6-curve-segment-2d.md) | `IfcCurveDim` | None | open |
| [E7](E7-service-life-factor.md) | `IfcServiceLifeFactor.WR31` | User-defined factors fail | no report found |

The audit found no duplicate rule label and no broken INVERSE, UNIQUE or redeclared attribute in any of the five files.

Line numbers refer to the copies in `ifc-lite`. Those copies have the same declarations as the published files. Only comments, white space and, for IFC4 and IFC4X3, the schema name differ. The schema name in the quoted text is the published one.
