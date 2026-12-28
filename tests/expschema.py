"""Compare the verified raw EXPRESS path to the independent offline compiler."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import express
import generate_policies

COUNTS = {
    "IFC4_ADD2_TC1": (776, 123, 5264),
    "IFC4X3": (876, 133, 6004),
    "IFC2X3_TC1": (653, 97, 4014),
    "IFC4X1": (801, 130, 5390),
    "IFC4X2": (816, 129, 5531),
}


def process(binary, payload, expected=0):
    result = subprocess.run([binary], input=payload, stdout=subprocess.PIPE, timeout=60)
    assert result.returncode == expected, (binary, result.returncode, expected, payload[:60])
    if expected:
        assert not result.stdout
    return result.stdout


def request(binary, schema, model=None, expected=0):
    mode = b"T" if model is None else b"L"
    header = mode + b"\n" + str(len(schema)).encode() + b"\n"
    return process(binary, header + schema + (model or b""), expected)


def check_table(binary, path):
    raw = path.read_bytes()
    rows, abstract = generate_policies._compile(raw, path)
    entities, _ = express.parse(raw, path)
    names = sorted(rows)
    index = {key: i for i, key in enumerate(names, 1)}
    report = request(binary, raw)
    actual = report.decode("ascii").splitlines(keepends=True)
    assert len(actual) == len(entities), (path, len(actual))
    for line, key in zip(actual, names):
        parent = entities[key]["parent"]
        ref = f"E {key} {int(key in abstract)} {index[parent] if parent else 0} {rows[key]}\n"
        assert line == ref, (path.name, key, line, ref)
    totals = len(rows), len(abstract), sum(map(len, rows.values()))
    assert totals == COUNTS[path.stem]
    print(path.name, *totals, "entities / abstract / slots")
    return raw


def check_ac20(binary, schema, ifc_lite, dist):
    raw = (ifc_lite / "apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc").read_bytes()
    report = request(binary, schema, raw)
    assert report == process(dist / "ifc-bind", b"4\n" + raw)
    claim = json.loads((dist / "ac20-witnesses.json").read_text())
    assert hashlib.sha256(raw).hexdigest() == claim["source_sha256"]
    assert hashlib.sha256(report).hexdigest() == claim["ledger_sha256"]
    witnesses = []
    count = 0
    for row in report.splitlines():
        _, ident, _, _, status, *cells = row.split()
        assert status == b"0" and len(cells) % 4 == 0
        for i in range(0, len(cells), 4):
            count += 1
            if cells[i+3] != b"0":
                witnesses.append((int(ident), i//4, *map(int, cells[i:i+4])))
    assert count == 90166 and len(witnesses) == 22
    assert witnesses == [(item["id"], item["index"], *item["field_span"], item["policy"],
                          item["verdict"]) for item in claim["witnesses"]]
    print("AC20", count, "fields,", len(witnesses), "witnesses, identical ledger")


def check_legacy(binary, schema, models):
    for filename in ("ifcopenshell/1032-curve.ifc", "ifcopenshell/1030-sphere.ifc", "various/test.ifc"):
        raw = (models / filename).read_bytes()
        assert b"IFC2X3" in raw[:1024]
        report = request(binary, schema, raw)
        ids = [int(row.split()[1]) for row in report.splitlines()]
        assert ids and ids == list(map(int, re.findall(rb"(?m)^\s*#(\d+)\s*=", raw)))
        print(filename, len(ids), "rows")


def adversarial(binary):
    def schema(body):
        return b"SCHEMA demo; " + body + b" END_SCHEMA;"

    for body in (
        b"ENTITY A SUBTYPE OF (B); END_ENTITY; ENTITY B SUBTYPE OF (A); END_ENTITY;",
        b"ENTITY A SUBTYPE OF (A); END_ENTITY;",
        b"ENTITY A SUBTYPE OF (B); END_ENTITY;",
        b"ENTITY A; END_ENTITY; ENTITY a; END_ENTITY;",
        b"ENTITY A; END_ENTITY; TYPE A = REAL; END_TYPE;",
        b"ENTITY A; DERIVE SELF\\A.x: REAL := 1; END_ENTITY;",
        b"ENTITY A; x: REAL; END_ENTITY; ENTITY B SUBTYPE OF (A); DERIVE SELF\\B.x: REAL := 1; END_ENTITY;",
        b"ENTITY A; x: REAL; X: STRING; END_ENTITY;",
        b"ENTITY A; x: Missing; END_ENTITY;",
        b"ENTITY A; x: OPTIONAL; END_ENTITY;",
        b"ENTITY A; x: SET [1:?] OF Missing; END_ENTITY;",
        b"TYPE T = SELECT (Missing, REAL); END_TYPE;",
        b"TYPE T = LIST [1:2] OF UNIQUE ARRAY [1:2] OF Missing; END_TYPE;",
        b"TYPE T = U; END_TYPE; TYPE U = T; END_TYPE;",
        b"ENTITY A; X REAL; END_ENTITY;",
        b"ENTITY A;",
        b"ENTITY A; (*",
        b"ENTITY A; WHERE r: 'oops;",
        # C2: references() short-circuit and keyword bypass counterexamples
        b"TYPE T = SELECT (ENUMERATION, MissingType1, MissingType2); END_TYPE;",
        b"ENTITY Base; a: REAL; b: REAL; END_ENTITY;"
        b" ENTITY Sub SUBTYPE OF (Base);"
        b" DERIVE SELF\\Base.a : ENUMERATION := 1; SELF\\Base.b : TotallyMissing := 2; END_ENTITY;",
        b"ENTITY Base; a: REAL; b: REAL; END_ENTITY;"
        b" ENTITY Sub SUBTYPE OF (Base);"
        b" DERIVE SELF\\Base.a : REAL := 1; SELF\\Base.b : TotallyMissing := 2; END_ENTITY;",
        b"ENTITY A; x: SET [1:?] OF OF; END_ENTITY;",
        b"ENTITY A; x: SET [1:?] OF SELECT; END_ENTITY;",
        b"ENTITY A; x: SET [1:?] OF ENUMERATION; END_ENTITY;",
        b"ENTITY A; x: SET [1:?] OF UNIQUE; END_ENTITY;",
        b"ENTITY A; x: SET [1:?] OF FIXED; END_ENTITY;",
        b"TYPE T = SELECT (OF, REAL); END_TYPE;",
        b"TYPE T = SELECT (SET, LIST, ARRAY, BAG, UNIQUE, FIXED, SELECT); END_TYPE;",
        b"ENTITY A; x: ENUMERATION; END_ENTITY;",
        b"ENTITY A; x: OPTIONAL OPTIONAL; END_ENTITY;",
        # H4: unclosed nested block comments
        b"(* outer (* inner *) ENTITY EVIL; END_ENTITY; (* *)",
        b"(*)",
        b"(* (*) *) ENTITY A; END_ENTITY;",
        # H5: conflicting multi-WHERE TYPE sign constraints
        b"TYPE T = REAL; WHERE a: SELF > 0; b: SELF >= 0; END_TYPE;",
        b"TYPE T = REAL; WHERE a: SELF >= 0; b: SELF > 0; END_TYPE;",
        b"TYPE T = REAL; WHERE a: SELF < 10; b: SELF > 0; c: SELF >= 0; END_TYPE;",
        # H6: builtin/keyword shadowing
        b"TYPE REAL = REAL; END_TYPE;",
        b"TYPE REAL = STRING; END_TYPE;",
        b"TYPE STRING = REAL; END_TYPE;",
        b"ENTITY END_ENTITY; END_ENTITY;",
        b"ENTITY REAL; END_ENTITY;",
        b"ENTITY SELECT; END_ENTITY;",
    ):
        request(binary, schema(body), expected=1)
    request(binary, b"SCHEMA REAL; ENTITY A; END_ENTITY; END_SCHEMA;", expected=1)
    request(binary, b"SCHEMA ENTITY; ENTITY A; END_ENTITY; END_SCHEMA;", expected=1)
    request(binary, schema(b"ENTITY A; END_ENTITY;")[:-1], expected=1)
    request(binary, schema(b"") + schema(b""), expected=1)
    # H4: valid nested block comments
    assert request(binary, b"SCHEMA demo; (* outer (* inner *) still comment *) ENTITY A; END_ENTITY; END_SCHEMA;") == b"E A 0 0 \n"
    assert request(binary, b"SCHEMA demo; (* a *(* b *) c *) (* d ((* e **) f *) ENTITY A; END_ENTITY; END_SCHEMA;") == b"E A 0 0 \n"
    # C2: valid ENUMERATION OF (...) still accepted
    assert request(binary, schema(b"TYPE E = ENUMERATION OF (A, B); END_TYPE; ENTITY X; e: E; END_ENTITY;")) == b"E X 0 0 0\n"
    # H5: valid multi-WHERE TYPE sign preservation
    assert request(binary, schema(b"TYPE T = REAL; WHERE a: SELF > 0; b: SELF < 10; END_TYPE; ENTITY A; x: T; END_ENTITY;")) == b"E A 0 0 3\n"
    assert request(binary, schema(b"TYPE T = REAL; WHERE a: SELF < 10; b: SELF > 0; END_TYPE; ENTITY A; x: T; END_ENTITY;")) == b"E A 0 0 3\n"
    assert request(binary, schema(b"TYPE T = REAL; WHERE a: SELF >= 0; b: SELF < 10; END_TYPE; ENTITY A; x: T; END_ENTITY;")) == b"E A 0 0 5\n"
    assert request(binary, schema(b"TYPE T = REAL; WHERE a: SELF < 10; b: SELF >= 0; END_TYPE; ENTITY A; x: T; END_ENTITY;")) == b"E A 0 0 5\n"
    assert request(binary, schema(b"TYPE T = REAL; WHERE a: SELF > 0; b: {0 < SELF <= 10}; END_TYPE; ENTITY A; x: T; END_ENTITY;")) == b"E A 0 0 3\n"
    # H6: IFCGLOBALLYUNIQUEID only gets GlobalId policy (7) when underlying resolved type is STRING
    assert request(binary, schema(b"TYPE IfcGloballyUniqueId = REAL; END_TYPE; ENTITY A; z: IfcGloballyUniqueId; END_ENTITY;")) == b"E A 0 0 0\n"
    assert request(binary, schema(b"TYPE IfcGloballyUniqueId = REAL; WHERE p: SELF > 0; END_TYPE; ENTITY A; z: IfcGloballyUniqueId; END_ENTITY;")) == b"E A 0 0 3\n"
    assert request(binary, schema(b"TYPE IfcGloballyUniqueId = BINARY(22) FIXED; END_TYPE; ENTITY A; z: IfcGloballyUniqueId; END_ENTITY;")) == b"E A 0 0 0\n"
    assert request(binary, schema(b"TYPE MyStr = STRING(22) FIXED; END_TYPE; TYPE IfcGloballyUniqueId = MyStr; END_TYPE; ENTITY A; z: IfcGloballyUniqueId; END_ENTITY;")) == b"E A 0 0 7\n"
    for payload in (b"", b"T\n5\na", b"T\n0\na", b"L\n-1\n", b"X\n0\n", b"L\n" + b"9"*50 + b"\n"):
        process(binary, payload, 2)

    # Count the edge from the root to sentinel zero in the 128-edge bound.
    chain = b"ENTITY E0; v: OPTIONAL REAL; END_ENTITY;"
    for i in range(1, 129):
        chain += f"ENTITY E{i} SUBTYPE OF (E{i-1}); END_ENTITY;".encode()
        if i == 127:
            report = request(binary, schema(chain)).splitlines()
            assert len(report) == 128 and all(row.endswith(b" 1") for row in report)
    request(binary, schema(chain), expected=1)

    decoy = b"ENTITY FAKE; END_ENTITY;"
    tricky = b"\xef\xbb\xbf" + schema(
        b"(* " + decoy + b" *) -- " + decoy + b"\n"
        b"FUNCTION Test:STRING; RETURN ('abc''; END_FUNCTION; " + decoy + b"'); END_FUNCTION;"
        b"ENTITY b SUBTYPE OF (a); DERIVE SELF\\A.x : REAL := 1.; END_ENTITY;"
        b"ENTITY A ABSTRACT; x: OPTIONAL REAL; WHERE w: x > 0 'decoy'; END_ENTITY;"
    )
    assert request(binary, tricky) == b"E A 1 0 1\nE B 0 1 2\n"
    tests = schema(
        b"TYPE T = REAL; WHERE p: {0.0 <= SELF <= 1.0}; END_TYPE;"
        b"TYPE U = T; END_TYPE; TYPE IfcGloballyUniqueId = STRING(22) FIXED; END_TYPE;"
        b"ENTITY A; x: OPTIONAL U; y: OPTIONAL REAL; z: IfcGloballyUniqueId;"
        b" WHERE w: (NOT EXISTS(y)) OR (y > 0.00); END_ENTITY;"
    )
    assert request(binary, tests) == b"E A 0 0 647\n"
    inherited = schema(
        b"ENTITY Base ABSTRACT; a: REAL; b: OPTIONAL REAL; END_ENTITY;"
        b"ENTITY Middle SUBTYPE OF (Base); c: REAL; WHERE r: b >= 0; END_ENTITY;"
        b"ENTITY Child SUBTYPE OF (Middle); d: OPTIONAL REAL;"
        b" DERIVE SELF\\Base.a : REAL := 1.; WHERE w: c > 0; END_ENTITY;"
    )
    assert request(binary, inherited) == b"E BASE 1 0 01\nE CHILD 0 3 2631\nE MIDDLE 0 1 060\n"
    request(binary, inherited.replace(b"c > 0", b"b > 0"), expected=1)
    request(binary, inherited.replace(b"Base.a", b"Base.missing"), expected=1)
    request(binary, inherited.replace(b"Base.a", b"Middle.a"), expected=1)
    request(binary, inherited.replace(b"REAL :=", b"Missing :="), expected=1)
    request(binary, inherited.replace(b"d: OPTIONAL", b"A: OPTIONAL"), expected=1)
    model = b"ISO-10303-21;HEADER;FILE_SCHEMA(('DEMO'));ENDSEC;DATA;#1=A($);ENDSEC;END-ISO-10303-21;"
    base = schema(b"ENTITY A; x: REAL; END_ENTITY;")
    for raw, status, code, verdict in (
        (base, 0, 48, 1),
        (base.replace(b"REAL", b"OPTIONAL REAL"), 0, 49, 0),
        (base.replace(b"A;", b"A ABSTRACT;", 1), 2, 48, 1),
    ):
        line = request(binary, raw, model).split()
        assert (int(line[4]), int(line[-2]), int(line[-1])) == (status, code, verdict), line
    # C3: SCHEMA <-> FILE_SCHEMA enforcement
    for mismatched in (
        b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;#1=A($);ENDSEC;END-ISO-10303-21;",
        b"ISO-10303-21;HEADER;FILE_SCHEMA(('DEMO_2'));ENDSEC;DATA;#1=A($);ENDSEC;END-ISO-10303-21;",
        b"ISO-10303-21;HEADER;ENDSEC;DATA;#1=A($);ENDSEC;END-ISO-10303-21;",
        b"ISO-10303-21;HEADER;FILE_SCHEMA(('DEMO'));FILE_SCHEMA(('DEMO'));ENDSEC;DATA;#1=A($);ENDSEC;END-ISO-10303-21;",
    ):
        request(binary, base, mismatched, expected=1)
    ifc4_schema = b"SCHEMA IFC4; ENTITY A; x: REAL; END_ENTITY; END_SCHEMA;"
    request(binary, ifc4_schema, b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;#1=A(1.);ENDSEC;END-ISO-10303-21;", expected=0)
    request(binary, ifc4_schema, b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4_ADD2_TC1'));ENDSEC;DATA;#1=A(1.);ENDSEC;END-ISO-10303-21;", expected=0)
    request(binary, ifc4_schema, b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4X3'));ENDSEC;DATA;#1=A(1.);ENDSEC;END-ISO-10303-21;", expected=1)
    request(binary, ifc4_schema, b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC2X3'));ENDSEC;DATA;#1=A(1.);ENDSEC;END-ISO-10303-21;", expected=1)
    ifc4x3_schema = b"SCHEMA IFC4X3_DEV_923b0514; ENTITY A; x: REAL; END_ENTITY; END_SCHEMA;"
    request(binary, ifc4x3_schema, b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4X3'));ENDSEC;DATA;#1=A(1.);ENDSEC;END-ISO-10303-21;", expected=0)
    request(binary, ifc4x3_schema, b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4X3_ADD2'));ENDSEC;DATA;#1=A(1.);ENDSEC;END-ISO-10303-21;", expected=0)
    request(binary, ifc4x3_schema, b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;#1=A(1.);ENDSEC;END-ISO-10303-21;", expected=1)
    print("Adversarial syntax, inheritance, framing, aliases, comments, signs, shadowing and schema matching passed")


def check_cross_revision_refusal(binary, raw, ifc_lite, models):
    ac20 = (ifc_lite / "apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc").read_bytes()
    ifc2x3_model = (models / "ifcopenshell/1032-curve.ifc").read_bytes()
    # Cross-revision mismatches must be refused (exit 1)
    for key in ("IFC2X3_TC1", "IFC4X1", "IFC4X2", "IFC4X3"):
        request(binary, raw[key], ac20, expected=1)
    for key in ("IFC4_ADD2_TC1", "IFC4X1", "IFC4X2", "IFC4X3"):
        request(binary, raw[key], ifc2x3_model, expected=1)
    print("Cross-revision SCHEMA <-> FILE_SCHEMA refusal verified")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path, nargs="?", default=ROOT / "bazel-bin/expcli/expcli")
    parser.add_argument("--ifc-lite", type=Path, default=Path.home() / "build-workers/ifc-lite")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    schemas = args.ifc_lite / "packages/codegen/schemas"
    models = args.ifc_lite / "tests/models"
    adversarial(args.binary)
    raw = {k: check_table(args.binary, schemas / f"{k}.exp") for k in COUNTS}
    check_ac20(args.binary, raw["IFC4_ADD2_TC1"], args.ifc_lite, args.dist)
    check_legacy(args.binary, raw["IFC2X3_TC1"], models)
    check_cross_revision_refusal(args.binary, raw, args.ifc_lite, models)


if __name__ == "__main__":
    main()
