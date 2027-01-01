# Journal outline: *Automation in Construction*

Status: outline. Results that already exist are marked **[have]**, and work that must be done before submission is marked **[need]**.

## Working title

Reproducible conformance verdicts for IFC models: exact checking, tool disagreement and signed receipts for tendering and digital permits

## Difference from the conference paper

The conference paper addresses verification researchers and is about contracts and proofs. This article addresses people who commission, exchange and
approve models. It asks what a conformance verdict is worth, when tools disagree, and how a verdict can be kept as evidence. The proofs appear in half a page. The overlap must be
declared to the editor.

## Research questions

1. **RQ1.** What kinds of schema violations occur in openly available IFC models, and how often?
2. **RQ2.** How often do validators disagree on the same file, and does the cause lie in a tool, in the standard or in the schema?
3. **RQ3.** Does floating-point evaluation of placement chains change results that matter in practice?
4. **RQ4.** What must a record of a check contain to be useful as evidence in a tender or a permit procedure?

## Abstract (draft)

Clients and authorities require IFC models that conform to the schema, but a conformance verdict depends on the tool that gives it. We examine this with validation programs that
are proved to follow a written definition of the rules, and compare them with an established validator. On one industrial model both report the same 170 findings. [need: results on the
larger corpus.] We evaluate placement chains exactly instead of in floating point, and describe a signed record that names the file, the rules
that were checked and those that were not. We also discuss a misspelt name in the published IFC4 schema that makes one rule reject correct models.

## Structure

### 1. Introduction
- A verdict as a contractual fact: what follows when a file is rejected or accepted wrongly.
- Three sources of disagreement: tool, standard, schema.
- Contributions, one for each research question.

### 2. Background and related work
- IFC as ISO 16739-1:2018 and 2024. EXPRESS rules, exchange requirements and implementer agreements, and which of them each tool checks.
- Validation tools: the buildingSMART service, IfcOpenShell, IFC-Lite. Studies of IFC quality and exchange. **[need: a systematic literature search. No journal references have been collected or verified yet.]**
- Digital permits and automated compliance checking. **[need: the same]**

### 3. Method
- 3.1 Checks and their definitions, by rule family. **[have]**
- 3.2 Corpus: selection, provenance, licences, authoring tools, schema versions, deduplication by content. **[need: finish the differential corpus]**
- 3.3 Comparison protocol: matching by rule and instance, treatment of refusals, time-outs and *unknown*. **[need: fix the protocol before looking at results]**
- 3.4 Classification of differences by two people, with agreement reported. **[need]**

### 4. Data quality in open IFC models (RQ1)
- Violations by rule family, entity, schema and authoring tool. **[need]**
- Detailed case AC20-FZK-Haus: 44,249 instances, 170 findings, of which 157 are `WHERE` violations and 140 of these one rule, `IfcShapeModel.WR11`. One systematic exporter
  habit explains most findings, so the number of findings is a poor measure of quality. **[have]**

### 5. Disagreement between validators (RQ2)
- Agreement on AC20 (170 of 170) and on 129 files, most with a planted violation: the same 251 violations of entity `WHERE` rules on both sides. **[have: `paper/data/oracle.json`]**
- Rate and causes of disagreement on the open corpus. **[need: `scoreboard/`]**
- The misspelt `IFCTRANFORMERTYPE`: two tools can both be faithful and both be unhelpful. IfcOpenShell applies the published rule and rejects correct models. Ours
  cannot compile it and gives no verdict, and so it misses a transformer that is typed as a wall. **[have]**

### 6. Exact placement (RQ3)
- Exact rational evaluation. Irrational axes are recognised with an integer certificate. **[have]**
- AC20: 126 of 127 placements are rational. In `#502` the squared norm of a direction is 1000000000000660211131501 with the integer root 10^12, which is the trace of a unit vector rounded by the
  exporter. **[have]**
- Drift of a floating-point chain against the exact result, by chain depth and distance from the origin, in millimetres. **[need. We have measured no drift, and the article must not
  suggest a practical effect until we have.]**
- If the drift is far below construction tolerance, say so. Exactness then matters for reproducible comparison and not for building.

### 7. Verdicts as evidence (RQ4)
- The `ifc-certify-receipt/v1` record: SHA-256 and size of the file, declared schema and tables used, verdict (`pass`, `fail`, `incomplete`, `unsupported`), rules checked
  and total, rules skipped, families out of scope, findings with byte ranges, and hashes of the programs and rule tables, signed with Ed25519. **[have as a design with an implementation in progress]**
- Why `incomplete` differs from `pass`, and why a receipt must name what it did not check.
- What a receipt does not show: who made the model, whether it is the current revision, whether the design is good, or whether it meets the exchange
  requirements of the project.
- Tender scenario: the client publishes the rule set, the bidder attaches a receipt, and the client recomputes it from the file.
- Permit scenario: the authority stores the receipt with the file. Key rotation, time stamps and archiving over decades.
- Legal status of such a record. **[need: a co-author or reviewer from procurement or permitting. We make no legal claim.]**

### 8. Discussion
- Implications for clients, vendors, authorities and standards bodies.
- Threats to validity: open models are not representative, IfcOpenShell was used during development, one team wrote both the definitions and the tests, and AI agents produced code, proofs and reviews.

### 9. Conclusion

## Figures and tables

| No. | Content | Source | State |
|---|---|---|---|
| F1 | Path from file to receipt | diagram | need |
| F2 | Violations by rule family and authoring tool | corpus | need |
| F3 | Causes of disagreement | classified differences | need |
| F4 | Placement drift by chain depth | experiment | need |
| T1 | Which tool checks which rule family | documentation of the tools | need |
| T2 | AC20 findings by rule | `dist/ifc-where`, `dist/ifc-schema-check` | have |
| T3 | Fields of a receipt and the question that each answers | receipt definition | have |

## Order of work

1. Finish the open corpus and fix the comparison protocol.
2. Run the drift experiment.
3. Literature search with verified references.
4. Classify differences with a second rater.
5. Find a partner from an authority or a contracting client for Section 7.
