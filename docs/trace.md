# JSONL scanner interchange v1

Use [tools/trace.py](../tools/trace.py) to tie a scan to the exact source bytes
used by another reader. The default scanner is `dist/ifc-scan` in this repo.
Pass `--scanner bazel-bin/cli/cli` to run a local Bazel build instead.

```sh
python3 tools/trace.py body.step > body.jsonl
python3 tools/trace.py --start 1966 --end 2526517 AC20-FZK-Haus.ifc > model.jsonl
python3 tests/trace.py --scanner bazel-bin/cli/cli
```

The second command uses the offsets of the [pinned export](real-model.md).
Only use them with that exact file. Select bytes *after* `DATA;` and *before*
`ENDSEC;` yourself. The wrapper makes no attempt to locate section markers.
By default it scans the entire input, suitable for a standalone DATA body.

## Example

For the 19 bytes `DATA;#7=A();ENDSEC;` without a newline, select
`--start 5 --end 12`. The trace contains one JSON object per line.

```jsonl
{"kind":"header","format":"rattle-ifc-trace","version":1,"profile":"ifc-spf-data-v0","sha256":"bf02bcd5ec5f7f4766dd5ac5b781575494a9809086f6a40415ab29c8dc06b9a9","bytes":19,"interval":[5,12]}
{"kind":"record","id":"7","type":"A","keyword":[8,9],"record":[5,12]}
{"kind":"outcome","status":"accepted","records":1}
```

Omitting `--end` leaves the closing marker inside the interval. The header
then says `"interval":[5,19]`, the record stays the same and the final line is

```jsonl
{"kind":"outcome","status":"refused","records":1,"offset":12,"reason":"strict framing refusal"}
```

## Comparing traces

1. Require matching format, version, [grammar profile](grammar.md), SHA-256,
   byte length and interval. The lowercase hexadecimal digest covers the entire
   file exactly as read, including bytes outside the interval.
2. Compare records in emission order. Keep duplicate IDs. The ID is a decimal
   string without redundant leading zeros. The type preserves the original
   ASCII spelling. Every span is `[start,end)` in bytes from the beginning of
   the original file. The record span includes the hash and semicolon.
3. Require exactly one final outcome and check its record count. A refusal
   preserves the accepted prefix. Its absolute offset identifies the start of
   the failed record or the unexpected byte. The scanner exposes no finer
   cause. Acceptance only covers the selected bytes and their framing.

| Wrapper exit | Meaning |
| --- | --- |
| 0 | Accepted with complete trace |
| 1 | Refused with complete trace |
| 2 | Usage, file, scanner process or protocol error |

Discard output if the terminal line is missing, the process failed, or the
exit status disagrees with the outcome. The wrapper checks scanner exit,
line syntax, ordering, bounds, source IDs, keyword prefixes, terminators and
coverage of gaps by complete trivia before emitting JSON. It trusts the
scanner to decide the framing of argument groups. The Python wrapper sits
outside the Rattle proof boundary.

The wrapper holds the file and selected interval in memory, and spools the
scanner's compact text output to a temporary file until validation finishes.
