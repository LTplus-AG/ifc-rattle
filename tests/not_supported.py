#!/usr/bin/env python3
"""Files that hold one of four patterns end with exit code 65 and the one line NOT SUPPORTED, in every program.

Usage: not_supported.py DIRECTORY [--reference DIRECTORY] [--schemas DIRECTORY] [--only check,parse]
DIRECTORY holds the released programs `ifc-*` and bundles. With --reference, the answers to all other
files must be the same bytes as those of the programs there. The modes that take an EXPRESS schema need
the pinned schemas (--schemas or IFC_SCHEMAS).
"""
import argparse
import collections
import concurrent.futures
import json
import os
import pathlib
import random
import re
import subprocess
import sys

LINE = b"NOT SUPPORTED\n"
# Written from the description, not from the code: signs 0x20 to 0x7E are plain, all others may stand in between.
GAP = rb"[^\x20-\x7e]"
PATTERN = re.compile(rb"\\" + GAP + rb"*S" + GAP + rb"*\\" + GAP + rb"*'|\*" + GAP + rb"+/|/\*/|\x00", re.S)

HEAD = """ISO-10303-21;
HEADER;
/* header */
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('name','2027-01-01T00:00:00',(''),(''),'','','');
FILE_SCHEMA(('%s'));
ENDSEC;
DATA;
"""
DATA = """#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCCARTESIANPOINT((3.,4.,0.));
#3=IFCPOLYLINE((#1,#2));
#4=IFCAXIS2PLACEMENT3D(#1,$,$);
/* note */
#5=IFCLOCALPLACEMENT($,#4);
#6=IFCMATERIAL('text','c',$);
#7=IFCMATERIAL($,$,$);
#8=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,-1.,2.);
#9=IFCPROPERTYSINGLEVALUE('p',$,IFCPOSITIVELENGTHMEASURE(0.),$);
"""
TAIL = "ENDSEC;\nEND-ISO-10303-21;\n"
# Where a pattern is put. All but the first and the last leave a file that the grammar still allows.
PLACES = ("start", "header text", "header comment", "text", "comment", "end")

Mode = collections.namedtuple("Mode", "program name before file wrong")
Wrong = collections.namedtuple("Wrong", "name before status")


def put(file, place, signs):
    if place == "start":
        return signs + file
    if place == "end":
        return file + signs
    marker = {"header text": b"'name", "header comment": b"/* header ", "text": b"'text", "comment": b"/* note "}[place]
    if marker not in file:
        return None
    at = file.index(marker) + len(marker)
    return file[:at] + signs + file[at:]


def patterns():
    """(kind, bytes). Each of the four, without and with other bytes in between."""
    gaps = [b"\n", b"\r\n", b"\t", b"\x01", b"\x1f", b"\x7f", b"\x80", b"\xa0", b"\xff", b"\r\n\x80" * 2000]
    yield "text", b"\\S\\'"
    for gap in gaps:
        yield "text", b"\\" + gap + b"S\\'"
        yield "text", b"\\S" + gap + b"\\'"
        yield "text", b"\\S\\" + gap + b"'"
        yield "text", gap.join([b"\\", b"S", b"\\", b"'"])
        yield "comment", b"*" + gap + b"/"
        yield "comment", b"/*" + gap + b"/"
        yield "zero", b"*" + gap + b"\0/"
    yield "slashes", b"/*/"
    yield "slashes", b"/*/*/"
    yield "text", b"\\S\\S\\'"
    yield "text", b"\\\\S\\'"
    yield "zero", b"\0"
    yield "zero", b"*\0/"


ALLOWED = [
    b"", b"\\S\\", b"\\S\\A", b"\\S\\ '", b"\\S \\'", b"\\ S\\'", b"\\s\\'", b"\\S'", b"\\X\\'", b"/S/'", b"\\S\\\\'", b"S\\'",
    b"*", b"/", b"*/", b"/*", b"/**/", b"/***/", b"/* /", b"/* */", b"* /", b"*\n /", b"* \n/", b"*\n;/", b"/\n*/", b"/\n*",
    b"*\n*/", b"/ */", b"//", b"*\n", b"\n/", b"\n", b"\t", b"\r\n", b"\x01", b"\x7f", b"\x80", b"\xff", b"\\X\\00", b"\\X2\\00A7\\X0\\",
    b"0", b"\\0",
]


def random_signs(seed, count):
    source = random.Random(seed)
    signs = [b"\\", b"\\", b"S", b"S", b"'", b"*", b"*", b"/", b"/", b"\n", b"\xff", b"\x7f", b" ", b"A"]
    for _ in range(count):
        yield b"".join(source.choice(signs) for _ in range(source.randint(1, 9)))


def framed(mode, schema):
    return mode + b"\n%d\n" % len(schema) + schema


def modes(directory, schemas):
    four, three = [(HEAD % name + DATA + TAIL).encode() for name in ("IFC4", "IFC4X3_ADD2")]
    older = DATA.replace("('text','c',$)", "('text')").replace("IFCMATERIAL($,$,$)", "IFCMATERIAL($)")
    two = (HEAD % "IFC2X3" + older + TAIL).encode()
    yield Mode("scan", "DATA body", b"", DATA.encode(), [])
    for program in ("parse", "check", "columns", "objects", "project"):
        for name, file in (("IFC4", four), ("IFC4X3", three)):
            yield Mode(program, name, b"", file, [])
    lines = [Wrong(n, b, 1) for n, b in (("other word", b"ALLX\n"), ("small letters", b"all\n"), ("nothing", b"\n"), ("no line feed", b"3 0"), ("sign", b"-3 0\n"))]
    for program in ("segments", "exact"):
        for before in (b"ALL\n", b"3 0\n"):
            yield Mode(program, before[:-1].decode(), before, four, lines + [Wrong("one number", b"3\n", 1)])
    for before in (b"ALL\n", b"5\n"):
        yield Mode("place", before[:-1].decode(), before, four, lines + [Wrong("two numbers", b"5 0\n", 1)])
    for program, letters in (("bind", "W"), ("rel", "")):
        wrong = [Wrong("other number", b"5\n", 2), Wrong("no line feed", b"4", 2), Wrong("nothing", b"", 2), Wrong("other letter", b"X4\n", 2)]
        for letter in ("", *letters):
            for digit, file in (("4", four), ("3", three)):
                yield Mode(program, letter + digit, (letter + digit + "\n").encode(), file, wrong)
    wrong = [Wrong("unknown rule", b"T4\nZ 1 2\n\n", 2), Wrong("short rule", b"T4\nI 1 2\n\n", 2), Wrong("pattern in the rules", b"T4\n/*/\n\n", 2)]
    for digit, file in (("4", four), ("3", three)):
        yield Mode("rel", "T" + digit, f"T{digit}\nU 5 0\nI 5 6 0 0 4294967295 0\n\n".encode(), file, wrong)
    wrong = [Wrong("other number", b"C5\n", 3), Wrong("other letter", b"X4\n", 3), Wrong("no line feed", b"C4", 3),
             Wrong("no length", b"E\n\n", 3), Wrong("length too long", b"E\n99999999\nSCHEMA", 3), Wrong("pattern as length", b"E\n/*/\n", 3)]
    for letter in "CF":
        for digit, file in (("4", four), ("3", three)):
            yield Mode("schema-check", letter + digit, (letter + digit + "\n").encode(), file, wrong)
    for name, file in (("ifc4", four), ("ifc4x3", three)):
        rules = (directory / f"{name}.wherebin").read_bytes()
        changed = rules.replace(b"\nIFCZONE ", b"\nI/*/\\S\\'\0*\x80/ ", 1)
        assert changed != rules
        wrong = [Wrong("cut off", rules[:-4], 1), Wrong("no end line", rules[:-1], 1), Wrong("other letter", b"X" + rules[1:], 1)]
        yield Mode("where", name, rules, file, wrong)
        yield Mode("where", name + ", patterns in the rules", changed, file, [])
        # The third mode takes its rules from any schema and doesn't look at the schema in the header.
        yield Mode("where", name + " rules, any header", b"W 0" + rules[3:], file, [])
        types = (directory / f"{name}.typebin").read_bytes()
        assert b"\0" in types
        marked = types.replace(b"IFCZONE", b"I/*/\0*\n", 1)
        assert marked != types
        broken = types[:8] + b"\xff\xff\xff\xff" + types[12:]
        wrong = [Wrong("cut off", types[:1000], 2), Wrong("length too short", (len(types) - 5).to_bytes(4, "little") + types[4:], 2), Wrong("broken table", broken, 2)]
        yield Mode("type", name, types, file, wrong)
        yield Mode("type", name + ", patterns in the types", marked, file, [])
    for path in sorted((directory / "mvd").glob("*.mvdbin")):
        profile = path.read_bytes()
        assert b"\0" in profile
        file = two if path.name.startswith("IFC2X3") else three if path.name.startswith("IFC4X3") else four
        yield Mode("mvd", path.stem, profile, file, [Wrong("other letters", b"X" + profile[1:], 2), Wrong("cut off", profile[:200], 2)])
        marked = profile.replace(b"IFCZONE", b"I/*/\0*\n", 1)
        assert marked != profile
        yield Mode("mvd", path.stem + ", patterns in the profile", marked, file, [])
    for name, before in (("required", b"6 0 IFCMATERIAL 011\n"), ("negative", b"7 3 IFCRECTANGLEPROFILEDEF\n"),
                         ("positive", b"8 2 IFCPROPERTYSINGLEVALUE IFCPOSITIVELENGTHMEASURE\n")):
        words = before[:-1].split(b" ")
        wrong = [Wrong("a word less", b" ".join(words[:-1]) + b"\n", 1), Wrong("a word more", before[:-1] + b" X\n", 1),
                 Wrong("no number", b"x" + before, 1), Wrong("pattern in the line", b" ".join([words[0], words[1], b"/*/", b"X\\S\\'", b"\n"]), 1)]
        for schema, file in (("IFC4", four), ("IFC4X3", three)):
            yield Mode(name, schema, before, file, wrong)
    if schemas:
        for name, label, file in (("IFC2X3_TC1.exp", "IFC2X3", two), ("IFC4_ADD2_TC1.exp", "IFC4", four), ("IFC4X3.exp", "IFC4X3", (HEAD % "IFC4X3" + DATA + TAIL).encode())):
            schema = (schemas / name).read_bytes()
            # A remark in the schema holds all four, and its last sign would be half of one.
            marked = schema + b"\n(* /*/ \\S\\' *\n/ \0 *)\n--*"
            for program, letter, status in (("exp", b"L", 2), ("exptype", b"C", 2), ("expwhere", b"E", 2), ("schema-check", b"E", 3)):
                wrong = [Wrong("no length", letter + b"\n\n", status), Wrong("length too long", letter + b"\n99999999\nSCHEMA", status),
                         Wrong("other letter", b"Q" + framed(letter, schema)[1:], status), Wrong("pattern as length", letter + b"\n/*/\n", status)]
                yield Mode(program, f"{letter.decode()} {label}", framed(letter, schema), file, wrong)
                yield Mode(program, f"{letter.decode()} {label}, patterns in the schema", framed(letter, marked), file, [])


def run(program, data):
    done = subprocess.run([program], input=data, capture_output=True, timeout=120)
    return done.returncode, done.stdout, done.stderr


def main():
    options = argparse.ArgumentParser()
    options.add_argument("directory", type=pathlib.Path)
    options.add_argument("--reference", type=pathlib.Path)
    options.add_argument("--schemas", type=pathlib.Path, default=os.environ.get("IFC_SCHEMAS"))
    options.add_argument("--only", default="")
    options.add_argument("--jobs", type=int, default=2)
    args = options.parse_args()
    listed = json.loads(pathlib.Path(__file__).with_name("not_supported.json").read_text())
    call = set(listed["call"].values())
    without = {entry[0] for entry in listed["no_call"].values()}
    present = {p.name[4:] for p in args.directory.glob("ifc-*") if p.is_file() and os.access(p, os.X_OK)}
    failures = collections.defaultdict(list)
    counts = collections.defaultdict(collections.Counter)
    if present != call | without:
        failures["(list)"].append(f"programs and list differ: {sorted(present ^ (call | without))}")
    only = set(filter(None, args.only.split(",")))
    table = [m for m in modes(args.directory, args.schemas) if not only or m.program in only]
    missing = (only or call) - {m.program for m in table} - without
    if not args.schemas:
        skipped = missing & {"exp", "exptype", "expwhere"}
        missing -= skipped
        print(f"NOT TESTED without --schemas: schema-check E, {', '.join(sorted(skipped))}. A release needs them.", file=sys.stderr)
    if missing:
        failures["(list)"].append(f"no mode is tested for {sorted(missing)}")

    def expect(group, mode, name, data, file, status=None):
        """One run. `file` is None when 65 must not come, whatever the bytes are."""
        refused = file is not None and PATTERN.search(file) is not None
        got = run(args.directory / f"ifc-{mode.program}", data)
        bad = None
        if refused:
            if got != (65, LINE, b""):
                bad = f"expected 65 and the one line, got {got[0]}, {got[1][:40]!r}, {got[2][:40]!r}"
        elif got[0] == 65 or b"NOT SUPPORTED" in got[1] + got[2]:
            bad = f"refused without a pattern in the file, {got[0]}"
        elif status is not None and got[0] != status:
            bad = f"expected exit code {status}, got {got[0]}"
        elif args.reference:
            ref = args.reference / f"ifc-{mode.program}"
            if not ref.exists() and mode.program == "schema-check":
                ref = args.reference / "ifc-certify"
            before = run(ref, data)
            if got != before:
                bad = f"differs from the reference: {before[0]}, {before[1][:40]!r} and now {got[0]}, {got[1][:40]!r}"
        return mode.program, "pattern" if refused else group, bad and f"{mode.program} [{mode.name}] {name}: {bad}"

    def jobs():
        seen = set()
        for mode in table:
            first = mode.program not in seen
            seen.add(mode.program)

            def case(group, name, file, before=mode.before, mode=mode):
                return expect, group, mode, name, before + file, file
            normal = 1 if mode.program in ("schema-check", "mvd") else 2 if mode.program == "objects" else 0
            yield expect, "harmless", mode, "harmless file", mode.before + mode.file, mode.file, normal
            yield case("harmless", "empty file", b"")
            for kind, signs in patterns():
                assert PATTERN.search(signs), (kind, signs)
                yield case("pattern", f"{kind} {signs[:12]!r} alone", signs)
                for place in PLACES:
                    if (file := put(mode.file, place, signs)) is not None:
                        yield case("pattern", f"{kind} {signs[:12]!r} at: {place}", file)
            for signs in ALLOWED:
                assert not PATTERN.search(signs), signs
                for place in PLACES:
                    if (file := put(mode.file, place, signs)) is not None:
                        yield case("allowed", f"{signs!r} at: {place}", file)
            # Half of a pattern before the file and half in it is none.
            for signs in (b"/", b"\n/", b"*/", b"'", b"S\\'", b"\\'"):
                yield case("allowed", f"{signs!r} first in the file", signs + mode.file)
            for signs in random_signs(f"{mode.program} {mode.name}", 60 if first else 12):
                place = "comment"
                yield case("random", f"{signs!r} at: {place}", put(mode.file, place, signs))
            if first:
                for byte in range(256):
                    yield case("every byte", f"star {byte:#04x} slash", put(mode.file, "comment", b"*%c/" % byte))
                    yield case("every byte", f"text {byte:#04x}", put(mode.file, "text", b"\\S%c\\'" % byte))
                long = put(mode.file, "comment", b"long " * 400_000)
                yield case("long", "2 MB", long)
                yield case("long", "2 MB and a pattern as the last three bytes", long + b"/*/")
            for wrong in mode.wrong:
                for signs in (b"", b"/*/", b"\0", b"*\n/", b"\\S\\'"):
                    yield expect, "wrong frame", mode, f"{wrong.name}, then {signs!r}", wrong.before + signs + mode.file, None, wrong.status
                    yield expect, "wrong frame", mode, f"{wrong.name}, {signs!r} at the end", wrong.before + mode.file + signs, None, wrong.status
        # Modes that take no file, only a schema.
        if args.schemas:
            schema = (args.schemas / "IFC4_ADD2_TC1.exp").read_bytes() + b"\n(* /*/ \\S\\' *\n/ \0 *)\n"
            for program, letter in (("exp", b"T"), ("exptype", b"T"), ("expwhere", b"B"), ("expwhere", b"M")):
                if not only or program in only:
                    mode = Mode(program, letter.decode(), b"", b"", [])
                    yield expect, "schema only", mode, "patterns in the schema", framed(letter, schema), None, 0
        for program in sorted(without if not only else without & only):
            mode = Mode(program, "no call", b"", b"", [])
            for signs in (b"'\\S\\''\n", b"'/*/'\n", b"/*/\n", b"*\n/\n", b"\0\n", b"1 2 3\n/*/\n"):
                yield expect, "no call", mode, repr(signs), signs, None

    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for program, group, bad in pool.map(lambda job: job[0](*job[1:]), jobs()):
            counts[program][group, bad is None] += 1
            if bad:
                failures[program].append(bad)
    for program in sorted(counts):
        groups = sorted({g for g, _ in counts[program]})
        cells = [f"{g} {counts[program][g, True]}/{counts[program][g, True] + counts[program][g, False]}" for g in groups]
        print(f"{'FAIL' if program in failures else 'ok  '} ifc-{program}: {', '.join(cells)}")
    for program in sorted(failures):
        for line in failures[program][:4]:
            print(f"  {line}", file=sys.stderr)
    if failures:
        raise SystemExit(f"{len([p for p in failures if p != '(list)'])} programs fail")
    print(f"{sum(sum(c.values()) for c in counts.values())} runs are right" + ("" if args.reference else " (not compared with a reference)"))


if __name__ == "__main__":
    main()
