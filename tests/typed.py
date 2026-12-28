"""Check whole-file typed IFC geometry projection, exit codes, and trace bytes."""

import argparse
from collections import Counter
import hashlib
from pathlib import Path
import re
import subprocess
import sys

from parser import CLOSE, DATA, HEADER, OPEN, POINT, PREFIX, build
import real_model


DECIMAL_RE = re.compile(rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
REF_RE = re.compile(rb"#([0-9]+)")
SHIELD_RE = re.compile(rb"/\*.*?\*/|'(?>(?:\\\\|\\S\\[\x20-\x7e]|''|[^'])*)'", re.DOTALL)
MAX_ID = 0xFFFFFFFF


def nonzero_mantissa(token):
    for byte in token:
        if byte in (ord("e"), ord("E")):
            return False
        if ord("1") <= byte <= ord("9"):
            return True
    return False


def examples():
    # Empty and trivia-only DATA sections have no unsupported entities.
    yield "empty", build()[0], 0, []
    yield "trivia-only", build(b" /* #1=IFCWALL(); */ \r\n\t ")[0], 0, []
    yield "bom-and-envelope-trivia", build(
        b"#007 /*a*/ = /*b*/ IfcCartesianPoint /*c*/ ( /*d*/ ( /*e*/ +001.500E+02 /*f*/ , /*g*/ -.25 /*h*/ ) /*i*/ ) /*j*/ ;\r\n"
        b"#8=ifcdirection((0.,1e-9999));\n"
        b"#9=IfcPolyline((#07,#7));",
        prefix=(
            b"\xef\xbb\xbfiso-10303-21;/* ' */Header ;\r\n"
            b"File_Schema /* ) */ (('IFC4'));endsec; /*DATA;*/ Data ;"
        ),
        suffix=b"EndSec ;\nend-iso-10303-21 ;\r\n",
    )[0], 0, [
        "P 7 +001.500E+02 -.25",
        "D 8 0. 1e-9999",
        "L 9 7 7",
    ]

    # Supported entities only (exit 0).
    for name, data, lines in (
        (
            "points-2d-3d-tokens",
            (
                b"#1=IFCCARTESIANPOINT((0.,0.));\n"
                b"#2=IfcCartesianPoint((0.,-0.0,0e5));\n"
                b"#3=ifccartesianpoint((0,-4,+12));\n"
                b"#4=IFCCARTESIANPOINT((1.,.5));\n"
                b"#5=IFCCARTESIANPOINT((-.125,1.e+2,1e-2));\n"
                b"#6=IFCCARTESIANPOINT((3.50E-2,+7.0E+4,-0.0e-0));\n"
                b"#7=IFCCARTESIANPOINT((+001.500E+02,-00.250));\n"
                b"#8=IFCCARTESIANPOINT((123456789012345678901234567890.000000000000000000000000001,+.00));"
            ),
            [
                "P 1 0. 0.",
                "P 2 0. -0.0 0e5",
                "P 3 0 -4 +12",
                "P 4 1. .5",
                "P 5 -.125 1.e+2 1e-2",
                "P 6 3.50E-2 +7.0E+4 -0.0e-0",
                "P 7 +001.500E+02 -00.250",
                "P 8 123456789012345678901234567890.000000000000000000000000001 +.00",
            ],
        ),
        (
            "directions-2d-3d-nonzero",
            (
                b"#1=IFCDIRECTION((1.,0.));\n"
                b"#2=IfcDirection((0.,-1.));\n"
                b"#3=ifcdirection((0.,0.,1.));\n"
                b"#4=IFCDIRECTION((0.,1e-9999));\n"
                b"#5=IFCDIRECTION((.0,0.000000000000000000000000001));\n"
                b"#6=IFCDIRECTION((+0.0,-0e+10,+.0001e-20));\n"
                b"#7=IFCDIRECTION((-0.,+0.,9E+0));\n"
                b"#8=IFCDIRECTION((0,1));\n"
                b"#9=IFCDIRECTION((-5,0,0));"
            ),
            [
                "D 1 1. 0.",
                "D 2 0. -1.",
                "D 3 0. 0. 1.",
                "D 4 0. 1e-9999",
                "D 5 .0 0.000000000000000000000000001",
                "D 6 +0.0 -0e+10 +.0001e-20",
                "D 7 -0. +0. 9E+0",
                "D 8 0 1",
                "D 9 -5 0 0",
            ],
        ),
        (
            "polylines-mixed-files-forward-repeated-sparse",
            (
                b"#4294967295=IFCPOLYLINE((#0000,#20,#0));\n"
                b"#11=IfcPolyline((#30,#31,#30,#32));\n"
                b"#12=ifcpolyline((#00020,#20));\n"
                b"#30=IFCCARTESIANPOINT((1.,2.,3.));\n"
                b"#000=IFCCARTESIANPOINT((0.,0.));\n"
                b"#31=IFCCARTESIANPOINT((4.,5.,6.));\n"
                b"#20=IFCCARTESIANPOINT((3.,4.));\n"
                b"#32=IFCCARTESIANPOINT((7.,8.,9.));\n"
                b"#5=IFCDIRECTION((0.,1.,0.));"
            ),
            [
                "L 4294967295 0 20 0",
                "L 11 30 31 30 32",
                "L 12 20 20",
                "P 30 1. 2. 3.",
                "P 0 0. 0.",
                "P 31 4. 5. 6.",
                "P 20 3. 4.",
                "P 32 7. 8. 9.",
                "D 5 0. 1. 0.",
            ],
        ),
        (
            "typed-comments-and-decoy-tokens",
            (
                b"#1=IFCCARTESIANPOINT(/* #99 */(/* (1.) */1./* ,3. */,/* ) */2.)/* ,3. */);\n"
                b"#2=IFCCARTESIANPOINT((3.,4.));\n"
                b"#3=IFCDIRECTION(/* 0 */(0.,/* #99 */1./* ,0. */));\n"
                b"#4=IFCPOLYLINE(/* #99 */(#1/* ,#99 */,/* #88 */#2)/* #77 */);"
            ),
            [
                "P 1 1. 2.",
                "P 2 3. 4.",
                "D 3 0. 1.",
                "L 4 1 2",
            ],
        ),
    ):
        yield name, build(data)[0], 0, lines

    # Accepted projections containing unsupported entities (exit 2, full output).
    for name, data, lines in (
        (
            "unknown-no-refs",
            b"#1=EmptyEntity();",
            ["U 1 EmptyEntity"],
        ),
        (
            "unknown-original-case-and-mixed",
            (
                b"#7=IfcCartesianPoint((1.,2.,3.));\n"
                b"#8=IfcAxis2Placement3D(#7,#9,$);\n"
                b"#9=IfcDirection((0.,0.,1.));\n"
                b"#10=my_Custom_2(#8,#7,#8);\n"
                b"#11=IFCCARTESIANPOINT((4.,5.,6.));\n"
                b"#12=IfcPolyline((#7,#11));"
            ),
            [
                "P 7 1. 2. 3.",
                "U 8 IfcAxis2Placement3D 7 9",
                "D 9 0. 0. 1.",
                "U 10 my_Custom_2 8 7 8",
                "P 11 4. 5. 6.",
                "L 12 7 11",
            ],
        ),
        (
            "unknown-cycles-self-nested-zero-padded-bounds",
            (
                b"#4294967295=Z(#0000);\n"
                b"#0006=M(X((#4294967295,(#0,#006,#4294967295))));\n"
                b"#0=A(#6);"
            ),
            [
                "U 4294967295 Z 0",
                "U 6 M 4294967295 0 6 4294967295",
                "U 0 A 6",
            ],
        ),
        (
            "unknown-shielded-comments-strings-and-bytes",
            (
                b"#1=Q('A''s #4294967296; /* #88 */ B\xc3\xbcro',/* ' \xff #99 */#2,$,*,.T.,\"0AF\");\n"
                b"#2/* #88 */=IfcWall/* #89 */(#1,#2)/* #90 */;"
            ),
            [
                "U 1 Q 2",
                "U 2 IfcWall 1 2",
            ],
        ),
        (
            "keyword-near-misses-are-unknown",
            (
                b"#1=IFCCARTESIANPOINTLIST($);\n"
                b"#2=IFCCARTESIANPOINT2D((1.));\n"
                b"#3=IFCCARTESIANPOIN();\n"
                b"#4=IFCDIRECTIONAL((0.,0.));\n"
                b"#5=IFCPOLYLINES((#1));\n"
                b"#6=XIFCPOLYLINE(#5,#1);"
            ),
            [
                "U 1 IFCCARTESIANPOINTLIST",
                "U 2 IFCCARTESIANPOINT2D",
                "U 3 IFCCARTESIANPOIN",
                "U 4 IFCDIRECTIONAL",
                "U 5 IFCPOLYLINES 1",
                "U 6 XIFCPOLYLINE 5 1",
            ],
        ),
        (
            "unknown-depth-128",
            b"#1=R" + b"(" * 128 + b"#2" + b")" * 128 + b";#2=A();",
            ["U 1 R 2", "U 2 A"],
        ),
    ):
        yield name, build(data)[0], 2, lines

    # Invalid files (exit 1, no stdout).
    for name, raw in (
        ("empty-file", b""),
        ("body-only", b"#1=IFCCARTESIANPOINT((1.,2.));"),
        ("no-opening", b"HEADER;" + HEADER + DATA + b"#1=IFCCARTESIANPOINT((1.,2.));\n" + CLOSE),
        ("no-header", b"ISO-10303-21;" + HEADER + DATA + b"#1=IFCCARTESIANPOINT((1.,2.));\n" + CLOSE),
        ("bad-header", OPEN + b"X('broken);" + DATA + b"#1=IFCCARTESIANPOINT((1.,2.));\n" + CLOSE),
        ("no-data-end", PREFIX + b"#1=IFCCARTESIANPOINT((1.,2.));\n" + b"END-ISO-10303-21;"),
        ("no-close", PREFIX + b"#1=IFCCARTESIANPOINT((1.,2.));\n" + b"ENDSEC;"),
        ("trailing-junk", PREFIX + b"#1=IFCCARTESIANPOINT((1.,2.));\n" + CLOSE + b"X"),
        ("bad-footer-over-duplicate", build(POINT, POINT, suffix=b"ENDSEC;")[0]),
    ):
        yield name, raw, 1, []

    for name, data in (
        # Syntax and lexical errors
        ("second-data", b"#1=IFCCARTESIANPOINT((1.,2.));ENDSEC;DATA;"),
        ("overflow-declaration", b"#4294967296=IFCCARTESIANPOINT((1.,2.));"),
        ("overflow-reference", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1,#4294967296));"),
        ("bad-u-syntax", b"#1=A(,,);"),
        ("bad-u-binary", b'#1=A("2");'),
        ("bad-u-exponent", b"#1=A(1.0E+);"),
        ("depth-129", b"#1=R" + b"(" * 129 + b"#2" + b")" * 129 + b";#2=A();"),
        ("unclosed-string", b"#1=A('open);"),
        ("unclosed-comment", b"#1=IFCCARTESIANPOINT((1.,2.));/* open"),
        # Duplicate IDs
        ("duplicate-point", b"#1=IFCCARTESIANPOINT((1.,2.));#1=IFCCARTESIANPOINT((3.,4.));"),
        ("duplicate-padded", b"#0001=IFCCARTESIANPOINT((1.,2.));#1=IFCDIRECTION((1.,0.));"),
        ("duplicate-with-unknown", b"#1=IFCCARTESIANPOINT((1.,2.));#01=IFCWALL();"),
        # Dangling references
        ("dangling-polyline", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1,#99));"),
        ("dangling-unknown", b"#1=A(#99);"),
        ("dangling-header-decoy-u", b"#1=A(#71,#72);"),
        ("dangling-header-decoy-l", b"#1=IFCPOLYLINE((#71,#72));"),
        ("dangling-fake-target", b"#1=A('#2=B();',#2);/* #2=B(); */"),
        ("dangling-shield-ended", b"#1=A('A''s #2',/* #2 */#2);"),
        ("dangling-depth-128", b"#1=R" + b"(" * 128 + b"#3" + b")" * 128 + b";#2=A();"),
        # Bad IFCCARTESIANPOINT
        ("point-0d", b"#1=IFCCARTESIANPOINT(());"),
        ("point-1d", b"#1=IFCCARTESIANPOINT((1.));"),
        ("point-1d-mixed-case", b"#1=IfcCartesianPoint((1.));"),
        ("point-4d", b"#1=IFCCARTESIANPOINT((1.,2.,3.,4.));"),
        ("point-flat", b"#1=IFCCARTESIANPOINT(1.,2.);"),
        ("point-empty-outer", b"#1=IFCCARTESIANPOINT();"),
        ("point-extra-outer-arg", b"#1=IFCCARTESIANPOINT((1.,2.),$);"),
        ("point-two-lists", b"#1=IFCCARTESIANPOINT((1.,2.),(3.,4.));"),
        ("point-triple-nested", b"#1=IFCCARTESIANPOINT(((1.,2.)));"),
        ("point-omitted-coord", b"#1=IFCCARTESIANPOINT((1.,$));"),
        ("point-derived-coord", b"#1=IFCCARTESIANPOINT((1.,*));"),
        ("point-ref-coord", b"#1=IFCCARTESIANPOINT((#2,2.));#2=A();"),
        ("point-string-coord", b"#1=IFCCARTESIANPOINT(('1.',2.));"),
        ("point-enum-coord", b"#1=IFCCARTESIANPOINT((.T.,2.));"),
        ("point-binary-coord", b'#1=IFCCARTESIANPOINT(("0A",2.));'),
        ("point-typed-coord", b"#1=IFCCARTESIANPOINT((IFCLENGTHMEASURE(1.),IFCLENGTHMEASURE(2.)));"),
        ("point-nested-coord", b"#1=IFCCARTESIANPOINT(((1.),2.));"),
        ("point-trailing-comma", b"#1=IFCCARTESIANPOINT((1.,2.,));"),
        ("point-split-decimal-space", b"#1=IFCCARTESIANPOINT((1. 0,2.));"),
        ("point-split-decimal-comment", b"#1=IFCCARTESIANPOINT((1./**/0,2.));"),
        ("point-split-sign", b"#1=IFCCARTESIANPOINT((+ 1.,2.));"),
        ("point-bad-decimal", b"#1=IFCCARTESIANPOINT((1.2.3,2.));"),
        ("point-bad-exponent", b"#1=IFCCARTESIANPOINT((1.0E+,2.));"),
        # Bad IFCDIRECTION
        ("direction-0d", b"#1=IFCDIRECTION(());"),
        ("direction-1d", b"#1=IFCDIRECTION((1.));"),
        ("direction-4d", b"#1=IFCDIRECTION((1.,0.,0.,0.));"),
        ("direction-flat", b"#1=IFCDIRECTION(1.,0.);"),
        ("direction-empty-outer", b"#1=IFCDIRECTION();"),
        ("direction-extra-outer-arg", b"#1=IFCDIRECTION((1.,0.),$);"),
        ("direction-triple-nested", b"#1=IFCDIRECTION(((1.,0.)));"),
        ("direction-omitted", b"#1=IFCDIRECTION((1.,$));"),
        ("direction-ref", b"#1=IFCDIRECTION((#2,0.));#2=A();"),
        ("direction-typed-coord", b"#1=IFCDIRECTION((IFCREAL(1.),IFCREAL(0.)));"),
        ("direction-zero-2d", b"#1=IFCDIRECTION((0.,0.));"),
        ("direction-zero-3d-ints", b"#1=IFCDIRECTION((0,0,0));"),
        ("direction-zero-signed", b"#1=IFCDIRECTION((-0.,+0.0));"),
        ("direction-zero-leading-dot", b"#1=IFCDIRECTION((.0,-.0,+.000));"),
        ("direction-zero-nonzero-exponent-2d", b"#1=IFCDIRECTION((0e1,0.0E+25));"),
        ("direction-zero-nonzero-exponent-3d", b"#1=IFCDIRECTION((0.0e-5,-00.00E+9,+0e123));"),
        ("direction-zero-mixed-case", b"#1=IfcDirection((0e1,0.0));"),
        ("direction-split-exponent", b"#1=IFCDIRECTION((1e +2,0.));"),
        # Bad IFCPOLYLINE
        ("polyline-empty-inner", b"#1=IFCPOLYLINE(());"),
        ("polyline-single-point", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1));"),
        ("polyline-single-mixed-case", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IfcPolyline((#1));"),
        ("polyline-flat", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCCARTESIANPOINT((3.,4.));#3=IFCPOLYLINE(#1,#2);"),
        ("polyline-empty-outer", b"#1=IFCPOLYLINE();"),
        ("polyline-extra-outer-arg", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCCARTESIANPOINT((3.,4.));#3=IFCPOLYLINE((#1,#2),$);"),
        ("polyline-triple-nested", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCCARTESIANPOINT((3.,4.));#3=IFCPOLYLINE(((#1,#2)));"),
        ("polyline-omitted-elem", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1,$));"),
        ("polyline-number-elem", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1,1));"),
        ("polyline-string-elem", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1,'#1'));"),
        ("polyline-typed-elem", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1,IFCLABEL('#1')));"),
        ("polyline-space-in-ref", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((# 1,#1));"),
        ("polyline-target-direction", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCDIRECTION((1.,0.));#3=IFCPOLYLINE((#1,#2));"),
        ("polyline-target-self", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1,#2));"),
        ("polyline-target-polyline", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCPOLYLINE((#1,#1));#3=IFCPOLYLINE((#1,#2));"),
        ("polyline-target-unknown", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCWALL($);#3=IFCPOLYLINE((#1,#2));"),
        ("polyline-mixed-2d-3d", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCCARTESIANPOINT((1.,2.,3.));#3=IFCPOLYLINE((#1,#2));"),
        ("polyline-mixed-3d-2d", b"#1=IFCCARTESIANPOINT((1.,2.,3.));#2=IFCCARTESIANPOINT((1.,2.));#3=IFCPOLYLINE((#1,#2));"),
        ("polyline-mixed-third-vertex", b"#1=IFCCARTESIANPOINT((1.,2.));#2=IFCCARTESIANPOINT((3.,4.));#3=IFCCARTESIANPOINT((5.,6.,7.));#4=IFCPOLYLINE((#1,#2,#3));"),
        ("polyline-mixed-forward", b"#3=IFCPOLYLINE((#1,#2));#1=IFCCARTESIANPOINT((1.,2.));#2=IFCCARTESIANPOINT((1.,2.,3.));"),
        # Precedence: invalid beats unknown and leaks no partial rows.
        ("invalid-beats-unknown-bad-direction", b"#1=IFCWALL();\n#2=IFCCARTESIANPOINT((1.,2.));\n#3=IFCDIRECTION((0.,0.));"),
        ("invalid-beats-unknown-mixed-polyline", b"#1=IFCWALL();\n#2=IFCCARTESIANPOINT((1.,2.));\n#3=IFCCARTESIANPOINT((1.,2.,3.));\n#4=IFCPOLYLINE((#2,#3));"),
        ("invalid-beats-unknown-dangling", b"#1=IFCCARTESIANPOINT((1.,2.));\n#2=IFCWALL(#99);"),
    ):
        yield name, build(data)[0], 1, []


def pinned_expected(path):
    source = path.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    if digest != real_model.SHA256:
        raise ValueError(f"expected AC20-FZK-Haus.ifc SHA-256 {real_model.SHA256}, got {digest}")

    body = source[real_model.DATA_START:real_model.DATA_END]
    if not body.startswith(b"\n"):
        raise ValueError("expected LF after DATA; in pinned model")

    # Independent physical-line oracle for this pinned export only: each
    # declaration occupies one line ending with ';\n'.
    rows = []
    declared = set()
    point_dims = {}
    polylines = []
    unknown_refs = []
    counts = Counter()

    for idx, line in enumerate(body.splitlines(keepends=True)[1:], 1):
        match = real_model.ROW.fullmatch(line)
        if not match:
            raise ValueError(f"unexpected row layout at pinned record {idx}")
        eid = int(match[1])
        if eid > MAX_ID or eid in declared:
            raise ValueError(f"invalid or duplicate ID #{eid} at pinned record {idx}")
        declared.add(eid)
        kw = match[2]
        args = line[match.end(2):-2]
        upper = kw.upper()

        if upper in (b"IFCCARTESIANPOINT", b"IFCDIRECTION"):
            if not (args.startswith(b"((") and args.endswith(b"))")):
                raise ValueError(f"unexpected coordinate shape at #{eid}")
            tokens = args[2:-2].split(b",")
            if len(tokens) not in (2, 3) or not all(DECIMAL_RE.fullmatch(t) for t in tokens):
                raise ValueError(f"unexpected coordinate tokens at #{eid}: {tokens!r}")
            if upper == b"IFCCARTESIANPOINT":
                point_dims[eid] = len(tokens)
                counts["P"] += 1
                rows.append(b" ".join((b"P", str(eid).encode("ascii"), *tokens)))
            else:
                if not any(nonzero_mantissa(t) for t in tokens):
                    raise ValueError(f"zero direction at #{eid}: {tokens!r}")
                counts["D"] += 1
                rows.append(b" ".join((b"D", str(eid).encode("ascii"), *tokens)))
        elif upper == b"IFCPOLYLINE":
            if not (args.startswith(b"((") and args.endswith(b"))")):
                raise ValueError(f"unexpected polyline shape at #{eid}")
            tokens = args[2:-2].split(b",")
            refs = []
            for tok in tokens:
                ref = REF_RE.fullmatch(tok)
                if not ref:
                    raise ValueError(f"unexpected polyline ref at #{eid}: {tok!r}")
                target = int(ref[1])
                if target > MAX_ID:
                    raise ValueError(f"overflow polyline ref at #{eid}")
                refs.append(target)
            if len(refs) < 2:
                raise ValueError(f"short polyline at #{eid}")
            polylines.append((eid, refs))
            counts["L"] += 1
            rows.append(b" ".join((b"L", str(eid).encode("ascii"), *(str(r).encode("ascii") for r in refs))))
        else:
            stripped = SHIELD_RE.sub(b"", args)
            refs = [int(x) for x in REF_RE.findall(stripped)]
            if any(r > MAX_ID for r in refs):
                raise ValueError(f"overflow reference at #{eid}")
            unknown_refs.extend(refs)
            counts["U"] += 1
            fields = [b"U", str(eid).encode("ascii"), kw]
            fields.extend(str(r).encode("ascii") for r in refs)
            rows.append(b" ".join(fields))

    polyline_ref_count = 0
    for eid, refs in polylines:
        polyline_ref_count += len(refs)
        dims = {point_dims.get(r) for r in refs}
        if len(dims) != 1 or None in dims:
            raise ValueError(f"incompatible polyline #{eid} point dimensions: {dims}")
    if not set(unknown_refs) <= declared:
        raise ValueError("unresolved reference in pinned model")

    inventory = (counts["P"], counts["D"], counts["L"], counts["U"], polyline_ref_count, len(unknown_refs))
    if inventory != (11359, 875, 355, 31660, 1695, 66569):
        raise ValueError(f"pinned typed inventory changed: {inventory}")

    expected = b"".join(row + b"\n" for row in rows)
    return source, expected, counts


def first_diff(expected, actual):
    exp_lines = expected.splitlines(keepends=True)
    act_lines = actual.splitlines(keepends=True)
    for idx, (exp, act) in enumerate(zip(exp_lines, act_lines), 1):
        if exp != act:
            return f"line {idx}: expected {exp[:160]!r}, got {act[:160]!r}"
    if len(exp_lines) != len(act_lines):
        if len(exp_lines) > len(act_lines):
            return (
                f"truncated at line {len(act_lines) + 1}: "
                f"expected {len(exp_lines)} lines, got {len(act_lines)} "
                f"(next expected {exp_lines[len(act_lines)][:160]!r})"
            )
        return (
            f"extra output at line {len(exp_lines) + 1}: "
            f"expected {len(exp_lines)} lines, got {len(act_lines)} "
            f"(first extra {act_lines[len(exp_lines)][:160]!r})"
        )
    return f"expected {expected[:160]!r}, got {actual[:160]!r}"


def check(executable, name, data, status, expected_stdout):
    run = subprocess.run([executable], input=data, capture_output=True, timeout=60)
    if run.returncode != status:
        raise ValueError(
            f"{name}: expected exit {status}, got {run.returncode}, "
            f"stdout {run.stdout[:160]!r}, stderr {run.stderr[:160]!r}"
        )
    if run.stdout != expected_stdout:
        diff = first_diff(expected_stdout, run.stdout)
        raise ValueError(f"{name}: stdout mismatch ({diff}), stderr {run.stderr[:160]!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--model", type=Path, help="optional pinned AC20-FZK-Haus.ifc")
    args = parser.parse_args()
    executable = args.executable.absolute()

    seen = set()
    counts = Counter()
    for name, data, status, lines in examples():
        if name in seen:
            raise ValueError(f"duplicate test case name: {name}")
        seen.add(name)
        if status == 1 and lines:
            raise ValueError(f"{name}: invalid case must expect empty stdout")
        expected = "".join(line + "\n" for line in lines).encode("ascii")
        check(executable, name, data, status, expected)
        counts[status] += 1

    print(
        f"Typed projection checks passed for {sum(counts.values())} synthetic files "
        f"(exit counts {dict(sorted(counts.items()))})."
    )
    if args.model:
        source, expected, kinds = pinned_expected(args.model)
        check(executable, "AC20-FZK-Haus.ifc", source, 2, expected)
        print(
            f"Pinned model accepted with exit 2: {sum(kinds.values())} rows "
            f"(P={kinds['P']}, D={kinds['D']}, L={kinds['L']}, U={kinds['U']})."
        )
    else:
        print("Pinned typed check skipped. Supply --model AC20-FZK-Haus.ifc to include it.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
