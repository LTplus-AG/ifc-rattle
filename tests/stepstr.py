"""Comprehensive ISO 10303-21 parity, AC20-FZK-Haus, adversarial, and negative-proof-control tests for stepstr/strcli."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUILD = ROOT.parent / "rattle-ifc-build/bazel-bin"
DEFAULT_AC20 = ROOT.parent / "ifc-lite-rattle/apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc"


# ---------------------------------------------------------------------------
# Independent Python ISO 10303-21 §6.3.3 / §7.3.3.1 reference decoder
# ---------------------------------------------------------------------------

def _is_scalar(cp: int) -> bool:
    return 0 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF)


def _hex_digit(b: int) -> int | None:
    if 48 <= b <= 57:
        return b - 48
    if 65 <= b <= 70:
        return b - 55
    if 97 <= b <= 102:
        return b - 87
    return None


def _parse_hex(raw: bytes, start: int, width: int) -> int | None:
    val = 0
    for i in range(width):
        d = _hex_digit(raw[start + i])
        if d is None:
            return None
        val = val * 16 + d
    return val


def py_decode_step_string(raw: bytes) -> list[int] | None:
    """Independent reference ISO 10303-21 string decoder using Python's iso-8859-* codecs."""
    if len(raw) < 2 or raw[0] != 39 or raw[-1] != 39:
        return None
    end = len(raw) - 1
    pos = 1
    page = 1
    out: list[int] = []
    while pos < end:
        b = raw[pos]
        if b == 39:
            if pos + 1 >= end or raw[pos + 1] != 39:
                return None
            out.append(39)
            pos += 2
        elif b == 92:
            if pos + 1 >= end:
                return None
            d = raw[pos + 1]
            if d == 92:
                out.append(92)
                pos += 2
            elif d == ord("N") or d == ord("F"):
                if pos + 2 >= end or raw[pos + 2] != 92:
                    return None
                # ISO 10303-21 §6.3.3 print control directives emit zero characters
                pos += 3
            elif d == ord("P"):
                if pos + 3 >= end or raw[pos + 3] != 92:
                    return None
                p = raw[pos + 2]
                if not (ord("A") <= p <= ord("I")):
                    return None
                page = p - ord("A") + 1
                pos += 4
            elif d == ord("S"):
                if pos + 3 >= end or raw[pos + 2] != 92:
                    return None
                c = raw[pos + 3]
                if not (0x20 <= c <= 0x7E):
                    return None
                try:
                    ch = bytes([c + 0x80]).decode(f"iso-8859-{page}")
                except UnicodeDecodeError:
                    return None
                out.append(ord(ch))
                pos += 4
            elif d == ord("X"):
                if pos + 2 >= end:
                    return None
                k = raw[pos + 2]
                if k == 92:
                    if pos + 4 >= end:
                        return None
                    cp = _parse_hex(raw, pos + 3, 2)
                    if cp is None:
                        return None
                    out.append(cp)
                    pos += 5
                elif k in (ord("2"), ord("4")):
                    width = 4 if k == ord("2") else 8
                    if pos + 3 >= end or raw[pos + 3] != 92:
                        return None
                    j = pos + 4
                    count = 0
                    closed = False
                    while j < end:
                        if j + 4 <= end and raw[j:j + 4] == b"\\X0\\":
                            if count == 0:
                                return None
                            pos = j + 4
                            closed = True
                            break
                        if j + width > end:
                            return None
                        cp = _parse_hex(raw, j, width)
                        if cp is None or not _is_scalar(cp):
                            return None
                        out.append(cp)
                        j += width
                        count += 1
                    if not closed:
                        return None
                else:
                    return None
            else:
                return None
        elif 0x20 <= b <= 0x7E:
            out.append(b)
            pos += 1
        else:
            return None
    return out


# ---------------------------------------------------------------------------
# strcli helpers
# ---------------------------------------------------------------------------

def format_expected_d(cps: list[int]) -> str:
    if not cps:
        return "0\n"
    return f"{len(cps)} " + " ".join(f"U+{cp:04X}" for cp in cps) + "\n"


def run_d(strcli: Path, raw: bytes) -> tuple[int, str]:
    res = subprocess.run([str(strcli)], input=b"D\n" + raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    return res.returncode, res.stdout.decode("ascii")


def run_l(strcli: Path, raw: bytes) -> tuple[int, str]:
    res = subprocess.run([str(strcli)], input=b"L\n" + raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    return res.returncode, res.stdout.decode("ascii")


def run_e(strcli: Path, a: bytes, b: bytes) -> tuple[int, str]:
    payload = b"E\n" + f"{len(a)}\n".encode("ascii") + a + b
    res = subprocess.run([str(strcli)], input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    return res.returncode, res.stdout.decode("ascii")


def run_batch(strcli: Path, items: list[bytes]) -> list[str]:
    parts = [b"B\n"]
    for raw in items:
        parts.append(f"{len(raw)}\n".encode("ascii"))
        parts.append(raw)
    res = subprocess.run([str(strcli)], input=b"".join(parts), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    assert res.returncode == 0, f"batch failed rc={res.returncode} stderr={res.stderr}"
    lines = res.stdout.decode("ascii").splitlines()
    assert len(lines) == len(items), f"expected {len(items)} lines, got {len(lines)}"
    return lines


def assert_decode_matches(strcli: Path, raw: bytes, expected_text: str | None = None):
    py = py_decode_step_string(raw)
    rc, out = run_d(strcli, raw)
    rc_l, out_l = run_l(strcli, raw)
    if py is None:
        assert rc == 1 and out == "", f"expected D refusal for {raw!r}, got rc={rc} out={out!r}"
        assert rc_l == 1 and out_l == "", f"expected L refusal for {raw!r}, got rc={rc_l} out={out_l!r}"
    else:
        if expected_text is not None:
            assert [ord(c) for c in expected_text] == py, f"py mismatch on {raw!r}: {py} vs {expected_text!r}"
        exp_line = format_expected_d(py)
        assert rc == 0 and out == exp_line, f"D mismatch for {raw!r}: got rc={rc} {out!r}, expected {exp_line!r}"
        assert rc_l == 0 and out_l == f"{len(py)}\n", f"L mismatch for {raw!r}: got rc={rc_l} {out_l!r}"


# ---------------------------------------------------------------------------
# 1. All escape forms & counterexamples
# ---------------------------------------------------------------------------

def test_escape_forms_and_counterexamples(strcli: Path) -> int:
    cases: list[tuple[bytes, str]] = [
        (b"''", ""),
        (b"'hello world'", "hello world"),
        (b"''''", "'"),
        (b"'O''Brien'", "O'Brien"),
        (b"'a''''b'", "a''b"),
        (b"'\\\\'", "\\"),
        (b"'C:\\\\Users\\\\IFC'", "C:\\Users\\IFC"),
        (b"'\\N\\'", ""),
        (b"'\\F\\'", ""),
        (b"'a\\N\\b'", "ab"),
        (b"'a\\F\\b'", "ab"),
        (b"'line1\\N\\line2\\F\\page2'", "line1line2page2"),
        # Uniqueness H2 counterexample (three spellings of Müller)
        (b"'M\\X\\FCller'", "Müller"),
        (b"'M\\X2\\00FC\\X0\\ller'", "Müller"),
        (b"'M\\S\\|ller'", "Müller"),
        (b"'M\\PA\\\\S\\|ller'", "Müller"),
        (b"'M\\X4\\000000FC\\X0\\ller'", "Müller"),
        # WhereVM L2 counterexample
        (b"'\\X\\41'", "A"),
        (b"'A'", "A"),
        (b"'\\X2\\0041\\X0\\'", "A"),
        (b"'\\X4\\00000041\\X0\\'", "A"),
        # Lowercase hex
        (b"'\\x41'" if False else b"'\\X\\fc'", "ü"),
        (b"'\\X2\\00fc00df\\X0\\'", "üß"),
        (b"'\\X4\\0001f600\\X0\\'", "\U0001F600"),
        # Escaped quote and backslash right after directives
        (b"'\\X2\\00FC\\X0\\\\\\'", "ü\\"),
        (b"'\\X4\\0001F600\\X0\\\\\\'", "\U0001F600\\"),
        (b"'C:\\\\X2\\\\00E9\\\\X0\\\\ \\X2\\00FC\\X0\\'", "C:\\X2\\00E9\\X0\\ ü"),
        # \S\ with apostrophe and backslash operands (0x27+0x80=0xA7 §, 0x5C+0x80=0xDC Ü)
        (b"'5\\S\\''", "5§"),
        (b"'\\S\\\\'", "Ü"),
        # BMP & UCS-4 boundaries
        (b"'\\X2\\0000D7FFE000FFFF\\X0\\'", "\x00\uD7FF\uE000\uFFFF"),
        (b"'\\X4\\000000000000D7FF0000E0000010FFFF\\X0\\'", "\x00\uD7FF\uE000\U0010FFFF"),
        # Codepage switching \PA\..\PI\ and back, plus \X\ independence from active page
        (b"'\\PB\\\\S\\!\\PE\\\\S\\0\\PG\\\\S\\A\\PH\\\\S\\`\\PI\\\\S\\]\\PA\\\\S\\|'",
         "\u0104\u0410\u0391\u05D0\u0130\u00FC"),
        (b"'\\PE\\\\X\\FC\\S\\0'", "\u00FC\u0410"),
        (b"'\\PA\\\\PB\\\\PC\\\\PD\\\\PE\\\\PF\\\\PG\\\\PH\\\\PI\\'", ""),
    ]
    for raw, expected in cases:
        assert_decode_matches(strcli, raw, expected)

    # Exact equivalence matrix for Uniqueness H2 ('Müller' in 5 encodings)
    mullers = [
        b"'M\\X\\FCller'",
        b"'M\\X2\\00FC\\X0\\ller'",
        b"'M\\S\\|ller'",
        b"'M\\PA\\\\S\\|ller'",
        b"'M\\X4\\000000FC\\X0\\ller'",
    ]
    eq_checks = 0
    for a in mullers:
        for b in mullers:
            rc, out = run_e(strcli, a, b)
            assert rc == 0 and out == "1\n", f"expected equal({a!r}, {b!r}) == 1, got rc={rc} out={out!r}"
            eq_checks += 1
    # Inequality check
    rc, out = run_e(strcli, b"'M\\X\\FCller'", b"'M\\X\\F6ller'")
    assert rc == 0 and out == "0\n"
    eq_checks += 1

    # Exact equivalence matrix for WhereVM L2 ('A' in 4 encodings)
    as_enc = [b"'A'", b"'\\X\\41'", b"'\\X2\\0041\\X0\\'", b"'\\X4\\00000041\\X0\\'"]
    for a in as_enc:
        for b in as_enc:
            rc, out = run_e(strcli, a, b)
            assert rc == 0 and out == "1\n", f"expected equal({a!r}, {b!r}) == 1"
            eq_checks += 1
    rc, out = run_e(strcli, b"'\\X\\41'", b"'a'")
    assert rc == 0 and out == "0\n"
    eq_checks += 1

    # ISO 10303-21 §6.3.3 print control directives:
    # 'a\N\b' == 'ab', char_len('a\N\b') == 2, '\N\' != '\X\0A', '\F\' -> [], '\T\' -> refused
    rc, out = run_e(strcli, b"'a\\N\\b'", b"'ab'")
    assert rc == 0 and out == "1\n"
    rc, out = run_l(strcli, b"'a\\N\\b'")
    assert rc == 0 and out == "2\n"
    rc, out = run_e(strcli, b"'a\\F\\b'", b"'ab'")
    assert rc == 0 and out == "1\n"
    rc, out = run_e(strcli, b"'\\N\\'", b"'\\X\\0A'")
    assert rc == 0 and out == "0\n"
    rc, out = run_d(strcli, b"'\\F\\'")
    assert rc == 0 and out == "0\n"
    rc, out = run_d(strcli, b"'\\T\\'")
    assert rc == 1 and out == ""
    eq_checks += 3

    # Exhaustive ISO 8859-1..9 x 95 printable ASCII operands (855 tests) via batch + spot D checks
    cp_items: list[bytes] = []
    for page in range(1, 10):
        letter = chr(ord("A") + page - 1).encode("ascii")
        for c in range(0x20, 0x7F):
            cp_items.append(b"'\\P" + letter + b"\\\\S\\" + bytes([c]) + b"'")
    cp_lines = run_batch(strcli, cp_items)
    cp_assigned = 0
    cp_unassigned = 0
    for raw, line in zip(cp_items, cp_lines):
        py = py_decode_step_string(raw)
        if py is None:
            assert line == "ERR", f"expected ERR for unassigned {raw!r}, got {line!r}"
            cp_unassigned += 1
        else:
            exp = "OK " + format_expected_d(py).rstrip("\n")
            assert line == exp, f"codepage mismatch for {raw!r}: got {line!r}, exp {exp!r}"
            cp_assigned += 1
    assert cp_assigned + cp_unassigned == 9 * 95 == 855

    # Exhaustive \X\00 .. \X\FF (256 bytes, uppercase and lowercase = 512 tests)
    x_items = [f"'\\X\\{v:02X}'".encode("ascii") for v in range(256)] + [
        f"'\\X\\{v:02x}'".encode("ascii") for v in range(256)
    ]
    x_lines = run_batch(strcli, x_items)
    for idx, (raw, line) in enumerate(zip(x_items, x_lines)):
        v = idx % 256
        exp = f"OK 1 U+{v:04X}"
        assert line == exp, f"\\X\\ mismatch for {raw!r}: got {line!r}, exp {exp!r}"

    total = len(cases) + eq_checks + len(cp_items) + len(x_items)
    print(
        f"Escape & equivalence tests: {total} passed "
        f"({len(cases)} direct forms, {eq_checks} semantic-eq checks, "
        f"855 ISO-8859-1..9 cells [{cp_assigned} defined / {cp_unassigned} unassigned refused], "
        f"512 \\X\\ bytes)"
    )
    return total


# ---------------------------------------------------------------------------
# 2. Real IFC strings from AC20-FZK-Haus.ifc
# ---------------------------------------------------------------------------

def test_ac20_real_strings(strcli: Path, ac20_path: Path) -> dict[str, int]:
    data = ac20_path.read_bytes()
    quoted = re.findall(rb"'(?:''|[^'])*'", data)
    assert len(quoted) > 10000, f"unexpectedly few strings in {ac20_path}: {len(quoted)}"

    lines = run_batch(strcli, quoted)
    escaped_count = 0
    umlaut_count = 0
    for raw, line in zip(quoted, lines):
        py = py_decode_step_string(raw)
        assert py is not None, f"AC20 string unexpectedly malformed in reference decoder: {raw!r}"
        exp = "OK " + format_expected_d(py).rstrip("\n")
        assert line == exp, f"AC20 mismatch on {raw!r}: got {line!r}, expected {exp!r}"
        if b"\\" in raw or b"''" in raw[1:-1]:
            escaped_count += 1
        if any(cp in (0xC4, 0xD6, 0xDC, 0xDF, 0xE4, 0xF6, 0xFC) for cp in py):
            umlaut_count += 1

    # Also test direct D/L/E CLI invocations on real AC20 German strings (including multi-char \X2\00F600DF\X0\)
    real_samples = [
        b"'Au\\X2\\00DF\\X0\\enw\\X2\\00E4\\X0\\nde'",
        b"'Baurichtma\\X2\\00DF\\X0\\gr\\X2\\00F600DF\\X0\\e als Nominalgr\\X2\\00F600DF\\X0\\e einstellen'",
        b"'AC_Pset_Schiebet\\X2\\00FC\\X0\\r_3-teilig'",
        b"' \\X2\\00D6\\X0\\ffnungs\\X2\\00FC\\X0\\berstand unten '",
    ]
    for s in real_samples:
        assert_decode_matches(strcli, s)
    # Cross-encoding equality on real AC20 string: \X2\ vs \X\ vs \S\
    rc, out = run_e(
        strcli,
        b"'Au\\X2\\00DF\\X0\\enw\\X2\\00E4\\X0\\nde'",
        b"'Au\\X\\DFenw\\S\\dnde'",
    )
    assert rc == 0 and out == "1\n"

    print(
        f"AC20-FZK-Haus.ifc parity: {len(quoted)}/{len(quoted)} quoted strings matched 100% "
        f"({escaped_count} with escapes, {umlaut_count} with German umlauts/eszett)"
    )
    return {"total": len(quoted), "escaped": escaped_count, "umlaut": umlaut_count}


# ---------------------------------------------------------------------------
# 3. Adversarial malformed strings (all must be refused cleanly)
# ---------------------------------------------------------------------------

MALFORMED_STRINGS: list[tuple[str, bytes]] = [
    ("empty input", b""),
    ("single quote only", b"'"),
    ("unclosed quote", b"'abc"),
    ("missing opening quote", b"abc'"),
    ("unquoted text", b"hello"),
    ("trailing garbage after close", b"'abc'def"),
    ("trailing space after close", b"'abc' "),
    ("leading space before open", b" 'abc'"),
    ("bare single quote inside", b"'a'b'"),
    ("triple quote", b"'''"),
    ("trailing lone backslash", b"'abc\\'"),
    ("single backslash only", b"'\\'"),
    ("unclosed \\X2\\", b"'\\X2\\00FC'"),
    ("unclosed \\X2\\ with partial terminator", b"'\\X2\\00FC\\X0'"),
    ("empty \\X2\\\\X0\\", b"'\\X2\\\\X0\\'"),
    ("odd 1 hex digit in \\X2\\", b"'\\X2\\0\\X0\\'"),
    ("2 hex digits in \\X2\\", b"'\\X2\\00\\X0\\'"),
    ("3 hex digits in \\X2\\", b"'\\X2\\00F\\X0\\'"),
    ("5 hex digits in \\X2\\", b"'\\X2\\00FC0\\X0\\'"),
    ("6 hex digits in \\X2\\", b"'\\X2\\00FC00\\X0\\'"),
    ("7 hex digits in \\X2\\", b"'\\X2\\00FC00F\\X0\\'"),
    ("invalid hex in \\X2\\", b"'\\X2\\00GG\\X0\\'"),
    ("space inside \\X2\\", b"'\\X2\\00FC 00DF\\X0\\'"),
    ("high surrogate D800 in \\X2\\", b"'\\X2\\D800\\X0\\'"),
    ("low surrogate DFFF in \\X2\\", b"'\\X2\\DFFF\\X0\\'"),
    ("unclosed \\X4\\", b"'\\X4\\00000041'"),
    ("empty \\X4\\\\X0\\", b"'\\X4\\\\X0\\'"),
    ("4 hex digits in \\X4\\", b"'\\X4\\0041\\X0\\'"),
    ("7 hex digits in \\X4\\", b"'\\X4\\0000004\\X0\\'"),
    ("12 hex digits in \\X4\\", b"'\\X4\\000000410042\\X0\\'"),
    ("invalid hex in \\X4\\", b"'\\X4\\000000ZZ\\X0\\'"),
    ("surrogate D800 in \\X4\\", b"'\\X4\\0000D800\\X0\\'"),
    ("surrogate DFFF in \\X4\\", b"'\\X4\\0000DFFF\\X0\\'"),
    ("out-of-range 00110000 in \\X4\\", b"'\\X4\\00110000\\X0\\'"),
    ("out-of-range FFFFFFFF in \\X4\\", b"'\\X4\\FFFFFFFF\\X0\\'"),
    ("out-of-range 80000000 in \\X4\\", b"'\\X4\\80000000\\X0\\'"),
    ("invalid hex \\X\\ZZ", b"'\\X\\ZZ'"),
    ("invalid hex \\X\\4G", b"'\\X\\4G'"),
    ("truncated \\X\\4", b"'\\X\\4'"),
    ("truncated \\X\\", b"'\\X\\'"),
    ("truncated \\X", b"'\\X'"),
    ("unknown directive \\Q\\", b"'\\Q\\'"),
    ("unknown directive \\A\\", b"'\\A\\'"),
    ("standalone \\X0\\", b"'\\X0\\'"),
    ("unknown \\X1\\", b"'\\X1\\00\\X0\\'"),
    ("unknown \\X3\\", b"'\\X3\\0000\\X0\\'"),
    ("truncated \\N", b"'\\N'"),
    ("bad \\Nx", b"'\\Nx'"),
    ("truncated \\F", b"'\\F'"),
    ("bad \\Fx", b"'\\Fx'"),
    ("non-existent \\T\\ directive", b"'\\T\\'"),
    ("truncated \\T", b"'\\T'"),
    ("bad \\Tx", b"'\\Tx'"),
    ("truncated \\P", b"'\\P'"),
    ("truncated \\PA", b"'\\PA'"),
    ("out-of-range \\PJ\\", b"'\\PJ\\'"),
    ("lowercase \\Pa\\", b"'\\Pa\\'"),
    ("digit \\P0\\", b"'\\P0\\'"),
    ("truncated \\S", b"'\\S'"),
    ("missing \\S\\ operand", b"'\\S\\'"),
    ("bad \\S!x", b"'\\S!x'"),
    ("unassigned ISO-8859-3 0xA5", b"'\\PC\\\\S\\%'"),
    ("unassigned ISO-8859-6 0xA1", b"'\\PF\\\\S\\!'"),
    ("unassigned ISO-8859-7 0xAE", b"'\\PG\\\\S\\.'"),
    ("unassigned ISO-8859-8 0xA1", b"'\\PH\\\\S\\!'"),
    ("raw NUL control byte", b"'\x00'"),
    ("raw LF control byte", b"'\n'"),
    ("raw CR control byte", b"'\r'"),
    ("raw TAB control byte", b"'\t'"),
    ("raw 0x1F control byte", b"'\x1f'"),
    ("raw 0x7F DEL byte", b"'\x7f'"),
    ("raw 0x80 high byte", b"'\x80'"),
    ("raw Latin-1 0xFC byte", b"'\xfc'"),
    ("raw UTF-8 ü bytes", b"'\xc3\xbc'"),
    ("raw control byte as \\S\\ operand", b"'\\S\\\x1f'"),
    ("raw DEL as \\S\\ operand", b"'\\S\\\x7f'"),
    ("raw high byte as \\S\\ operand", b"'\\S\\\x80'"),
]


def test_adversarial_malformed(strcli: Path) -> int:
    for name, raw in MALFORMED_STRINGS:
        assert py_decode_step_string(raw) is None, f"py reference accepted malformed {name}: {raw!r}"
        rc_d, out_d = run_d(strcli, raw)
        assert rc_d == 1 and out_d == "", f"D accepted malformed {name} ({raw!r}): rc={rc_d} out={out_d!r}"
        rc_l, out_l = run_l(strcli, raw)
        assert rc_l == 1 and out_l == "", f"L accepted malformed {name} ({raw!r}): rc={rc_l} out={out_l!r}"
    # Verify E mode refuses malformed on left, right, or both
    for a, b in [(b"'A'", b"'a'b'"), (b"'\\X\\ZZ'", b"'A'"), (b"'\\X2\\00FC'", b"'\\Q\\'")]:
        rc_e, out_e = run_e(strcli, a, b)
        assert rc_e == 1 and out_e == "", f"E accepted malformed ({a!r}, {b!r}): rc={rc_e} out={out_e!r}"
    # M3: Verify B mode framing error emits zero stdout even after earlier valid entries
    for bad_batch in (b"B\n3\n'A'bad\n", b"B\n3\n'A'99\n'B'", b"B\n3\n'A'5"):
        res = subprocess.run([str(strcli)], input=bad_batch, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        assert res.returncode == 2 and res.stdout == b"", (
            f"B framing error leaked stdout for {bad_batch!r}: rc={res.returncode} stdout={res.stdout!r}"
        )
    print(f"Adversarial malformed tests: {len(MALFORMED_STRINGS)} malformed inputs x (D, L) + 3 E-refusals + 3 B-framing checks all refused cleanly!")
    return len(MALFORMED_STRINGS)


# ---------------------------------------------------------------------------
# 4. Negative proof controls against stepstr.dev
# ---------------------------------------------------------------------------

STEPSTR_MUTATIONS = [
    (
        "emit LF (10) on \\N\\ instead of empty []",
        "step_backslash",
        "    if d == b'N' {\n        if end - pos < 3 || bytes[pos + 2] != 92 {\n            return None;\n        }\n        return Some((pos + 3, page, out));\n    }",
        "    if d == b'N' {\n        if end - pos < 3 || bytes[pos + 2] != 92 {\n            return None;\n        }\n        out.push(10);\n        return Some((pos + 3, page, out));\n    }",
    ),
    (
        "emit FF (12) on \\F\\ instead of empty []",
        "step_backslash",
        "    if d == b'F' {\n        if end - pos < 3 || bytes[pos + 2] != 92 {\n            return None;\n        }\n        return Some((pos + 3, page, out));\n    }",
        "    if d == b'F' {\n        if end - pos < 3 || bytes[pos + 2] != 92 {\n            return None;\n        }\n        out.push(12);\n        return Some((pos + 3, page, out));\n    }",
    ),
    (
        "corrupt ISO-8859-1 \\S\\ offset (+128 -> +127)",
        "iso8859",
        "return Some((c as u32) + 128);",
        "return Some((c as u32) + 127);",
    ),
    (
        "corrupt \\PA\\..\\PI\\ page number (p - 64 -> p - 63)",
        "step_backslash",
        "return Some((pos + 4, p - 64, out));",
        "return Some((pos + 4, p - 63, out));",
    ),
    (
        "accept raw control bytes (< 32)",
        "step",
        "if b < 32 || b > 126 {",
        "if b > 126 {",
    ),
    (
        "accept surrogate codepoints in is_scalar",
        "is_scalar",
        "cp <= 1114111 && (cp < 55296 || cp > 57343)",
        "cp <= 1114111",
    ),
    (
        "forge equality on unequal lengths in eq_u32",
        "eq_u32",
        "if a.len() != b.len() {\n        return false;\n    }",
        "if a.len() != b.len() {\n        return true;\n    }",
    ),
]


def test_negative_proof_controls(dev_bin: Path) -> int:
    if not dev_bin.is_file():
        raise SystemExit(f"Missing {dev_bin}; build //stepstr:stepstr.dev first")
    with tempfile.TemporaryDirectory(prefix="stepstr-controls-") as temp:
        root = Path(temp)
        work = root / "_main"
        runfiles = dev_bin.with_name("stepstr.dev.runfiles")
        for item in runfiles.iterdir():
            if item.is_dir() and item.name != "_main":
                (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
        shutil.copytree(ROOT / "stepstr", work / "stepstr")
        for dep in (runfiles / "_main").iterdir():
            if dep.name != "stepstr":
                (work / dep.name).symlink_to(dep.resolve(), target_is_directory=dep.is_dir())
        source = work / "stepstr/src/lib.rt"
        original = source.read_text(encoding="utf-8")

        def trial():
            return subprocess.run(
                [str(dev_bin)],
                cwd=work,
                text=True,
                timeout=120,
                env=dict(os.environ, RATTLE_DEV_STATE=str(root / "dev")),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )

        baseline = trial()
        assert baseline.returncode == 0 and "stepstr passes its trial" in baseline.stdout, baseline.stdout
        for name, fn, before, after in STEPSTR_MUTATIONS:
            assert original.count(before) == 1, f"{name}: expected 1 occurrence of {before!r}"
            source.write_text(original.replace(before, after), encoding="utf-8")
            res = trial()
            assert res.returncode == 1, f"{name}: expected rejection (rc=1), got rc={res.returncode}\n{res.stdout[:800]}"
            assert (
                f"`{fn}` has goals" in res.stdout
                or "found no proof" in res.stdout
                or "expected type" in res.stdout
                or "does not follow" in res.stdout
            ), f"{name}: unexpected rejection output:\n{res.stdout[:800]}"
            print(f"  control rejected ({fn}): {name}")
        print(f"Negative proof controls: {len(STEPSTR_MUTATIONS)}/{len(STEPSTR_MUTATIONS)} mutations rejected by AnTT!")
    return len(STEPSTR_MUTATIONS)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--strcli", type=Path, default=DEFAULT_BUILD / "strcli/strcli", help="Path to compiled strcli binary")
    ap.add_argument("--stepstr-dev", type=Path, default=DEFAULT_BUILD / "stepstr/stepstr.dev", help="Path to stepstr.dev")
    ap.add_argument("--ac20", type=Path, default=DEFAULT_AC20, help="Path to AC20-FZK-Haus.ifc")
    args = ap.parse_args()

    test_escape_forms_and_counterexamples(args.strcli)
    test_ac20_real_strings(args.strcli, args.ac20)
    test_adversarial_malformed(args.strcli)
    test_negative_proof_controls(args.stepstr_dev)


if __name__ == "__main__":
    main()
