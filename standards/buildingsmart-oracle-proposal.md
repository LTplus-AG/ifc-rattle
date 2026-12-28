# Proposal: a second, independent opinion for IFC validation

To: buildingSMART Validation Service Steering Group, Technical Room, and the working group for IFC5 (IFCX)
Date: 28 December 2026
Status: draft for discussion

## Summary

The Validation Service is the reference that vendors and clients rely on. Its schema check depends on one engine, IfcOpenShell. When a verdict is
disputed, there is no second implementation that reads the same EXPRESS text independently.

We offer two open resources that could provide one:

- **rattle-ifc**, a set of IFC checks whose contracts are proved by a proof assistant.
- **ifc-conformance-vectors**, a collection of small IFC files with an expected verdict and the clause that it follows from. It is in preparation.

We propose that they run beside the service in continuous integration, **without any effect on published results**. The two would be compared, and each
difference would be read by a person. We expect such differences to reveal faults on both sides.

**The decision we ask for:** agree to a trial of three months on public or synthetic files, and name one technical contact.

## What this would give buildingSMART

1. *Early warning.* A change in a rule engine that alters a verdict shows up as a new difference before release.
2. *Schema feedback.* Compiling every rule finds mistakes that ordinary use hides. One example is a missing letter in
   `IfcTransformer.CorrectTypeAssigned`, which makes the IFC4 rule reject each correctly typed transformer
   ([draft report](errata-ifctransformertype.md)). IfcOpenShell developers had noticed it too.
3. *Clear answers in a dispute.* A verdict from rattle-ifc can be traced to a written definition of the rule and to a byte range in the file.
4. *A reusable test set.* Vendors can run the vectors in their own builds, whatever engine they use.

## What exists today

| Area | IFC4 ADD2 TC1 | IFC4.3 | Remarks |
|---|---|---|---|
| Exchange structure (ISO 10303-21) | yes | yes | includes `\S\` directives, complex instances, several `DATA` sections |
| References, unique instance names | yes | yes | a file with a broken graph is refused |
| Attribute count, mandatory and derived attributes, GlobalId form | yes | yes | |
| Declared types, `SELECT`, aggregates | yes | yes | |
| `INVERSE` cardinalities | 153 | 165 | |
| Entity `WHERE` rules | 651 of 652 | 752 of 752 | see the limits below |
| Local placement | exact | exact | rational arithmetic, no tolerance |

On the public model AC20-FZK-Haus, rattle-ifc and IfcOpenShell 0.9.0.post1 report the same 170 findings. On 129 files, most of them small and made to violate
one rule each, both list the same 251 violations of entity `WHERE` rules, with no difference in either direction. This was measured by the
authors, who had used IfcOpenShell's results during development, and one purpose of the trial is to have it repeated by someone else.

## What it does not do

We would like these limits to be known before any discussion of merit.

- It covers the schema. It does not cover the Gherkin rules for implementer agreements and informal propositions, bSDD checks, or signatures.
- One of the two global rules of IFC4 is checked. `WHERE` rules of defined types are covered only in part.
- IFC2X3 is supported for few checks.
- The proofs show that a program meets its written definition. They do not show that the definition reads the standard correctly. In our own reviews
  we found definitions that did not, and corrected them.
- The shipped translation of the 1,403 rules is made by a tested program without a proof. A verified translator exists for 1,271 of them.
- The proof tools are new, and their authors say that further faults should be expected.
- The code, proofs and reviews were produced with AI coding agents.
- The programs run on x86-64 Linux.

"Formally verified" is therefore a statement about the relation between a program and a definition. It is not a claim that the tool is always right, and we would ask that no material
describes it as more than an independent opinion.

## Proposed trial

| Phase | Weeks | Work | Result |
|---|---|---|---|
| 1. Set-up | 1 to 2 | agree on a file set and a mapping between rule names; run both engines offline | shared list of files |
| 2. Comparison | 3 to 8 | run nightly; classify each difference | public or restricted log, as you prefer |
| 3. Review | 9 to 12 | discuss the log; decide on vectors to adopt | short report with a recommendation to continue or stop |

Each difference is put into one of five classes: fault in rattle-ifc, fault in the service, ambiguity in the standard, fault in the schema, or known
difference in scope. We would publish faults in our tool with the same prominence as others. Findings that concern the
service would go to its maintainers first.

**Integration.** The programs read a file from standard input, write text lines and need no network. A job in continuous integration would start a container for each file
and compare its output with the service's result. The service itself stays unchanged.

**Data protection.** We ask for no user uploads. Public models, synthetic files and the vectors are enough. If buildingSMART later wishes to
include real submissions, the programs can run entirely inside its own infrastructure.

**Effort.** We would provide the adapter, the vectors and the first classification. From buildingSMART we would need a technical contact who can
judge differences in interpretation. We ask for no funding, endorsement or certification.

**Independence.** The vectors and the mapping should live where both sides can change them. Expected results should come from the text of the standard and carry
a reference to the clause, and not from the output of any engine, ours included.

## IFC5 (IFCX)

rattle-ifc does not support IFC5. Its data model and serialisation differ, and little of the ISO 10303-21 work carries over. Two experiences may still
be useful to the working group while the specification is open:

- **Constraints should name types by reference and not by string.** `TYPEOF` compares strings, so a misspelt type name is legal and silently makes a
  rule false. A constraint language in which unknown names are errors removes this class of fault.
- **Vectors can precede tools.** A small file with an expected verdict for each constraint, published with the draft, tests the text of the
  specification before implementations diverge.

We would be glad to contribute such vectors for a part that the group chooses.

## Open points on our side

- The repository needs a licence before anybody can use it. We intend an open source licence.
- The vectors are not published yet.
- The larger comparison with IfcOpenShell on open models is still running. We will share the results whatever they show.

## Next step

A call of 45 minutes with one person from the Validation Service and one from the Technical Room would be enough to agree on the
file set, or to tell us that this is not useful.
