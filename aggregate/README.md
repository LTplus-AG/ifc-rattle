# Aggregate bounds and uniqueness

`aggregate::valid(lo, hi, unique, classes)` checks a closed size interval. If `unique` is true, the original list must satisfy the standard AnTT `Nodup` predicate. The checker consumes its input vector and sorts it only when distinctness matters. The proof transfers strict order or a repeated neighbour back through the sort's permutation, so repeated classes fail even when far apart in the input. Without uniqueness each occurrence counts toward cardinality.

An upstream adapter supplies one unsigned 32-bit class per element. Within a row, equal classes must mean equal elements and unequal classes must mean unequal elements under the chosen EXPRESS comparison. Unresolved comparisons need separate handling. The checker does not establish this encoding, infer a schema bound, evaluate EXPRESS equality or enforce element types. Bounds use unsigned 32-bit integers. For an unbounded upper limit a caller may supply the maximum only when it has independently established that the actual cardinality fits.

The `//aggcli:aggcli` adapter accepts LF-terminated ASCII rows of decimal integers `minimum maximum unique [class ...]` separated by single spaces. The flag is exactly `0` or `1`. Output is `0` and LF on success or `1` and LF on a violation. A malformed row aborts the batch with exit status 2 and no output. For example, `1 5 1 1 2 4` passes and `1 5 1 1 2 1` fails. The row framing and association of numbers with parameters are outside the aggregate theorem.

Run `python3 tests/aggregate_protocol.py bazel-bin/aggcli/aggcli` for exhaustive small bounds, duplicate and malformed-row cases.
