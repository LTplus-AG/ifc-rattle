"""Independent adversarial fixtures for the unified checked field ledger CLI.

Exercises both compiled revisions (IFC4 via b"4\\n" and IFC4X3 DEV via b"3\\n")
on tiny self-contained STEP models:
- substitution of optional IfcWall.OwnerHistory and GlobalId spelling boundaries
- invented required slots vs genuine mandatory/optional/derived policies
- wrong arity (short, empty, zero-arity, excess -> policy 255 / verdict 6)
- signed bare decimals (positive/nonnegative/zero/negative/non-bare)
- wrapped IfcPositiveRatioMeasure (negative/zero/positive/decoy/trivia)
- string, comment, header, and nested-list decoys
- case folding, UTF-8 BOM, and exterior/interior STEP trivia with exact spans
- row/field ordering, leading-zero and boundary IDs, omissions, forward refs
- malformed envelopes, syntax, duplicate IDs, dangling links, unknown keywords

Does not assume full EXPRESS type, aggregate, or non-sign WHERE proofs.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys

from unsupported import answered, unsupported

REV_IFC4 = b"4\n"
REV_IFC4X3 = b"3\n"
REVISIONS = (REV_IFC4, REV_IFC4X3)

# Pinned (table_index, policy_string) pairs for the subset of entities used in
# these fixtures across IFC4_ADD2_TC1 (776 entries) and IFC4X3_DEV (876 entries).
TABLES = {
    REV_IFC4: {
        "IFCACTIONREQUEST": (0, "711111111"),
        "IFCAXIS2PLACEMENT2D": (31, "01"),
        "IFCBEAMSTANDARDCASE": (34, "711111111"),
        "IFCBLOCK": (37, "0333"),
        "IFCBOUNDEDCURVE": (48, ""),
        "IFCCARTESIANPOINT": (75, "0"),
        "IFCCARTESIANPOINTLIST2D": (77, "0"),
        "IFCCSHAPEPROFILEDEF": (156, "01133336"),
        "IFCCURVESTYLEFONTPATTERN": (166, "53"),
        "IFCDERIVEDUNIT": (171, "001"),
        "IFCDOOR": (191, "7111111144111"),
        "IFCLOCALPLACEMENT": (349, "10"),
        "IFCOWNERHISTORY": (404, "00111110"),
        "IFCPERSON": (411, "11111111"),
        "IFCPROJECTEDCRS": (459, "0111111"),
        "IFCPROPERTYSINGLEVALUE": (475, "0111"),
        "IFCQUANTITYCOUNT": (487, "01151"),
        "IFCQUANTITYLENGTH": (488, "01151"),
        "IFCSIUNIT": (600, "2010"),
        "IFCSWEPTDISKSOLIDPOLYGONAL": (686, "034114"),
        "IFCWALL": (757, "711111111"),
        "IFCZSHAPEPROFILEDEF": (775, "011333366"),
    },
    REV_IFC4X3: {
        "IFCACTIONREQUEST": (0, "711111111"),
        "IFCALIGNMENTCANT": (18, "71111113"),
        "IFCALIGNMENTHORIZONTALSEGMENT": (21, "110000540"),
        "IFCAXIS2PLACEMENT2D": (40, "01"),
        "IFCBLOCK": (48, "0333"),
        "IFCBOUNDEDCURVE": (60, ""),
        "IFCBRIDGE": (64, "7111111111"),
        "IFCCARTESIANPOINT": (92, "0"),
        "IFCCARTESIANPOINTLIST2D": (94, "01"),
        "IFCCSHAPEPROFILEDEF": (178, "01133336"),
        "IFCCURVESTYLEFONTPATTERN": (189, "53"),
        "IFCDERIVEDUNIT": (196, "0011"),
        "IFCDOOR": (220, "7111111144111"),
        "IFCLOCALPLACEMENT": (401, "10"),
        "IFCOWNERHISTORY": (466, "00111110"),
        "IFCPERSON": (475, "11111111"),
        "IFCPROJECTEDCRS": (524, "1111111"),
        "IFCPROPERTYSINGLEVALUE": (540, "0111"),
        "IFCQUANTITYCOUNT": (551, "01151"),
        "IFCQUANTITYLENGTH": (552, "01151"),
        "IFCSIUNIT": (689, "2010"),
        "IFCSWEPTDISKSOLIDPOLYGONAL": (774, "034116"),
        "IFCWALL": (859, "711111111"),
        "IFCZSHAPEPROFILEDEF": (875, "011333366"),
    },
}

GOOD_GUID = b"'2O2Fr$t4X7Zf8NOew3FLOH'"
ZERO_GUID = b"'0000000000000000000000'"
MAX_GUID = b"'3_$zZaA90123456789abcd'"


@dataclass(frozen=True)
class Field:
    token: bytes
    verdict: int
    lead: bytes = b""
    trail: bytes = b""


@dataclass(frozen=True)
class Row:
    rid: int
    keyword: bytes
    fields: tuple
    id_raw: bytes = None
    lead: bytes = b""
    before_eq: bytes = b""
    after_eq: bytes = b""
    after_kw: bytes = b""
    before_close: bytes = b""
    before_semi: bytes = b""
    trail: bytes = b"\n"


def f(token: bytes, verdict: int, lead: bytes = b"", trail: bytes = b"") -> Field:
    return Field(token, verdict, lead, trail)


def wrap_step(body: bytes, header: bytes = b"FILE_SCHEMA(('IFC4'));\n",
              bom: bool = False, lower: bool = False,
              tail_ws: bytes = b"\n") -> tuple[bytes, int]:
    """Assemble one STEP file and return (source_bytes, data_body_offset)."""
    p = b"\xef\xbb\xbf" if bom else b""
    if lower:
        prefix = p + b"iso-10303-21;\nheader;\n" + header + b"endsec;\ndata;\n"
        suffix = b"endsec;\nend-iso-10303-21;" + tail_ws
    else:
        prefix = p + b"ISO-10303-21;\nHEADER;\n" + header + b"ENDSEC;\nDATA;\n"
        suffix = b"ENDSEC;\nEND-ISO-10303-21;" + tail_ws
    return prefix + body + suffix, len(prefix)


def build_model(rev: bytes, rows: list[Row], *,
                header: bytes = b"FILE_SCHEMA(('IFC4'));\n",
                bom: bool = False, lower: bool = False,
                body_prefix: bytes = b"", body_suffix: bytes = b"",
                tail_ws: bytes = b"\n") -> tuple[bytes, bytes]:
    """Build a STEP file and its exact expected canonical ASCII ledger bytes."""
    if rev == REV_IFC4X3:
        header = header.replace(b"'IFC4'", b"'IFC4X3_ADD2'")
    table = TABLES[rev]
    parts = [body_prefix]
    rel_pos = len(body_prefix)
    recorded = []
    for r in rows:
        id_bytes = r.id_raw if r.id_raw is not None else str(r.rid).encode("ascii")
        head = (r.lead + b"#" + id_bytes + r.before_eq + b"="
                + r.after_eq + r.keyword + r.after_kw + b"(")
        parts.append(head)
        rel_pos += len(head)
        spans = []
        for idx, item in enumerate(r.fields):
            if idx:
                parts.append(b",")
                rel_pos += 1
            if item.lead:
                parts.append(item.lead)
                rel_pos += len(item.lead)
            start = rel_pos
            parts.append(item.token)
            rel_pos += len(item.token)
            end = rel_pos
            spans.append((start, end, item.token, item.verdict))
            if item.trail:
                parts.append(item.trail)
                rel_pos += len(item.trail)
        tail = r.before_close + b")" + r.before_semi + b";" + r.trail
        parts.append(tail)
        rel_pos += len(tail)
        recorded.append((r, spans))
    parts.append(body_suffix)
    source, base = wrap_step(b"".join(parts), header=header, bom=bom,
                             lower=lower, tail_ws=tail_ws)

    lines = []
    for r, spans in recorded:
        key = r.keyword.decode("ascii").upper()
        table_index, slots = table[key]
        status = int(len(spans) != len(slots)) + 2 * int(key == "IFCBOUNDEDCURVE")
        nums = [str(r.rid), str(table_index), str(len(slots)), str(status)]
        for idx, (s, e, tok, verdict) in enumerate(spans):
            abs_s, abs_e = base + s, base + e
            assert source[abs_s:abs_e] == tok, (source[abs_s:abs_e], tok)
            policy = ord(slots[idx]) if idx < len(slots) else 255
            nums.extend((str(abs_s), str(abs_e), str(policy), str(verdict)))
        lines.append(("R " + " ".join(nums) + "\n").encode("ascii"))
    return source, b"".join(lines)


class Runner:
    def __init__(self, executable: Path):
        self.exe = executable
        self.accepted = 0
        self.rejected = 0

    def _run(self, rev: bytes, source: bytes):
        return subprocess.run(
            [self.exe], input=rev + source,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        )

    def expect_ok(self, name: str, rev: bytes, source: bytes, expected: bytes):
        res = self._run(rev, source)
        if res.returncode != 0 or res.stdout != expected:
            raise AssertionError(
                f"{name} (rev={rev!r}): expected exit 0 and {expected!r}, "
                f"got exit {res.returncode}, stdout={res.stdout!r}, stderr={res.stderr!r}\n"
                f"source={source!r}"
            )
        self.accepted += 1

    def expect_reject(self, name: str, rev: bytes, source: bytes):
        res = self._run(rev, source)
        if not (answered(res) if unsupported(source) else res.returncode == 1 and res.stdout == b""):
            raise AssertionError(
                f"{name} (rev={rev!r}): expected exit 1 with empty stdout, or 65 if it isn't supported, "
                f"got exit {res.returncode}, stdout={res.stdout!r}, stderr={res.stderr!r}\n"
                f"source={source!r}"
            )
        self.rejected += 1


def wall_fields(guid, owner, *rest):
    tail = list(rest) + [f(b"$", 0)] * (7 - len(rest))
    return (guid, owner, *tail)


def test_wall_owner_history_and_globalid(run: Runner):
    """Substitution of optional IfcWall.OwnerHistory and GlobalId boundaries."""
    for rev in REVISIONS:
        # 1. Optional OwnerHistory omitted ($) -> verdict 0 (not IFC2x3 mandatory).
        src, exp = build_model(rev, [
            Row(1, b"IFCWALL", wall_fields(f(GOOD_GUID, 0), f(b"$", 0))),
        ])
        run.expect_ok("wall_owner_omitted", rev, src, exp)

        # 2. OwnerHistory pointing to genuine IfcOwnerHistory, wrong-type entity,
        #    self-reference, derived marker '*', wrapped ratios, string decoys.
        #    Also tests that full EXPRESS type checking is NOT assumed.
        src, exp = build_model(rev, [
            Row(10, b"IFCCARTESIANPOINT", (f(b"(0.,0.)", 0),)),
            Row(11, b"IFCOWNERHISTORY", (
                f(b"#10", 0), f(b"#10", 0), f(b"$", 0), f(b".NOCHANGE.", 0),
                f(b"$", 0), f(b"$", 0), f(b"$", 0), f(b"0", 0),
            )),
            Row(1, b"IFCWALL", wall_fields(f(GOOD_GUID, 0), f(b"#11", 0))),
            Row(2, b"IFCWALL", wall_fields(f(ZERO_GUID, 0), f(b"#10", 0))),
            Row(3, b"IFCWALL", wall_fields(f(MAX_GUID, 0), f(b"#3", 0))),
            Row(4, b"IFCWALL", wall_fields(f(GOOD_GUID, 0), f(b"*", 2))),
            Row(5, b"IFCWALL", wall_fields(f(GOOD_GUID, 0), f(b"IFCPOSITIVERATIOMEASURE(0.)", 3))),
            Row(6, b"IFCWALL", wall_fields(f(GOOD_GUID, 0), f(b"IFCPOSITIVERATIOMEASURE(-1.)", 3))),
            Row(7, b"IFCWALL", wall_fields(f(GOOD_GUID, 0), f(b"IFCPOSITIVERATIOMEASURE(1E-9999)", 0))),
            Row(8, b"IFCWALL", wall_fields(f(GOOD_GUID, 0), f(b"'#999'", 0), f(b"'IFCPOSITIVERATIOMEASURE(-1.)'", 0))),
            Row(9, b"IFCWALL", wall_fields(f(b"$", 1), f(b"#11", 0))),
        ])
        run.expect_ok("wall_owner_substitutions", rev, src, exp)

        # 3. OwnerHistory substituted with dangling reference -> exit 1, empty stdout.
        bad, _ = wrap_step(b"#1=IFCWALL('2O2Fr$t4X7Zf8NOew3FLOH',#999,$,$,$,$,$,$,$);\n")
        run.expect_reject("wall_owner_dangling", rev, bad)

        # 4. GlobalId spelling boundaries on IfcWall slot 0 (policy 55 = '7').
        bad_guids = (
            b"'short'",                     # too short
            b"'000000000000000000000'",     # 21 chars (23 bytes)
            b"'00000000000000000000000'",   # 23 chars (25 bytes)
            b"'4000000000000000000000'",    # leading char > '3'
            b"'A000000000000000000000'",    # leading char not in '0'..'3'
            b"'000000000000000000000+'",    # '+' outside base64 alphabet
            b"'000000000000000000000-'",    # '-' outside base64 alphabet
            b"'000000000000000000000 '",    # space outside alphabet
            b"'00000000000000000000'''",    # 24-byte STEP literal with escaped ''
            b"123",                         # non-string
            b"IFCPOSITIVERATIOMEASURE(0.)", # wrapper in GlobalId slot -> 7 (not 3)
        )
        rows = [
            Row(1, b"IFCWALL", wall_fields(f(b"*", 2), f(b"$", 0))),
            Row(2, b"IFCWALL", wall_fields(f(b"$", 1), f(b"$", 0))),
        ]
        for idx, tok in enumerate(bad_guids, start=3):
            rows.append(Row(idx, b"IFCWALL", wall_fields(f(tok, 7), f(b"$", 0))))
        src, exp = build_model(rev, rows)
        run.expect_ok("wall_globalid_boundaries", rev, src, exp)


def test_invented_required_and_markers(run: Runner):
    """Ensure optional slots stay optional and mandatory/derived markers enforce."""
    for rev in REVISIONS:
        src, exp = build_model(rev, [
            # All 8 slots of IfcPerson are optional ('11111111') -> all 0.
            Row(1, b"IFCPERSON", tuple(f(b"$", 0) for _ in range(8))),
            # IfcDoor optional positive slots 8,9 ('4'=52) omitted -> 0.
            Row(2, b"IFCDOOR", (f(GOOD_GUID, 0),) + tuple(f(b"$", 0) for _ in range(12))),
            # IfcCShapeProfileDef optional nonnegative slot 7 ('6'=54) omitted -> 0.
            Row(3, b"IFCCSHAPEPROFILEDEF", (
                f(b".AREA.", 0), f(b"$", 0), f(b"$", 0),
                f(b"1.", 0), f(b"1.", 0), f(b"1.", 0), f(b"1.", 0), f(b"$", 0),
            )),
            # Genuine mandatory omissions across policies 0, 3, 5.
            Row(4, b"IFCCARTESIANPOINT", (f(b"$", 1),)),
            Row(5, b"IFCBLOCK", (f(b"$", 1), f(b"$", 1), f(b"$", 1), f(b"$", 1))),
            Row(6, b"IFCCURVESTYLEFONTPATTERN", (f(b"$", 1), f(b"$", 1))),
            # Derived slot policy '2' (50) on IfcSiUnit ('2010').
            Row(7, b"IFCSIUNIT", (f(b"*", 0), f(b".LENGTHUNIT.", 0), f(b"$", 0), f(b".METRE.", 0))),
            Row(8, b"IFCSIUNIT", (f(b"$", 2), f(b".LENGTHUNIT.", 0), f(b"$", 0), f(b".METRE.", 0))),
            Row(9, b"IFCSIUNIT", (f(b"#4", 2), f(b".LENGTHUNIT.", 0), f(b"$", 0), f(b".METRE.", 0))),
            Row(10, b"IFCSIUNIT", (f(b"'*'", 2), f(b"'$'", 0), f(b"$", 0), f(b"'*'", 0))),
            Row(11, b"IFCSIUNIT", (f(b"IFCPOSITIVERATIOMEASURE(1.)", 2), f(b"*", 2), f(b"*", 2), f(b"*", 2))),
        ])
        run.expect_ok("invented_required_and_markers", rev, src, exp)


def test_wrong_arity(run: Runner):
    """Short, empty, zero-arity, and excess-arity rows."""
    for rev in REVISIONS:
        src, exp = build_model(rev, [
            # Short arity: fewer fields than expected_arity (still exits 0).
            Row(1, b"IFCWALL", (f(GOOD_GUID, 0), f(b"$", 0))),
            Row(2, b"IFCBLOCK", ()),
            Row(3, b"IFCSIUNIT", (f(b"*", 0),)),
            # Zero-arity entity with exact 0 args and with excess args.
            Row(4, b"IFCBOUNDEDCURVE", ()),
            Row(5, b"IFCBOUNDEDCURVE", (f(b"$", 6),)),
            Row(6, b"IFCBOUNDEDCURVE", (f(b"*", 6), f(b"1.", 6))),
            # Excess arity on non-zero entities: extra slots get policy 255, verdict 6.
            Row(7, b"IFCCARTESIANPOINT", (
                f(b"(0.,0.)", 0), f(b"$", 6), f(b"*", 6),
                f(b"1.", 6), f(b"IFCPOSITIVERATIOMEASURE(-1.)", 6),
            )),
            Row(8, b"IFCWALL", wall_fields(f(GOOD_GUID, 0), f(b"$", 0)) + (f(b"$", 6), f(b"1.", 6))),
        ])
        run.expect_ok("wrong_arity", rev, src, exp)


def test_signed_decimals_and_wrappers(run: Runner):
    """Bare decimal sign policies (3,4,5,6) and wrapped positive-ratio rules (0,1)."""
    zeros = (
        b"0", b"0.", b".0", b"0.0", b"-0", b"-0.", b"-.0", b"-0.0",
        b"+0", b"+0.", b"+.0", b"-0.000E+9", b"+0.0e-9999", b"0E+999999", b"-0.e-1",
    )
    negatives = (
        b"-1", b"-1.", b"-.5", b"-0.00000000000000000001", b"-1E-9999", b"-1.e+9999",
    )
    positives = (
        b"1", b"+1", b".1", b"+.00000000000000000001", b"1E-9999", b"+1.e+9999",
        b"0.00000000000000000001",
    )
    non_bare = (
        b"'1.'", b"#1", b".T.", b"(1.)", b'"0"', b'"0F"',
        b"IFCPOSITIVERATIOMEASURE(1.)",
        b"IFCPOSITIVERATIOMEASURE(0.)",
        b"IFCPOSITIVERATIOMEASURE(-1.)",
        b"IFCPOSITIVELENGTHMEASURE(1.)",
    )

    for rev in REVISIONS:
        # Policy 5 (mandatory nonnegative) vs policy 3 (mandatory positive) side by side.
        rows = [Row(1, b"IFCCARTESIANPOINT", (f(b"(0.,0.)", 0),))]
        rid = 2
        for tok in zeros:
            rows.append(Row(rid, b"IFCCURVESTYLEFONTPATTERN", (f(tok, 0), f(tok, 4))))
            rid += 1
        for tok in negatives:
            rows.append(Row(rid, b"IFCCURVESTYLEFONTPATTERN", (f(tok, 4), f(tok, 4))))
            rid += 1
        for tok in positives:
            rows.append(Row(rid, b"IFCCURVESTYLEFONTPATTERN", (f(tok, 0), f(tok, 0))))
            rid += 1
        for tok in non_bare:
            rows.append(Row(rid, b"IFCCURVESTYLEFONTPATTERN", (f(tok, 5), f(tok, 5))))
            rid += 1
        # '*' on decimal policies -> verdict 2.
        rows.append(Row(rid, b"IFCCURVESTYLEFONTPATTERN", (f(b"*", 2), f(b"*", 2))))
        src, exp = build_model(rev, rows)
        run.expect_ok("bare_decimals_5_and_3", rev, src, exp)

        # Optional decimal policies: 4 (IfcDoor slots 8,9) and 6 (IfcCShapeProfileDef slot 7).
        def door(a, va, b, vb):
            return (f(GOOD_GUID, 0),) + (f(b"$", 0),) * 7 + (f(a, va), f(b, vb)) + (f(b"$", 0),) * 3

        def cshape(last, vlast):
            return (
                f(b".AREA.", 0), f(b"$", 0), f(b"$", 0),
                f(b"1.", 0), f(b"1.", 0), f(b"1.", 0), f(b"1.", 0), f(last, vlast),
            )

        src, exp = build_model(rev, [
            Row(1, b"IFCCARTESIANPOINT", (f(b"(0.,0.)", 0),)),
            Row(2, b"IFCDOOR", door(b"$", 0, b"1E-9999", 0)),
            Row(3, b"IFCDOOR", door(b"-0.0E+5", 4, b"-1E-9999", 4)),
            Row(4, b"IFCDOOR", door(b"IFCPOSITIVERATIOMEASURE(1.)", 5, b"'2.'", 5)),
            Row(5, b"IFCDOOR", door(b"*", 2, b"#1", 5)),
            Row(6, b"IFCCSHAPEPROFILEDEF", cshape(b"$", 0)),
            Row(7, b"IFCCSHAPEPROFILEDEF", cshape(b"-0.0e+99", 0)),
            Row(8, b"IFCCSHAPEPROFILEDEF", cshape(b"-1E-9999", 4)),
            Row(9, b"IFCCSHAPEPROFILEDEF", cshape(b"IFCPOSITIVERATIOMEASURE(0.)", 5)),
            Row(10, b"IFCCSHAPEPROFILEDEF", cshape(b"*", 2)),
            Row(11, b"IFCQUANTITYLENGTH", (f(b"'L'", 0), f(b"$", 0), f(b"$", 0), f(b"-1.E-9999", 4), f(b"$", 0))),
        ])
        run.expect_ok("optional_decimals_4_and_6", rev, src, exp)

        # Wrapped IfcPositiveRatioMeasure under both mandatory (0=48) and optional (1=49) slots.
        src, exp = build_model(rev, [
            Row(1, b"IFCCARTESIANPOINT", (f(b"(0.,0.)", 0),)),
            Row(2, b"IFCPROPERTYSINGLEVALUE", (
                f(b"IFCPOSITIVERATIOMEASURE(-1.)", 3), f(b"$", 0),
                f(b"IFCPOSITIVERATIOMEASURE(0.)", 3), f(b"$", 0),
            )),
            Row(3, b"IFCPROPERTYSINGLEVALUE", (
                f(b"IFCPOSITIVERATIOMEASURE(-0.000E+9)", 3), f(b"$", 0),
                f(b"IfcPositiveRatioMeasure(+.0e-5)", 3), f(b"$", 0),
            )),
            Row(4, b"IFCPROPERTYSINGLEVALUE", (
                f(b"ifcpositiveratiomeasure( /*a*/ -1E-9999 /*b*/ )", 3), f(b"$", 0),
                f(b"IfcPositiveRatioMeasure /*1*/ ( /*2*/ -.0 /*3*/ )", 3), f(b"$", 0),
            )),
            Row(5, b"IFCPROPERTYSINGLEVALUE", (
                f(b"IFCPOSITIVERATIOMEASURE(1.)", 0), f(b"$", 0),
                f(b"IfcPositiveRatioMeasure( /*ok*/ +1E-9999 /*ok*/ )", 0), f(b"$", 0),
            )),
            # Non-decimal operands inside IfcPositiveRatioMeasure -> sign 0 -> verdict 0.
            Row(6, b"IFCPROPERTYSINGLEVALUE", (
                f(b"IFCPOSITIVERATIOMEASURE('0.')", 0),
                f(b"IFCPOSITIVERATIOMEASURE($)", 0),
                f(b"IFCPOSITIVERATIOMEASURE(#1)", 0),
                f(b"$", 0),
            )),
            # Other wrapper names & bare negatives/zeros in ordinary slots -> verdict 0.
            Row(7, b"IFCPROPERTYSINGLEVALUE", (
                f(b"IFCRATIOMEASURE(-1.)", 0),
                f(b"IFCPOSITIVELENGTHMEASURE(0.)", 0),
                f(b"IFCPOSITIVERATIOMEASUREX(0.)", 0),
                f(b"IFCPOSITIVERATIOMEASUR(0.)", 0),
            )),
            Row(8, b"IFCPROPERTYSINGLEVALUE", (
                f(b"-1.", 0), f(b"0.", 0),
                f(b"(IFCPOSITIVERATIOMEASURE(-1.))", 0),
                f(b"'IFCPOSITIVERATIOMEASURE(-1.)'", 0),
            )),
        ])
        run.expect_ok("wrapped_ratios_and_decoy_wrappers", rev, src, exp)


def test_decoys_case_fold_and_trivia(run: Runner):
    """Strings, comments, header decoys, UTF-8 BOM, case folding, and exact spans."""
    header = (
        b"file_description(('ENDSEC; DATA; #999=IFCNOTREAL();'),'2;1');\n"
        b"file_name('/*not comment*/','2026',('a'),('b'),'c','d','e');\n"
        b"file_schema(('IFC4'));\n"
    )
    for rev in REVISIONS:
        # 1. BOM + lowercase envelope + comments/whitespace everywhere + shielding decoys.
        src, exp = build_model(
            rev,
            [
                Row(
                    7, b"iFcCaRtEsIaNpOiNt",
                    (f(b"'#999''ENDSEC;END-ISO-10303-21;''/*=*/'", 0,
                       lead=b" /* #999 */ \t\r\n", trail=b" /**/ "),),
                    id_raw=b"007",
                    lead=b"/* #999=IFCBOGUS(); */ \x0b\x0c ",
                    before_eq=b" /*eq*/ ",
                    after_eq=b"\t",
                    after_kw=b" /*kw*/ ",
                    before_close=b" /*end*/ ",
                    before_semi=b" /**/ ",
                    trail=b" /* 'unclosed quote in comment */ \n",
                ),
                Row(
                    8, b"ifcBlock",
                    (
                        f(b"#0007", 0, lead=b" ", trail=b" "),
                        f(b"1.", 0, lead=b"/* -1. */", trail=b"/* 0. */"),
                        f(b"-1.", 4, lead=b"/* 1. */ ", trail=b""),
                        f(b"0.0", 4, lead=b"/* /* non-nested */", trail=b"\t"),
                    ),
                ),
                Row(
                    9, b"IfcSiUnit",
                    (
                        f(b"*", 0, lead=b"/*lead*/ ", trail=b" /*trail*/"),
                        f(b".LENGTHUNIT.", 0),
                        f(b"$", 0, lead=b"/*lead*/", trail=b"/*trail*/"),
                        f(b".METRE.", 0),
                    ),
                ),
                Row(
                    10, b"iFcPrOpErTySiNgLeVaLuE",
                    (
                        f(b"'ok'", 0, lead=b"/* IFCPOSITIVERATIOMEASURE(0.) */ "),
                        f(b"$", 0),
                        f(b"iFcPoSiTiVeRaTiOmEaSuRe\t/*a*/(\n/*b*/-0.0e+5/*c*/)", 3,
                          lead=b"  ", trail=b"  "),
                        f(b"$", 0),
                    ),
                ),
            ],
            header=header,
            bom=True,
            lower=True,
            body_prefix=b"/* leading DATA comment #999 */\n",
            body_suffix=b"/* trailing DATA comment ENDSEC; */\n",
            tail_ws=b" \t\r\n",
        )
        run.expect_ok("decoys_bom_case_trivia", rev, src, exp)

        # 2. Empty DATA section (with and without trivia) -> exit 0, empty stdout.
        empty_plain, _ = build_model(rev, [])
        empty_trivia, _ = build_model(rev, [], body_prefix=b" /* empty #999 */ \t\r\n")
        run.expect_ok("empty_data_plain", rev, empty_plain, b"")
        run.expect_ok("empty_data_trivia", rev, empty_trivia, b"")

        # 3. No full schema type proof assumed: non-list point, arbitrary wall args.
        src, exp = build_model(rev, [
            Row(1, b"IFCCARTESIANPOINT", (f(b"'not-a-list'", 0),)),
            Row(2, b"IFCWALL", (
                f(GOOD_GUID, 0), f(b"#2", 0), f(b"123", 0), f(b".FOO.", 0),
                f(b"()", 0), f(b"$", 0), f(b"$", 0), f(b"$", 0), f(b"$", 0),
            )),
        ])
        run.expect_ok("no_full_type_proof", rev, src, exp)


def test_reordering_and_boundary_ids(run: Runner):
    """Exact source row order with non-monotonic, 0, max-u32 IDs and forward refs."""
    for rev in REVISIONS:
        src, exp = build_model(rev, [
            Row(4294967295, b"IFCLOCALPLACEMENT", (f(b"$", 0), f(b"#0", 0))),
            Row(7, b"IFCWALL", wall_fields(
                f(GOOD_GUID, 0), f(b"#42", 0),
                f(b"$", 0), f(b"$", 0), f(b"$", 0), f(b"#4294967295", 0),
            )),
            Row(0, b"IFCAXIS2PLACEMENT2D", (f(b"#100", 0), f(b"$", 0))),
            Row(42, b"IFCOWNERHISTORY", (
                f(b"#100", 0), f(b"#100", 0), f(b"$", 0), f(b".NOCHANGE.", 0),
                f(b"$", 0), f(b"$", 0), f(b"$", 0), f(b"0", 0),
            )),
            Row(100, b"IFCCARTESIANPOINT", (f(b"(0.,0.)", 0),)),
        ])
        run.expect_ok("reordered_forward_refs_and_u32_bounds", rev, src, exp)


def test_revisions_and_table_boundaries(run: Runner):
    """Verify IFC4 vs IFC4X3 schema differences and first/last table indices."""
    # First (0) and last (775 / 875) entries in each compiled table.
    for rev in REVISIONS:
        src, exp = build_model(rev, [
            Row(1, b"IFCACTIONREQUEST", wall_fields(f(GOOD_GUID, 0), f(b"$", 0))),
            Row(2, b"IFCZSHAPEPROFILEDEF", (
                f(b".AREA.", 0), f(b"$", 0), f(b"$", 0),
                f(b"1.", 0), f(b"1.", 0), f(b"1.", 0), f(b"1.", 0),
                f(b"0.", 0), f(b"-1.", 4),
            )),
        ])
        run.expect_ok("table_first_and_last", rev, src, exp)

    # IFC4-only entity accepted in IFC4, rejected in IFC4X3.
    beam_src, beam_exp4 = build_model(REV_IFC4, [
        Row(1, b"IFCBEAMSTANDARDCASE", wall_fields(f(GOOD_GUID, 0), f(b"$", 0))),
    ])
    run.expect_ok("ifc4_only_beam", REV_IFC4, beam_src, beam_exp4)
    run.expect_reject("ifc4_only_beam_rejected_in_4x3", REV_IFC4X3, beam_src)

    # IFC4X3-only entities accepted in IFC4X3, rejected in IFC4.
    align_src, align_exp3 = build_model(REV_IFC4X3, [
        Row(1, b"IFCALIGNMENTCANT", (
            f(GOOD_GUID, 0), f(b"$", 0), f(b"$", 0), f(b"$", 0),
            f(b"$", 0), f(b"$", 0), f(b"$", 0), f(b"0.", 4),
        )),
        Row(2, b"IFCALIGNMENTHORIZONTALSEGMENT", (
            f(b"$", 0), f(b"$", 0), f(b"#1", 0), f(b"0.", 0), f(b"0.", 0),
            f(b"0.", 0), f(b"0.", 0), f(b"0.", 4), f(b".LINE.", 0),
        )),
        Row(3, b"IFCBRIDGE", (f(GOOD_GUID, 0),) + (f(b"$", 0),) * 9),
    ])
    run.expect_ok("ifc4x3_only_entities", REV_IFC4X3, align_src, align_exp3)
    run.expect_reject("ifc4x3_only_rejected_in_4", REV_IFC4, align_src)

    # Same STEP records, different policies / arities between IFC4 and IFC4X3:
    # - IFCSWEPTDISKSOLIDPOLYGONAL: slot 5 is '4' in IFC4 (0. -> 4), '6' in IFC4X3 (0. -> 0)
    # - IFCQUANTITYCOUNT: slot 3 is nonnegative in both the NUMBER and INTEGER revisions
    # - IFCPROJECTEDCRS: slot 0 is '0' in IFC4 ($ -> 1), '1' in IFC4X3 ($ -> 0)
    # - IFCCARTESIANPOINTLIST2D: arity 1 in IFC4 (2nd arg -> 255/6), arity 2 in IFC4X3 (2nd arg -> 49/0)
    # - IFCDERIVEDUNIT: arity 3 in IFC4 (4th arg -> 255/6), arity 4 in IFC4X3 (4th arg -> 49/0)
    rows_4 = [
        Row(1, b"IFCCARTESIANPOINT", (f(b"(0.,0.)", 0),)),
        Row(2, b"IFCSWEPTDISKSOLIDPOLYGONAL", (
            f(b"#1", 0), f(b"1.", 0), f(b"$", 0), f(b"$", 0), f(b"$", 0), f(b"0.", 4),
        )),
        Row(3, b"IFCQUANTITYCOUNT", (f(b"'c'", 0), f(b"$", 0), f(b"$", 0), f(b"-1", 4), f(b"$", 0))),
        Row(4, b"IFCQUANTITYCOUNT", (
            f(b"'c'", 0), f(b"$", 0), f(b"$", 0), f(b"IFCPOSITIVERATIOMEASURE(0.)", 5), f(b"$", 0),
        )),
        Row(5, b"IFCPROJECTEDCRS", (f(b"$", 1),) + (f(b"$", 0),) * 6),
        Row(6, b"IFCCARTESIANPOINTLIST2D", (f(b"((0.,0.))", 0), f(b"$", 6))),
        Row(7, b"IFCDERIVEDUNIT", (f(b"(#1)", 0), f(b".USERDEFINED.", 0), f(b"$", 0), f(b"$", 6))),
    ]
    rows_3 = [
        Row(1, b"IFCCARTESIANPOINT", (f(b"(0.,0.)", 0),)),
        Row(2, b"IFCSWEPTDISKSOLIDPOLYGONAL", (
            f(b"#1", 0), f(b"1.", 0), f(b"$", 0), f(b"$", 0), f(b"$", 0), f(b"0.", 0),
        )),
        Row(3, b"IFCQUANTITYCOUNT", (f(b"'c'", 0), f(b"$", 0), f(b"$", 0), f(b"-1", 4), f(b"$", 0))),
        Row(4, b"IFCQUANTITYCOUNT", (
            f(b"'c'", 0), f(b"$", 0), f(b"$", 0), f(b"IFCPOSITIVERATIOMEASURE(0.)", 5), f(b"$", 0),
        )),
        Row(5, b"IFCPROJECTEDCRS", (f(b"$", 0),) + (f(b"$", 0),) * 6),
        Row(6, b"IFCCARTESIANPOINTLIST2D", (f(b"((0.,0.))", 0), f(b"$", 0))),
        Row(7, b"IFCDERIVEDUNIT", (f(b"(#1)", 0), f(b".USERDEFINED.", 0), f(b"$", 0), f(b"$", 0))),
    ]
    src4, exp4 = build_model(REV_IFC4, rows_4)
    src3, exp3 = build_model(REV_IFC4X3, rows_3)
    assert src4 != src3
    run.expect_ok("cross_revision_diff_ifc4", REV_IFC4, src4, exp4)
    run.expect_ok("cross_revision_diff_ifc4x3", REV_IFC4X3, src3, exp3)


def test_malformed_and_refusals(run: Runner):
    """Syntax, envelope, duplicate IDs, missing links, and unknown keywords -> exit 1 + empty stdout."""
    good_row = b"#1=IFCCARTESIANPOINT((0.,0.));\n"
    deep_128 = b"(" * 128 + b"0." + b")" * 128

    raw_bad = [
        ("empty_file", b""),
        ("no_magic", b"HEADER;ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("no_header", b"ISO-10303-21;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("no_header_endsec", b"ISO-10303-21;HEADER;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("no_data", b"ISO-10303-21;HEADER;ENDSEC;ENDSEC;END-ISO-10303-21;\n"),
        ("no_data_endsec", b"ISO-10303-21;HEADER;ENDSEC;DATA;END-ISO-10303-21;\n"),
        ("no_end_magic", b"ISO-10303-21;HEADER;ENDSEC;DATA;ENDSEC;\n"),
        ("trailing_garbage", b"ISO-10303-21;HEADER;ENDSEC;DATA;ENDSEC;END-ISO-10303-21;X"),
        ("trailing_comment", b"ISO-10303-21;HEADER;ENDSEC;DATA;ENDSEC;END-ISO-10303-21;/*c*/"),
        ("reserved_header_kw", b"ISO-10303-21;HEADER;DATA(1);ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("two_data_sections", b"ISO-10303-21;HEADER;ENDSEC;DATA;ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n"),
    ]
    body_bad = [
        # Syntax errors
        ("missing_hash", b"1=IFCCARTESIANPOINT((0.));\n"),
        ("missing_eq", b"#1 IFCCARTESIANPOINT((0.));\n"),
        ("missing_semi", b"#1=IFCCARTESIANPOINT((0.))\n"),
        ("empty_id", b"#=IFCCARTESIANPOINT((0.));\n"),
        ("negative_id", b"#-1=IFCCARTESIANPOINT((0.));\n"),
        ("overflow_u32_id", b"#4294967296=IFCCARTESIANPOINT((0.));\n"),
        ("unclosed_string", b"#1=IFCCARTESIANPOINT('abc);\n"),
        ("unclosed_comment", b"#1=IFCCARTESIANPOINT((0.)); /* unclosed"),
        ("overlap_comment", b"#1=IFCCARTESIANPOINT(/*/(0.));\n"),
        ("unclosed_paren", b"#1=IFCCARTESIANPOINT((0.);\n"),
        ("trailing_comma", b"#1=IFCCARTESIANPOINT((0.),);\n"),
        ("leading_comma", b"#1=IFCCARTESIANPOINT(,(0.));\n"),
        ("empty_typed_param", b"#1=IFCPROPERTYSINGLEVALUE('a',$,IFCLABEL(),$);\n"),
        ("multi_typed_param", b"#1=IFCPROPERTYSINGLEVALUE('a',$,IFCLABEL('a','b'),$);\n"),
        ("dot_only_decimal", b"#1=IFCBLOCK($,.,1.,1.);\n"),
        ("dangling_exp", b"#1=IFCBLOCK($,1E,1.,1.);\n"),
        ("dangling_exp_sign", b"#1=IFCBLOCK($,1E+,1.,1.);\n"),
        ("double_minus", b"#1=IFCBLOCK($,--1.,1.,1.);\n"),
        ("empty_binary", b'#1=IFCCARTESIANPOINT("");\n'),
        ("bad_binary_pad", b'#1=IFCCARTESIANPOINT("4");\n'),
        ("nonzero_empty_binary", b'#1=IFCCARTESIANPOINT("1");\n'),
        ("nonhex_binary", b'#1=IFCCARTESIANPOINT("0G");\n'),
        ("empty_enum", b"#1=IFCCARTESIANPOINT(..);\n"),
        ("digit_enum", b"#1=IFCCARTESIANPOINT(.123.);\n"),
        ("nesting_over_127", b"#1=IFCCARTESIANPOINT(" + deep_128 + b");\n"),
        ("unquoted_eq_in_args", b"#1=IFCCARTESIANPOINT(1=2);\n"),
        ("late_syntax_error", good_row + b"#2=IFCCARTESIANPOINT((0.);\n"),
        # Duplicate IDs
        ("dup_adjacent", good_row + b"#1=IFCCARTESIANPOINT((1.,1.));\n"),
        ("dup_non_adjacent", good_row + b"#2=IFCCARTESIANPOINT((1.));\n#1=IFCCARTESIANPOINT((2.));\n"),
        ("dup_leading_zero", b"#01=IFCCARTESIANPOINT((0.));\n#1=IFCCARTESIANPOINT((1.));\n"),
        ("dup_zero_id", b"#0=IFCCARTESIANPOINT((0.));\n#00=IFCCARTESIANPOINT((1.));\n"),
        # Missing links (dangling references)
        ("dangling_simple", b"#1=IFCLOCALPLACEMENT($,#2);\n"),
        ("dangling_zero", good_row + b"#2=IFCLOCALPLACEMENT($,#0);\n"),
        ("dangling_nested", good_row + b"#2=IFCPROPERTYSINGLEVALUE('a',$,IFCLABEL((#99)),$);\n"),
        # Unknown keywords (including atomic failure after a valid row)
        ("unknown_kw", b"#1=IFCNOTANENTITY();\n"),
        ("unknown_kw_suffix", b"#1=IFCWALL_EXTRA('2O2Fr$t4X7Zf8NOew3FLOH',$,$,$,$,$,$,$,$);\n"),
        ("late_unknown_kw", good_row + b"#2=IFCNOTANENTITY();\n"),
    ]

    for rev in REVISIONS:
        declared = b"IFC4X3_ADD2" if rev == REV_IFC4X3 else b"IFC4"
        opposite = b"IFC4" if rev == REV_IFC4X3 else b"IFC4X3_ADD2"
        correct = b"FILE_SCHEMA(('"+declared+b"'));"
        wrong = b"FILE_SCHEMA(('"+opposite+b"'));"
        labels = ((b"iFc4X3", b"IFC4X3_DEV_923b0514", b"ifc4x3_add2") if rev == REV_IFC4X3
                  else (b"ifc4", b"iFc4_Add2_tc1"))
        for label in labels:
            head = b"FILE_NAME('FILE_SCHEMA((''IFC2X3''));');/* decoy */FiLe_ScHeMa(( /*X*/ '" + label + b"'));"
            src, expected = build_model(rev, [], header=head, bom=True, lower=True)
            run.expect_ok("label_" + label.decode(), rev, src, expected)
        for i, header in enumerate((wrong, b"", correct+correct, wrong+correct,
                                    b"/* " + correct + b" */" + wrong,
                                    b"X('FILE_SCHEMA((''"+declared+b"''));');"+wrong,
                                    b"FILE_SCHEMA(('"+declared+b"','IFC2X3'));")):
            src, _ = wrap_step(good_row, header)
            run.expect_reject(f"schema_decoy_{i}", rev, src)
        for name, src in raw_bad:
            run.expect_reject(name, rev, src)
        for name, body in body_bad:
            src, _ = build_model(rev, [], body_prefix=body)
            run.expect_reject(name, rev, src)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("executable", type=Path, help="path to the unified ledger checker binary")
    exe = cli.parse_args().executable.resolve()
    run = Runner(exe)
    test_wall_owner_history_and_globalid(run)
    test_invented_required_and_markers(run)
    test_wrong_arity(run)
    test_signed_decimals_and_wrappers(run)
    test_decoys_case_fold_and_trivia(run)
    test_reordering_and_boundary_ids(run)
    test_revisions_and_table_boundaries(run)
    test_malformed_and_refusals(run)
    print(f"ledger adversarial passed {run.accepted} accepted and {run.rejected} rejected cases across both revisions.")


if __name__ == "__main__":
    main()
