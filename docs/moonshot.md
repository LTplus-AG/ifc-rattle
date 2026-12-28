# From a verified scanner to independently checkable IFC edits

For the implemented geometry, schema and placement checks and their remaining proof obligations, see [the exact geometry guide](exact.md).

**The demonstration to aim for** is a user moving a point on one polyline in a large model. Another polyline shares that point and must stay exactly where it was. A second program checks the original file, the edited file and the requested change. It either confirms the change and its scope or points to the first conflicting record and byte range.

## What the parser establishes

The [scanner grammar](grammar.md) defines record framing. The whole-file
profile adds [physical section boundaries](../envelope/README.md) and
[bounded argument syntax](../values/README.md). The
[file uniqueness theorem](../parser/proofs/Lib.antt) gives each byte
sequence one ordered table of rows and one terminal status. On a DATA
error, the table contains the valid prefix, including duplicate IDs.
A failure to recognize the envelope yields no rows and `E 0`.

The [pure trace function](../parse/src/main.rt) connects this result to
the [wire grammar](../wire/specs/Lib.antt). Its exactness contract fixes
the bytes for every row and optional error, including decimal spelling,
field order, spaces and line feeds. Reading stdin, writing stdout and
flushing the stream remain separate I/O operations. See the
[verification notes](verification.md) for the build and trust boundary.

The optional [graph audit](../graph/specs/Lib.antt) checks the declarations
and local references of a syntactically accepted DATA body. It builds a
single declaration index, allowing forward references, and checks for
duplicates before resolving references. [Reference extraction](../refs/specs/Grammar.antt)
preserves occurrence order and shields strings and comments. The syntax
trace remains useful even when those graph checks fail. A map alone can
lose evidence because [IFC-Lite's index](https://github.com/LTplus-AG/ifc-lite/blob/8f3f0ce1288e312f7c5f45f25c56885ec9ebac4a/rust/processing/src/parallel_scan.rs)
lets the last duplicate win.

## First milestone — extend the guarantee to large inputs

Keep the exact byte trace as the reference result for streaming, parallel
and optimized implementations. Give the transport its own contract for
short reads, partial writes and error reporting. Test the distinction
between a successfully delivered refusal and a truncated response.

### Four experiments to run in parallel

| Workstream | First experiment | Gate |
| --- | --- | --- |
| Specification review | Give a reviewer only the contracts. Ask whether a scanner could skip the last valid record, truncate a keyword, or silently stop on a duplicate. Implement each wrong version against a frozen spec. | Each mutation fails its intended proof obligation. A syntax error or timeout is inconclusive. |
| Linear work | Count byte inspections, including lookahead and, in the later permissive profile, recovery, in a mathematical cost model. Charge every revisit to forward progress or a bounded credit. Include input with no records. | Derive concrete constants for `work ≤ a × input_bytes + b` for every byte string. Separately measure peak live memory and stack use. Termination alone leaves this open. |
| Streaming and parallelism | Prove that feeding `x` then `y`, with finalization only once, yields the same trace as feeding their concatenation. Split each small fixture at every byte, including within comment delimiters and doubled quotes. | Bound the size of continuation state, then prove that parallel chunk summaries compose associatively and that the actual merge preserves offsets, refusals and order. Fall back to sequential streaming if summary size cannot be bounded. |
| Independent comparisons | Compare the Rattle trace against [IFC-Lite's scanner](https://github.com/LTplus-AG/ifc-lite/blob/8f3f0ce1288e312f7c5f45f25c56885ec9ebac4a/rust/core/src/parser/scanner.rs) and a separate grammar interpreter. Start with generated cases and pinned [buildingSMART datasets](https://github.com/buildingSMART/Certification-datasets). | Record the common profile, file digests, tool revisions, counts and exclusions. Reduce every disagreement to a fixture, a reviewed profile difference or a documented open issue. Agreement is test evidence. |

Two earlier local IFC-Lite experiments are useful reading. The Verus scanner work at `3f5787c01d` leaves a file-wide work bound and the connection to production shard stitching open. The numeric reader at `0c3b7072de` separates recognition from correctly rounded conversion. Their proofs apply to their own programs. The [Rattle JSON author's correction](https://github.com/anthropics/rattle/issues/1734) shows why contract review should pay particular attention to encodings and valid spellings that a writer never emits.

## Second milestone — prove a useful query

The [local segment query](segments.md) now covers the bounded decimal case
with ordered point and coordinate provenance. The remaining work here is
full numeric coverage, reference-token offsets and the schema rules beyond
the [three-class projection](typed.md).

Start with three DATA records under an explicit IFC 4.3.2.0 profile.

```step
#1=IFCCARTESIANPOINT((0.,0.));
#2=IFCCARTESIANPOINT((3.,4.));
#3=IFCPOLYLINE((#1,#2));
```

1. **Values.** Recover nested lists, references and exact decimal values with their original byte spans. Check depth and width limits separately from syntax. Delay binary floating-point conversion until it has its own rounding contract.
2. **Schema.** Check the tiny slice of [buildingSMART's EXPRESS listing](https://standards.buildingsmart.org/IFC/RELEASE/IFC4_3/HTML/annex-a-express.html) for `IfcCartesianPoint.Coordinates`, `IfcPolyline.Points` and their dimensional constraints. Build on the graph audit by checking each resolved target’s entity type. Publish a list of supported rules. Unsupported rules keep an explicit unknown status.
3. **Query.** Prove that the ordered coordinate pairs for #3 are exactly those read from #1 and #2, with squared distance 25 in squared local units. Return the source ranges for every step. Vary record order and reference order independently, and check a mixed-dimension rejection.

The proof ends at local coordinates. Project units, placements, geometry tolerances and valid project structure each need a separate argument.

## Third milestone — check an edit made by any producer

Add `#4=IFCPOLYLINE((#2,#1));` to the example. Request a change to the second point of #3 only. A producer must allocate a fresh #5 at (6, 8), redirect just the second reference in #3, and leave #2 intact. The checker must establish squared distances 100 for #3 and 25 for #4.

The producer supplies a proposed mapping of input intervals to output intervals, inserted records and affected references. The checker independently parses both inputs and checks complete interval coverage, byte equality outside the allowed edits, ID freshness, and the requested graph change. A false mapping, a hidden extra insertion or a second redirected reference must fail. A certificate may guide the work. Checking that nothing else changed still requires reading the untouched bytes unless the checker already trusts a matching immutable index.

**Stretch goal.** Maintain checked chunk boundaries, record spans and inverse references across edits. Recompute until the lexical state and unchanged suffix agree, translating offsets by the edit length. Prove equivalence to a fresh full scan and use one whenever reuse cannot be justified. Then extend the same check to unit-aware federation and schema migration, with an explicit list of information lost during conversion.

## What earns a verification claim

Use a pinned, clean build of the linked Rattle program. Preserve the exact contract, toolchain identity, proof verdict, axioms and real execution results. Review the [upstream threat model](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL.md) for each toolchain revision. Library checks can miss whole-program obligations. Resource exhaustion remains possible. Foreign calls add assumptions and weaken executable coverage.

Keep a standalone x86-64 Linux checker with a file or pipe interface. Rust and browser builds can consume the same fixtures and submit results for checking. The [Rattle guide](https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md) explains why an FFI wrapper or a separate WebAssembly implementation needs its own assurance argument. Optimize only after the scalar reference passes its gates, starting with a SIMD delimiter search proved to return exactly the same first match.

## Evidence exchanged between implementations

Use [trace version 1](trace.md) for record comparisons. Match the whole-input
SHA-256, profile and source interval before comparing ordered events. Compare
IDs as decimal strings, original keyword bytes and absolute half-open spans.
Compare terminal outcomes explicitly. A recovering production scan and a
strict refusal can disagree by design. Preserve the first divergent offset.

For a future edit certificate, pin both file digests and the input profile.
List edits sorted by original start, with nonoverlapping half-open spans,
the expected old bytes or their SHA-256, and base64 replacement bytes.
Use one combined replacement for multiple insertions at the same position.
Reject ambiguous order and ranges outside the original file. Copy each gap
from the source verbatim, compare it against the proposed output, then check
the replacement and the final untouched suffix. Check the computed output
digest and re-scan. This establishes byte preservation only. The independent
query and reference checks above must still establish the intended edit.
