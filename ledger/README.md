# Checked field ledger

[select](src/lib.rt) takes the IFC bytes, the revision byte and two ordered
tables. Its [Selected](specs/Lib.antt) contract pairs 52 (`4`) with IFC4
and 51 (`3`) with IFC4X3. It requires a matching [header](../profile/README.md)
and a complete ledger for the corresponding table. Those conditions are
necessary and sufficient for the exact output. No other byte selects a table.

The lower-level [render](src/lib.rt) accepts the original IFC bytes and an ordered table
of entity names, field policies and abstract-entity flags. On success
[Ledger](specs/Lib.antt) relates a complete [binding model](../binding/specs/Lib.antt)
to the exact output bytes. Every such derivation forces the same output. A refusal
excludes every matching model. Row and field violations appear in the output.

Each line starts with `R`, then the instance ID, zero-based schema table
index, expected arity and row verdict. The low bit signals a mismatch in
the supplied field count, including any missing trailing fields. The next
bit signals instantiation of an abstract entity. A verdict of 3 reports
both issues. A verdict of 0 leaves field violations possible.

Every supplied field contributes four numbers in source order. They
give its absolute start, exclusive end, numeric
policy byte and [verdict](../assessment/README.md). A field beyond the
declared arity has policy 255. Every number has one leading space and
canonical unsigned decimal digits. One LF ends each line.

For example, run the [ratio fixture](../tests/examples/ratio.ifc) against
the compiled IFC4 table.

```sh
{ printf '4\n'; cat tests/examples/ratio.ifc; } | bazel-bin/bindingcli/bindingcli
```

```text
R 15065 475 4 0 89 105 48 0 106 107 49 0 108 135 49 3 136 137 49 0
```

The row verdict is 0. The third field spans bytes [108, 135) and uses
policy byte 49. Its field verdict of 3 records the nonpositive wrapped
ratio. Byte offsets exclude the selector line. The CLI supplies the two tables in
the documented order. Generation of their contents from EXPRESS, request
framing and operating system I/O remain outside the theorem.
