# Scanner conformance

Run from the repository root with Python 3.9 or later. The runner uses only
the standard library.

```sh
python3 tests/conformance.py --check-fixtures
python3 tests/conformance.py -- bazel-bin/cli/cli
python3 tests/conformance.py --against ./other-scanner -- bazel-bin/cli/cli
```

The first command checks coordinates and challenges the runner with wrong
output and a failing process. The other commands launch each supplied program
once per case, feed the exact input bytes on stdin and check stdout against
the expected trace. Two scanners that agree on a wrong answer still fail.
Each run has a five-second timeout. Programs must exit successfully for both
accepted and rejected bodies and terminate each emitted line with LF.

[The cases](cases.json) pair UTF-8 text with explicit traces under the
[strict DATA body grammar](../docs/grammar.md). No trailing newline is added
to the input. Offsets count encoded bytes. The runner adds binary inputs and
cuts a record at every interior byte to check that incomplete records never
replace earlier output or expose declarations between quotes.

All examples are synthetic. Passing them gives evidence about these examples
only. Full-file handling, recovery after a rejected record, higher-level IFC
syntax and model semantics require separate checks.

## Generated bodies

```sh
python3 tests/generated.py -- bazel-bin/cli/cli
python3 tests/generated.py --seed 42 -- bazel-bin/cli/cli
python3 tests/generated.py --seed 42 --emit 3 > batch-3.bin
```

Each seed produces eight batches of 128 records. The generator records byte
positions as it appends each fragment. It never parses the completed input to
derive the expected answer. Groups include deep nesting, punctuation inside
comments and escaped strings, and arbitrary bytes. Seven batches end with
a deliberately invalid suffix. Each must preserve all preceding records and
emit exactly one error at the start of that suffix.

On failure the runner prints the seed and zero-based batch index. Pass those
to `--seed` and `--emit` under the same Python version to reproduce the input.
The output is binary and may contain NUL bytes.

## Shielding and nesting

`python3 tests/shielding.py bazel-bin/cli/cli` places each possible byte
inside a comment and a quoted string alongside fake declarations, then
scans a record with 100,000 nested groups in the same input. The expected
trace comes from the byte counts during construction.

## Challenge the contracts

`bazel build //scanner:scanner.dev`, then `python3 tests/mutations.py`,
checks nine deliberately wrong implementations against the same contracts.
See the [verification notes](../docs/verification.md) for what counts as a failure.


## Independent and whole-file checks

```sh
python3 tests/oracle.py -- bazel-bin/cli/cli
python3 tests/parser.py bazel-bin/parse/parse
python3 tests/whole_oracle.py bazel-bin/parse/parse
python3 tests/integrity.py bazel-bin/audit/audit
```

The scanner oracle derives traces for 384 seeded mutations after checking
the fixed fixtures. The whole-file tests construct byte offsets from known
fragments before invoking the parser. The generated suite checks each valid
file alongside two variants carrying the same syntax fault, one in a DATA
record and one in the header. Only the DATA variant should retain earlier
rows. Pass `--seed` and `--rounds` to vary this suite. The optional
[real model](../docs/real-model.md) check exercises all three executables. Integrity cases include forward
references, cycles, quoted and commented decoys, duplicate IDs, unresolved
targets, error precedence and an input read failure.

See [verification](../docs/verification.md) for the separate negative
proof controls and their build prerequisites.

## Typed geometry and local measurements

The [typed projection tests](typed.py) check ordered output for all four
node tags, including every row of the optional [AC20 export](../docs/real-model.md).
Set `IFC_SCHEMAS` for the [schema tests](schema.py). The
[batch audit](batch.py) extracts physical point and polyline records from
the pinned export, then compares every S and U line using exact fractions.
The [replay test](replay.py) changes a target while preserving the distance.

```sh
python3 tests/typed.py bazel-bin/objects/objects --model "$IFC_MODEL"
python3 tests/schema.py "$IFC_SCHEMAS" --model "$IFC_MODEL"
python3 tests/batch.py bazel-bin/segments/segments "$IFC_MODEL"
python3 tests/replay.py bazel-bin/parse/parse bazel-bin/segments/segments
```

## Files that are not supported

```sh
python3 tests/not_supported_list.py
python3 tests/not_supported.py dist --schemas "$IFC_SCHEMAS"
python3 tests/not_supported.py dist --schemas "$IFC_SCHEMAS" --reference ./older-release
```

Every program that takes bytes of an IFC file ends with exit code 65 and the
line `NOT SUPPORTED` when the file holds one of four patterns. The first
command reads the build: a new program must call `support`, or have a written
reason in [the list](not_supported.json). The second runs every program in
every mode. With `--reference`, all other files must get the same bytes as
from the older programs.
