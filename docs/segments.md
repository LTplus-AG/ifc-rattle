# Replaying a local polyline measurement

This page describes the original six-place `S` format. The [18-place query](exact.md) covers all 1,340 AC20 segments and uses the `X` format.

Build `//segments` and `//parse` as in the [setup guide](../README.md#reproduce).
Use a polyline ID and a zero-based segment index, each in unsigned 32-bit
decimal, separated by one space and followed by LF. All offsets start
at the first byte **after** that LF.

```sh
{ printf '3 0\n'; cat tests/examples/segment.ifc; } | bazel-bin/segments/segments > answer.txt
python3 tools/replay.py tests/examples/segment.ifc 3 0 --parser bazel-bin/parse/parse < answer.txt
```

The [fixture](../tests/examples/segment.ifc) is 140 bytes. The polyline
precedes both of its targets. Its answer is

```text
S 3 0 25000000000000 1 78 80 81 83 2 108 110 111 113
```

The first three numbers are the requested ID, segment index and squared
length numerator. Divide by 10¹² to obtain 25 in squared model units.
Then each point ID is followed by two or three half-open coordinate ranges.
Both points have the same dimension. For this input, the first pair of
ranges gives `0.` and `0.` and the second gives `3.` and `4.`.

The [replayer](../tools/replay.py) takes the requested ID and index separately
from the claim. It uses the file parser's row table, reads the arguments
again in Python and recomputes the squared length with fractions. It
checks one claim and its source rows. It does not certify unrelated
geometry or bind unchanged coordinates to a particular file digest.
The [adversarial test](../tests/replay.py) adds #4 at (4.00, 3) and changes
only the second target from #2 to #4. Both distances agree. Replaying
either answer against the other file fails.

## Scope of the proof

[Query](../segment/src/lib.rt) returns rows, nodes and an answer containing
three source row indices and a numerator. Its success contract requires
both [Model](../model/specs/Lib.antt) and [Segment](../segment/specs/Lib.antt)
on the **same file bytes**. The line has the requested ID and polyline tag.
Its references at positions i and i+1 give the ordered point IDs. Each
point's row and node agree on that ID. Each axis is tied to its original
byte slice. Shape checks establish the dimensions and the exact argument
lists. Opaque entities stay in the model, outside the three-class projection.

[Fixed](../fixed/specs/Lib.antt) accepts optional signs, integers or decimals
from −1000 through 1000 with at most six fractional digits. Exponents and
extra digits, even trailing zeroes, are unsupported. The representation adds
1,000,000,000 to the signed number of millionths. A 2D point has implicit
zero Z. This common bias cancels in the [metric](../metric/specs/Lib.antt).
Each absolute difference is at most 2,000,000,000. Three squares sum to at
most 12,000,000,000,000,000,000, which fits a u64. The proof checks the
integer operations and their bounds. There is no rounding.

The query theorem is a success implication. The component proofs include
completeness for model loading, decimal conversion and the metric. There
is no separate completeness theorem for the combined query, batch enumeration
or wire encoding. The [CLI](../segments/src/main.rt) and Python replay are
tested. Model coordinates precede placements and unit conversions.

## Batch and refusals

```sh
{ printf 'ALL\n'; cat "$IFC_MODEL"; } | bazel-bin/segments/segments
```

Batch mode loads once and calls the same measurement function on every
adjacent pair in source order. The CLI uses the following statuses.

| Exit | Meaning |
| --- | --- |
| 0 | Every requested segment has an S line. An empty batch has no lines. |
| 1 | Malformed request or rejected model, including wrong target types and mixed dimensions. No answers. |
| 2 | At least one U line with the requested ID and index. Includes missing queries and unsupported coordinates. |
| 4 | I/O failure. Discard any output. |

The [pinned AC20 export](real-model.md) contains 355 polylines with 1,340
adjacent pairs. Independent enumeration and exact arithmetic give the
following breakdown.

| Segment classification | Count |
| --- | ---: |
| Eligible and returned exactly by the proved procedure | 507 |
| Eligible but missing or mismatched | 0 |
| Unsupported due to extra decimal places alone | 822 |
| Unsupported with both extra places and exponent notation across the endpoints | 11 |
| Invalid under the geometry profile | 0 |

The [independent segment tests](../tests/segments.py) count 335 supported
2D segments and 172 supported 3D segments. Counting only the first failing
axis yields 828 excess-precision and 5 exponent refusals. The table uses
[all axes of both endpoints](../tests/batch.py), so six more segments
show both causes.

For example, segment 0 of #14992 runs from #14984 to #14986. The returned
numerator 18404100000000 represents 18.4041 squared model units.
The batch exits 2. A U never supplies a numerical result. These are
observations on the pinned input, separate from the [schema findings](typed.md#reproduce-the-missing-element).
