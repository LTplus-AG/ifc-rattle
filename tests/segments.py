"""Independent exact Fraction replay and adversarial checks for the segments query."""

import argparse
from collections import Counter
from fractions import Fraction
import hashlib
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from parser import CLOSE, DATA, HEADER, OPEN, PREFIX, build
import real_model


MAX_ID = 0xFFFFFFFF
SCALE_SQ = 10**12
MAX_ABS = Fraction(1000)

UINT_RE = re.compile(rb"0|[1-9][0-9]*")
FIXED_RE = re.compile(
    rb"^(?P<sign>[+-]?)(?:(?P<whole>[0-9]+)(?:\.(?P<frac>[0-9]{0,6}))?|\.(?P<lfrac>[0-9]{1,6}))$"
)
TOKEN_RE = re.compile(
    rb"(?P<skip>[ \t\r\n\v\f]+|/\*.*?\*/)"
    rb"|(?P<iso>(?i:END-ISO-10303-21|ISO-10303-21)(?![A-Za-z0-9_]))"
    rb"|(?P<string>'(?:[^']|'')*')"
    rb"|(?P<binary>\"[0-9a-fA-F]+\")"
    rb"|(?P<enum>\.[A-Za-z][A-Za-z0-9_]*\.)"
    rb"|(?P<ref>#[0-9]+)"
    rb"|(?P<key>[A-Za-z][A-Za-z0-9_]*)"
    rb"|(?P<number>[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
    rb"|(?P<punct>[=();,*$])",
    re.S,
)

AC20_FIRST_ELIGIBLE = (
    b"S 14992 0 18404100000000 "
    b"14984 387376 387378 387379 387384 "
    b"14986 387415 387419 387420 387425\n"
)


def parse_fixed(token: bytes):
    """Parse one supported fixed-point decimal token to an exact Fraction, or None."""
    match = FIXED_RE.fullmatch(token)
    if not match:
        return None
    whole_raw = match.group("whole")
    frac_raw = match.group("frac") if whole_raw is not None else match.group("lfrac")
    whole = int(whole_raw.lstrip(b"0") or b"0") if whole_raw else 0
    if whole > 1000:
        return None
    if frac_raw:
        scale = 10 ** len(frac_raw)
        value = Fraction(whole * scale + int(frac_raw), scale)
    else:
        value = Fraction(whole)
    if value > MAX_ABS:
        return None
    return -value if match.group("sign") == b"-" else value


def _parse_ref_id(raw: bytes) -> int:
    value = int(raw[1:].lstrip(b"0") or b"0")
    if value > MAX_ID:
        raise ValueError(f"entity ID overflow: {raw!r}")
    return value


def _parse_uint(raw: bytes, label: str, limit=None) -> int:
    if not UINT_RE.fullmatch(raw):
        raise ValueError(f"non-canonical integer for {label}: {raw!r}")
    value = int(raw)
    if limit is not None and value > limit:
        raise ValueError(f"{label} exceeds limit {limit}: {value}")
    return value


def index_ifc(source: bytes) -> dict:
    """Independently index IFC-SPF entities, points (with absolute byte spans), and polylines."""
    pos = 3 if source.startswith(b"\xef\xbb\xbf") else 0

    def tokens():
        nonlocal pos
        end = len(source)
        while pos < end:
            match = TOKEN_RE.match(source, pos)
            if not match:
                raise ValueError(f"unexpected byte at {pos}: {source[pos:pos + 16]!r}")
            pos = match.end()
            if match.lastgroup != "skip":
                yield match.lastgroup, match[0], match.start(), match.end()

    stream = iter(tokens())

    def take(expected_kind=None, expected_upper=None):
        try:
            kind, raw, start, end = next(stream)
        except StopIteration as exc:
            raise ValueError("unexpected end of IFC source") from exc
        if expected_kind is not None and kind != expected_kind:
            raise ValueError(f"expected {expected_kind} at {start}, got {kind} ({raw!r})")
        if expected_upper is not None and raw.upper() != expected_upper:
            raise ValueError(f"expected {expected_upper!r} at {start}, got {raw!r}")
        return kind, raw, start, end

    take("iso", b"ISO-10303-21")
    take("punct", b";")
    take("key", b"HEADER")
    take("punct", b";")
    depth = 0
    while True:
        kind, raw, _, _ = take()
        if raw == b"(":
            depth += 1
        elif raw == b")":
            depth -= 1
        elif depth == 0 and kind == "key" and raw.upper() == b"ENDSEC":
            take("punct", b";")
            break
    take("key", b"DATA")
    take("punct", b";")

    entities = {}
    points = {}
    polylines = []
    polyline_map = {}

    while True:
        kind, raw, start, _ = take()
        if kind == "key" and raw.upper() == b"ENDSEC":
            take("punct", b";")
            break
        if kind != "ref":
            raise ValueError(f"expected entity declaration at {start}, got {raw!r}")
        eid = _parse_ref_id(raw)
        if eid in entities:
            raise ValueError(f"duplicate entity ID #{eid}")
        take("punct", b"=")
        _, kw_raw, _, _ = take("key")
        kw = kw_raw.upper()
        entities[eid] = kw
        take("punct", b"(")

        if kw == b"IFCCARTESIANPOINT":
            take("punct", b"(")
            coords = []
            while True:
                _, num_raw, ns, ne = take("number")
                coords.append((ns, ne, num_raw))
                _, sep, _, _ = take("punct")
                if sep == b")":
                    break
                if sep != b",":
                    raise ValueError(f"expected ',' or ')' in point #{eid}, got {sep!r}")
            take("punct", b")")
            take("punct", b";")
            if len(coords) not in (2, 3):
                raise ValueError(f"invalid coordinate count for point #{eid}: {len(coords)}")
            points[eid] = coords
        elif kw == b"IFCPOLYLINE":
            take("punct", b"(")
            refs = []
            while True:
                _, ref_raw, _, _ = take("ref")
                refs.append(_parse_ref_id(ref_raw))
                _, sep, _, _ = take("punct")
                if sep == b")":
                    break
                if sep != b",":
                    raise ValueError(f"expected ',' or ')' in polyline #{eid}, got {sep!r}")
            take("punct", b")")
            take("punct", b";")
            if len(refs) < 2:
                raise ValueError(f"short polyline #{eid}: {len(refs)} vertices")
            polylines.append((eid, refs))
            polyline_map[eid] = refs
        else:
            depth = 1
            while depth > 0:
                _, tok, _, _ = take()
                if tok == b"(":
                    depth += 1
                elif tok == b")":
                    depth -= 1
            take("punct", b";")

    take("iso", b"END-ISO-10303-21")
    take("punct", b";")
    if next(stream, None) is not None:
        raise ValueError("trailing tokens after END-ISO-10303-21;")
    return {
        "entities": entities,
        "points": points,
        "polylines": polylines,
        "polyline_map": polyline_map,
    }


def expected_verdict(index: dict, line_id: int, seg_idx: int) -> tuple:
    """Compute the independent exact Fraction verdict for one (line_id, seg_idx)."""
    refs = index["polyline_map"].get(line_id)
    if refs is None or not (0 <= seg_idx < len(refs) - 1):
        return ("U", line_id, seg_idx)
    id_a, id_b = refs[seg_idx], refs[seg_idx + 1]
    pa = index["points"].get(id_a)
    pb = index["points"].get(id_b)
    if pa is None or pb is None or len(pa) != len(pb) or len(pa) not in (2, 3):
        return ("U", line_id, seg_idx)
    va = [parse_fixed(raw) for _, _, raw in pa]
    vb = [parse_fixed(raw) for _, _, raw in pb]
    if any(v is None for v in va) or any(v is None for v in vb):
        return ("U", line_id, seg_idx)
    squared = sum((a - b) ** 2 for a, b in zip(va, vb))
    scaled = squared * SCALE_SQ
    if scaled.denominator != 1:
        raise ValueError(f"non-integer scaled squared distance: {scaled}")
    spans_a = tuple((lo, hi) for lo, hi, _ in pa)
    spans_b = tuple((lo, hi) for lo, hi, _ in pb)
    return ("S", line_id, seg_idx, scaled.numerator, id_a, spans_a, id_b, spans_b)


def format_verdict(verdict: tuple) -> bytes:
    """Serialize a verdict tuple into the canonical LF-terminated wire line."""
    if verdict[0] == "U":
        _, line_id, seg_idx = verdict
        return f"U {line_id} {seg_idx}\n".encode("ascii")
    _, line_id, seg_idx, num, id_a, spans_a, id_b, spans_b = verdict
    parts = ["S", str(line_id), str(seg_idx), str(num), str(id_a)]
    for lo, hi in spans_a:
        parts.extend((str(lo), str(hi)))
    parts.append(str(id_b))
    for lo, hi in spans_b:
        parts.extend((str(lo), str(hi)))
    return (" ".join(parts) + "\n").encode("ascii")


def replay_line(source: bytes, line: bytes, index=None) -> tuple:
    """Independently replay one S/U output line against original source bytes.

    Verifies wire formatting, entity provenance, reference order, exact byte spans
    within each endpoint point declaration, fixed-point eligibility, and exact
    Fraction squared distance. Raises ValueError on any discrepancy or tampering.
    """
    if b"\r" in line:
        raise ValueError(f"CR not permitted in output line: {line!r}")
    body = line[:-1] if line.endswith(b"\n") else line
    if not body:
        raise ValueError("empty output line")
    fields = body.split(b" ")
    if index is None:
        index = index_ifc(source)

    tag = fields[0]
    if tag == b"U":
        if len(fields) != 3:
            raise ValueError(f"malformed U line: {line!r}")
        line_id = _parse_uint(fields[1], "line_id", MAX_ID)
        seg_idx = _parse_uint(fields[2], "index", MAX_ID)
        want = expected_verdict(index, line_id, seg_idx)
        if want[0] != "U":
            raise ValueError(f"false U for supported segment #{line_id}[{seg_idx}]")
        return ("U", line_id, seg_idx)

    if tag != b"S" or len(fields) not in (14, 18):
        raise ValueError(f"malformed output line: {line!r}")

    dim = 2 if len(fields) == 14 else 3
    line_id = _parse_uint(fields[1], "line_id", MAX_ID)
    seg_idx = _parse_uint(fields[2], "index", MAX_ID)
    numerator = _parse_uint(fields[3], "numerator")

    b_pos = 5 + 2 * dim
    id_a = _parse_uint(fields[4], "idA", MAX_ID)
    id_b = _parse_uint(fields[b_pos], "idB", MAX_ID)
    spans_a = tuple(
        (_parse_uint(fields[5 + 2 * k], f"a{k}"), _parse_uint(fields[6 + 2 * k], f"b{k}"))
        for k in range(dim)
    )
    spans_b = tuple(
        (_parse_uint(fields[b_pos + 1 + 2 * k], f"a{k}"), _parse_uint(fields[b_pos + 2 + 2 * k], f"b{k}"))
        for k in range(dim)
    )

    refs = index["polyline_map"].get(line_id)
    if refs is None:
        raise ValueError(f"S line references non-polyline #{line_id}")
    if not (0 <= seg_idx < len(refs) - 1):
        raise ValueError(f"S line segment {seg_idx} out of range for #{line_id}")
    if (id_a, id_b) != (refs[seg_idx], refs[seg_idx + 1]):
        raise ValueError(
            f"endpoint mismatch for #{line_id}[{seg_idx}]: "
            f"expected ({refs[seg_idx]}, {refs[seg_idx + 1]}), got ({id_a}, {id_b})"
        )

    pa = index["points"].get(id_a)
    pb = index["points"].get(id_b)
    if pa is None or pb is None or len(pa) != dim or len(pb) != dim:
        raise ValueError(f"endpoint dimension/type mismatch for #{line_id}[{seg_idx}]")

    coords = []
    for label, vid, claimed, actual in (("A", id_a, spans_a, pa), ("B", id_b, spans_b, pb)):
        vals = []
        for k, ((lo, hi), (alo, ahi, _)) in enumerate(zip(claimed, actual)):
            if not (0 <= lo < hi <= len(source)):
                raise ValueError(f"span out of source bounds for vertex {label} #{vid}[{k}]: {(lo, hi)}")
            if (lo, hi) != (alo, ahi):
                raise ValueError(
                    f"provenance mismatch for vertex {label} #{vid}[{k}]: "
                    f"expected {(alo, ahi)} ({source[alo:ahi]!r}), got {(lo, hi)} ({source[lo:hi]!r})"
                )
            val = parse_fixed(source[lo:hi])
            if val is None:
                raise ValueError(
                    f"unsupported coordinate token in S line for #{vid}[{k}]: {source[lo:hi]!r}"
                )
            vals.append(val)
        coords.append(vals)

    squared = sum((a - b) ** 2 for a, b in zip(coords[0], coords[1]))
    if Fraction(numerator, SCALE_SQ) != squared:
        raise ValueError(
            f"squared distance mismatch for #{line_id}[{seg_idx}]: "
            f"claimed {numerator}/10^12, exact {squared}"
        )
    return ("S", line_id, seg_idx, numerator, id_a, spans_a, id_b, spans_b)


def replay_output(source: bytes, output: bytes, query=None, returncode=None, index=None) -> list:
    """Replay full CLI stdout against original IFC bytes (and optional query/exit code)."""
    if b"\r" in output:
        raise ValueError("CR byte found in output")
    if output and not output.endswith(b"\n"):
        raise ValueError(f"output missing trailing LF: {output[-40:]!r}")
    lines = output[:-1].split(b"\n") if output else []
    if index is None:
        index = index_ifc(source)
    verdicts = [replay_line(source, line + b"\n", index) for line in lines]

    if query == "ALL":
        expected_keys = [
            (lid, k) for lid, refs in index["polylines"] for k in range(len(refs) - 1)
        ]
        got_keys = [(v[1], v[2]) for v in verdicts]
        if got_keys != expected_keys:
            raise ValueError(f"ALL order/coverage mismatch: expected {expected_keys[:8]}, got {got_keys[:8]}")
        want_rc = 2 if any(v[0] == "U" for v in verdicts) else 0
        if returncode is not None and returncode != want_rc:
            raise ValueError(f"ALL exit mismatch: expected {want_rc}, got {returncode}")
    elif isinstance(query, tuple):
        if len(verdicts) != 1 or (verdicts[0][1], verdicts[0][2]) != query:
            raise ValueError(f"single query {query} mismatch: got {verdicts!r}")
        want_rc = 0 if verdicts[0][0] == "S" else 2
        if returncode is not None and returncode != want_rc:
            raise ValueError(f"single query {query} exit mismatch: expected {want_rc}, got {returncode}")
    return verdicts


def run_cli(executable: Path, prefix: bytes, source: bytes):
    return subprocess.run([executable], input=prefix + source, capture_output=True, timeout=60)


def check_valid(executable: Path, name: str, source: bytes, prefix: bytes, query, want_rc: int):
    run = run_cli(executable, prefix, source)
    if run.returncode != want_rc:
        raise ValueError(
            f"{name}: expected exit {want_rc}, got {run.returncode}, "
            f"stdout={run.stdout[:160]!r}, stderr={run.stderr[:160]!r}"
        )
    idx = index_ifc(source)
    verdicts = replay_output(source, run.stdout, query=query, returncode=run.returncode, index=idx)
    if query == "ALL":
        expected = b"".join(
            format_verdict(expected_verdict(idx, lid, k))
            for lid, refs in idx["polylines"]
            for k in range(len(refs) - 1)
        )
    else:
        expected = format_verdict(expected_verdict(idx, query[0], query[1]))
    if run.stdout != expected:
        raise ValueError(f"{name}: exact stdout mismatch\nexpected: {expected[:200]!r}\ngot:      {run.stdout[:200]!r}")
    return verdicts, run.stdout


def check_invalid(executable: Path, name: str, payload: bytes):
    run = subprocess.run([executable], input=payload, capture_output=True, timeout=60)
    if run.returncode != 1 or run.stdout != b"":
        raise ValueError(
            f"{name}: expected exit 1 and empty stdout, got exit {run.returncode}, "
            f"stdout={run.stdout[:160]!r}, stderr={run.stderr[:160]!r}"
        )


def synthetic_valid_cases():
    # Empty and polyline-free models (including unknown entities): ALL exits 0 with empty stdout.
    yield "empty-all", build()[0], b"ALL\n", "ALL", 0
    yield "no-polylines-with-unknown", build(
        b"#1=IFCCARTESIANPOINT((1.,2.));\n#2=IFCDIRECTION((0.,1.));\n#3=IFCWALL($,#1);"
    )[0], b"ALL\n", "ALL", 0

    # Provenance: BOM, mixed-case envelope/keywords, header decoys, comments, zero-padded IDs.
    prov_src = build(
        b"#007 /*a*/ = /*b*/ IfcCartesianPoint /*c*/ ( /*d*/ ( /*e*/ +001.500 /*f*/ , /*g*/ -.25 /*h*/ ) /*i*/ ) /*j*/ ;\r\n"
        b"#8=IFCCARTESIANPOINT((4.5,3.75));\n"
        b"#009=IfcPolyline(/* #99 */(#007/* ,#8 */,/* #7 */#8)/* #77 */);",
        prefix=(
            b"\xef\xbb\xbfiso-10303-21;/* ' */Header ;\r\n"
            b"File_Name('ENDSEC;DATA;#9=IFCPOLYLINE((#7,#8));');\n"
            b"File_Schema /* ) */ (('IFC4'));endsec; /*DATA;*/ Data ;"
        ),
        suffix=b"EndSec ;\nend-iso-10303-21 ;\r\n",
    )[0]
    yield "provenance-bom-comments-all", prov_src, b"ALL\n", "ALL", 0
    yield "provenance-bom-comments-single-padded", prov_src, b"00009 0000\n", (9, 0), 0

    # Forward references, source line order (non-monotonic IDs), repeated/closed vertices, 2D & 3D, u32::MAX & #0.
    fwd_src = build(
        b"#4294967295=IFCPOLYLINE((#0005,#20,#5));\n"
        b"#11=IfcPolyline((#30,#31,#30,#32));\n"
        b"#0=IFCPOLYLINE((#20,#20));\n"
        b"#30=IFCCARTESIANPOINT((1.,2.,3.));\n"
        b"#99=IFCWALL(#30,#0);\n"
        b"#005=IFCCARTESIANPOINT((0.,0.));\n"
        b"#31=IFCCARTESIANPOINT((4.,6.,15.));\n"
        b"#20=IFCCARTESIANPOINT((3.,4.));\n"
        b"#32=IFCCARTESIANPOINT((1,2,3));"
    )[0]
    yield "forward-order-2d-3d-bounds-all", fwd_src, b"ALL\n", "ALL", 0
    yield "forward-single-max-id-seg1", fwd_src, b"4294967295 1\n", (4294967295, 1), 0
    yield "forward-single-3d-seg2", fwd_src, b"11 2\n", (11, 2), 0
    yield "forward-single-zero-id", fwd_src, b"0 0\n", (0, 0), 0

    # Tiny nonzero decimals, signed zeros, trailing/leading dots, leading zeros, exact 6 fractional digits, point #0.
    tiny_src = build(
        b"#000=IFCCARTESIANPOINT((-0.,+0.0));\n"
        b"#2=IFCCARTESIANPOINT((0.000001,.000000));\n"
        b"#3=IFCCARTESIANPOINT((0.000000,-0.0));\n"
        b"#4=IFCCARTESIANPOINT((0.,0.,0.));\n"
        b"#5=IFCCARTESIANPOINT((.000001,-.000001,+.000001));\n"
        b"#6=IFCCARTESIANPOINT((+0000000000000.000004,-000000000000.000005,000000.000001));\n"
        b"#10=IFCPOLYLINE((#0,#2,#3,#0));\n"
        b"#11=IFCPOLYLINE((#4,#5,#6));"
    )[0]
    yield "tiny-nonzero-and-zeros-all", tiny_src, b"ALL\n", "ALL", 0
    yield "tiny-nonzero-unit-2d", tiny_src, b"10 0\n", (10, 0), 0
    yield "tiny-nonzero-3d", tiny_src, b"11 0\n", (11, 0), 0

    # Exact range boundaries (+/-1000) including 12*10^18 (> i64::MAX, fits u64).
    range_src = build(
        b"#1=IFCCARTESIANPOINT((-1000.,-1000.000000,-1000));\n"
        b"#2=IFCCARTESIANPOINT((+1000,+1000.,1000.000000));\n"
        b"#3=IFCCARTESIANPOINT((-999.999999,+0000000001000.000000));\n"
        b"#4=IFCCARTESIANPOINT((999.999999,-1000.));\n"
        b"#10=IFCPOLYLINE((#1,#2));\n"
        b"#11=IFCPOLYLINE((#3,#4));"
    )[0]
    yield "range-bounds-u64-max-diag-all", range_src, b"ALL\n", "ALL", 0
    yield "range-bounds-u64-max-diag-single", range_src, b"10 0\n", (10, 0), 0

    # Unsupported segments (exit 2): precision >6, tiny <10^-6, 7 trailing zeros, exponents, |c|>1000, >u32 whole.
    unsup_src = build(
        b"#1=IFCCARTESIANPOINT((0.,0.));\n"
        b"#2=IFCCARTESIANPOINT((3.,4.));\n"
        b"#3=IFCCARTESIANPOINT((0.0000001,0.));\n"
        b"#4=IFCCARTESIANPOINT((0.0000000,0.));\n"
        b"#5=IFCCARTESIANPOINT((0e0,0.));\n"
        b"#6=IFCCARTESIANPOINT((1e-9999,0.));\n"
        b"#7=IFCCARTESIANPOINT((1.0E+0,0.));\n"
        b"#8=IFCCARTESIANPOINT((1000.000001,0.));\n"
        b"#9=IFCCARTESIANPOINT((-1000.000001,0.));\n"
        b"#10=IFCCARTESIANPOINT((4294967296.,0.));\n"
        b"#11=IFCCARTESIANPOINT((99999999999999999999.0,0.));\n"
        b"#12=IFCDIRECTION((1.,0.));\n"
        b"#13=IFCWALL($);\n"
        b"#20=IFCPOLYLINE((#1,#2,#3,#2,#1));\n"
        b"#21=IFCPOLYLINE((#1,#4));\n"
        b"#22=IFCPOLYLINE((#1,#5));\n"
        b"#23=IFCPOLYLINE((#1,#6));\n"
        b"#24=IFCPOLYLINE((#1,#7));\n"
        b"#25=IFCPOLYLINE((#1,#8));\n"
        b"#26=IFCPOLYLINE((#1,#9));\n"
        b"#27=IFCPOLYLINE((#1,#10));\n"
        b"#28=IFCPOLYLINE((#1,#11));"
    )[0]
    yield "mixed-supported-and-unsupported-all", unsup_src, b"ALL\n", "ALL", 2
    yield "mixed-supported-seg0-ok", unsup_src, b"20 0\n", (20, 0), 0
    yield "mixed-supported-seg3-ok", unsup_src, b"20 3\n", (20, 3), 0
    yield "unsup-tiny-7frac", unsup_src, b"20 1\n", (20, 1), 2
    yield "unsup-seven-zero-frac", unsup_src, b"21 0\n", (21, 0), 2
    yield "unsup-zero-exponent", unsup_src, b"22 0\n", (22, 0), 2
    yield "unsup-tiny-exponent", unsup_src, b"23 0\n", (23, 0), 2
    yield "unsup-one-exponent", unsup_src, b"24 0\n", (24, 0), 2
    yield "unsup-over-pos-1000", unsup_src, b"25 0\n", (25, 0), 2
    yield "unsup-under-neg-1000", unsup_src, b"26 0\n", (26, 0), 2
    yield "unsup-whole-u32-overflow", unsup_src, b"27 0\n", (27, 0), 2
    yield "unsup-whole-huge", unsup_src, b"28 0\n", (28, 0), 2

    # Out-of-range index, non-polyline IDs, and absent IDs (exit 2, U line).
    yield "out-of-range-next", unsup_src, b"20 4\n", (20, 4), 2
    yield "out-of-range-u32-max", unsup_src, b"20 4294967295\n", (20, 4294967295), 2
    yield "out-of-range-padded", unsup_src, b"0020 0004\n", (20, 4), 2
    yield "non-polyline-point", unsup_src, b"1 0\n", (1, 0), 2
    yield "non-polyline-direction", unsup_src, b"12 0\n", (12, 0), 2
    yield "non-polyline-unknown", unsup_src, b"13 0\n", (13, 0), 2
    yield "absent-id", unsup_src, b"9999 0\n", (9999, 0), 2
    yield "absent-max-id", unsup_src, b"4294967295 0\n", (4294967295, 0), 2


def synthetic_invalid_cases():
    valid_ifc = build(
        b"#1=IFCCARTESIANPOINT((0.,0.));\n"
        b"#2=IFCCARTESIANPOINT((3.,4.));\n"
        b"#10=IFCPOLYLINE((#1,#2));"
    )[0]

    # Malformed queries (exit 1, empty stdout).
    for name, prefix in (
        ("query-empty", b""),
        ("query-all-no-lf", b"ALL"),
        ("query-all-crlf", b"ALL\r\n"),
        ("query-all-trailing-space", b"ALL \n"),
        ("query-all-leading-space", b" ALL\n"),
        ("query-all-lowercase", b"all\n"),
        ("query-hash-id", b"#10 0\n"),
        ("query-missing-index", b"10\n"),
        ("query-missing-index-space", b"10 \n"),
        ("query-leading-space", b" 10 0\n"),
        ("query-double-space", b"10  0\n"),
        ("query-trailing-space", b"10 0 \n"),
        ("query-crlf", b"10 0\r\n"),
        ("query-tab", b"10\t0\n"),
        ("query-extra-field", b"10 0 1\n"),
        ("query-neg-id", b"-10 0\n"),
        ("query-plus-id", b"+10 0\n"),
        ("query-neg-index", b"10 -1\n"),
        ("query-plus-index", b"10 +0\n"),
        ("query-alpha-id", b"abc 0\n"),
        ("query-alpha-index", b"10 xyz\n"),
        ("query-id-u32-overflow", b"4294967296 0\n"),
        ("query-index-u32-overflow", b"10 4294967296\n"),
        ("query-id-huge-overflow", b"99999999999999999999 0\n"),
        ("query-index-huge-overflow", b"10 99999999999999999999\n"),
    ):
        yield name, prefix + (valid_ifc if name not in ("query-empty", "query-all-no-lf") else b"")
    yield "query-single-no-lf", b"10 0"

    # Invalid IFC inputs (exit 1, empty stdout under both ALL and single query).
    bad_files = [
        ("ifc-empty", b""),
        ("ifc-no-envelope", b"#1=IFCCARTESIANPOINT((0.,0.));"),
        ("ifc-bad-header", OPEN + b"X('broken);" + DATA + b"#1=IFCCARTESIANPOINT((0.,0.));\n" + CLOSE),
        ("ifc-trailing-junk", valid_ifc + b"X"),
        ("ifc-duplicate-id", build(b"#1=IFCCARTESIANPOINT((0.,0.));#001=IFCCARTESIANPOINT((1.,1.));")[0]),
        ("ifc-dangling-ref", build(b"#1=IFCCARTESIANPOINT((0.,0.));#10=IFCPOLYLINE((#1,#99));")[0]),
        ("ifc-decl-id-overflow", build(b"#4294967296=IFCCARTESIANPOINT((0.,0.));")[0]),
        ("ifc-ref-id-overflow", build(b"#1=IFCCARTESIANPOINT((0.,0.));#10=IFCPOLYLINE((#1,#4294967296));")[0]),
        ("ifc-polyline-wrong-type-dir", build(
            b"#1=IFCCARTESIANPOINT((0.,0.));#2=IFCDIRECTION((1.,0.));#10=IFCPOLYLINE((#1,#2));"
        )[0]),
        ("ifc-polyline-wrong-type-forward-dir", build(
            b"#10=IFCPOLYLINE((#1,#2));#1=IFCCARTESIANPOINT((0.,0.));#2=IFCDIRECTION((1.,0.));"
        )[0]),
        ("ifc-polyline-wrong-type-unknown", build(
            b"#1=IFCCARTESIANPOINT((0.,0.));#2=IFCWALL($);#10=IFCPOLYLINE((#1,#2));"
        )[0]),
        ("ifc-polyline-wrong-type-self", build(
            b"#1=IFCCARTESIANPOINT((0.,0.));#10=IFCPOLYLINE((#1,#10));"
        )[0]),
        ("ifc-polyline-mixed-2d-3d", build(
            b"#1=IFCCARTESIANPOINT((0.,0.));#2=IFCCARTESIANPOINT((1.,2.,3.));#10=IFCPOLYLINE((#1,#2));"
        )[0]),
        ("ifc-polyline-mixed-3d-2d", build(
            b"#1=IFCCARTESIANPOINT((1.,2.,3.));#2=IFCCARTESIANPOINT((0.,0.));#10=IFCPOLYLINE((#1,#2));"
        )[0]),
        ("ifc-polyline-mixed-third-vertex", build(
            b"#1=IFCCARTESIANPOINT((0.,0.));#2=IFCCARTESIANPOINT((3.,4.));"
            b"#3=IFCCARTESIANPOINT((5.,6.,7.));#10=IFCPOLYLINE((#1,#2,#3));"
        )[0]),
        ("ifc-polyline-mixed-forward", build(
            b"#10=IFCPOLYLINE((#1,#2));#1=IFCCARTESIANPOINT((0.,0.));#2=IFCCARTESIANPOINT((1.,2.,3.));"
        )[0]),
        ("ifc-polyline-single-point", build(
            b"#1=IFCCARTESIANPOINT((0.,0.));#10=IFCPOLYLINE((#1));"
        )[0]),
        ("ifc-point-1d", build(b"#1=IFCCARTESIANPOINT((1.));")[0]),
        ("ifc-point-4d", build(b"#1=IFCCARTESIANPOINT((1.,2.,3.,4.));")[0]),
        ("ifc-zero-direction-elsewhere", build(
            b"#1=IFCCARTESIANPOINT((0.,0.));#2=IFCCARTESIANPOINT((3.,4.));"
            b"#10=IFCPOLYLINE((#1,#2));#99=IFCDIRECTION((0.,0.));"
        )[0]),
    ]
    for name, bad in bad_files:
        yield f"{name}-all", b"ALL\n" + bad
        yield f"{name}-single", b"10 0\n" + bad
    # Invalid IFC must beat absent-ID U (exit 1, not exit 2).
    yield "ifc-invalid-beats-absent-query", b"9999 0\n" + bad_files[-1][1]


def check_replay_adversarial(executable: Path):
    """Verify replay accepts real CLI output and rejects same-distance endpoint/span tampering."""
    source = build(
        b"#1=IFCCARTESIANPOINT((0.,0.));\n"
        b"#2=IFCCARTESIANPOINT((3.,4.));\n"
        b"#3=IFCCARTESIANPOINT((3.,4.));\n"
        b"#4=IFCCARTESIANPOINT((4.,3.));\n"
        b"#5=IFCCARTESIANPOINT((-3.,4.));\n"
        b"#6=IFCCARTESIANPOINT((1e-2,0.));\n"
        b"#10=IFCPOLYLINE((#1,#2));\n"
        b"#11=IFCPOLYLINE((#1,#6));"
    )[0]
    idx = index_ifc(source)
    _, real_s = check_valid(executable, "tamper-baseline-s", source, b"10 0\n", (10, 0), 0)
    _, real_u = check_valid(executable, "tamper-baseline-u", source, b"11 0\n", (11, 0), 2)
    assert real_u == b"U 11 0\n"

    # Parse real_s fields: S line_id idx num idA a0 b0 a1 b1 idB c0 d0 c1 d1
    toks = real_s.rstrip(b"\n").split(b" ")
    assert toks[:5] == [b"S", b"10", b"0", b"25000000000000", b"1"], toks
    p1 = idx["points"][1]
    p2 = idx["points"][2]
    p3 = idx["points"][3]
    p4 = idx["points"][4]
    p5 = idx["points"][5]
    p6 = idx["points"][6]

    def fmt_s(lid, seg, num, ia, sa, ib, sb):
        return format_verdict(("S", lid, seg, num, ia, sa, ib, sb))

    s1 = tuple((a, b) for a, b, _ in p1)
    s2 = tuple((a, b) for a, b, _ in p2)
    s3 = tuple((a, b) for a, b, _ in p3)
    s4 = tuple((a, b) for a, b, _ in p4)
    s5 = tuple((a, b) for a, b, _ in p5)
    s6 = tuple((a, b) for a, b, _ in p6)

    tampered = [
        # Same numeric distance (25), but endpoints swapped (#2 -> #1 instead of #1 -> #2).
        ("swapped-endpoints-same-dist", fmt_s(10, 0, 25 * SCALE_SQ, 2, s2, 1, s1), (10, 0)),
        # Same numeric distance (25) and identical coordinates (3.,4.), wrong point ID #3.
        ("substituted-identical-point-same-dist", fmt_s(10, 0, 25 * SCALE_SQ, 1, s1, 3, s3), (10, 0)),
        # Same numeric distance (25), equidistant rotated point #4 (4.,3.).
        ("substituted-rotated-point-same-dist", fmt_s(10, 0, 25 * SCALE_SQ, 1, s1, 4, s4), (10, 0)),
        # Same numeric distance (25), equidistant reflected point #5 (-3.,4.).
        ("substituted-reflected-point-same-dist", fmt_s(10, 0, 25 * SCALE_SQ, 1, s1, 5, s5), (10, 0)),
        # Same point ID #2 and identical raw bytes b"3.", but x-span stolen from #3.
        ("displaced-span-same-bytes-same-dist", fmt_s(10, 0, 25 * SCALE_SQ, 1, s1, 2, (s3[0], s2[1])), (10, 0)),
        # Same point ID #2 and spans inside #2, but x/y spans swapped -> (4.,3.), same dist 25!
        ("swapped-coord-spans-same-dist", fmt_s(10, 0, 25 * SCALE_SQ, 1, s1, 2, (s2[1], s2[0])), (10, 0)),
        # Unshifted spans (+4 bytes, as if ALL\n prefix were included).
        (
            "prefix-shifted-spans",
            fmt_s(10, 0, 25 * SCALE_SQ, 1, tuple((a + 4, b + 4) for a, b in s1), 2, tuple((a + 4, b + 4) for a, b in s2)),
            (10, 0),
        ),
        # Numerator perturbed by +/- 1 (10^-12).
        ("numerator-plus-one", fmt_s(10, 0, 25 * SCALE_SQ + 1, 1, s1, 2, s2), (10, 0)),
        ("numerator-minus-one", fmt_s(10, 0, 25 * SCALE_SQ - 1, 1, s1, 2, s2), (10, 0)),
        # False U for supported segment, and false S for unsupported exponent segment.
        ("false-u-for-supported", b"U 10 0\n", (10, 0)),
        ("false-s-for-exponent", fmt_s(11, 0, 100000000, 1, s1, 6, s6), (11, 0)),
        # Non-canonical formatting.
        ("non-canonical-leading-zero", real_s.replace(b"S 10 ", b"S 010 "), (10, 0)),
        ("non-canonical-crlf", real_s[:-1] + b"\r\n", (10, 0)),
        ("non-canonical-trailing-space", real_s[:-1] + b" \n", (10, 0)),
    ]

    for name, bad_out, query in tampered:
        try:
            replay_output(source, bad_out, query=query, index=idx)
        except ValueError:
            pass
        else:
            raise ValueError(f"replay failed to reject tampered output: {name} ({bad_out!r})")

    # Mutating source coordinate byte must invalidate the previously valid real output.
    altered_source = source.replace(b"#2=IFCCARTESIANPOINT((3.,4.));", b"#2=IFCCARTESIANPOINT((3.,5.));", 1)
    assert altered_source != source
    try:
        replay_output(altered_source, real_s, query=(10, 0))
    except ValueError:
        pass
    else:
        raise ValueError("replay failed to reject real output against altered source")
    return len(tampered) + 1


def pinned_ac20(executable: Path, model_path: Path):
    """Pinned independent physical-line inventory and full verdict check for AC20-FZK-Haus.ifc."""
    source = model_path.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    if digest != real_model.SHA256:
        raise ValueError(f"expected AC20-FZK-Haus.ifc SHA-256 {real_model.SHA256}, got {digest}")
    body = real_model.data_body(model_path)
    if not body.startswith(b"\n"):
        raise ValueError("expected LF after DATA; in pinned model")

    entities = {}
    points = {}
    polylines = []
    polyline_map = {}
    invalid_records = 0

    pos = 1
    while pos < len(body):
        row = real_model.ROW.match(body, pos)
        if not row:
            raise ValueError(f"unexpected fixture layout at DATA byte {pos}")
        eid = int(row[1])
        kw = row[2].upper()
        entities[eid] = kw
        args_start = row.end(2)
        args = body[args_start:row.end() - 2]
        if kw == b"IFCCARTESIANPOINT":
            if not (args.startswith(b"((") and args.endswith(b"))")):
                invalid_records += 1
            else:
                toks = args[2:-2].split(b",")
                if len(toks) not in (2, 3):
                    invalid_records += 1
                else:
                    off = real_model.DATA_START + args_start + 2
                    coords = []
                    for tok in toks:
                        coords.append((off, off + len(tok), tok))
                        off += len(tok) + 1
                    points[eid] = coords
        elif kw == b"IFCPOLYLINE":
            if not (args.startswith(b"((") and args.endswith(b"))")):
                invalid_records += 1
            else:
                toks = args[2:-2].split(b",")
                refs = [int(t[1:]) for t in toks]
                if len(refs) < 2:
                    invalid_records += 1
                else:
                    polylines.append((eid, refs))
                    polyline_map[eid] = refs
        pos = row.end()

    index = {
        "entities": entities,
        "points": points,
        "polylines": polylines,
        "polyline_map": polyline_map,
    }

    expected_lines = []
    eligible = unsupported = elig_2d = elig_3d = 0
    unsup_reasons = Counter()
    first_eligible_line = None

    for eid, refs in polylines:
        for k in range(len(refs) - 1):
            verdict = expected_verdict(index, eid, k)
            line = format_verdict(verdict)
            expected_lines.append(line)
            if verdict[0] == "S":
                eligible += 1
                if len(verdict[5]) == 2:
                    elig_2d += 1
                else:
                    elig_3d += 1
                if first_eligible_line is None:
                    first_eligible_line = line
            else:
                unsupported += 1
                pa = points[refs[k]]
                pb = points[refs[k + 1]]
                for _, _, tok in pa + pb:
                    if parse_fixed(tok) is None:
                        if b"e" in tok.lower():
                            unsup_reasons["exponent"] += 1
                        elif b"." in tok and len(tok.split(b".")[1]) > 6:
                            unsup_reasons["frac_gt_6"] += 1
                        else:
                            unsup_reasons["range"] += 1
                        break

    counts = (len(points), len(polylines), eligible + unsupported, eligible, unsupported, invalid_records)
    if counts != (11359, 355, 1340, 507, 833, 0):
        raise ValueError(f"pinned AC20 inventory changed: {counts}")
    if (elig_2d, elig_3d) != (335, 172) or dict(unsup_reasons) != {"frac_gt_6": 828, "exponent": 5}:
        raise ValueError(f"pinned AC20 breakdown changed: 2d={elig_2d}, 3d={elig_3d}, unsup={dict(unsup_reasons)}")
    if first_eligible_line != AC20_FIRST_ELIGIBLE:
        raise ValueError(f"unexpected first eligible AC20 line: {first_eligible_line!r}")

    # Verify raw provenance bytes and exact Fraction on first eligible example.
    assert source[387376:387378] == b"0." and source[387379:387384] == b"-0.24"
    assert source[387415:387419] == b"4.29" and source[387420:387425] == b"-0.24"
    assert Fraction(18404100000000, SCALE_SQ) == Fraction(429, 100) ** 2

    # Full ALL batch run: assert exit 2, exact byte match on all 1,340 verdicts, and full replay.
    run = run_cli(executable, b"ALL\n", source)
    if run.returncode != 2:
        raise ValueError(f"AC20 ALL: expected exit 2, got {run.returncode}, stderr={run.stderr[:160]!r}")
    expected_all = b"".join(expected_lines)
    if run.stdout != expected_all:
        exp_rows = expected_all.splitlines(keepends=True)
        got_rows = run.stdout.splitlines(keepends=True)
        for i, (e, g) in enumerate(zip(exp_rows, got_rows), 1):
            if e != g:
                raise ValueError(f"AC20 ALL mismatch at line {i}: expected {e!r}, got {g!r}")
        raise ValueError(f"AC20 ALL line count mismatch: expected {len(exp_rows)}, got {len(got_rows)}")
    replay_output(source, run.stdout, query="ALL", returncode=run.returncode, index=index)

    # Single-segment queries on AC20: first eligible 2D, first eligible 3D, first unsupported, OOR, non-polyline.
    for label, prefix, query, want_rc, exact_line in (
        ("AC20-first-eligible-2d", b"14992 0\n", (14992, 0), 0, AC20_FIRST_ELIGIBLE),
        ("AC20-first-eligible-3d", b"76501 0\n", (76501, 0), 0, None),
        ("AC20-first-unsupported", b"15693 0\n", (15693, 0), 2, b"U 15693 0\n"),
        ("AC20-out-of-range", b"14992 4\n", (14992, 4), 2, b"U 14992 4\n"),
        ("AC20-non-polyline-point", b"14984 0\n", (14984, 0), 2, b"U 14984 0\n"),
    ):
        single = run_cli(executable, prefix, source)
        if single.returncode != want_rc:
            raise ValueError(f"{label}: expected exit {want_rc}, got {single.returncode}")
        if exact_line is not None and single.stdout != exact_line:
            raise ValueError(f"{label}: expected {exact_line!r}, got {single.stdout!r}")
        replay_output(source, single.stdout, query=query, returncode=single.returncode, index=index)

    # Same-distance swapped-endpoint tamper on real AC20 first eligible output must fail replay.
    swapped_ac20 = (
        b"S 14992 0 18404100000000 "
        b"14986 387415 387419 387420 387425 "
        b"14984 387376 387378 387379 387384\n"
    )
    try:
        replay_line(source, swapped_ac20, index=index)
    except ValueError:
        pass
    else:
        raise ValueError("replay failed to reject swapped AC20 endpoints with same distance")

    print(
        f"AC20-FZK-Haus.ifc passed (exit 2): {len(points)} points, {len(polylines)} polylines, "
        f"{eligible + unsupported} segments ({eligible} supported [2D={elig_2d}, 3D={elig_3d}], "
        f"{unsupported} unsupported [frac>6={unsup_reasons['frac_gt_6']}, exp={unsup_reasons['exponent']}], "
        f"{invalid_records} invalid); first eligible: {AC20_FIRST_ELIGIBLE.decode().strip()}."
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("executable", type=Path)
    cli.add_argument("--model", type=Path, help="optional pinned AC20-FZK-Haus.ifc")
    args = cli.parse_args()
    executable = args.executable.absolute()

    seen = set()
    counts = Counter()

    for name, source, prefix, query, want_rc in synthetic_valid_cases():
        if name in seen:
            raise ValueError(f"duplicate test name: {name}")
        seen.add(name)
        check_valid(executable, name, source, prefix, query, want_rc)
        counts[want_rc] += 1

    for name, payload in synthetic_invalid_cases():
        if name in seen:
            raise ValueError(f"duplicate test name: {name}")
        seen.add(name)
        check_invalid(executable, name, payload)
        counts[1] += 1

    tamper_count = check_replay_adversarial(executable)
    print(
        f"Segments checks passed: {sum(counts.values())} CLI cases "
        f"(exit counts {dict(sorted(counts.items()))}) and {tamper_count} replay tamper rejections."
    )

    if args.model:
        pinned_ac20(executable, args.model)
    else:
        print("Pinned AC20 check skipped. Supply --model AC20-FZK-Haus.ifc to include it.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
