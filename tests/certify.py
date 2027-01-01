"""End-to-end verification & negative proof control suite for `certify` + `certifycli`."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import tempfile
import time

from unsupported import answered, unsupported

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUILD = Path(os.environ.get("RATTLE_IFC_BUILD", str(ROOT.parent / "rattle-ifc-build/bazel-bin")))
DEFAULT_IFC_LITE = Path.home() / "build-workers/ifc-lite"


def wrap_ifc(body: str, schema: str = "IFC4") -> bytes:
    return (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\n"
        "FILE_NAME('test.ifc','2026-12-27T00:00:00',(''),(''),'','','');\n"
        f"FILE_SCHEMA(('{schema}'));\n"
        "ENDSEC;\n"
        "DATA;\n"
        + body
        + "\nENDSEC;\n"
        "END-ISO-10303-21;\n"
    ).encode("ascii")


def run_certify(binary: Path, payload: bytes, expected_rc: int | None = None) -> tuple[int, bytes, float]:
    t0 = time.perf_counter()
    proc = subprocess.run([str(binary)], input=payload, capture_output=True, timeout=60)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert not proc.stderr, f"unexpected stderr: {proc.stderr!r}"
    if expected_rc is not None:
        assert proc.returncode == expected_rc, (
            f"expected rc={expected_rc}, got {proc.returncode}, stdout={proc.stdout[:200]!r}"
        )
    if proc.returncode in (2, 3):
        assert proc.stdout == b"", f"expected empty stdout on rc={proc.returncode}, got {proc.stdout[:120]!r}"
    return proc.returncode, proc.stdout, elapsed_ms


def parse_report(raw: bytes) -> tuple[dict[str, int], list[str]]:
    lines = raw.decode("ascii").splitlines()
    assert len(lines) >= 2, f"report too short: {lines!r}"
    assert lines[0] == "CERTIFY 1", f"bad header: {lines[0]!r}"
    parts = lines[1].split()
    assert parts[0] == "S" and len(parts) == 15, f"bad summary line: {lines[1]!r}"
    keys = (
        "rows",
        "ledger_findings",
        "abstract_rows",
        "arity_errors",
        "inverse_slots",
        "inverse_violations",
        "unique_keys",
        "unique_violations",
        "wr11_targets",
        "wr11_failures",
        "project_status",
        "placements_rational",
        "placements_irrational",
        "placements_error",
    )
    summary = {k: int(v) for k, v in zip(keys, parts[1:])}
    return summary, lines[2:]


def check_no_symlinks() -> None:
    src_dir = ROOT / "certifycli/src"
    for name in ("ifc4.rt", "ifc4x3.rt", "relations4.rt", "relations4x3.rt"):
        path = src_dir / name
        assert path.is_file(), f"missing {path}"
        assert not path.is_symlink(), f"{path} must be a regular copied file, not a symlink"
    print("Schema table ownership check passed (no symlinks in certifycli/src)")


def test_ac20_compact_and_full(binary: Path, ifc_lite: Path, dist: Path) -> None:
    ac20 = (ifc_lite / "apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc").read_bytes()

    # Compact C4 mode (single invocation)
    rc, stdout, wall_ms = run_certify(binary, b"C4\n" + ac20, expected_rc=1)
    summary, body = parse_report(stdout)
    expected_summary = {
        "rows": 44249,
        "ledger_findings": 22,
        "abstract_rows": 0,
        "arity_errors": 0,
        "inverse_slots": 119769,
        "inverse_violations": 0,
        "unique_keys": 1306,
        "unique_violations": 0,
        "wr11_targets": 253,
        "wr11_failures": 140,
        "project_status": 0,
        "placements_rational": 126,
        "placements_irrational": 1,
        "placements_error": 0,
    }
    assert summary == expected_summary, f"AC20 C4 summary mismatch:\n  got:      {summary}\n  expected: {expected_summary}"

    l_lines = [l for l in body if l.startswith("L ")]
    w_lines = [l for l in body if l.startswith("W ")]
    q_lines = [l for l in body if l.startswith("Q ")]
    assert len(l_lines) == 22
    assert len(w_lines) == 140 and all(l.endswith(" 0") for l in w_lines)
    assert len(q_lines) == 1
    assert len(body) == 22 + 140 + 1, f"unexpected extra lines in C4 compact report: {len(body)}"

    # Verify exact 22 ledger findings breakdown: 5 missing required, 8 zero positive ratios, 9 negative lengths
    breakdown: dict[tuple[int, int], int] = {}
    witnesses = []
    for line in l_lines:
        _, ident, slot, start, end, policy, verdict = line.split()
        p_int, v_int = int(policy), int(verdict)
        breakdown[(p_int, v_int)] = breakdown.get((p_int, v_int), 0) + 1
        witnesses.append((int(ident), int(slot), int(start), int(end), p_int, v_int))
    assert breakdown == {(48, 1): 5, (49, 3): 8, (53, 4): 9}, f"unexpected breakdown: {breakdown}"

    claim_path = dist / "ac20-witnesses.json"
    if claim_path.is_file():
        claim = json.loads(claim_path.read_text())
        expected_w = [
            (item["id"], item["index"], *item["field_span"], item["policy"], item["verdict"])
            for item in claim["witnesses"]
        ]
        assert witnesses == expected_w, "C4 ledger witnesses disagree with ac20-witnesses.json"

    # Verify irrational placement #502 witness
    q_parts = q_lines[0].split()
    assert len(q_parts) == 21
    assert int(q_parts[1]) == 502 and int(q_parts[2]) == 4
    norm_sq, root = int(q_parts[3]), int(q_parts[4])
    assert root * root < norm_sq < (root + 1) * (root + 1)
    assert math.isqrt(norm_sq) == root

    # Measure 3 warm runs for timing stability
    times = [wall_ms]
    for _ in range(2):
        _, _, ms = run_certify(binary, b"C4\n" + ac20, expected_rc=1)
        times.append(ms)
    median_ms = sorted(times)[1]
    print(
        f"AC20 C4 single-invocation PASS: rc={rc}, wall={wall_ms:.1f} ms (median={median_ms:.1f} ms), "
        f"rows={summary['rows']}, ledger={summary['ledger_findings']} (5 req / 8 ratio / 9 neg-len), "
        f"inv={summary['inverse_violations']}/{summary['inverse_slots']}, "
        f"uniq={summary['unique_violations']}/{summary['unique_keys']}, "
        f"wr11={summary['wr11_failures']}/{summary['wr11_targets']}, "
        f"proj={summary['project_status']}, "
        f"placements={summary['placements_rational']}R+{summary['placements_irrational']}I(#502)+{summary['placements_error']}E"
    )

    # Full F4 mode
    _, full_stdout, full_ms = run_certify(binary, b"F4\n" + ac20, expected_rc=1)
    full_summary, full_body = parse_report(full_stdout)
    assert full_summary == expected_summary
    tag_counts = {}
    for line in full_body:
        t = line.split(" ", 1)[0]
        tag_counts[t] = tag_counts.get(t, 0) + 1
    assert tag_counts == {"R": 44249, "I": 119769, "U": 1306, "W": 253, "P": 126, "Q": 1}, tag_counts
    print(f"AC20 F4 full report PASS: wall={full_ms:.1f} ms, tags={tag_counts}")


def test_clean_bases_and_violations(binary: Path) -> None:
    clean_body = "\n".join([
        "#1=IFCPROJECT('0000000000000000000001',$,'P',$,$,$,$,$,$);",
        "#2=IFCCARTESIANPOINT((0.,0.,0.));",
        "#3=IFCAXIS2PLACEMENT3D(#2,$,$);",
        "#4=IFCLOCALPLACEMENT($,#3);",
        "#10=IFCWALL('0000000000000000000010',$,'W',$,$,#4,$,$,$);",
        "#20=IFCBUILDINGSTOREY('0000000000000000000020',$,'S',$,$,#4,$,$,$,$);",
        "#30=IFCRELCONTAINEDINSPATIALSTRUCTURE('0000000000000000000030',$,$,$,(#10),#20);",
    ])

    for mode, schema in ((b"C4\n", "IFC4"), (b"F4\n", "IFC4"), (b"C3\n", "IFC4X3"), (b"F3\n", "IFC4X3")):
        raw = wrap_ifc(clean_body, schema=schema)
        _, out, _ = run_certify(binary, mode + raw, expected_rc=0)
        summary, body = parse_report(out)
        assert summary["rows"] == 7
        assert summary["ledger_findings"] == 0
        assert summary["abstract_rows"] == 0
        assert summary["arity_errors"] == 0
        assert summary["inverse_violations"] == 0
        assert summary["unique_violations"] == 0
        assert summary["wr11_failures"] == 0
        assert summary["project_status"] == 0
        assert summary["placements_rational"] == 1
        assert summary["placements_irrational"] == 0
        assert summary["placements_error"] == 0
        if mode.startswith(b"C"):
            assert body == [], f"expected empty findings on clean {mode!r}: {body}"
    print("Clean IFC4 (C4/F4) & IFC4X3 (C3/F3) bases PASS (exit 0)")

    # Synthetic violation coverage: each violation class independently triggers exit 1
    # 1. Abstract row (IFCADDRESS)
    raw_abs = wrap_ifc("#1=IFCADDRESS($,$,$);")
    _, out, _ = run_certify(binary, b"C4\n" + raw_abs, expected_rc=1)
    s, body = parse_report(out)
    assert s["abstract_rows"] == 1 and any(l.startswith("A 1 ") and l.endswith(" 2") for l in body)

    # 2. Arity error
    raw_arity = wrap_ifc("#1=IFCCARTESIANPOINT((0.,0.,0.),$);")
    _, out, _ = run_certify(binary, b"C4\n" + raw_arity, expected_rc=1)
    s, body = parse_report(out)
    assert s["arity_errors"] == 1 and any(l.startswith("A 1 ") and l.endswith(" 1") for l in body)

    # 3. Inverse violation (unowned IfcMaterialLayer — ToMaterialLayerSet [1:1])
    raw_inv = wrap_ifc("#50=IFCMATERIALLAYER($,100.,$,$,$,$,$);")
    _, out, _ = run_certify(binary, b"C4\n" + raw_inv, expected_rc=1)
    s, body = parse_report(out)
    assert s["inverse_violations"] == 1 and any(l.startswith("I ") and " 50 0 0" in l for l in body)

    # 4. Unique violation (duplicate GlobalId on IFCWALL + IFCDOOR)
    raw_uniq = wrap_ifc(
        "#10=IFCWALL('0000000000000000000010',$,$,$,$,$,$,$,$);\n"
        "#11=IFCDOOR('0000000000000000000010',$,$,$,$,$,$,$,$,$,$,$,$);"
    )
    _, out, _ = run_certify(binary, b"C4\n" + raw_uniq, expected_rc=1)
    s, body = parse_report(out)
    assert s["unique_violations"] == 1 and any(l.startswith("U ") and l.endswith(" 11 10 0") for l in body)

    # 5. Project violation (two IfcProject instances)
    raw_proj = wrap_ifc(
        "#1=IFCPROJECT('0000000000000000000001',$,'P1',$,$,$,$,$,$);\n"
        "#2=IFCPROJECT('0000000000000000000002',$,'P2',$,$,$,$,$,$);"
    )
    _, out, _ = run_certify(binary, b"C4\n" + raw_proj, expected_rc=1)
    s, body = parse_report(out)
    assert s["project_status"] == 2 and "J 2" in body

    # 6. Placement error (zero direction)
    raw_place = wrap_ifc(
        "#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        "#2=IFCDIRECTION((0.,0.,0.));\n"
        "#3=IFCDIRECTION((1.,0.,0.));\n"
        "#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);\n"
        "#5=IFCLOCALPLACEMENT($,#4);"
    )
    _, out, _ = run_certify(binary, b"C4\n" + raw_place, expected_rc=1)
    s, body = parse_report(out)
    assert s["placements_error"] == 1 and any(l == "E 5 7" for l in body)

    # 7. M1: WR11 refusal on valid file with malformed role attributes (#1=IFCREPRESENTATIONMAP($,$);)
    # Must NOT return exit 2 / empty stdout; must report exit 1, WERR, and all ledger/other findings.
    raw_wr11_err = wrap_ifc("#1=IFCREPRESENTATIONMAP($,$);")
    _, out_c, _ = run_certify(binary, b"C4\n" + raw_wr11_err, expected_rc=1)
    s_c, body_c = parse_report(out_c)
    assert s_c["rows"] == 1
    assert s_c["ledger_findings"] == 2
    assert s_c["wr11_targets"] == 0 and s_c["wr11_failures"] == 1
    assert "WERR" in body_c
    assert sum(1 for l in body_c if l.startswith("L 1 ")) == 2
    _, out_f, _ = run_certify(binary, b"F4\n" + raw_wr11_err, expected_rc=1)
    s_f, body_f = parse_report(out_f)
    assert s_f == s_c
    assert "WERR" in body_f and any(l.startswith("R 1 ") for l in body_f)
    print("All 7 synthetic violation classes (abstract, arity, inverse, unique, project, placement, WR11-WERR) PASS")


def test_dynamic_exp_mode(binary: Path, ifc_lite: Path) -> None:
    schemas = ifc_lite / "packages/codegen/schemas"
    exp_2x3 = (schemas / "IFC2X3_TC1.exp").read_bytes()
    exp_4 = (schemas / "IFC4_ADD2_TC1.exp").read_bytes()
    curve = (ifc_lite / "tests/models/ifcopenshell/1032-curve.ifc").read_bytes()
    ac20 = (ifc_lite / "apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc").read_bytes()

    def frame_e(exp: bytes, ifc: bytes) -> bytes:
        return b"E\n" + str(len(exp)).encode("ascii") + b"\n" + exp + ifc

    # Real IFC2X3 model with IFC2X3_TC1.exp -> exit 0
    _, out, ms = run_certify(binary, frame_e(exp_2x3, curve), expected_rc=0)
    summary, body = parse_report(out)
    assert summary == {
        "rows": 28,
        "ledger_findings": 0,
        "abstract_rows": 0,
        "arity_errors": 0,
        "inverse_slots": 0,
        "inverse_violations": 0,
        "unique_keys": 0,
        "unique_violations": 0,
        "wr11_targets": 0,
        "wr11_failures": 0,
        "project_status": 0,
        "placements_rational": 1,
        "placements_irrational": 0,
        "placements_error": 0,
    }, summary
    assert body == []
    print(f"Dynamic E mode IFC2X3_TC1.exp + 1032-curve.ifc PASS (exit 0, wall={ms:.1f} ms, 28 rows, 1R placement)")

    # Dynamic E mode on IFC4 AC20
    _, out4, ms4 = run_certify(binary, frame_e(exp_4, ac20), expected_rc=1)
    summary4, body4 = parse_report(out4)
    assert summary4["rows"] == 44249
    assert summary4["ledger_findings"] == 22
    assert summary4["project_status"] == 0
    assert summary4["placements_rational"] == 126
    assert summary4["placements_irrational"] == 1
    assert summary4["placements_error"] == 0
    assert len(body4) == 22 + 1
    print(f"Dynamic E mode IFC4_ADD2_TC1.exp + AC20 PASS (exit 1, wall={ms4:.1f} ms)")

    # Cross-revision mismatches -> exit 2
    run_certify(binary, frame_e(exp_2x3, ac20), expected_rc=2)
    run_certify(binary, frame_e(exp_4, curve), expected_rc=2)
    # Malformed .exp -> exit 2
    run_certify(binary, frame_e(b"SCHEMA bad; ENTITY A;", curve), expected_rc=2)
    print("Dynamic E mode cross-revision & malformed .exp refusals PASS (exit 2)")


def test_refusals_and_bad_framing(binary: Path) -> None:
    # Bad framing -> exit 3
    bad_frames = (
        b"",
        b"X4\n",
        b"C4",
        b"C5\n" + wrap_ifc(""),
        b"F2\n" + wrap_ifc(""),
        b"E\n",
        b"E\n\n",
        b"E\n-1\n",
        b"E\nabc\n",
        b"E\n999\nabc",
        b"E\n" + b"9" * 40 + b"\n",
    )
    for payload in bad_frames:
        run_certify(binary, payload, expected_rc=3)

    # Syntax error -> exit 2
    run_certify(binary, b"C4\nnot an ifc file", expected_rc=2)
    run_certify(binary, b"C4\n" + wrap_ifc("#1=IFCCARTESIANPOINT((0.,0.,0.)"), expected_rc=2)
    # Dangling reference -> exit 2
    run_certify(binary, b"C4\n" + wrap_ifc("#1=IFCAXIS2PLACEMENT3D(#999,$,$);"), expected_rc=2)
    # Duplicate entity ID -> exit 2
    run_certify(
        binary,
        b"C4\n" + wrap_ifc("#1=IFCCARTESIANPOINT((0.,0.,0.));\n#1=IFCCARTESIANPOINT((1.,0.,0.));"),
        expected_rc=2,
    )
    # Header mismatch -> exit 2
    run_certify(binary, b"C3\n" + wrap_ifc("#1=IFCCARTESIANPOINT((0.,0.,0.));", schema="IFC4"), expected_rc=2)
    run_certify(binary, b"C4\n" + wrap_ifc("#1=IFCCARTESIANPOINT((0.,0.,0.));", schema="IFC4X3"), expected_rc=2)
    print("Bad framing (exit 3) & syntax/dangling-ref/duplicate-id/header-mismatch refusals (exit 2) PASS")


DIRECTIVE = re.compile(
    r"''|\\\\|\\[NF]\\|\\P([A-I])\\|\\S\\([ -~])|\\X\\[0-9A-F]{2}"
    r"|\\X2\\((?:[0-9A-F]{4})+)\\X0\\|\\X4\\((?:[0-9A-F]{8})+)\\X0\\|[ -&(-\[\]-~]"
)


def strict(body: str) -> bool:
    """ISO 10303-21 string contents, written independently of `stepstr` and `certify`."""
    page, pos = 1, 0
    while pos < len(body):
        m = DIRECTIVE.match(body, pos)
        if not m:
            return False
        if m[1]:
            page = ord(m[1]) - 64
        if m[2]:
            try:
                bytes([ord(m[2]) + 128]).decode(f"iso8859_{page}")
            except UnicodeDecodeError:
                return False
        for digits, width in ((m[3], 4), (m[4], 8)):
            for i in range(0, len(digits or ""), width):
                cp = int(digits[i:i + width], 16)
                if cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
                    return False
        pos = m.end()
    return True


def one_literal(body: str) -> bool:
    """Whether the scanner ends the literal at its last quote."""
    return re.fullmatch(r"(?:''|\\\\|\\S\\[ -~]|\\(?!\\|S\\[ -~])|[^'\\])*'", body + "'", re.S) is not None


def string_findings(binary: Path, mode: bytes, raw: bytes, prefix: bytes | None = None) -> tuple[int, list[tuple[int, str]]]:
    rc, out, _ = run_certify(binary, (mode + b"\n" if prefix is None else prefix) + raw)
    found = []
    for line in parse_report(out)[1]:
        if line.startswith("X "):
            _, ident, start, end = line.split()
            found.append((int(ident), raw[int(start):int(end)].decode("latin-1")))
    return rc, found


def test_string_escapes(binary: Path, ifc_lite: Path) -> None:
    wall = "#1=IFCWALL('0000000000000000000001',$,{},$,$,$,$,$,$);"
    good = (
        r"\X2\00FC\X0\ ", r"\S\'", r"5\S\' x", r"\X\FC", r"\X4\0001F600\X0\ ", r"\\", r"C:\\temp", "it''s",
        r"\N\a\F\ ", r"\PE\\S\0", r"\X2\00FC00E9\X0\abcdef", r"\\X2\\00fc\\X0\\", r"\S\a\S\f", "", "/* no comment */",
    )
    bad = (
        r"C:\temp", r"a\b", r"\X2\00fc\X0\ ", r"\X\fc", r"\X4\0001f600\X0\ ", r"\X2\00FC", r"\X2\\X0\ ", r"\X2\00F\X0\ ",
        r"\X2\D800\X0\ ", r"\X4\00110000\X0\ ", r"\PC\\S\%", r"\T\ ", r"\PJ\ ", r"\X2\00FC\X0\\X2\00e9\X0\ ", "a\nb",
    )
    assert all(map(strict, good)) and not any(map(strict, bad))
    for body in good + bad:
        raw, clean = wrap_ifc(wall.format(f"'{body}'")), body in good
        if unsupported(raw):
            for mode in (b"C4\n", b"F4\n"):
                assert answered(subprocess.run([str(binary)], input=mode + raw, capture_output=True, timeout=60)), body
            continue
        rc, found = string_findings(binary, b"C4", raw)
        assert (rc, found) == ((0, []) if clean else (1, [(1, f"'{body}'")])), (body, rc, found)
        # ifc-lite reads the full report and refuses rows that it does not know, so only the status tells.
        rc, full, _ = run_certify(binary, b"F4\n" + raw)
        assert rc == (0 if clean else 1), body
        assert {line[0] for line in parse_report(full)[1]} <= set("RIUNWPQEJ"), body

    # Strings in lists, typed values, trivia and complex instances. Text in a comment is no string.
    raw = wrap_ifc(
        "#1=IFCPROPERTYSINGLEVALUE('P',$,IFCLABEL('a\\b'),$);\n"
        "#2=IFCPERSON($,'F','G',('ok',/* 'c\\d' */ 'e\\f', 'g\\h'),$,$,$,$);\n"
        "#3 = /* it's */ IFCPERSON($,'F','\\X\\Fc',$,$,$,$,$);"
    )
    rc, found = string_findings(binary, b"C4", raw)
    assert rc == 1 and found == [(1, "'a\\b'"), (2, "'e\\f'"), (2, "'g\\h'"), (3, "'\\X\\Fc'")], found

    for name, text in (("backslash-single", r"'C:\temp'"), ("x2-lowercase-hex", r"'\X2\00fc\X0\'")):
        raw = (ROOT / f"scoreboard/cases/ambiguous/{name}.ifc").read_bytes()
        assert string_findings(binary, b"C4", raw) == (1, [(1, text)]), name
        exp = (ifc_lite / "packages/codegen/schemas/IFC4_ADD2_TC1.exp").read_bytes()
        frame = b"E\n%d\n" % len(exp) + exp
        assert string_findings(binary, b"E", raw, frame) == (1, [(1, text)]), name
    raw = wrap_ifc(wall.format(r"'a\b'"), schema="IFC4X3")
    assert string_findings(binary, b"C3", raw) == (1, [(1, r"'a\b'")])

    # One file with many random strings, judged by the oracle above.
    rng = random.Random(8)
    pieces = ("\\", "\\\\", "''", "X", "2", "4", "0", "\\X\\", "\\X2\\", "\\X4\\", "\\X0\\", "\\S\\", "\\PB\\", "\\PC\\", "\\PF\\",
              "\\PH\\", "\\N\\", "\\F\\", "\\T\\", "00FC", "00fc", "0001F600", "D800", "FC", "fc", "a", "F", "%", "~", " ", "A1", "\t", "\\S\\'",
              "\\X2\\00FC\\X0\\", "\\X2\\00e9\\X0\\", "\\X4\\0001F600\\X0\\", "\\X\\E9")
    bodies: list[str] = []
    while len(bodies) < 20000:
        body = "".join(rng.choices(pieces, k=rng.randint(1, 6)))
        if one_literal(body) and not unsupported(f"'{body}'".encode("latin-1")):
            bodies.append(body)
    raw = wrap_ifc("\n".join(f"#{i}=IFCPERSON($,'{b}',$,$,$,$,$,$);" for i, b in enumerate(bodies, 1)))
    _, found = string_findings(binary, b"C4", raw)
    expected = [(i, f"'{b}'") for i, b in enumerate(bodies, 1) if not strict(b)]
    assert 2000 < len(expected) < 18000, len(expected)
    assert found == expected, next(p for p in zip(found, expected) if p[0] != p[1])
    print(f"ISO 10303-21 string escapes PASS: {len(good)} valid, {len(bad)} invalid, nested strings, both C8 files, "
          f"{len(bodies)} random strings ({len(expected)} invalid) agree with the oracle")


def test_negative_proof_controls(bazel_bin: Path) -> None:
    dev = bazel_bin / "certify/certify.dev"
    assert dev.is_file(), f"Build //certify:certify.dev first (missing {dev})"

    controls = [
        (
            "C1 exploit: skip all ledger rows in scan_ledger_row",
            "scan_ledger_row",
            "if pos >= end || buf[pos] != b'R' {",
            "if true || pos >= end || buf[pos] != b'R' {",
        ),
        (
            "C2 exploit: skip all ledger cells in scan_ledger_cells",
            "scan_ledger_cells",
            "'cells: while cur < end {",
            "'cells: while false && cur < end {",
        ),
        (
            "spurious refusal in parse_space_uint",
            "parse_space_uint",
            "if pos >= end || buf[pos] != b' ' {",
            "if true || pos >= end || buf[pos] != b' ' {",
        ),
        (
            "H1 exploit: forge placement error on rational placement",
            "scan_placements",
            "                Ok(Ok(frame)) => {\n                    rational += 1;\n                    if emit_rational {\n                        emit_rational_line(&mut out, row.0, frame);\n                    }\n                }",
            "                Ok(Ok(_frame)) => {\n                    error += 1;\n                    emit_place_error_line(&mut out, row.0, 2);\n                }",
        ),
        (
            "M1 exploit: forge WERR on valid wr11_buf",
            "certify_pinned",
            "    let (wr11_counts, mut body4, wr11_raw) = match wr11_opt {",
            "    let (wr11_counts, mut body4, wr11_raw) = match None::<Vec<u8>> {",
        ),
        (
            "drop profile::matches check in certify_pinned",
            "certify_pinned",
            "    if !profile::matches(bytes, x3) {\n        return None;\n    }",
            "    if false && !profile::matches(bytes, x3) {\n        return None;\n    }",
        ),
        (
            "swap summary fields in write_header_summary",
            "write_header_summary",
            "    wire::field(&mut out, s.0.1);\n    wire::field(&mut out, s.0.2);",
            "    wire::field(&mut out, s.0.2);\n    wire::field(&mut out, s.0.1);",
        ),
        (
            "ignore project_status in has_violations",
            "has_violations",
            "        || s.4 != 0 || s.5.2 != 0",
            "        || false || s.5.2 != 0",
        ),
        (
            "C8 exploit: skip stepstr::decode",
            "strict_string",
            "        None => false,\n",
            "        None => upper_hex(raw),\n",
        ),
        (
            "C8 exploit: accept lower-case hex digits",
            "strict_string",
            "        Some(_) => upper_hex(raw),",
            "        Some(_) => true,",
        ),
        (
            "C8 exploit: pass over the strings of a record",
            "scan_strings",
            "'tokens: while pos < text.len() {",
            "'tokens: while false && pos < text.len() {",
        ),
        (
            "C8 exploit: treat a string literal as other text",
            "token",
            "            return (end, true);",
            "            return (end, false);",
        ),
        (
            "C8 exploit: ignore bad strings in verdict",
            "verdict",
            "    has_violations(s) || bad_strings\n",
            "    has_violations(s)\n",
        ),
        (
            "C8 exploit: drop string findings from the pinned verdict",
            "certify_pinned",
            "scan_all_strings(bytes, &rows, compact, Vec::new());\n    let violated = verdict(summary, bad_strings);",
            "scan_all_strings(bytes, &rows, compact, Vec::new());\n    let violated = verdict(summary, false);",
        ),
        (
            "C8 exploit: drop string findings from the dynamic verdict",
            "certify_dynamic",
            "scan_all_strings(ifc_bytes, &rows, true, Vec::new());\n    let violated = verdict(summary, bad_strings);",
            "scan_all_strings(ifc_bytes, &rows, true, Vec::new());\n    let violated = verdict(summary, false);",
        ),
    ]

    # A certify.dev from before a dependency was added does not name it. A trial takes it as an argument.
    script = dev.read_text(encoding="utf-8")
    added = [dep for dep in ("scanner", "stepstr") if f"'{dep}/{dep}.rti'" not in script]
    extra = [word for dep in added for word in ("--interface", f"{dep}/{dep}.rti", "--contracts", f"{dep}/{dep}.contracts")]
    runfiles = dev.with_name("certify.dev.runfiles")

    def trial(root: Path, before: str = "", after: str = "") -> subprocess.CompletedProcess[str]:
        work = root / "_main"
        work.mkdir(parents=True)
        for item in runfiles.iterdir():
            if item.is_dir() and item.name != "_main":
                (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
        shutil.copytree(ROOT / "certify", work / "certify")
        for dep in (runfiles / "_main").iterdir():
            if dep.name != "certify" and dep.name not in added:
                (work / dep.name).symlink_to(dep.resolve(), target_is_directory=dep.is_dir())
        for name in added:
            (work / name).symlink_to((bazel_bin / name).resolve(), target_is_directory=True)
        if before:
            # The checked logic and unchanged proofs carry over. Every goal is still checked.
            shutil.copytree(root.parent / "baseline/dev", root / "dev")
            source = work / "certify/src/lib.rt"
            original = source.read_text(encoding="utf-8")
            assert original.count(before) == 1, f"expected a unique mutation site: {before!r}"
            source.write_text(original.replace(before, after), encoding="utf-8")
        return subprocess.run(
            [str(dev), *extra], cwd=work, text=True, timeout=240, env=dict(os.environ, RATTLE_DEV_STATE=str(root / "dev")),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )

    with tempfile.TemporaryDirectory(prefix="rattle-certify-controls-") as temp, ThreadPoolExecutor(4) as pool:
        baseline = trial(Path(temp) / "baseline")
        assert baseline.returncode == 0 and "certify passes its trial" in baseline.stdout, (
            f"certify.dev baseline failed:\n{baseline.stdout}"
        )
        trials = [pool.submit(trial, Path(temp) / str(i), c[2], c[3]) for i, c in enumerate(controls)]
        print("certify trial PASS (no open goals)")
        for (name, function, _, _), future in zip(controls, trials):
            result = future.result()
            assert result.returncode == 1, f"{name}: expected proof rejection (rc=1), got {result.returncode}\n{result.stdout[:800]}"
            has_open_goal = f"`{function}` has goals that its tactic doesn't prove" in result.stdout
            has_proof_err = "certify/proofs/Lib.antt" in result.stdout and (
                "found no proof" in result.stdout
                or "the goal does not follow" in result.stdout
                or "`grind` builds no proof here" in result.stdout
                or "expected type" in result.stdout
                or "has no field" in result.stdout
            )
            assert has_open_goal or has_proof_err, (
                f"{name}: rejected for unexpected reason:\n{result.stdout[:1000]}"
            )
            goals = re.findall(r"^    goal ([^, ]+)", result.stdout, re.MULTILINE)
            detail = ", ".join(goals) if goals else "handwritten proof rejected"
            print(f"Negative proof control PASS — '{name}' rejected in {function} ({detail})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bazel-bin", type=Path, default=DEFAULT_BUILD)
    parser.add_argument("--ifc-lite", type=Path, default=DEFAULT_IFC_LITE)
    parser.add_argument("--certifycli", type=Path, help="the program to test, in place of the one in --bazel-bin")
    parser.add_argument("--part", choices=("behavior", "proofs", "all"), default="all")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    args = parser.parse_args()

    if args.part != "proofs":
        binary = args.certifycli or args.bazel_bin / "certifycli/certifycli"
        assert binary.is_file(), f"missing binary {binary}"
        check_no_symlinks()
        test_ac20_compact_and_full(binary, args.ifc_lite, args.dist)
        test_clean_bases_and_violations(binary)
        test_dynamic_exp_mode(binary, args.ifc_lite)
        test_refusals_and_bad_framing(binary)
        test_string_escapes(binary, args.ifc_lite)
    if args.part != "behavior":
        test_negative_proof_controls(args.bazel_bin)
    print(f"ALL CERTIFY CHECKS PASSED ({args.part}).")


if __name__ == "__main__":
    main()
