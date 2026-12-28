# Source evidence for an omitted required attribute

`required::missing(file, row_index, field, keyword, slots)` returns a complete parsed table and the byte offset of the omission, or `None`. The soundness and completeness contracts use [Missing](specs/Lib.antt). A witness requires all of the following.

- The full file parses successfully under the supported STEP profile.
- The indexed row's original keyword folds to the supplied uppercase schema keyword.
- Splitting its original argument slice gives a top-level field at the supplied position. Its span, excluding adjacent trivia, consists of exactly one byte, `$`.
- The same position in the supplied exchange layout has code `0` for a required explicit attribute.

Both indices and the returned file offset are zero-based. Row index means source order, independent of the instance number. A dollar sign in a string, comment or nested list does not qualify. A successful witness makes no claim about the other attributes or the origin of the layout. The caller must establish the schema selection and flattened layout. A separate [layout check](../layout/README.md) handles overall arity.

The `//requiredcli:requiredcli` adapter accepts a single ASCII header `ROW FIELD KEYWORD SLOTS` followed by LF, then the original file. The indices are unsigned decimal 32-bit integers and the layout uses `012` codes. On a witness it writes the decimal offset and LF with status 0. No witness or malformed input gives status 1 and empty stdout. The header and operating-system I/O are outside the theorem.
