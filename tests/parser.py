"""Check a whole-file IFC-SPF parser. Pass the executable and optionally --model FILE."""

import argparse
import hashlib
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys

import conformance
import real_model


OPEN = b"ISO-10303-21;\nHEADER;\n"
HEADER = (
    b"FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\n"
    b"/* ENDSEC;DATA;#71=DECOY(); */\n"
    b"FILE_NAME('O''Neil; ENDSEC;DATA;#72=DECOY();','2026-01-01T00:00:00',"
    b"('author'),('org'),'writer','origin','');\n"
    b"FILE_SCHEMA(('IFC4'));\n"
)
DATA = b"ENDSEC;\nDATA;\n"
CLOSE = b"ENDSEC;\nEND-ISO-10303-21;\n"
PREFIX = OPEN + HEADER + DATA
POINT = (7, b"#007=", b"IfcCartesianPoint", b"((1.,2.,3.));")
AXIS = (8, b"#8 = ", b"IFCAXIS2PLACEMENT3D", b"(#7,$,$);")


def build(*parts, prefix=PREFIX, suffix=CLOSE, bad=None):
    """Measure original byte offsets at construction time, before running any reader."""
    source = bytearray(prefix)
    events = []
    for part in parts:
        if isinstance(part, bytes):
            source.extend(part)
            continue
        identifier, lead, key, rest = part
        start = len(source)
        source.extend(lead)
        ks = len(source)
        source.extend(key)
        ke = len(source)
        source.extend(rest)
        events.append(f"R {identifier} {ks} {ke} {start} {len(source)}")
    if bad is not None:
        events.append(f"E {len(source)}")
        source.extend(bad + b"\n#91=AFTER($);")
    source.extend(suffix)
    return bytes(source), events


def examples():
    yield "empty", build(prefix=b"ISO-10303-21;HEADER;ENDSEC;DATA;")
    yield "header-decoys", build(POINT, AXIS)
    yield "bom-and-trivia", build(
        POINT, b"\r\n", AXIS,
        prefix=(b"\xef\xbb\xbfiso-10303-21;/* ' */Header ;\r\n"
                b"File_Schema /* ) */ (('IFC4'));endsec; /*DATA;*/ Data ;"),
        suffix=b"EndSec ;\nend-iso-10303-21 ;\r\n",
    )
    yield "multiline", build(
        b"\n/* #7=WRONG(); */", POINT, b"\r\n",
        (9, b"#9 /* ; */ =\n", b"IFCPOLYLINE", b" (\n(#7, /* ); */ #7)\n)\t;"),
    )
    yield "values", build(
        (1, b"#1=", b"VALUES", b"($,*,.F.,.T.,.U.,.NOTDEFINED.,#9);"),
        (2, b"#2=", b"NUMS", b"(0,-4,+12,1.,-0.25,3.50E-2,+7.0E+4);"),
        (3, b"#3=", b"LISTS", b"((1,2,(3,4)),(('a','b'),('c','d')));"),
        (4, b"#4=", b"BITS", b'("0AF","18");'),
        (5, b"#5=", b"TYPED", b"(IFCLABEL('a,''b'),IFCLENGTHMEASURE(-12.25));"),
        (6, b"#6=", b"TEXT", b"('','''','B\xc3\xbcro; #8=K(); ENDSEC;END-ISO-10303-21;');"),
    )
    yield "argument-boundaries", build(
        (1, b"#1=", b"EMPTY", b"();"),
        (2, b"#2=", b"AGG", b"((),(/**/),TYPED /* ) */ ((#0,#00004294967295)));"),
        (3, b"#3=", b"REAL", b"(.5,.T.,-.125,1.e+2,1e-2,.Label_2.);"),
        (4, b"#4=", b"BINARY", b'("0","3a8");'),
    )
    # Count both the outer record group and the typed constructor.
    for depth in (127, 128):
        args = b"(T(" + b"(" * (depth - 2) + b"1" + b")" * depth + b";"
        yield f"depth-{depth}", build((1, b"#1=", b"GROUPS", args))
    yield "depth-129", build(POINT, bad=b"#2=GROUPS" + b"(" * 129 + b"1" + b")" * 129 + b";")
    yield "first-bad", build(bad=b"#3=K(,,);")
    for name, bad in (
        ("overflow-id", b"#4294967296=K(1);"),
        ("missing-assignment", b"#3 K(1);"),
        ("unbalanced", b"#3=K((1,2);"),
        ("missing-terminator", b"#3=K(1)"),
        ("unclosed-quote", b"#3=K('text);"),
        ("unclosed-comment", b"#3=K(/*);"),
        ("second-data", b"ENDSEC;DATA;"),
    ):
        yield name, build(POINT, b"\n", AXIS, b" /**/ ", bad=bad)

    for value in (
        b",1", b"1,", b"1,,2", b"1 2", b"1/**/2", b"$*", b"($,)", b"(,1)",
        b"(1,,2)", b"#", b"#-1", b"# 1", b"#1x", b"#4294967296", b"..", b".YES", b".A-B.",
        b"+", b"-.", b"1.2.3", b"1.0E", b"1.0E+", b"--1", b"1/2", b"a/b",
        b'""', b'"1"', b'"2"', b'"3"', b'"4AB"', b'"0AG"', b'"0AB', b"BARE", b"IFCLABEL()",
        b"IFCLABEL('a','b')", b"IFCLABEL('a')#4", b"'a' 'b'", b"1=2",
    ):
        yield f"bad-argument {value!r}", build(POINT, b"\n", bad=b"#3=K(" + value + b");")

    # The raw suffix bounds the candidate body. A lexically unclosed unit
    # in the body is a DATA error, even if it contains the physical suffix.
    yield "unclosed-body-trivia", build(POINT, bad=b"/* no closer")
    yield "unclosed-before-physical-tail", build(AXIS, bad=b"#9=Q('open")
    # The physical suffix starts at ENDSEC, leaving FOO in the body.
    prefix, rows = build(POINT, b"\n", suffix=b"")
    yield "fused-physical-trailer", (prefix + b"FOO" + CLOSE, [*rows, f"E {len(prefix)}"])
    yield "marker-prefix-field", build(POINT, prefix=OPEN + b"Endsec_extra(1);DataX();Header_1($);" + DATA)

    # Failure to locate the physical envelope takes precedence over DATA errors.
    body = b"#1=K($);\n"
    for name, source in (
        ("no-file", b""),
        ("body-only", body),
        ("no-opening", b"HEADER;" + HEADER + DATA + body + CLOSE),
        ("no-header", b"ISO-10303-21;" + HEADER + DATA + body + CLOSE),
        ("bad-header", OPEN + b"X('broken);" + DATA + body + CLOSE),
        ("bad-header-args", OPEN + b'FILE_DESCRIPTION(,,,@@@,1.2.3,"9ZZ");' + DATA + body + CLOSE),
        ("header-reserved-endsec", OPEN + b"endsec();" + DATA + body + CLOSE),
        ("header-reserved-data", OPEN + b"DaTa (1);" + DATA + body + CLOSE),
        ("header-reserved-header", OPEN + b"HEADER/**/();" + DATA + body + CLOSE),
        ("header-nonzero-padding", OPEN + b'X("2");' + DATA + body + CLOSE),
        ("no-header-end", OPEN + HEADER + b"DATA;" + body + CLOSE),
        ("no-data", OPEN + HEADER + b"ENDSEC;" + body + CLOSE),
        ("parameterized-data", OPEN + HEADER + b"ENDSEC;DATA('x');" + body + CLOSE),
        ("no-data-end", PREFIX + body + b"END-ISO-10303-21;"),
        ("no-close", PREFIX + body + b"ENDSEC;"),
        ("truncated-close", PREFIX + body + CLOSE[:-2]),
        ("trailing-junk", PREFIX + body + CLOSE + b"X"),
    ):
        yield name, (source, ["E 0"])


def pinned_file(executable, model):
    source = model.read_bytes()
    if hashlib.sha256(source).hexdigest() != real_model.SHA256:
        raise ValueError(f"expected AC20-FZK-Haus.ifc SHA-256 {real_model.SHA256}")
    run = subprocess.run([executable], input=source, capture_output=True, check=True, timeout=60)
    # Shift the whole-file trace back to DATA-relative coordinates for the
    # existing physical-line oracle. Require canonical record lines throughout.
    relative = BytesIO()
    for line in BytesIO(run.stdout):
        if not re.fullmatch(rb"R(?: (?:0|[1-9][0-9]{0,19})){5}\n", line):
            raise ValueError(f"malformed or refused full-file trace: {line[:120]!r}")
        _, identifier, *fields = line.split()
        spans = [str(int(x) - real_model.DATA_START).encode("ascii") for x in fields]
        relative.write(b" ".join((b"R", identifier, *spans)) + b"\n")
    real_model.compare(source[real_model.DATA_START:real_model.DATA_END], relative.getvalue())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--model", type=Path, help="optional pinned AC20-FZK-Haus.ifc")
    args = parser.parse_args()
    executable = args.executable.absolute()
    for count, (name, (source, events)) in enumerate(examples(), 1):
        failure = conformance.compare([executable], source, events)
        if failure:
            raise ValueError(f"{name}: {failure}")
    print(f"{count} synthetic whole-file cases passed.")
    if args.model:
        pinned_file(executable, args.model)
    else:
        print("Pinned whole-file check skipped. Supply --model AC20-FZK-Haus.ifc to include it.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
