# What the proof establishes

The [whole-file parser](../parser/src/lib.rt) composes three verified
libraries. Its result is a vector of record spans and an optional error
offset. A successful parse supplies evidence for a single-section
IFC-SPF syntax profile. This profile excludes some valid IFC constructs
and accepts some syntax outside IFC.

## Scanner

The [scanner](../scanner/src/lib.rt) works directly on a DATA body.
Its independent [AnTT predicates](../scanner/specs/Grammar.antt) describe byte
ranges. The intended language is the [strict DATA body profile](grammar.md).
The correspondence between the written grammar and the predicates is a
human review obligation.

### Reading the contracts

Call `next(bytes, pos)` at zero, then at the end of the previous successful
record. The sole precondition is `pos ≤ length bytes`. The library is
`#![total]` on x86-64 Linux. The contracts require each call to terminate
without panic, including on arbitrary bytes, under Rattle's assumptions.

| Result | Checked claim |
| --- | --- |
| `Ok(Some((id, k, h, start, end)))` | `pos ≤ start < k < h < end ≤ length bytes`. Only trivia occupies the gap before the record. A witness for `Record` covers the entire interval, including the ID, keyword, argument group and terminator. |
| `Ok(None)` | Every remaining byte belongs to whitespace or a closed comment. Consequently reporting end of input cannot silently hide a nontrivial suffix. |
| `Err(start)` | `pos ≤ start < length bytes`. Every skipped byte belongs to trivia. At `start` there is neither whitespace nor a complete comment. A `Refusal` identifies a specific obstruction, and no record can start there. |

A successful step has strictly positive length. The CLI's
[loop invariant](../cli/proofs/Invariants.antt) carries a proof of
`Prefix` from byte zero. Each [inductive step](../cli/proofs/Lib.antt)
appends the exact record certified by `next`, including its leading trivia.
The cursor cannot jump past an intervening record. Order and duplicates
matter. No map keyed by ID is involved.

### How to audit a successful record

1. `Digits` reads the actual input bytes. Each constructor multiplies the
   preceding mathematical value by ten and adds the next digit. `extend`
   proves the result of the checked machine operation against unbounded
   arithmetic. At least one digit and an explicit unsigned 32-bit limit are
   required in `Record`.
2. `Key` requires an ASCII letter, followed by zero or more allowed bytes.
   `Trivia` accounts for every gap. `Clear` excludes an earlier comment end.
3. `Inside` accounts for the group by positive nesting depth. A quote or
   comment advances only as a complete unit. `Text` requires paired internal
   apostrophes. A plain step excludes punctuation that could hide a boundary.
4. The group closes at depth one. Further trivia and the final semicolon
   complete the record. See the [loop measures](../scanner/proofs/Invariants.antt)
   and [proofs of preservation](../scanner/proofs/Lib.antt).

### Why a valid next record cannot be refused

The `complete` clause of `next` quantifies over **any** leading `Trivia`
and `Record` derivation at the cursor. It forces exactly the corresponding
success result. The `exhausted` clause forces `Ok(None)` for an all-trivia
suffix. Together with the forward contracts these give both directions at
each step, even for ambiguous-looking input. For example, treating `#123`
as `#1` followed by a missing equals sign cannot justify a refusal.

- [Numbers](../scanner/specs/Numbers.antt) proves that maximal digit runs
  agree on both endpoint and mathematical value. Overflow cannot become
  valid again. Keyword endpoints also agree.
- [Spacing](../scanner/specs/Spacing.antt) compares two trivia derivations
  in input order. A closed comment has exactly one first closing delimiter.
- [Strings](../scanner/specs/Strings.antt) rules out crossing an unpaired
  closing apostrophe. [Groups](../scanner/specs/Groups.antt) compares
  forward walks by cursor and depth. Final and blocked states admit no
  further step.
- [Records](../scanner/specs/Records.antt) aligns each delimiter and
  proves `excludes_record` and `record_unique`. The
  [public proofs](../scanner/proofs/Lib.antt) apply these results to the
  executable branches of `record` and `next`.

## Whole-file proof

| Layer | Success evidence | Refusal evidence |
| --- | --- | --- |
| [Envelope](../envelope/specs/Grammar.antt) | Marker bytes, validated header fields, one candidate DATA interval, ordered bounds and physical trailer | Failed marker, malformed header, suffix mismatch or crossed bounds |
| [Arguments](../values/specs/Grammar.antt) | Recursive grammar over the exact slice, including leading and trailing trivia, with 127 available descents after the outer opening | An invalid token, missing delimiter, malformed nested item, depth exhaustion or trailing nontrivia |
| [File](../parser/specs/Lib.antt) | A `Table` starting empty at body byte zero and covering the body through trailing trivia | Empty output and `NoEnvelope` at zero, or a proven prefix and a scanner or argument refusal at the next nontrivia position |

The [loop invariant](../parser/proofs/Invariants.antt) relates the live
vector to every record consumed so far. Each [push](../parser/proofs/Lib.antt)
appends exactly one row with the parsed ID and four offsets translated by
the DATA base. `Args` checks the bytes from the end of that keyword up to
the record semicolon. This preserves order, gaps, duplicates and absolute
coordinates on both success and prefix return. Refusal witnesses are proof
terms. The executable exposes the offset.

### Why the result is exact

For every input the parser produces a `File` derivation. Conversely, for
**any** derivation `File bytes rows status`, its `complete` clause forces
exactly those rows and that status. The second direction also covers malformed
files, where two different prefix lengths or error offsets would be observable.

1. [Number](../values/specs/Numbers.antt), [scalar](../values/specs/Scalars.antt)
   and [list](../values/specs/Lists.antt) proofs exclude an argument refusal
   for any accepted derivation. The depth budget is part of the predicate.
2. [Envelope determinism](../envelope/specs/Determinism.antt) fixes both
   ends of the DATA interval and excludes a simultaneous refusal. In
   particular, a header field name cannot consume the closing marker.
3. [Outcome uniqueness](../parser/proofs/Files.antt) reads a table as a
   forward sequence of records. Two such walks must agree on trivia, the
   next record and its arguments, or the terminal event. The
   [file theorem](../parser/proofs/Lib.antt) combines this with envelope
   determinism. The [slice lemmas](../parser/proofs/Slices.antt) show that
   absolute offsets recover the exact validated argument bytes.
4. The [wire grammar](../wire/specs/Lib.antt) specifies canonical decimal
   fields, spaces, record order, newlines and the optional error line.
   [Encoder uniqueness](../wire/proofs/Lib.antt) and the parser contract
   imply that the total [trace function](../parse/src/main.rt) produces
   exactly those bytes.

## Optional reference integrity

The [graph contract](../graph/src/lib.rt) checks four outcomes in both
directions against the [graph predicates](../graph/specs/Lib.antt).
Syntax errors take precedence over duplicates, which take precedence
over dangling references.

* The [index](../ids/specs/Lib.antt) is a sorted permutation of the DATA
  IDs, preserving multiplicities. Any two such indices agree. Exit 2
  carries proof of two adjacent entries with the same ID in that index.
* [Coverage](../refs/specs/Coverage.antt) constructs a reference walk from
  every accepted argument derivation, including nested lists, strings,
  comments and typed values. The [collector](../refs/src/lib.rt) must
  return the ordered occurrences in that walk. An internal inability to
  scan a valid argument cannot justify a dangling-reference report.
* Exit 3 witnesses a particular row and occurrence whose ID is absent from
  the declaration index. Exit 0 requires a valid file, strictly increasing
  sorted IDs and a declared target for every occurrence. The witnesses
  are proof terms. The [audit CLI](../audit/src/main.rt) exposes only the
  status, with an additional code 4 for input failure.

## Typed geometry projection

[The model contract](../model/specs/Lib.antt) requires the original rows
and a one-to-one correspondence with nodes, preserving their order.
Geometry and link predicates apply to the whole graph. [The typed graph
guide](typed.md) explains the three supported classes, opaque rows and
the separate scope of the experimental EXPRESS adapter.

The [field splitter](../fields/src/lib.rt) proves both directions of its
span relation and covers every accepted argument group. The columns CLI
checks the slice in its total helper. Absolute offset formatting is tested.
The [segment query](../segment/src/lib.rt) proves that success implies both
the full Model and the [Segment relation](../segment/specs/Lib.antt) for
the supplied ID and index. [This guide](segments.md) covers the numeric
representation, replay checks and limits of that implication.

## Scope and trust boundary

This profile uses a single HEADER and DATA section, simple records,
32-bit unsigned IDs and a maximum of 128 nested groups. It accepts
arbitrary non-reserved header field names and syntax such as `#0`.
It does not enforce required IFC metadata, decode STEP string escapes,
evaluate arbitrary EXPRESS constraints, check target types outside the
geometry projection or interpret units and placements.

The file CLI checks reads, writes and flushes. The byte theorem covers
its pure transformation. OS streams, transport failures, the scanner
CLI's formatter and the Python JSONL adapter remain outside it. There
is no machine-checked linear work bound or physical resource guarantee.

## Rechecking and challenging the proof

See [the execution boundary](execution.md) and [exact geometry and EXPRESS](exact.md) for the scope of the additional
arithmetic, conformance, source witness and placement proofs.

Use the [setup instructions](../README.md). Build the library and the linked
executable normally. No project target lists unproved modules, extra axioms
or foreign code. The pinned upstream standard library, compiler, proof
checker, caches and machine model remain subject to the
[Rattle threat model](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/THREAT_MODEL.md).
Stack and heap exhaustion can still abort a verified program.

```sh
bazel build //cli //parse //audit //objects //columns //segments \
  //exactcli //bigcli //decimalcli //framecli //layoutcli //conformcli \
  //aggcli //requiredcli //positivecli //negativecli //projectcli //logiccli //scalecli //composecli //bindingcli \
  //expcli //relcli //typecli //wherecli //placecli //certifycli //strcli \
  //certify:certify.dev //stepstr:stepstr.dev \
  //expschema/... //inverses:inverses.dev //uniqueness:uniqueness.dev //reftypes:reftypes.dev //wherevm:wherevm.dev //placement:placement.dev \
  //wr11:wr11.dev //sources:sources.dev //roles:roles.dev //chain:chain.dev \
  //profile:profile.dev //dispatch:dispatch.dev //binding:binding.dev //ledger:ledger.dev //globalid:globalid.dev \
  //signs:signs.dev //assessment:assessment.dev //precision:precision.dev \
  //negative:negative.dev //project:project.dev //logic:logic.dev //scale:scale.dev //compose:compose.dev \
  //wide:wide.dev //precise:precise.dev //exact:exact.dev //bignat:bignat.dev \
  //decimal:decimal.dev //frame:frame.dev //layout:layout.dev //conformance:conformance.dev \
  //aggregate:aggregate.dev //required:required.dev //positive:positive.dev \
  //scanner:scanner.dev //values:values.dev //envelope:envelope.dev //parser:parser.dev \
  //wire:wire.dev //ids:ids.dev //refs:refs.dev //graph:graph.dev \
  //shape:shape.dev //kinds:kinds.dev //dimensions:dimensions.dev \
  //magnitude:magnitude.dev //model:model.dev \
  //fixed:fixed.dev //metric:metric.dev //fields:fields.dev //lookup:lookup.dev //segment:segment.dev
./scripts/check.sh
python3 tests/mutations.py --crate all
```

The [negative controls](../tests/mutations.py) work in a disposable copy.
They first require a successful baseline, then change one executable expression
per trial with the contract unchanged. A failure counts only at an expected
proof obligation, including a mismatched proof term for a mutated digit or ID.
Source compilation errors, timeouts and tactic resource limits
are inconclusive and fail the control. These trials supplement the linked
build, which is the source of the proof verdict.
