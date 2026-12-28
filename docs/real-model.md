# Optional IFC4 model check

Use the [AC20-FZK-Haus.ifc export in IFC-Lite](https://github.com/LTplus-AG/ifc-lite/blob/8f3f0ce1288e312f7c5f45f25c56885ec9ebac4a/apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc).
Run from this repository with an existing IFC-Lite checkout and your scanner
executable. The check uses only the Python standard library.

```sh
python3 tests/real_model.py \
  /path/to/ifc-lite/apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc \
  -- /path/to/scanner
```

The check requires the original 2,526,544 bytes with SHA-256
`ea6f04eaf92fac4d7ad0038bc3d2dfea4c094dd3f516ecc33c50bf1835ca108d`.
It sends bytes `[1966, 2526517)` to standard input, including the newline
after `DATA;` and the one before `ENDSEC;`. Scanner offsets are relative
to this slice.

This export has one record per physical line. The check derives the ID and
keyword from each line prefix and the record end from the final semicolon.
It compares every output line in order, including all four offsets, and
rejects omissions, extra output and nonzero exits. Expect 44,249 records,
115 distinct keywords and 2,524,551 DATA bytes. This tests framing on one
real export. It leaves header detection, argument validation and general
correctness to separate checks.


The whole-file check also supplies the unmodified export to the parser.
It requires a successful result with no error event, translates the
absolute spans back by 1,966 bytes, and compares all rows with the same
physical-line oracle. This checks the observed record coordinates. It
does not independently decode the nested values.

```sh
python3 tests/parser.py bazel-bin/parse/parse --model /path/to/AC20-FZK-Haus.ifc
```

The [integrity test](../tests/integrity.py) independently inventories this
export using its physical line layout. It finds 44,249 distinct declarations
and 68,264 reference occurrences pointing to 43,109 distinct IDs. The test
checks that each target is declared and that the checker returns zero.
Run all three checks with `IFC_MODEL=/path/to/AC20-FZK-Haus.ifc ./scripts/check.sh`.
