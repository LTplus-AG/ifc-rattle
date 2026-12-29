# Reproducers

Small files for the differences of class A and B in [`discrepancies.md`](../discrepancies.md), for ifcopenshell 0.9.0.post1.

| File | Shows |
| --- | --- |
| [`A1-transformer-type.ifc`](A1-transformer-type.ifc) | `IfcTransformer.CorrectTypeAssigned` names `IFCTRANFORMERTYPE` |
| [`A2-service-life-factor.ifc`](A2-service-life-factor.ifc) | `IfcServiceLifeFactor.WR31` reads an attribute that the entity does not have |
| [`B1-instance-equality.ifc`](B1-instance-equality.ifc) | `:=:` compares values instead of instances |
| [`B2-float-sum.ifc`](B2-float-sum.ifc) | Binary floating point changes a verdict |
| [`B2-float-underflow.ifc`](B2-float-underflow.ifc) | Binary floating point changes a verdict |
| [`B3-real-range.ifc`](B3-real-range.ifc) | A REAL outside the binary64 range makes the file unreadable |
| [`B3-real-range-large.ifc`](B3-real-range-large.ifc) | A REAL outside the binary64 range makes the file unreadable |
| [`B4-derived-value.ifc`](B4-derived-value.ifc) | A value for a derived attribute is not reported |
| [`B5-set-duplicate.ifc`](B5-set-duplicate.ifc) | A repeated member of a SET or LIST OF UNIQUE is not reported |
| [`B6-unique.ifc`](B6-unique.ifc) | UNIQUE rules other than GlobalId and IfcApplication are not checked |
| [`B7-json-percent.ifc`](B7-json-percent.ifc) | `--rules --json` stops if a violated rule contains `%` |
| [`B8-rule-exception.ifc`](B8-rule-exception.ifc) | A translated rule stops with a Python exception |
| [`B8-rational-weights.ifc`](B8-rational-weights.ifc) | A translated rule stops with a Python exception |
| [`B9-duplicate-name.ifc`](B9-duplicate-name.ifc) | Broken exchange structure is accepted |
| [`B9-missing-end.ifc`](B9-missing-end.ifc) | Broken exchange structure is accepted |
| [`B9-unterminated-comment.ifc`](B9-unterminated-comment.ifc) | Broken exchange structure is accepted |
| [`B10-lone-surrogate.ifc`](B10-lone-surrogate.ifc) | A string with an impossible character is accepted |

Run one with:

```sh
python -m ifcopenshell.validate --rules B1-instance-equality.ifc
```

B7 also needs `--json`. For B1, B4, B6, B9 and B10 the defect is that ifcopenshell reports no issue. For B5 it reports the equal names but not the repeated instance.

`crafted_cases.py` copies these files from `cases/` and `conformance-vectors/cases/`.
