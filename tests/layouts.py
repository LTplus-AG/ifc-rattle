"""Verify the Rattle layout binary and tools/layouts.py over both pinned schemas."""

import argparse
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from parser import build
from real_model import SHA256

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import express
import layouts
import typed_graph

PINNED_SCHEMAS = (
    # (filename, schema_id, entities, total_slots, required, optional, derived, derived_was_opt, zero_slot)
    ("IFC4_ADD2_TC1.exp", "IFC4_ADD2_TC1", 776, 5264, 1384, 3872, 8, 2, 21),
    ("IFC4X3.exp", "IFC4X3_DEV_923b0514", 876, 6004, 1566, 4430, 8, 2, 20),
)


def run_cli(model_path, schema, columns, objects, layout, expected_exit, timeout=90):
    result = subprocess.run(
        [
            sys.executable,
            ROOT / "tools/layouts.py",
            model_path,
            "--schema",
            schema,
            "--columns",
            columns,
            "--objects",
            objects,
            "--layout",
            layout,
        ],
        capture_output=True,
        timeout=timeout,
    )
    assert result.returncode == expected_exit, (
        result.returncode,
        result.stderr[:400],
        result.stdout[:400],
    )
    return json.loads(result.stdout)


def check_protocol_primitives(layout_binary):
    assert layouts.run_layout(layout_binary, []) == []
    pairs = [
        ("", ""),
        ("", "0"),
        ("", "1"),
        ("", "2"),
        ("0", ""),
        ("1", ""),
        ("2", ""),
    ]
    for s in ("0", "1", "2"):
        for a in ("0", "1", "2"):
            pairs.append((s, a))
    pairs.extend([
        ("012", "002"),
        ("012", "012"),
        ("012", "102"),
        ("012", "022"),
        ("012", "010"),
        ("012", "011"),
        ("012", "01"),
        ("012", "0120"),
        ("210", "210"),
        ("210", "200"),
        ("210", "010"),
        ("210", "110"),
    ])
    expected = [layouts.independent_ok(s, a) for s, a in pairs]
    actual = layouts.run_layout(layout_binary, pairs)
    assert actual == expected, (pairs, expected, actual)
    for bad_pair in (("3", "0"), ("0", "3"), ("0\n", "0"), ("0", "0 "), ("01", "a")):
        try:
            layouts.encode_batch([bad_pair])
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted malformed vector {bad_pair!r}")
    print(f"Layout protocol primitives passed ({len(pairs)} vectors including empty sides and all 9 cell pairs).")


def check_schema_vectors(schema_path, layout_binary, expected_stats):
    _, schema_id, exp_ents, exp_total, exp_req, exp_opt, exp_der, exp_der_opt, exp_zero = expected_stats
    raw = schema_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    assert typed_graph.SCHEMAS.get(digest) == schema_id, (schema_path, digest)
    entities, _ = express.parse(raw, schema_path)
    assert len(entities) == exp_ents, (schema_path.name, len(entities), exp_ents)

    total = req = opt = der = der_opt = zero = 0
    pairs = []
    expected = []
    for name, spec in sorted(entities.items()):
        fields = spec["fields"]
        slots = layouts.slot_digits(fields)
        assert len(slots) == len(fields)
        if not fields:
            zero += 1
        for _, _, is_opt, is_der in fields:
            total += 1
            if is_der:
                der += 1
                if is_opt:
                    der_opt += 1
            elif is_opt:
                opt += 1
            else:
                req += 1

        # Minimal valid vector: present for required/optional, '*' for derived.
        base = "".join("2" if s == "2" else "0" for s in slots)
        pairs.append((slots, base))
        expected.append(True)

        # Optional-omitted valid vector when the entity has any optional slot.
        if "1" in slots:
            omitted = "".join("2" if s == "2" else ("1" if s == "1" else "0") for s in slots)
            pairs.append((slots, omitted))
            expected.append(True)

        # Arity bounds: extra slot (all 3 digits for zero-slot, present for all) and missing slot.
        if not slots:
            for extra in ("0", "1", "2"):
                pairs.append((slots, extra))
                expected.append(False)
        else:
            pairs.append((slots, base + "0"))
            expected.append(False)
            pairs.append((slots, base[:-1]))
            expected.append(False)

        # Single-slot minimal mutations covering every slot of every entity.
        for idx, slot in enumerate(slots):
            for digit in ("0", "1", "2"):
                if digit == base[idx]:
                    continue
                mutated = base[:idx] + digit + base[idx + 1:]
                pairs.append((slots, mutated))
                expected.append(layouts.allows(slot, digit))

    assert (total, req, opt, der, der_opt, zero) == (
        exp_total, exp_req, exp_opt, exp_der, exp_der_opt, exp_zero
    ), (schema_path.name, (total, req, opt, der, der_opt, zero))

    verdicts = layouts.run_layout(layout_binary, pairs)
    assert verdicts == expected, f"{schema_path.name}: vector mismatch"
    for (slots, actual), verdict in zip(pairs, verdicts):
        assert verdict == layouts.independent_ok(slots, actual)
    print(
        f"{schema_path.name}: verified all {exp_ents} entities and {total} slots "
        f"(req={req}, opt={opt}, der={der} [was_opt={der_opt}], zero={zero}) "
        f"across {len(pairs)} minimal vectors."
    )


def render_valid_record(eid, name, fields, point_id, omit_optional=False):
    if name == "IFCCARTESIANPOINT":
        return f"#{eid}=IFCCARTESIANPOINT((0.,0.));".encode("ascii")
    if name == "IFCDIRECTION":
        return f"#{eid}=IFCDIRECTION((1.,0.));".encode("ascii")
    if name == "IFCPOLYLINE":
        return f"#{eid}=IFCPOLYLINE((#{point_id},#{point_id}));".encode("ascii")
    args = []
    for _, _, optional, derived in fields:
        if derived:
            args.append("*")
        elif optional and omit_optional:
            args.append("$")
        else:
            args.append("0")
    return f"#{eid}={name}({','.join(args)});".encode("ascii")


def check_schema_integration(schema_path, schema_id, columns, objects, layout_binary):
    entities, _ = express.load(schema_path)
    ordered = sorted(entities)
    point_id = ordered.index("IFCCARTESIANPOINT") + 1

    # End-to-end Graph._project + layoutcli pass over every entity in the schema.
    for omit_optional in (False, True):
        lines = [
            render_valid_record(idx, name, entities[name]["fields"], point_id, omit_optional)
            for idx, name in enumerate(ordered, 1)
        ]
        source = build(b"\n".join(lines))[0]
        res = layouts.check(source, schema_path, columns, objects, layout_binary)
        assert res["schema"] == schema_id
        assert res["instances"] == res["checked"] == res["passed"] == len(ordered)
        assert res["failed"] == res["unknown"] == res["violations"] == 0
        assert res["findings"] == []

    # Targeted end-to-end failure modes with exact byte span checks.
    foreign_entity = "IFCALIGNMENT" if schema_id == "IFC4_ADD2_TC1" else "IFCBEAMSTANDARDCASE"
    assert foreign_entity not in entities
    records = [
        b"#1=IFCCARTESIANPOINT((0.,0.));",
        b"#2=IFCAXIS2PLACEMENT2D($,#1);",  # required '$'
        b"#3=IFCAXIS2PLACEMENT2D(*,#1);",  # required '*'
        b"#4=IFCAXIS2PLACEMENT2D(#1,*);",  # optional '*'
        b"#5=IFCSPACE($,$,$,$,$,$,$,$,$,$,$);",  # inherited required '$'
        b"#6=IFCSPACE('0',*,$,$,$,$,$,$,$,$,$);",  # inherited optional '*'
        b"#7=IFCSIUNIT(0,.LENGTHUNIT.,$,.METRE.);",  # derived (was required) given value
        b"#8=IFCSIUNIT($,.LENGTHUNIT.,$,.METRE.);",  # derived (was required) given '$'
        b"#9=IFCGEOMETRICREPRESENTATIONSUBCONTEXT('a','b',*,0,*,*,#1,$,.MODEL_VIEW.,$);",  # derived (was optional) given value
        b"#10=IFCGEOMETRICREPRESENTATIONSUBCONTEXT('a','b',*,$,*,*,#1,$,.MODEL_VIEW.,$);",  # derived (was optional) given '$'
        b"#11=IFCLOOP();",  # concrete zero-slot valid
        b"#12=IFCLOOP($);",  # concrete zero-slot over-arity
        b"#13=IFCVERTEX();",  # concrete zero-slot valid
        b"#14=IFCVERTEX(0);",  # concrete zero-slot over-arity
        b"#15=IFCAXIS2PLACEMENT2D(#1);",  # under-arity
        b"#16=IFCAXIS2PLACEMENT2D(#1,$,$);",  # over-arity
        b"#17=IFCAXIS2PLACEMENT2D($,*);",  # multiple bad slots on one row
        b"#18=IFCBOGUS();",  # unknown entity with 0 args must fail closed
        b"#19=IFCBOGUS(#1);",  # unknown entity with args
        f"#20={foreign_entity}();".encode("ascii"),  # other schema's entity rejected
    ]
    source = build(b"\n".join(records))[0]
    with TemporaryDirectory() as tmp:
        model = Path(tmp) / "cases.ifc"
        model.write_bytes(source)
        res = run_cli(model, schema_path, columns, objects, layout_binary, expected_exit=1)

    assert res["schema"] == schema_id
    assert res["instances"] == 20
    assert res["checked"] == 17
    assert res["unknown"] == 3
    assert res["passed"] == 3
    assert res["failed"] == 17
    assert res["violations"] == 18

    expected_findings = [
        (2, "IFCAXIS2PLACEMENT2D", "Location", "required", b"$"),
        (3, "IFCAXIS2PLACEMENT2D", "Location", "unexpected_derived", b"*"),
        (4, "IFCAXIS2PLACEMENT2D", "RefDirection", "unexpected_derived", b"*"),
        (5, "IFCSPACE", "GlobalId", "required", b"$"),
        (6, "IFCSPACE", "OwnerHistory", "unexpected_derived", b"*"),
        (7, "IFCSIUNIT", "Dimensions", "derived_marker", b"0"),
        (8, "IFCSIUNIT", "Dimensions", "derived_marker", b"$"),
        (9, "IFCGEOMETRICREPRESENTATIONSUBCONTEXT", "Precision", "derived_marker", b"0"),
        (10, "IFCGEOMETRICREPRESENTATIONSUBCONTEXT", "Precision", "derived_marker", b"$"),
        (12, "IFCLOOP", None, "arity", b"#12=IFCLOOP($);"),
        (14, "IFCVERTEX", None, "arity", b"#14=IFCVERTEX(0);"),
        (15, "IFCAXIS2PLACEMENT2D", None, "arity", b"#15=IFCAXIS2PLACEMENT2D(#1);"),
        (16, "IFCAXIS2PLACEMENT2D", None, "arity", b"#16=IFCAXIS2PLACEMENT2D(#1,$,$);"),
        (17, "IFCAXIS2PLACEMENT2D", "Location", "required", b"$"),
        (17, "IFCAXIS2PLACEMENT2D", "RefDirection", "unexpected_derived", b"*"),
        (18, "IFCBOGUS", None, "unknown_entity", b"#18=IFCBOGUS();"),
        (19, "IFCBOGUS", None, "unknown_entity", b"#19=IFCBOGUS(#1);"),
        (20, foreign_entity, None, "unknown_entity", f"#20={foreign_entity}();".encode("ascii")),
    ]
    findings = res["findings"]
    assert len(findings) == len(expected_findings), findings
    for got, (eid, ent, field, code, raw_slice) in zip(findings, expected_findings):
        assert (got["id"], got["entity"], got["field"], got["code"]) == (eid, ent, field, code), (got, eid, ent, field, code)
        start, end = got["span"]
        assert source[start:end] == raw_slice, (got, source[start:end], raw_slice)
    print(f"{schema_path.name}: end-to-end integration passed (all {len(ordered)} valid entities x2 + 18 failure diagnostics).")


def write_stub(directory, name, body):
    path = directory / name
    path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def check_fail_closed(schema_path, columns, objects, layout_binary):
    good = build(b"#1=IFCCARTESIANPOINT((0.,0.));")[0]
    bad = build(b"#1=IFCCARTESIANPOINT((0.,0.));\n#2=IFCAXIS2PLACEMENT2D($,#1);")[0]
    empty = build()[0]

    # Empty DATA section passes with real binary.
    empty_res = layouts.check(empty, schema_path, columns, objects, layout_binary)
    assert empty_res["instances"] == 0 and empty_res["violations"] == 0

    with TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        good_file = tmp / "good.ifc"
        bad_file = tmp / "bad.ifc"
        empty_file = tmp / "empty.ifc"
        good_file.write_bytes(good)
        bad_file.write_bytes(bad)
        empty_file.write_bytes(empty)

        flip_fail = write_stub(tmp, "flip_fail", "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'1\\n')\n")
        flip_pass = write_stub(tmp, "flip_pass", "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'0\\n0\\n')\n")
        truncated = write_stub(tmp, "truncated", "import sys; sys.stdin.buffer.read()\n")
        extra = write_stub(tmp, "extra", "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'0\\n0\\n')\n")
        bad_token = write_stub(tmp, "bad_token", "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'2\\n')\n")
        crlf = write_stub(tmp, "crlf", "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'0\\r\\n')\n")
        no_lf = write_stub(tmp, "no_lf", "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'0')\n")
        nonzero = write_stub(tmp, "nonzero", "import sys; sys.stdin.buffer.read(); sys.exit(2)\n")
        missing = tmp / "does-not-exist"

        for label, model_file, stub, expected_msg in (
            ("false-reject", good_file, flip_fail, "layout disagreement"),
            ("false-accept", bad_file, flip_pass, "layout disagreement"),
            ("truncated", good_file, truncated, "length mismatch"),
            ("extra-line", good_file, extra, "length mismatch"),
            ("bad-token", good_file, bad_token, "malformed layout verdict"),
            ("crlf", good_file, crlf, "length mismatch"),
            ("no-lf", good_file, no_lf, "length mismatch"),
            ("nonzero-exit", good_file, nonzero, "exited 2"),
            ("empty-model-nonzero", empty_file, nonzero, "exited 2"),
            ("missing-binary", good_file, missing, ""),
            ("empty-model-missing", empty_file, missing, ""),
        ):
            payload = run_cli(model_file, schema_path, columns, objects, stub, expected_exit=1)
            assert "error" in payload, (label, payload)
            if expected_msg:
                assert expected_msg in payload["error"], (label, payload)

        # Unrecognized schema digest fails closed.
        bad_schema = tmp / "bad.exp"
        bad_schema.write_text("SCHEMA FAKE; END_SCHEMA;\n", encoding="utf-8")
        err = run_cli(good_file, bad_schema, columns, objects, layout_binary, expected_exit=1)
        assert "unrecognized schema digest" in err["error"], err

        # Syntax error and geometry-core rejection fail closed.
        syntax_bad = tmp / "syntax.ifc"
        syntax_bad.write_bytes(build(b"#1=IFCWALL(,);")[0])
        err = run_cli(syntax_bad, schema_path, columns, objects, layout_binary, expected_exit=1)
        assert "error" in err, err

        geom_bad = tmp / "geom.ifc"
        geom_bad.write_bytes(build(b"#1=IFCCARTESIANPOINT($);")[0])
        err = run_cli(geom_bad, schema_path, columns, objects, layout_binary, expected_exit=1)
        assert "error" in err, err

        # Clean CLI exit 0 check.
        ok = run_cli(good_file, schema_path, columns, objects, layout_binary, expected_exit=0)
        assert ok["instances"] == 1 and ok["passed"] == 1 and ok["violations"] == 0

    print("Fail-closed checks passed (disagreements, framing, exit codes, missing binary, bad schema/syntax/geometry).")


def check_boundary_reduction(schema_path, columns, objects, layout_binary):
    boundary = ROOT / "tests/examples/boundary.ifc"
    source = boundary.read_bytes()
    offset = source.index(b"#33774,") + len(b"#33774,")
    reduced = run_cli(boundary, schema_path, columns, objects, layout_binary, expected_exit=1)
    assert reduced["schema"] == "IFC4_ADD2_TC1"
    assert (reduced["instances"], reduced["checked"], reduced["unknown"],
            reduced["passed"], reduced["failed"], reduced["violations"]) == (2, 2, 0, 1, 1, 1), reduced
    finding = reduced["findings"][0]
    assert (finding["id"], finding["entity"], finding["field"], finding["span"],
            finding["code"], finding["expected"], finding["actual"]) == (
                77426, "IFCRELSPACEBOUNDARY", "RelatedBuildingElement",
                [offset, offset + 1], "required", "IFCELEMENT", "$"), finding
    assert source[offset:offset + 1] == b"$"

    # Cross-check against typed_graph.Graph.report on the same reduction.
    tg = typed_graph.Graph.report(source, schema_path, columns, objects)
    assert tg["violations"] == 1
    assert (tg["findings"][0]["id"], tg["findings"][0]["field"], tg["findings"][0]["span"]) == (
        finding["id"], finding["field"], finding["span"])

    # Repaired reduction passes cleanly with exit 0.
    element = b"#1=IFCVIRTUALELEMENT('0000000000000000000003',$,$,$,$,$,$,$);"
    repaired = source.replace(b"#33774,$", b"#33774,#1").replace(
        b"ENDSEC;\nEND-ISO", element + b"\nENDSEC;\nEND-ISO")
    with TemporaryDirectory() as tmp:
        repaired_file = Path(tmp) / "repaired.ifc"
        repaired_file.write_bytes(repaired)
        ok = run_cli(repaired_file, schema_path, columns, objects, layout_binary, expected_exit=0)
        assert (ok["instances"], ok["checked"], ok["passed"], ok["failed"], ok["violations"]) == (
            3, 3, 3, 0, 0), ok
    print("Reduced AC20 #77426 isolated RelatedBuildingElement '$' span and accepted the repaired reference.")


def check_ac20(model_path, schema_path, columns, objects, layout_binary):
    source = model_path.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    assert digest == SHA256, f"expected AC20-FZK-Haus.ifc SHA-256 {SHA256}, got {digest}"
    result = run_cli(model_path, schema_path, columns, objects, layout_binary, expected_exit=1, timeout=180)
    findings = result.pop("findings")
    assert result == {
        "schema": "IFC4_ADD2_TC1",
        "instances": 44249,
        "checked": 44249,
        "unknown": 0,
        "passed": 44244,
        "failed": 5,
        "classes": 115,
        "fields": 90166,
        "violations": 5,
    }, result
    expected = [(77426, 2477079), (77953, 2491630), (77981, 2492391), (78009, 2493154), (78592, 2509807)]
    assert len(findings) == len(expected), findings
    for finding, (ident, start) in zip(findings, expected):
        assert finding["id"] == ident and finding["entity"] == "IFCRELSPACEBOUNDARY", finding
        assert finding["field"] == "RelatedBuildingElement" and finding["code"] == "required", finding
        assert finding["expected"] == "IFCELEMENT" and finding["actual"] == "$", finding
        assert finding["span"] == [start, start + 1] and source[start:start + 1] == b"$", finding
    try:
        layouts.check(source, schema_path, columns, objects, layout_binary)
    except ValueError as error:
        assert str(error) == findings[0]["message"], error
    else:
        raise AssertionError("strict layout check accepted AC20 missing required boundary elements")
    print("Pinned AC20 model verified all 44,249 rows (90,166 fields). All 5 expected violations matched.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("schema_dir", nargs="?", type=Path, help="directory containing IFC4_ADD2_TC1.exp and IFC4X3.exp")
    cli.add_argument("--schema", type=Path, help="optional alias for schema_dir")
    cli.add_argument("--columns", type=Path, default=ROOT / "bazel-bin/columns/columns")
    cli.add_argument("--objects", type=Path, default=ROOT / "bazel-bin/objects/objects")
    cli.add_argument("--layout", type=Path, default=ROOT / "bazel-bin/layoutcli/layoutcli")
    cli.add_argument("--model", type=Path, help="optional pinned AC20-FZK-Haus.ifc")
    args = cli.parse_args()
    if args.schema_dir is not None and args.schema is not None:
        cli.error("supply either positional schema_dir or --schema, not both")
    schema_dir = args.schema_dir or args.schema
    if schema_dir is None:
        cli.error("supply schema_dir (or --schema) containing IFC4_ADD2_TC1.exp and IFC4X3.exp")

    check_protocol_primitives(args.layout)
    for stats in PINNED_SCHEMAS:
        filename, schema_id = stats[0], stats[1]
        schema_path = schema_dir / filename
        check_schema_vectors(schema_path, args.layout, stats)
        check_schema_integration(schema_path, schema_id, args.columns, args.objects, args.layout)

    ifc4 = schema_dir / "IFC4_ADD2_TC1.exp"
    check_fail_closed(ifc4, args.columns, args.objects, args.layout)
    check_boundary_reduction(ifc4, args.columns, args.objects, args.layout)
    if args.model:
        check_ac20(args.model, ifc4, args.columns, args.objects, args.layout)
    else:
        print("Pinned AC20 check skipped. Supply --model AC20-FZK-Haus.ifc to include it.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
