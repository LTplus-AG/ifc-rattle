# Launch announcement

Status: draft. **Do not post before the checklist at the end is complete.** On 28 December 2026 neither domain resolved.

## Main text (OSArch, buildingSMART forums, blog)

**An IFC validator with machine-checked proofs**

certify.ifclite.dev (also certify.ifclite.com) checks an IFC file against its schema and gives you a signed record of the result.

The checks are written in Rattle, a language in which a program comes with a contract and a proof that it meets the contract. The proofs run from the bytes of the
file to the bytes of the report. They cover the STEP syntax, references, mandatory and derived attributes, declared types, inverse cardinalities,
uniqueness, local placements in exact arithmetic, and the evaluation of 1,403 of the 1,404 entity WHERE rules of IFC4 and IFC4.3.

Some numbers:

- On AC20-FZK-Haus it reports the same 170 findings as IfcOpenShell 0.9.0.post1.
- The parser reads 102 test files at 200 MB/s. The checks that need the schema run at 53 to 85 MB/s. This was measured on a Ryzen 9 9900X3D that was also doing other work.
- An unverified Rust parser with a narrower job reaches 193 MB/s on the same files and is faster than ours on most of the large ones.
- 226 deliberately broken versions of the code all fail to verify.

What "verified" does not mean here:

- The proofs show that the program follows our written reading of the standard. That reading can be wrong. We found and fixed several mistakes of this kind, and an early contract
  was so weak that a program which rejected every file would have satisfied it.
- The proof tools are new. The programs that read the file and write the output are not covered by the proofs.
- The proofs cover how the rules are evaluated. The shipped translation of the rules from the schema is made by a tested script without a proof. A proved translator covers 1,271 of the 1,403 so far.
- It checks the schema. It does not check the buildingSMART implementer agreements, your exchange requirements, or whether the design is any good. It does not replace the buildingSMART Validation Service.
- The code, proofs and reviews were written with AI coding agents.

A result can also be `incomplete`. This means that nothing was found, but some check gave no answer. The record lists what was not checked.

One thing turned up on the way. In the published IFC4 schema, `IfcTransformer.CorrectTypeAssigned` misspells a type name, so the rule
rejects each correctly typed transformer. IfcOpenShell developers had seen it before us. It is fixed in IFC4.3.

If you have a file for which our result looks wrong, please send it or a reduced version. Those are the reports that we need most.

## Hacker News

**Title:** Show HN: An IFC (building model) validator with machine-checked proofs

**First comment:**

Buildings are exchanged as IFC files: a 1990s-style text format with a schema of about 800 entity types and 650 to 750 rules for each version. People increasingly need to know whether a file conforms, and
tools do not always agree.

This is a validator written in Rattle, with contracts proved in its proof assistant, AnTT. About 17k lines of code, 9.5k of specification and 21k of proof.

The part that may interest people here is what went wrong. Several of our first specifications were provable and nearly empty. One said, in effect, "if the checker says pass, the value
conforms", and a checker that fails everything satisfies that. Another had a disjunction with an unguarded branch, so `if true ||` in the right place made
the validator report no findings for any file, and it still verified. We now keep 226 broken variants in the test suite, and each must fail to verify.

That does not catch a specification that misreads the standard. Tests with results worked out by hand and comparison with IfcOpenShell do that, imperfectly.

The code, proofs and reviews were written with AI agents. The build is green whether a specification is strong or weak, so that part needs the closest reading.

## Lobsters

**Title:** Vacuous specifications in a verified file-format validator

**Tags:** formalmethods, show

**Text:** Notes on verifying an IFC validator from bytes to report: kinds of specification that wrong programs satisfied, the contract before and after each repair, and the mutants we keep to stop them
returning. The paper also states what stays trusted.

## Short version

We built an IFC validator whose checks are proved against a written contract, from file bytes to report. Same 170 findings as IfcOpenShell on AC20-FZK-Haus. The proofs do not
show that we read the standard correctly, so please send files where we are wrong. certify.ifclite.dev

## Checklist

- [ ] Both domains resolve and serve the current release.
- [ ] The page states what happens to uploaded files: where they are processed, how long they are kept, and who can see them. Add one sentence on this to the main text.
- [ ] The release on the site is the measured one: commit `4cf7173`, or update every number.
- [ ] The repository is public and has a licence. Add the link.
- [ ] The paper is public. Add the link to the Lobsters text.
- [ ] A receipt verifies on a second machine with the published key.
- [ ] The statement about the rule translation is still correct (`paper/tables/expwhere_note.tex`).
- [ ] The WHERE and type checks run on the site. `ifc-schema-check` alone does not include them.
- [ ] Somebody is available to answer on the day of the post.
