# `stepstr` — Machine-Checked `#![total]` ISO 10303-21 STEP-21 String Escape Decoder

Verified total Rattle library (`#![total]`, `#![targets("x86_64-linux")]`, zero axioms) implementing ISO 10303-21 §6.3.3 / §7.3.3.1 string literal escape decoding into exact Unicode scalar values (`Vec<u32>`).

This crate closes the STEP-21 string-escape semantic equivalence gaps identified in both `uniqueness` (H2: `'M\X\FCller'` == `'M\X2\00FC\X0\ller'` == `'M\S\|ller'`) and `wherevm` (L2: `'\X\41'` == `'A'`).

## Public API (`src/lib.rt`)

- `pub fn decode(raw: &[u8]) -> Option<Vec<u32>>` — decodes a quoted STEP-21 string `'...'` into Unicode scalar values (`U+0000..=U+D7FF`, `U+E000..=U+10FFFF`), rejecting missing outer quotes, unescaped `'`, raw control/non-ASCII bytes, and malformed/unknown escape directives.
- `pub fn equal(a: &[u8], b: &[u8]) -> Option<bool>` — semantic equality after escape decoding (`Some(decode(a)? == decode(b)?)`).
- `pub fn char_len(raw: &[u8]) -> Option<usize>` — exact decoded character count for EXPRESS `STRING(n)` / `STRING(n) FIXED` width checks.

## Supported ISO 10303-21 §6.3.3 / §7.3.3.1 Rules

| Syntax | Semantics |
| --- | --- |
| Outer `'...'` | Required delimiters; unescaped single `'` inside is rejected |
| Plain ASCII `0x20..=0x7E` (excluding `'`, `\`) | Emits `b as u32` |
| `''` | Emits `U+0027` (`'`) |
| `\\` | Emits `U+005C` (`\`) |
| `\N\` | ISO 10303-21 print control directive (newline); emits zero characters (`[]`) |
| `\F\` | ISO 10303-21 print control directive (form feed / page break); emits zero characters (`[]`) |
| `\PA\` .. `\PI\` | Selects active ISO 8859 codepage `1..=9` (default `1` = ISO 8859-1); emits zero characters (`[]`) |
| `\S\<c>` (`0x20 <= c <= 0x7E`) | Decodes byte `c + 0x80` under active ISO 8859-1..9 codepage (rejects unassigned positions in ISO 8859-3/6/7/8) |
| `\X\<h1><h2>` | Decodes single byte `0x00..=0xFF` as Unicode codepoint `U+0000..=U+00FF` (codepage-independent) |
| `\X2\<4 hex>+\X0\` | Decodes 1+ 16-bit BMP Unicode scalar values (rejects empty body, non-multiple-of-4 hex, surrogates `D800..=DFFF`, unclosed `\X2\`) |
| `\X4\<8 hex>+\X0\` | Decodes 1+ 32-bit UCS-4 Unicode scalar values `<= 0x10FFFF` (rejects empty body, non-multiple-of-8 hex, surrogates, `> 0x10FFFF`, unclosed `\X4\`) |

Note: `\T\` does not exist in ISO 10303-21 and is rejected. Because `\N\` and `\F\` are formatting/print-control directives rather than character encodings, `'a\N\b'` decodes to `'ab'` (`char_len == 2`) and `'\N\'` is **not** equal to `'\X\0A'` (`U+000A`).

## Known Limitations & Spec Boundaries

- **Lowercase hex digits (`L1`)**: ISO 10303-21 §7.3.3.1 defines `HEX` as uppercase `0-9A-F`. `stepstr` also accepts `a-f` in `\X\`, `\X2\` and `\X4\`, so that such strings from real exporters can still be compared. [`certify`](../certify/README.md) reports them as a violation (`UpperHex`).
- **`\S\'` in a file**: `\S\'` is `§` (`0x27 + 0x80 = 0xA7`), so its apostrophe does not end the string. `scanner::literal` reads `\S\` with any printable operand as one unit (`PageDir`), and `\\` as another. In a file, `'5\S\''` is therefore one string token, and `stepstr::decode` gives `5§` for it.

## Machine-Checked Proofs (`specs/Lib.antt`, `proofs/Lib.antt`, `proofs/Invariants.antt`)

- Independent inductive relations `Hex2Tail`, `Hex2`, `Hex4Tail`, `Hex4`, `Step`, `Decode bytes pos page out`, and `Decoded raw cps`.
- Determinism theorems: `hex2_unique`, `hex4_unique`, `step_unique`, `decode_unique`, `decoded_unique`.
- Soundness, refusal, and completeness for `decode`:
  - `decode(raw) = Some cps ↔ Decoded raw cps`
  - `decode(raw) = None → ∀ cps, ¬ Decoded raw cps`
- Equivalence for `equal`:
  - `equal(a, b) = Some true ↔ ∃ cps, Decoded a cps ∧ Decoded b cps`
  - `equal(a, b) = Some false → ∃ ca cb, Decoded a ca ∧ Decoded b cb ∧ ca ≠ cb`
  - `equal(a, b) = None → (¬∃ cps, Decoded a cps) ∨ (¬∃ cps, Decoded b cps)`
- Exact length for `char_len`:
  - `char_len(raw) = Some n ↔ ∃ cps, Decoded raw cps ∧ n = length cps`
- Kernel-checked `refl` sanity theorems (`sanity_muller_x`, `sanity_muller_x2`, `sanity_muller_s`, `sanity_muller_equiv`, `sanity_x41_eq_a`, `sanity_cyrillic_a`, `sanity_latin2_aogonek`, `sanity_emoji`, `sanity_escapes`, `sanity_print_controls`, `sanity_refusals`) plus direct `Decoded` witnesses (`decoded_muller_x`, `decoded_muller_x2`, `decoded_muller_s`).

## CLI (`//strcli:strcli`, `o3 = True`)

The program takes single texts that the caller has already cut out of a file, and doesn't check where they end there.

- `D\n<raw_step_string>` → `<len>[ U+XXXX ...]\n` (exit 0) or exit 1 on malformed input
- `E\n<len_a>\n<a><b>` → `1\n` or `0\n` (exit 0) or exit 1 on malformed input
- `L\n<raw_step_string>` → `<len>\n` (exit 0) or exit 1 on malformed input
- `B\n(<len>\n<raw>)*` → batch mode, one `OK <len>[ U+XXXX ...]\n` or `ERR\n` line per entry; framing errors (exit 2) emit zero stdout
