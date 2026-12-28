# Locating the IFC-SPF DATA body

`envelope::section(bytes)` returns `Some((start, stop))` for a recognized
envelope. The range `bytes[start..stop]` begins immediately after the
`DATA;` semicolon and ends just before the closing `ENDSEC` keyword.
It includes every byte of intervening trivia. `None` means that the
envelope could not be located under this profile.

For framing alone, feed the slice to `scanner::next` from position zero. Add
`start` to body-relative offsets to obtain file offsets. Check every
record and require `Ok(None)` before accepting a file. The envelope reader
treats the body as opaque so that callers can stream record events without
a separate validation pass. For example, a second DATA section would put
the first section's `ENDSEC;` inside the returned slice, where the strict
scanner rejects it.

For whole-file syntax, [`parser::parse`](../parser/src/lib.rt) also checks
each DATA record's arguments. A malformed header or missing physical suffix
produces `E 0` with no rows. Once the envelope is recognized, a body error
preserves earlier rows and reports its absolute byte offset.

### Physical suffix policy

The reader matches the closing markers backwards from EOF. It imposes
no token boundary immediately before the final `ENDSEC`. For instance,
if a valid record is followed by `FOOENDSEC; END-ISO-10303-21;`, the
candidate DATA body ends with `FOO`. The parser keeps the record and
reports `E` at the `F`. Likewise, an unterminated string or comment
in DATA cannot hide the physical suffix. See the
[whole-file regression cases](../tests/parser.py).

## Accepted envelope

- An optional UTF-8 BOM must occur at byte zero. Marker names ignore ASCII
  letter case. The leading statements are `ISO-10303-21;` and `HEADER;`.
- Zero or more header statements have the form `KEY(...);`. The scanner's
  [keyword and group rules](../docs/grammar.md) apply, including balanced
  nesting, doubled apostrophes and non-nesting block comments. Only an
  `ENDSEC;` between statements ends the header. Field names cannot equal
  `HEADER`, `ENDSEC` or `DATA` in any ASCII case. The complete group must
  satisfy the [argument grammar](../values/README.md). Required field names,
  field order, schema version and argument meanings are unchecked.
- The next marker is `DATA;`. Regular scanner trivia is allowed before
  each statement, between a keyword and its argument group, and before
  each semicolon through this marker.
- The suffix is `ENDSEC;` followed by `END-ISO-10303-21;`. It is matched
  backwards from EOF. Only the six scanner whitespace bytes are allowed
  before these two semicolons, between the markers and after the trailer.
  Comments immediately before the final `ENDSEC` belong to the DATA body.

Parameterized DATA markers, additional sections before DATA, comments
between the two closing markers, and signatures after the trailer are
outside this profile.

## Contract

The [section contract](src/lib.rt) requires totality on x86-64 Linux
and ordered, in-bounds offsets. The [grammar](specs/Grammar.antt)
accounts for every marker, header statement and trivia gap. A successful
result witnesses `Envelope`. A refusal witnesses `NoEnvelope`, identifying
a failed marker, header statement, suffix or section ordering.

The [determinism proof](specs/Determinism.antt) establishes that two
successful derivations select identical offsets. It also excludes overlap
between success and refusal using the
[argument disjointness theorem](../values/specs/Lib.antt) for header
fields. Thus every envelope admitted by this grammar must be returned.
The result makes no claim about the enclosed DATA records or IFC schema.
