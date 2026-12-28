"""Compile pinned EXPRESS tables and compare raw IFC verdicts with structural checks.

--part proofs runs the proof trial of reftypes, and then of copies that are
broken in one place each, all of which have to fail. --part runtime runs a
typecli. By default that is one compiled from this checkout without proofs.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile

from parser import build

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import express
from generate_policies import policies
from structural import Checks, GROUP, MAX
from typed_graph import DIST, Graph

IFCLITE = Path.home() / "build-workers/ifc-lite"
REVISIONS = ("IFC4_ADD2_TC1.exp", "IFC4X3.exp")
DEFAULT_BUILD = ROOT.parent / "rattle-ifc-build/bazel-bin"
LIBRARY = ("core", "os", "access", "global", "alloc", "heap", "std")
# The codes of `reftypes` for the bounds of a numeric type.
RELATIONS = {">": 0, ">=": 1, "<": 2, "<=": 3}
SCALARS = {"BOOLEAN": 5, "LOGICAL": 6, "STRING": 7, "INTEGER": 8,
           "REAL": 9, "BINARY": 10, "NUMBER": 11}


def le(value):
    return struct.pack("<I", value)


def text(value):
    raw = value.encode("ascii")
    return le(len(raw)) + raw


def vector(values):
    return le(len(values)) + b"".join(map(le, values))


def assemble(rows, domains, x3=False):
    """Frame a schema prefix without judging it, so tests can also build broken tables.

    A row is (name, policy, abstract, parent, slot domains) and a domain is
    (kind, choices, named, (lo, hi, unique)).
    """
    payload = bytes([x3]) + le(len(rows))
    for name, policy, abstract, parent, slots in rows:
        payload += text(name) + text(policy) + bytes([abstract]) + le(parent) + b"".join(map(le, slots))
    payload += le(len(domains))
    for kind, choices, named, (lo, hi, unique) in domains:
        payload += (bytes([kind]) + vector(choices) + le(len(named))
                    + b"".join(text(name) + le(child) for name, child in named)
                    + le(lo) + le(hi) + bytes([unique]))
    return le(len(payload)) + payload


def type_bounds(raw):
    """The (relation, limit) pairs of every type whose WHERE rules bound its value directly."""
    source = re.sub(r"\(\*.*?\*\)|--[^\n]*", " ", raw.decode("latin-1"), flags=re.S)
    number = r"(\d+)(?:\.0*)?"
    found = {}
    for name, rules in re.findall(r"\bTYPE\s+(\w+)\s*=.*?;(.*?)\bEND_TYPE\s*;", source, re.S | re.I):
        for rule in rules.split(";"):
            rule = re.sub(r"\s+", "", re.sub(r"^\s*(WHERE\b)?\s*\w+\s*:", "", rule, flags=re.I))
            pairs = []
            if match := re.fullmatch(rf"SELF(>=|<=|>|<){number}", rule, re.I):
                pairs = [(match[1], int(match[2]))]
            elif match := re.fullmatch(rf"\{{{number}(<=?)SELF(<=?){number}\}}", rule, re.I):
                pairs = [(match[2].replace("<", ">"), int(match[1])), (match[3], int(match[4]))]
            if pairs:
                found.setdefault(name.upper(), []).extend(pairs)
    return found


class Bounds:
    """Judge bounds by decimal comparison. structural.Checks calls this for each type of an alias chain."""

    def __init__(self, raw):
        self.limits, self.failed = type_bounds(raw), 0

    def check(self, declared, value, _):
        if value.kind == "number":
            x = Decimal(value.data)
            self.failed += not all({">": x > n, ">=": x >= n, "<": x < n, "<=": x <= n}[op]
                                   for op, n in self.limits.get(declared, ()))


def lower(entities, aliases, codes, limits=None):
    """Number the classes and slot domains. A domain follows every domain it uses."""
    classes = {name: i for i, name in enumerate(sorted(entities), 1)}
    declarations = []
    opcodes = []
    counts = Counter()

    def unwrap(expr):
        seen = set()
        while expr in aliases:
            if expr in seen:
                raise ValueError(f"cyclic EXPRESS type {expr}")
            seen.add(expr)
            expr = aliases[expr]
        return expr

    def options(expr):
        return tuple(member.strip() for member in expr.partition("(")[2][:-1].split(","))

    def alternatives(expr):
        for member in options(expr):
            base = unwrap(member)
            if base.startswith("SELECT "):
                yield from alternatives(base)
            else:
                yield member

    @lru_cache(maxsize=None)
    def domain(expr):
        base = unwrap(expr)
        choices, named, bounds = (), (), (0, 0, False)
        if base in classes:
            kind, choices = 1, (classes[base],)
        elif match := GROUP.fullmatch(base):
            group, low, high, unique, child = match.groups()
            lo, hi = int(low), MAX if high == "?" else int(high)
            if group == "ARRAY":
                lo = hi = hi - lo + 1
            kind, choices, bounds = 2, (domain(child),), (lo, hi, group == "SET" or bool(unique))
        elif base.startswith("SELECT "):
            members = sorted(set(alternatives(base)))
            kind = 3
            choices = tuple(classes[n] for n in members if n in classes)
            named = tuple((n, domain(n)) for n in members if n not in classes)
            if not named:
                # Without wrappers this is an entity reference, and an
                # aggregate of it takes the RefGroup path.
                kind = 1
                counts["entity_selects"] += 1
        elif base.startswith("ENUMERATION "):
            kind, named = 4, tuple((f".{n}.", 0) for n in options(base))
        else:
            kind = SCALARS[base.partition("(")[0]]
            link = expr
            while link in aliases:
                choices += tuple(4 * n + RELATIONS[op] for op, n in (limits or {}).get(link, ()))
                link = aliases[link]
        i = len(opcodes)
        opcodes.append((kind, choices, named, bounds))
        if kind == 2:
            counts["entity_groups"] += opcodes[choices[0]][0] == 1
        return i

    for name in classes:
        entity = entities[name]
        slots = tuple(domain(expr) for _, expr, _, _ in entity["fields"])
        declarations.append((name, codes[name], entity["abstract"], classes.get(entity["parent"], 0), slots))
    return declarations, opcodes, classes, counts


def compile_schema(path, x3):
    """Encode declarations only. Model bytes are appended verbatim at invocation."""
    rows, domains, classes, counts = lower(*express.load(path), policies(path), type_bounds(Path(path).read_bytes()))
    return assemble(rows, domains, x3), classes, counts + Counter(domains=len(domains))


def run(binary, table, source):
    result = subprocess.run([binary], input=table + source, stdout=subprocess.PIPE, check=True)
    reports = {}
    for line in result.stdout.splitlines():
        prefix, *numbers = line.split()
        assert prefix == b"R" and (len(numbers) - 3) % 4 == 0, line
        eid, index, status, *cells = map(int, numbers)
        assert eid not in reports, eid
        fields = [tuple(cells[i:i + 4]) for i in range(0, len(cells), 4)]
        reports[eid] = (index, status, fields)
    return reports


def exits(binary, payload):
    """Return the exit status. A refusal must not leave a partial report."""
    result = subprocess.run([binary], input=payload, stdout=subprocess.PIPE)
    assert result.returncode == 0 or not result.stdout, result
    return result.returncode


def ledger(code, value):
    """Independent reading of the binding ledger's code for a supplied field."""
    if value.kind == "marker":
        if value.data == "*":
            return 0 if code == "2" else 2
        return 2 if code == "2" else int(code in "0357")
    if code == "2":
        return 2
    if code in "78":
        return 0 if value.kind == "string" and re.fullmatch(r"'[0-3][0-9A-Za-z_$]{21}'", value.data) else 7
    if code in "01":
        ratio = value.kind == "typed" and value.data[0] == "IFCPOSITIVERATIOMEASURE"
        return 3 if ratio and value.data[1].kind == "number" and Decimal(value.data[1].data) <= 0 else 0
    if value.kind != "number":
        return 5
    number = Decimal(value.data)
    return 4 if number < 0 or (number == 0 and code in "34") else 0


def compare(source, schema, table, classes, args):
    graph = Graph._project(source, schema, args.columns, args.objects)
    bounds = Bounds(Path(schema).read_bytes())
    reference = Checks(graph, bounds, source=source)
    actual = run(args.typecli, table, source)
    assert list(actual) == list(graph.nodes), "row count or order differs"
    codes = policies(schema)
    slots, rejected, flagged, statuses = 0, [], [], {}
    for row in graph.nodes.values():
        spec = graph.entities[row.name]
        fields = spec["fields"]
        values = list(row.attributes.values())
        index, status, reported = actual[row.id]
        assert index + 1 == classes[row.name], (row.id, index, row.name)
        assert status == int(len(fields) != len(values)) + 2 * int(spec["abstract"])
        if status:
            statuses[row.id] = status
        assert len(reported) == len(values), row.id
        slots += len(values)
        for i, (value, (start, end, layout, got)) in enumerate(zip(values, reported, strict=True)):
            assert (start, end) == (value.start, value.end), (row.id, i, start, end)
            if i >= len(fields):
                assert layout == 6 and not got, (row.id, i, layout, got)
                continue
            field, expr, _, _ = fields[i]
            expected = ledger(codes[row.name][i], value)
            assert layout == expected, (row.id, field, source[start:end], layout, expected)
            if layout:
                flagged.append((row.id, field, layout))
            if value.kind == "marker":
                assert got == 1, (row.id, field, got)
                continue
            p, q, r, failed = len(reference.rules), len(reference.groups), len(reference.issues), bounds.failed
            reference.add(row, field, expr, value)
            wanted = (
                all(rule[2] for rule in reference.rules[p:])
                and all(group[2] for group in reference.groups[q:])
                and not any(issue[0] == "integer_for_real" for issue in reference.issues[r:])
                and bounds.failed == failed
            )
            assert got == int(wanted), (row.id, field, expr, source[start:end], wanted, got)
            if not got:
                rejected.append((row.id, field))
    return {"rows": len(actual), "slots": slots, "counts": dict(reference.counts), "rejected": rejected,
            "ledger": flagged, "statuses": statuses, "out_of_bounds": bounds.failed}


# Values of IfcPropertySingleValue.NominalValue, with verdicts written by hand.
WRAPPED = (
    ("POSITIVELENGTH", ("1.5", "1.E-99999", "0.1E-5"), ("0.", "-1.5", "-0.", "0.E9", "-1.E-99999")),
    ("POSITIVERATIO", ("1.5",), ("0.", "-0.1")),
    ("POSITIVEPLANEANGLE", ("0.5",), ("0.", "-0.5")),
    ("NONNEGATIVELENGTH", ("0.", "-0.", "0.1"), ("-0.1", "-1.E-99999")),
    ("NORMALISEDRATIO", ("0.5", "0.", "1.", "10.E-1"), ("1.5", "-0.1", "1.0000000000000000000000000000001", "1.E99999")),
    ("HEATINGVALUE", ("1.",), ("0.", "-1.")),
    ("PH", ("0.", "7.", "14.", "1400.E-2"), ("-1.", "14.1")),
    ("LENGTH", ("0.", "-1.5"), ()),
    ("RATIO", ("-0.1", "1.5"), ()),
    ("COUNT", ("0", "-1"), ()),
)


def wrapped_values(raw):
    """(value, verdict) for each type of WRAPPED that the schema has as a member of IfcValue."""
    entities, aliases = express.parse(raw, "schema")
    found, todo = set(), ["IFCVALUE"]
    while todo:
        name = todo.pop()
        found.add(name)
        if aliases.get(name, "").startswith("SELECT "):
            todo += [m.strip() for m in aliases[name].partition("(")[2][:-1].split(",")]
    for stem, *verdicts in WRAPPED:
        if f"IFC{stem}MEASURE" in found:
            for accepted, values in zip((True, False), verdicts):
                yield from ((f"IFC{stem}MEASURE({value})", accepted) for value in values)
    if "IFCPOSITIVEINTEGER" in found:
        yield from (("IFCPOSITIVEINTEGER(1)", True), ("IFCPOSITIVEINTEGER(0)", False), ("IFCPOSITIVEINTEGER(-1)", False))


def mutations(args, schemas):
    root = args.ifclite / "packages/validate/parity/corpus"
    manifest = json.loads((root / "manifest.json").read_bytes())
    detected, where_only = [], []
    for item in manifest:
        if item["targets"] not in ("invalid-type", "IfcWall.CorrectTypeAssigned"):
            continue
        index = int(item["schema"].startswith("IFC4X3"))
        name = item["file"]
        source = (root / name).read_bytes()
        report = compare(source, *schemas[index], args)
        if item["targets"] == "IfcWall.CorrectTypeAssigned":
            assert not report["rejected"], (name, report)
            where_only.append(name)
        else:
            assert report["rejected"], name
            detected.append(name)
    assert len(detected) >= 12, detected

    for index, (schema, table, classes) in enumerate(schemas):
        def fixture(body):
            raw = build(body)[0]
            return raw.replace(b"(('IFC4'))", b"(('IFC4X3_ADD2'))") if index else raw

        unit = b"#6=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);"
        curve = (b"#1=IFCLINE(#2,#3);#2=IFCCARTESIANPOINT((0.,0.));"
                 b"#3=IFCVECTOR(#4,1.);#4=IFCDIRECTION((1.,0.));")
        for suffix, body, accepted in (
            ("unique-set-control", b"#5=IFCUNITASSIGNMENT((/*gap*/#6));" + unit, True),
            ("aggregate-too-short", b"#5=IFCUNITASSIGNMENT(());" + unit, False),
            ("duplicate-reference-with-leading-zero", b"#5=IFCUNITASSIGNMENT((#6,#0006));" + unit, False),
            ("duplicate-numeric-select",
             curve + b"#5=IFCTRIMMEDCURVE(#1,(IFCPARAMETERVALUE(1.0),"
             b"ifcparametervalue(/* gap */10E-1)),(IFCPARAMETERVALUE(2.0)),.T.,.PARAMETER.);", False),
            ("distinct-numeric-select",
             curve + b"#5=IFCTRIMMEDCURVE(#1,(IFCPARAMETERVALUE(1.0),"
             b"ifcparametervalue(/* gap */11E-1)),(IFCPARAMETERVALUE(2.0)),.T.,.PARAMETER.);", True),
            ("select-wrapper-payload", b"#5=IFCPROPERTYSINGLEVALUE('x',$,IFCLABEL(1),$);", False),
            ("logical", b"#5=IFCPROPERTYSINGLEVALUE('x',$,IFCLOGICAL(.u.),$);", True),
            ("boolean", b"#5=IFCPROPERTYSINGLEVALUE('x',$,IFCBOOLEAN(.U.),$);", False),
            ("enum-case", b"#5=iFcSiUnIt(*,.lengthunit.,$,.metre.);", True),
            ("reference-out-of-order", b"#9=IFCAXIS2PLACEMENT2D(#5,$);#5=IFCCARTESIANPOINT((0.,0.));", True),
            ("wrong-reference-type", b"#9=IFCAXIS2PLACEMENT2D(#5,$);#5=IFCDIRECTION((0.,1.));", False),
        ):
            verdict = compare(fixture(body), schema, table, classes, args)
            assert bool(verdict["rejected"]) != accepted, (index, suffix, verdict)
            if not accepted:
                detected.append(f"{REVISIONS[index]}/{suffix}")

        wall = b"#5=IFCWALL(%s,$,$,$,$,$,$,$,$);"
        pset = (b"#6=IFCPROPERTYSET('0000000000000000000000',$,$,$,(#7));"
                b"#7=IFCPROPERTYSINGLEVALUE('x',$,$,$);" + wall % b"'1000000000000000000000'"
                + b"#8=IFCRELDEFINESBYPROPERTIES('2000000000000000000000',$,$,$,(#5),%s);")
        for suffix, body, rejected, flagged, statuses in (
            ("globalid", wall % b"'0000000000000000000000'", [], [], {}),
            ("globalid-short", wall % b"'0'", [], [(5, "GlobalId", 7)], {}),
            ("globalid-first-character", wall % b"'4000000000000000000000'", [], [(5, "GlobalId", 7)], {}),
            ("globalid-missing", wall % b"$", [], [(5, "GlobalId", 1)], {}),
            ("globalid-number", wall % b"1", [(5, "GlobalId")], [(5, "GlobalId", 7)], {}),
            ("sign", b"#5=IFCVECTOR(#4,-1.);#4=IFCDIRECTION((1.,0.));", [], [(5, "Magnitude", 4)], {}),
            ("arity-missing", b"#5=IFCPROPERTYSINGLEVALUE('x',$,$);", [], [], {5: 1}),
            ("arity-extra", b"#5=IFCPROPERTYSINGLEVALUE('x',$,$,$,1.);", [], [], {5: 1}),
            ("abstract", b"#5=IFCROOT('0000000000000000000000',$,$,$);", [], [], {5: 2}),
            ("abstract-arity", b"#5=IFCROOT('0000000000000000000000',$,$);", [], [], {5: 3}),
            ("entity-select", pset % b"#6", [], [], {}),
            ("entity-select-wrong", pset % b"#7", [(8, "RelatingPropertyDefinition")], [], {}),
            ("set-in-select", pset % b"IFCPROPERTYSETDEFINITIONSET((#6))", [], [], {}),
            ("set-in-select-duplicate", pset % b"IFCPROPERTYSETDEFINITIONSET((#6,#06))",
             [(8, "RelatingPropertyDefinition")], [], {}),
            ("set-in-select-empty", pset % b"IFCPROPERTYSETDEFINITIONSET(())",
             [(8, "RelatingPropertyDefinition")], [], {}),
            ("set-in-select-member", pset % b"IFCPROPERTYSETDEFINITIONSET((#7))",
             [(8, "RelatingPropertyDefinition")], [], {}),
            ("integer-real", b"#5=IFCDIMENSIONALEXPONENTS(1,0,-1,0,0,0,1.);",
             [(5, "LuminousIntensityExponent")], [], {}),
        ):
            verdict = compare(fixture(body), schema, table, classes, args)
            found = verdict["rejected"], verdict["ledger"], verdict["statuses"]
            assert found == (rejected, flagged, statuses), (index, suffix, found)
        for value, accepted in wrapped_values(schema.read_bytes()):
            verdict = compare(fixture(b"#5=IFCPROPERTYSINGLEVALUE('x',$,%s,$);" % value.encode()), schema, table, classes, args)
            assert verdict["rejected"] == ([] if accepted else [(5, "NominalValue")]), (index, value, verdict)
            assert verdict["out_of_bounds"] == int(not accepted), (index, value, verdict)
        # The same bound holds for a direct attribute and for an element of a list.
        for body, rejected in (
            (b"#5=IFCBOUNDINGBOX(#6,1.,%s,1.);#6=IFCCARTESIANPOINT((0.,0.,0.));", "YDim"),
            (b"#5=IFCINDEXEDCOLOURMAP(#6,%s,#7,(1));#6=IFCTRIANGULATEDFACESET(#8,$,$,((1,2,3)),$);"
             b"#7=IFCCOLOURRGBLIST(((0.,0.,0.)));#8=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(1.,0.,0.),(0.,1.,0.)));", "Opacity"),
            (b"#5=IFCINDEXEDCOLOURMAP(#6,$,#7,(1));#6=IFCTRIANGULATEDFACESET(#8,$,$,((1,2,3)),$);"
             b"#7=IFCCOLOURRGBLIST(((0.,%s,0.)));#8=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(1.,0.,0.),(0.,1.,0.)));", "ColourList"),
        ):
            for token in (b"0.5", b"-0.5"):
                verdict = compare(fixture(body % token), schema, table, classes, args)
                found = [field for _, field in verdict["rejected"]]
                assert found == ([rejected] if token == b"-0.5" else []), (index, token, verdict)
        # The other revision's header fails before any row is reported.
        other = fixture(wall % b"$").replace(b"(('IFC4X3_ADD2'))" if index else b"(('IFC4'))",
                                             b"(('IFC4'))" if index else b"(('IFC4X3_ADD2'))")
        assert exits(args.typecli, table + other) == 1, index
    return detected, where_only


# Verdicts below are written by hand, without the structural oracle.
PROBES = """
SCHEMA PROBES;
TYPE NESTED = SET [1:?] OF LIST [1:2] OF REAL; END_TYPE;
TYPE COUNTS = SET [1:?] OF NUMBER; END_TYPE;
TYPE LABEL = STRING; END_TYPE;
TYPE SIZE = REAL; END_TYPE;
TYPE KIND = ENUMERATION OF (RED, BLUE); END_TYPE;
TYPE ABOVE = NUMBER; WHERE WR1 : SELF > 12; END_TYPE;
TYPE LEAST = ABOVE; WHERE WR1 : SELF >= 13.0; END_TYPE;
TYPE SHARE = REAL; WHERE WR1 : { 0. <= SELF < 60. }; WR2 : SELF < 59; END_TYPE;
TYPE OPEN = INTEGER; WHERE WR1 : { 0 < SELF <= 3 }; END_TYPE;
TYPE UNREAD = REAL; WHERE WR1 : SELF > 0.5; WR2 : SELF <> 1; END_TYPE;
TYPE LIMITED = SELECT (ABOVE, LEAST, SHARE, OPEN, LABEL); END_TYPE;
TYPE BOXED = SELECT (NESTED, COUNTS, LABEL, SIZE, LEFT); END_TYPE;
TYPE SIDE = SELECT (LEFT, RIGHT); END_TYPE;
ENTITY LEFT; END_ENTITY;
ENTITY RIGHT; END_ENTITY;
ENTITY OTHER; END_ENTITY;
ENTITY CHILD SUBTYPE OF (LEFT); END_ENTITY;
"""
PROBED = (
    ("NUMBER", ("1", "-1", "1.", "1.5E3"), ("'1'", ".T.", "(1)", "#1", "SIZE(1.)")),
    ("INTEGER", ("0", "+7", "-7"), ("1.", "1.5", "1.E2", "'1'")),
    ("REAL", ("1.", "-1.5E-3"), ("1", "-1")),
    ("BINARY", ('"0FF"', '"1a"'), ("'0FF'", "15", ".T.")),
    ("ARRAY [2:4] OF INTEGER", ("(1,2,3)", "(1,1,1)"), ("()", "(1,2)", "(1,2,3,4)", "(1,2,3.)", "1")),
    ("ARRAY [0:0] OF INTEGER", ("(1)",), ("()", "(1,2)")),
    ("ARRAY [1:2] OF UNIQUE INTEGER", ("(1,2)",), ("(1,1)", "(1,+01)")),
    ("LIST [1:2] OF REAL", ("(1.)", "(1.,1.)"), ("()", "(1.,2.,3.)", "(1)")),
    ("NESTED", ("((1.,2.),(2.,1.))", "((1.),(1.,1.))", "((1.),(1.1))"),
     ("()", "(1.)", "((1.),())", "((1.,2.),(3.,4.),(1.0,/* gap */20.E-1))", "((0.),(-0.))", "((1.),(1))",
      "((100.),(1.E2))", "((1.,2.,3.))")),
    ("SET [1:?] OF NUMBER", ("(1,2)", "(1,-1)", "(1.E99999,1.E99998)"),
     ("(1,1.)", "(10,1.E1)", "(0,0.E5)", "(1,'1')")),
    ("SET [1:?] OF LABEL", ("('a','A')", "('a','a ')"), ("('a','a')",)),
    ("SET [1:?] OF KIND", ("(.RED.,.BLUE.)",), ("(.RED.,.red.)", "(.GREEN.)")),
    ("SET [1:?] OF BINARY", ('("0A","0B")',), ('("0A","0a")',)),
    ("SET [1:?] OF BOXED", ("(LABEL('1'),SIZE(1.))", "(#1,#4)", "(NESTED(((1.),(2.))),COUNTS((1,2)))"),
     ("(SIZE(1.),size(1.0))", "(#1,#01)", "(NESTED(((1.))),NESTED(((1.0))))")),
    ("BOXED", ("NESTED(((1.),(2.)))", "COUNTS((1,2.5))", "#1", "#4", "label('x')"),
     ("NESTED(((1.),(1.)))", "NESTED((1.))", "COUNTS((1,1.))", "COUNTS(())", "((1.),(2.))", "SIZE(1)", "'x'",
      "#2", "BOXED(#1)", "KIND(.RED.)")),
    ("ABOVE", ("13", "12.0000001", "1.21E1", "1.E99999", "+13"),
     ("12", "12.", "1.2E1", "120.E-1", "0", "-13", "1.E-99999", "-1.E99999")),
    ("LEAST", ("13", "13.", "1300.E-2"), ("12.5", "12", "-13")),
    ("SHARE", ("0.", "-0.0", "58.999"), ("59.", "60.", "-0.001", "5.9E1", "1")),
    ("OPEN", ("1", "3", "+003"), ("0", "4", "-1", "1.")),
    ("UNREAD", ("0.", "1."), ("1",)),
    ("LIST [1:?] OF OPEN", ("(1,2,3)",), ("(1,2,4)", "(0)")),
    ("LIMITED", ("ABOVE(13)", "LEAST(13)", "SHARE(1.)", "OPEN(3)", "LABEL('0')"),
     ("ABOVE(12)", "LEAST(12)", "SHARE(59.)", "OPEN(0)", "OPEN(4)", "ABOVE('13')", "13")),
    ("SIDE", ("#1", "#2", "#4"), ("#3", "LEFT(#1)", "(#1)")),
    ("SET [1:2] OF SIDE", ("(#1)", "(#1,#2)"), ("()", "(#3)", "(#1,#001)", "(#1,#2,#4)", "#1")),
    ("KIND", (".RED.", ".blue."), (".GREEN.", "'RED'", "RED(1)")),
)


def synthetic(binary):
    """Check single-slot entities over every operation, including forms no IFC slot uses."""
    names = [f"PROBE{i}" for i in range(len(PROBED))]
    source = PROBES + "".join(f"ENTITY {name}; X : {expr}; END_ENTITY;\n"
                              for name, (expr, _, _) in zip(names, PROBED)) + "END_SCHEMA;\n"
    entities, aliases = express.parse(source.encode("ascii"), "probes")
    codes = {name: "0" * len(entity["fields"]) for name, entity in entities.items()}
    rows, domains, _, counts = lower(entities, aliases, codes, type_bounds(source.encode("ascii")))
    assert counts == {"entity_selects": 1, "entity_groups": 1}, counts
    table, targets, checks = assemble(rows, domains), b"#1=LEFT();#2=RIGHT();#3=OTHER();#4=CHILD();", 0
    for name, (expr, *verdicts) in zip(names, PROBED):
        for wanted, tokens in zip((1, 0), verdicts):
            for token in tokens:
                body = targets + f"#9={name}({token});".encode("ascii")
                _, status, [(_, _, layout, got)] = run(binary, table, build(body)[0])[9]
                assert (status, layout, got) == (0, 0, wanted), (expr, token, status, layout, got)
                checks += 1
    return checks


def malformed(binary):
    """Every broken table must exit with 2, also when the model could not expose it."""
    none = (0, 0, False)
    one = (1, MAX, False)
    a, b = ("A", "0", False, 0, (0,)), ("B", "", False, 1, ())
    ref, real = (1, (1,), (), none), (9, (), (), none)
    source = build(b"#1=A($);")[0]

    def chain(n):
        """n classes, of which the last is n steps from the sentinel."""
        return [("A", "1", False, 0, (0,))] + [(f"C{i}", "", False, i, ()) for i in range(1, n)]

    good = {
        "control": ([a, b], [ref]),
        "aggregate": ([a, b], [ref, (2, (0,), (), one)]),
        "select": ([a, b], [real, (3, (1, 2), (("SIZE", 0),), none)]),
        "enum": ([a, b], [(4, (), ((".RED.", 0),), none)]),
        "bounded real": ([a, b], [ref, (9, (0, 1, MAX), (), none)]),
        "bounded integer": ([a, b], [ref, (8, (4,), (), none)]),
        "policy": ([("A", "8", False, 0, (0,)), b], [ref]),
        "128-step parents": (chain(128), [ref]),
    }
    bad = {
        "self-cycle parents": ([("A", "0", False, 1, (0,)), b], [ref]),
        "OOB domain + $": ([("A", "0", False, 0, (1,)), b], [ref]),
        "poisoned choice": ([a, b], [(1, (1, 3), (), none)]),
        "lowercase enum": ([a, b], [(4, (), ((".Red.", 0),), none)]),
        "bad policy byte X": ([("A", "X", False, 0, (0,)), b], [ref]),
        "two-class cycle": ([("A", "0", False, 2, (0,)), b], [ref]),
        "unused cycle": ([a, ("B", "", False, 2, ())], [ref]),
        "parent out of range": ([("A", "0", False, 3, (0,)), b], [ref]),
        "129-step parents": (chain(129), [ref]),
        "zero choice": ([a, b], [(1, (0,), (), none)]),
        "zero SELECT choice": ([a, b], [(3, (0,), (), none)]),
        "poisoned SELECT choice": ([a, b], [(3, (3,), (), none)]),
        "policy above range": ([("A", "9", False, 0, (0,)), b], [ref]),
        "policy below range": ([("A", "/", False, 0, (0,)), b], [ref]),
        "childless aggregate": ([a, b], [ref, (2, (), (), one)]),
        "two-child aggregate": ([a, b], [ref, real, (2, (0, 1), (), one)]),
        "aggregate child out of range": ([a, b], [ref, (2, (2,), (), one)]),
        "reversed bounds": ([a, b], [ref, (2, (0,), (), (2, 1, False))]),
        "self-referring aggregate": ([a, b], [ref, (2, (1,), (), one)]),
        "aggregate cycle": ([a, b], [ref, (2, (2,), (), one), (2, (1,), (), one)]),
        "self-referring SELECT": ([a, b], [(3, (), (("SIZE", 0),), none)]),
        "SELECT payload out of range": ([a, b], [real, (3, (), (("SIZE", 2),), none)]),
        "lowercase class": ([a, ("b", "", False, 1, ())], [ref]),
        "lowercase wrapper": ([a, b], [real, (3, (), (("Size", 0),), none)]),
        "bounded STRING": ([a, b], [ref, (7, (0,), (), none)]),
        "bounded BINARY": ([a, b], [ref, (10, (0,), (), none)]),
        "bounded BOOLEAN": ([a, b], [ref, (5, (0,), (), none)]),
        "bounded enum": ([a, b], [ref, (4, (0,), ((".RED.", 0),), none)]),
        "bounded any": ([a, b], [ref, (0, (0,), (), none)]),
        "unknown opcode": ([a, b], [ref, (12, (), (), none)]),
    }
    for wanted, cases in ((0, good), (2, bad)):
        for label, (rows, domains) in cases.items():
            table = assemble(rows, domains)
            assert exits(binary, table + source) == wanted, label
            # The table is judged before the model.
            assert exits(binary, table) == (wanted or 1), label
    framed = assemble(*good["control"])
    for size in range(len(framed)):
        assert exits(binary, framed[:size]) == 2, size
    assert exits(binary, le(len(framed) - 3) + framed[4:] + b"!") == 2
    return list(bad)


# ---- Proofs

# (what breaks, the function whose proof has to fail, before, after)
CONTROLS = [
    ("skip the bounds of a wrapped or direct value", "valued",
     "scalar(bytes, domain.0, &domain.2) && within(bytes, &domain.1)", "scalar(bytes, domain.0, &domain.2)"),
    ("take SELF > 0 for SELF >= 0", "meets", "if op == 0 { return greater(x, n); }", "if op == 0 { return !less(x, n); }"),
    ("take SELF <= 1 for SELF < 1", "meets", "    !greater(x, n)\n}", "    less(x, n)\n}"),
    ("ignore the sign of a positive length", "greater", "!x.0 && below_scaled", "below_scaled"),
    ("refuse -0 as a non-negative length", "less", "if x.0 && !is_zero(&x.1) { return true; }", "if x.0 { return true; }"),
    ("ignore the exponent", "less", "below_scaled(&x.1, &raise(x),", "below_scaled(&x.1, &Vec::new(),"),
    ("check only the first bound of a range", "within",
     "        if !bounded(bytes, code) { return false; }", "        return bounded(bytes, code);"),
    ("compare widths with the wrong exponent", "below_scaled",
     "let left = bignat::add(x, &as_digits(m));", "let left = bignat::add(y, &as_digits(m));"),
    ("allow a bound on a STRING", "well_domain", "kind == 8 || kind == 9", "kind == 7 || kind == 8 || kind == 9"),
]


def check_proofs(build, threads):
    """Prove this checkout against the built dependencies, with the options of the built dev script."""
    for path in sorted((ROOT / "reftypes").rglob("*")):
        if path.suffix in (".rt", ".antt"):
            words = re.sub(r"//.*|--.*|^(pub )?from .*", "", path.read_text(encoding="utf-8"), flags=re.M)
            assert not re.search(r"\b(axioms?|sorry|unsafe|assume|admit|unproved)\b", words), path
    line = next(x for x in (build / "reftypes/reftypes.dev").read_text().splitlines() if " theorem " in x)
    words = shlex.split(line)
    pairs = [pair for pair in zip(words, words[1:])
             if pair[0] in ("--logic", "--logic-hashes", "--checked-logic", "--interface", "--contracts", "--records")]
    source = (ROOT / "reftypes/src/lib.rt").read_text(encoding="utf-8")
    proofs = (ROOT / "reftypes/proofs/Lib.antt").read_text(encoding="utf-8").splitlines()

    def trial(root, text, threads, *extra):
        """Run in a workspace of links to the built crates and a copy of this one."""
        work = root / "_main"
        work.mkdir(parents=True)
        for item in (build / "reftypes/reftypes.dev.runfiles").iterdir():
            if item.is_dir() and item.name != "_main":
                (root / item.name).symlink_to(item.resolve())
        for item in build.iterdir():
            if item.is_dir() and item.name not in ("external", "reftypes"):
                (work / item.name).symlink_to(item)
        shutil.copytree(ROOT / "reftypes", work / "reftypes")
        (work / "reftypes/src/lib.rt").write_text(text, encoding="utf-8")
        files = [w for option, part in (("--spec", "specs"), ("--antt", "proofs"))
                 for p in sorted((work / "reftypes" / part).glob("*.antt"))
                 for w in (option, f"{p.name}={p.relative_to(work)}")]
        return subprocess.run(["./../rattle+/rattle", "theorem", "--threads", str(threads), "--untracked", "--trial",
                               "--output", str(root / "theorem"), "--crate-name", "reftypes",
                               *(w for pair in pairs for w in pair), *files, *extra, "reftypes/src/lib.rt"],
                              cwd=work, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=400)

    def control(root, case):
        name, function, before, after = case
        assert source.count(before) == 1, f"{name}: expected one mutation site"
        output = trial(root, source.replace(before, after), max(1, threads // 4), "--only", function, "--no-callees")
        errors = re.split(r"^(?=error: )", output.stdout, flags=re.M)[1:]
        assert output.returncode == 1 and errors, f"{name}: not rejected\n{output.stdout[:3000]}"
        found = []
        for error in errors:
            # A type error or a missing name would show nothing about the contract.
            reason = f"{name}: rejected for another reason\n{error[:3000]}"
            if error.startswith(f"error: `{function}` has goals that its tactic doesn't prove"):
                found += re.findall(r"^    goal ([^, ]+)", error, re.M)
                continue
            place = re.search(r"--> reftypes/proofs/Lib\.antt:(\d+):", error)
            assert place and ("found no proof" in error or "goal does not follow" in error), reason
            owner = next(x for x in reversed(proofs[:int(place[1])]) if re.match(r"\w", x))
            assert re.match(rf"(pub )?{function}-", owner), reason
            found.append(f"proofs/Lib.antt:{place[1]}")
        assert found, name
        return f"Negative control rejected in {function} ({', '.join(dict.fromkeys(found))}): {name}"

    with tempfile.TemporaryDirectory(prefix="rattle-reftypes-") as temp:
        root = Path(temp)
        result = trial(root / "baseline", source, threads)
        assert result.returncode == 0 and not result.stdout.strip(), result.stdout[:4000]
        print("Baseline trial: reftypes passes with 0 open goals, and no axiom is allowed", flush=True)
        with ThreadPoolExecutor(4) as pool:
            tasks = [pool.submit(control, root / f"control-{i}", case) for i, case in enumerate(CONTROLS)]
            for task in tasks:
                print(task.result(), flush=True)
        print(f"Negative proof controls: {len(CONTROLS)}/{len(CONTROLS)} rejected by AnTT", flush=True)


def compile_unproved(build, target, output, sources):
    """Compile a program. `sources` maps crates to files of this checkout, and all others use built interfaces."""
    library = (build / "external/rattle+/library").resolve()
    crates = {}

    def visit(path, name):
        if name in crates:
            return
        text = (ROOT / path / "BUILD.bazel").read_text(encoding="utf-8")
        labels = re.findall(r'"//([\w/:]+)"', text.partition("deps = [")[2].partition("]")[0])
        needs = [(p, n or p.rsplit("/")[-1]) for p, _, n in (label.partition(":") for label in labels)]
        for need in needs:
            visit(*need)
        crates[name] = path, [n for _, n in needs]

    visit(target, target)
    roots, below = [], []
    for name in LIBRARY:
        roots.append(",".join([f"{name}={library}/{name}/{name}.rti", *below]))
        below.append(name)
    # Built crates have to come before sources, and no built one here depends on a source.
    for name, (path, needs) in sorted(crates.items(), key=lambda item: item[0] in sources):
        roots.append(",".join([f"{name}={sources.get(name, build / path / f'{name}.rti')}", "core", *needs, "std"]))
    tool = build / "reftypes/reftypes.dev.runfiles/rattle+/rattle"
    result = subprocess.run([str(tool), "build", "--unproved", "--threads", "8", "--crate-name", target,
                             "--output", str(output), *roots], text=True, capture_output=True, timeout=300)
    assert result.returncode == 0, result.stderr[:4000]


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("--part", choices=("proofs", "runtime", "all"), help="default: runtime with --typecli, else all")
    cli.add_argument("--bazel-bin", type=Path, default=DEFAULT_BUILD)
    cli.add_argument("--threads", type=int, default=8)
    cli.add_argument("--ifclite", type=Path, default=IFCLITE)
    cli.add_argument("--schemas", type=Path)
    cli.add_argument("--model", type=Path)
    cli.add_argument("--emit-schema", choices=REVISIONS, help="write a reusable schema prefix to stdout")
    cli.add_argument("--typecli", type=Path, help="check this program instead of an unproved build of the checkout")
    cli.add_argument("--columns", type=Path, default=DIST / "ifc-columns")
    cli.add_argument("--objects", type=Path, default=DIST / "ifc-objects")
    args = cli.parse_args()
    schema_root = args.schemas or args.ifclite / "packages/codegen/schemas"
    if args.emit_schema:
        prefix, _, _ = compile_schema(schema_root / args.emit_schema, args.emit_schema == REVISIONS[1])
        sys.stdout.buffer.write(prefix)
        return
    part = args.part or ("runtime" if args.typecli else "all")
    build = args.bazel_bin.resolve()
    if part != "runtime":
        check_proofs(build, args.threads)
    if part == "proofs":
        return
    if args.typecli:
        check_runtime(args, schema_root)
        return
    with tempfile.TemporaryDirectory(prefix="rattle-typecli-") as temp:
        args.typecli = Path(temp) / "typecli"
        compile_unproved(build, "typecli", args.typecli,
                         {"typecli": ROOT / "typecli/src/main.rt", "reftypes": ROOT / "reftypes/src/lib.rt"})
        check_runtime(args, schema_root)


def check_runtime(args, schema_root):
    model = args.model or args.ifclite / "tests/models/ara3d/AC20-FZK-Haus.ifc"
    schemas = []
    for idx, name in enumerate(REVISIONS):
        schema = schema_root / name
        table, names, counts = compile_schema(schema, bool(idx))
        print(f"{name} compiled {len(names)} entities and {counts['domains']} slot domains, "
              f"{counts['entity_selects']} entity-only SELECTs.", flush=True)
        schemas.append((schema, table, names))
        # IFC4 declares 38 and IFC4X3 39. No slot uses IfcCurveOnSurface or
        # IfcVectorOrDirection.
        assert counts["entity_selects"] == (36, 37)[idx], counts
    refused = malformed(args.typecli)
    probes = synthetic(args.typecli)
    report = compare(model.read_bytes(), *schemas[0], args)
    assert report["rows"] == 44249 and report["slots"] == 90166, report
    for label, wanted in {"ref": 68264, "enum": 7687, "string": 14246, "number": 40237,
                          "select": 6611, "aggregate": 28015}.items():
        assert report["counts"][label] == wanted, (label, report["counts"])
    # The real policy codes expose these. Presence digits alone hid the values.
    findings = Counter((field, code) for _, field, code in report["ledger"])
    assert findings == {("LengthValue", 4): 9, ("NominalValue", 3): 8, ("RelatedBuildingElement", 1): 5}, findings
    # The same eight values break the bound of their type.
    assert report["out_of_bounds"] == 8 and [f for _, f in report["rejected"]] == ["NominalValue"] * 8, report["rejected"]
    detected, where_only = mutations(args, schemas)
    print(json.dumps({"AC20": report, "detected_domain_mutations": detected,
                      "entity_where_only": where_only,
                      "synthetic_verdicts": probes, "refused_tables": refused}, indent=2))


if __name__ == "__main__":
    main()
