"""Check relcli, the proven INVERSE and entity UNIQUE engine.

The proofs cover the evaluation of a rule table on raw bytes. This test covers
what they cannot: the compiled tables, checked against tools/relations.py and
IFC-Lite's EXPRESS AST, and a real model, whose whole report must equal the one
rebuilt from tools/relations.py byte by byte. BAG has no instance in either
schema, so those cases use the caller-rule mode.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time

from parser import PREFIX, build

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "relcli")]
import express
import generate
from relations import Relations, load_schema_relations
from structural import identity
from typed_graph import Graph

UNBOUNDED = 4294967295
MODES = {
    b"4": ("IFC4_ADD2_TC1.exp", "IFC4_ADD2_TC1", "ifc4", "relations4", PREFIX, (153, 4)),
    b"3": ("IFC4X3.exp", "IFC4X3_DEV_923b0514", "ifc4x3", "relations4x3",
           PREFIX.replace(b"(('IFC4'))", b"(('IFC4X3'))"), (165, 4)),
}
AST = """
import { readFileSync } from 'node:fs';
const { parseExpressRules } = await import(process.argv[1]);
const ast = parseExpressRules(readFileSync(process.argv[2], 'utf8'));
const entities = [...ast.entities].sort((a, b) => a.name.toUpperCase() < b.name.toUpperCase() ? -1 : 1);
const number = new Map(entities.map((e, i) => [e.name.toUpperCase(), i + 1]));
const get = name => entities[number.get(name.toUpperCase()) - 1];
const fields = e => [...e.supertypes.flatMap(s => fields(get(s))),
    ...e.explicit.filter(a => !a.redeclares).map(a => a.name.toUpperCase())];
const slot = (e, name) => fields(e).indexOf(name.toUpperCase());
const bound = b => b === undefined || b === null || b.value === undefined || b.value === '?' ? null : Number(b.value);
console.log(JSON.stringify({
  names: entities.map(e => e.name.toUpperCase()),
  parents: [0, ...entities.map(e => e.supertypes.length ? number.get(e.supertypes[0].toUpperCase()) : 0)],
  wide: entities.filter(e => e.supertypes.length > 1).length,
  inverses: ast.entities.flatMap(e => e.inverse.map(i => [number.get(e.name.toUpperCase()),
    number.get(i.entity.toUpperCase()), slot(get(i.entity), i.forAttribute),
    i.aggregate ? bound(i.low) : 1, i.aggregate ? bound(i.high) : 1, i.aggregate !== 'BAG'])),
  uniques: ast.entities.flatMap(e => (e.unique ?? []).map(u => [number.get(e.name.toUpperCase()),
    u.attributes.map(a => slot(e, a.name))])),
}));
"""


def embedded(module, relations):
    """Read the compiled tables back from the Rattle source, not from the generator."""
    text = (ROOT / "relcli/src" / f"{relations}.rt").read_text()
    names = re.findall(r'^    add\(out, b"(\w+)"', (ROOT / "relcli/src" / f"{module}.rt").read_text(), re.M)
    parents = [int(x) for row in re.findall(r"chain\(&mut out, &\[([^]]*)\]\)", text) for x in row.split(",")]
    inverses = [[int(a), int(b), int(c), int(lo), None if hi == "usize::MAX" else int(hi), one == "true"]
                for a, b, c, lo, hi, one in re.findall(
                    r"out\.push\(\((\d+), (\d+), (\d+), (\d+), (usize::MAX|\d+), (true|false)\)\);", text)]
    uniques = [[int(a), [int(x) for x in slots.split(",")]]
               for a, slots in re.findall(r"out\.push\(\((\d+), key\(&\[([^]]*)\]\)\)\);", text)]
    assert text.count("out.push(") == len(inverses) + len(uniques)
    return {"names": names, "parents": parents, "inverses": inverses, "uniques": uniques}


def check_tables(args, mode):
    filename, revision, module, relations, _, expected = MODES[mode]
    path = args.schemas / filename
    table = embedded(module, relations)
    assert (len(table["inverses"]), len(table["uniques"])) == expected
    assert table["names"] == sorted(table["names"])

    entities, _ = express.parse(path.read_bytes(), path)
    specs = load_schema_relations(path, entities, revision)
    names, parents = table["names"], table["parents"]
    assert set(names) == set(entities) and len(parents) == len(names) + 1
    assert [names[p - 1] if p else None for p in parents[1:]] == [entities[n]["parent"] for n in names]

    def field(owner, slot):
        return entities[names[owner - 1]]["fields"][slot][0].upper()

    assert [(names[o - 1], names[r - 1], field(r, s), lo, hi, one) for o, r, s, lo, hi, one in table["inverses"]] == [
        (s.owner, s.ref_entity, s.for_attr_upper, s.lo, s.hi, s.distinct) for s in specs.inverse_specs]
    assert [(names[o - 1], [field(o, s) for s in slots]) for o, slots in table["uniques"]] == [
        (s.owner, [f.upper() for f in s.fields]) for s in specs.unique_specs]

    parser = args.ifc_lite / "packages/codegen/dist/express/declaration-parser.js"
    ast = json.loads(subprocess.run(["node", "--input-type=module", "-e", AST, parser.as_uri(), str(path)],
                                    capture_output=True, check=True, text=True).stdout)
    assert ast.pop("wide") == 0
    for key, value in ast.items():
        assert value == table[key], (filename, key)
    for output, data in generate.generated(args.schemas):
        assert not output.is_symlink(), f"{output} must not depend on another package"
        assert output.read_bytes() == data, f"stale {output}"
    return f"{filename}: {expected[0]} INVERSE and {expected[1]} UNIQUE rows match relations.py and IFC-Lite"


def call(args, prefix, source):
    return subprocess.run([args.relcli], input=prefix + source, capture_output=True)


def expected_report(graph, relations):
    """Rebuild the complete report from tools/relations.py."""
    lines, nodes = [], list(graph.nodes.values())
    for k, spec in enumerate(relations.inverse_specs):
        for node in nodes:
            if spec not in relations.entity_inverses[node.name]:
                continue
            n = len(relations.inverse[node.id, spec.field_upper])
            lines.append(f"I {k} {node.id} {n} {int(spec.lo <= n and (spec.hi is None or n <= spec.hi))}\n")
    for k, spec in enumerate(relations.unique_specs):
        first = {}
        for node in nodes:
            if node.name not in relations._subtypes[spec.owner]:
                continue
            values = [node.attributes.get(f) for f in spec.fields]
            if any(v is None or v.kind == "marker" for v in values):
                lines.append(f"N {k} {node.id}\n")
                continue
            origin = first.setdefault(tuple(map(identity, values)), node.id)
            lines.append(f"U {k} {node.id} {origin} {int(origin == node.id)}\n")
    return "".join(lines).encode()


def compare(args, mode, source):
    schema = args.schemas / MODES[mode][0]
    graph = Graph._project(source, schema, args.columns, args.objects)
    relations = Relations(graph, schema)
    ran = call(args, mode + b"\n", source)
    assert ran.returncode == 0, (ran.returncode, source[-600:])
    assert ran.stdout == expected_report(graph, relations), source[-900:]
    counts = relations.check(args.aggregate)["counts"]
    failed = [line.split() for line in ran.stdout.decode().splitlines() if line[0] in "IU" and line.endswith(" 0")]
    assert sum(x[0] == "I" for x in failed) == counts["inverse_violations"]
    assert len({(x[1], x[3]) for x in failed if x[0] == "U"}) == counts["unique_violations"]
    return relations, failed, ran.stdout


def gid(n):
    return b"'%022d'" % n


def root(n, kind, rest, key=None):
    return b"#%d=%s(%s,$,$,$%s);" % (n, kind, gid(n) if key is None else key, rest)


ELEMENT = b",$,$,$,$,$"
STOREY = b",$,$,$,$,$,$"


def contains(n, items, target, key=None):
    return root(n, b"IFCRELCONTAINEDINSPATIALSTRUCTURE", b",(%s),#%d" % (items, target), key)


def check_schema(args, mode):
    """Named violations on the compiled rules, each compared with relations.py as well."""
    prefix = MODES[mode][4]
    wall, door = root(10, b"IFCWALL", ELEMENT), root(11, b"IFCDOOR", ELEMENT + (b",$,$,$,$"))
    s1, s2 = root(20, b"IFCBUILDINGSTOREY", STOREY), root(21, b"IFCBUILDINGSTOREY", STOREY)
    org = b"#1=IFCORGANIZATION($,'O',$,$,$);"
    layer = b"#50=IFCMATERIALLAYER($,100.,$,$,$,$,$);"
    psets = root(70, b"IFCPROPERTYSET", b",()") + root(71, b"IFCPROPERTYSET", b",()")
    defines = b"IFCRELDEFINESBYPROPERTIES"

    def app(n, version, name, key):
        return b"#%d=IFCAPPLICATION(#1,%s,%s,%s);" % (n, version, name, key)

    cases = [
        ("clean", wall + door + s1 + contains(30, b"#10,#11", 20), []),
        ("lower bound", b"#40=IFCPRODUCTDEFINITIONSHAPE($,$,());", [("IFCPRODUCTDEFINITIONSHAPE", "SHAPEOFPRODUCT", 40, 0)]),
        ("lower bound of a single inverse", layer, [("IFCMATERIALLAYER", "TOMATERIALLAYERSET", 50, 0)]),
        ("upper bound", wall + s1 + s2 + contains(30, b"#10", 20) + contains(31, b"#10", 21),
         [("IFCELEMENT", "CONTAINEDINSTRUCTURE", 10, 2)]),
        ("SET counts a repeated reference once", wall + s1 + contains(30, b"#10,#010,#10", 20), []),
        ("single inverse counts a repeated reference once", layer + b"#51=IFCMATERIALLAYERSET((#50,#50),$,$);", []),
        ("upper bound of a single inverse", layer + b"#51=IFCMATERIALLAYERSET((#50),$,$);#52=IFCMATERIALLAYERSET((#50),$,$);",
         [("IFCMATERIALLAYER", "TOMATERIALLAYERSET", 50, 2)]),
        # An opening is a subtype of the owner class.
        ("owner subtype", root(60, b"IFCOPENINGELEMENT", ELEMENT), [("IFCFEATUREELEMENTSUBTRACTION", "VOIDSELEMENTS", 60, 0)]),
        ("referring subtype", wall + b"#80=IFCMATERIAL('C',$,$);" + root(81, b"IFCRELASSOCIATESMATERIAL", b",(#10),#80"), []),
        ("nested SELECT", wall + psets + root(72, defines, b",(#10),#70")
         + root(73, defines, b",(#10),IFCPROPERTYSETDEFINITIONSET((#70,#71))"), []),
        ("references in comments", wall + door + s1 + s2 + contains(30, b"/* #11 */#10/* '#11 */", 20)
         + contains(31, b"#11/* #10 */", 21), []),
        ("target of another class", b"#1=IFCCARTESIANPOINT((0.,0.));" + s1 + contains(30, b"#1", 20), []),
        ("GlobalId shared by two subtypes", root(10, b"IFCWALL", ELEMENT) + root(11, b"IFCDOOR", ELEMENT + b",$,$,$,$", gid(10)),
         [("IFCROOT", "UR1", 11, 10)]),
        ("unset keys never collide", root(10, b"IFCWALL", ELEMENT, b"$") + root(11, b"IFCDOOR", ELEMENT + b",$,$,$,$", b"$"), []),
        ("every later holder fails", b"".join(root(n, b"IFCWALL", ELEMENT, gid(5)) for n in (12, 10, 11)),
         [("IFCROOT", "UR1", 10, 12), ("IFCROOT", "UR1", 11, 12)]),
        ("pairs that differ in one column", org + app(2, b"'1'", b"'A'", b"'I'") + app(3, b"'2'", b"'A'", b"'J'")
         + app(4, b"'1'", b"'B'", b"'K'"), []),
        ("equal pairs", org + app(2, b"'1'", b"'A'", b"'I'") + app(3, b"'1'", b"'A'", b"'J'"),
         [("IFCAPPLICATION", "UR2", 3, 2)]),
        ("columns do not run together", org + app(2, b"'1'", b"'A1'", b"'I'") + app(3, b"'11'", b"'A'", b"'J'"), []),
        ("one unset column", org + app(2, b"$", b"'A'", b"'I'") + app(3, b"$", b"'A'", b"'J'"), []),
        ("equal single keys", org + app(2, b"'1'", b"'A'", b"'I'") + app(3, b"'2'", b"'B'", b"'I'"),
         [("IFCAPPLICATION", "UR1", 3, 2)]),
        ("case of a string matters", org + app(2, b"'1'", b"'a'", b"'I'") + app(3, b"'1'", b"'A'", b"'i'"), []),
        ("enumeration names", b"#2=IFCPROPERTYENUMERATION('C',(IFCLABEL('R')),$);#3=IFCPROPERTYENUMERATION('C',(IFCLABEL('B')),$);",
         [("IFCPROPERTYENUMERATION", "UR1", 3, 2)]),
        ("empty data", b"", []),
    ]
    for name, body, wanted in cases:
        relations, failed, _ = compare(args, mode, build(body, prefix=prefix)[0])
        found = []
        for tag, rule, identifier, value, _ in failed:
            spec = (relations.inverse_specs if tag == "I" else relations.unique_specs)[int(rule)]
            found.append((spec.owner, spec.field_upper if tag == "I" else spec.label.upper(), int(identifier), int(value)))
        assert found == wanted, (name, found)
    return f"IFC{'4' if mode == b'4' else '4X3'}: {len(cases)} named cases passed"


def check_random(args, mode, seed):
    """Dense small graphs. Collisions, repeats and subtypes are all likely."""
    rng = random.Random(seed)
    prefix = MODES[mode][4]
    failures = 0
    for _ in range(12):
        ids = rng.sample(range(1, 90), 24)
        items, body = ids[:10], []
        pick = lambda pool, lo, hi: b",".join(b"#%d" % rng.choice(pool) for _ in range(rng.randint(lo, hi)))
        key = lambda: rng.choice([b"$", gid(rng.randint(1, 12)), gid(rng.randint(100, 999))])
        for n in items:
            kind, rest = rng.choice([(b"IFCWALL", ELEMENT), (b"IFCDOOR", ELEMENT + b",$,$,$,$"), (b"IFCOPENINGELEMENT", ELEMENT),
                                     (b"IFCBUILDINGSTOREY", STOREY), (b"IFCPROPERTYSET", b",()")])
            body.append(root(n, kind, rest, key()))
        for n in ids[10:]:
            choice = rng.randrange(5)
            if choice == 0:
                body.append(contains(n, pick(items, 1, 4), rng.choice(items), key()))
            elif choice == 1:
                body.append(root(n, b"IFCRELVOIDSELEMENT", b",#%d,#%d" % (rng.choice(items), rng.choice(items)), key()))
            elif choice == 2:
                body.append(root(n, b"IFCRELDEFINESBYPROPERTIES", b",(%s),IFCPROPERTYSETDEFINITIONSET((%s))"
                                 % (pick(items, 1, 3), pick(items, 1, 3)), key()))
            elif choice == 3:
                body.append(root(n, b"IFCRELAGGREGATES", b",#%d,(%s)" % (rng.choice(items), pick(items, 1, 4)), key()))
            else:
                body.append(b"#%d=IFCAPPLICATION(#%d,%s,%s,%s);" % (n, rng.choice(items), *(
                    rng.choice([b"$", b"'1'", b"'2'"]) for _ in range(3))))
        rng.shuffle(body)
        source = build(b"".join(body), prefix=prefix)[0]
        # relations.py ignores a reference of the wrong type inside a SELECT, so
        # require type-valid sets there. The engine counts every reference.
        kinds = {int(m[1]): m[2] for m in re.finditer(rb"#(\d+)=(\w+)\(", source)}
        source = re.sub(rb"DEFINITIONSET\(\(([^)]*)\)\)", lambda m: b"DEFINITIONSET((%s))" % b",".join(
            r for r in m[1].split(b",") if kinds[int(r[1:])] == b"IFCPROPERTYSET"), source)
        failures += len(compare(args, mode, source)[1])
    assert failures > 20, failures
    return f"seed {seed}: 12 random IFC{'4' if mode == b'4' else '4X3'} models agree with relations.py, {failures} violations"


def check_custom(args):
    """Caller rules reach BAG, which neither schema declares."""
    names = embedded("ifc4", "relations4")["names"]
    number = {n: i for i, n in enumerate(names, 1)}
    contained = f"I {number['IFCPRODUCT']} {number['IFCRELCONTAINEDINSPATIALSTRUCTURE']} 4"
    wall, storey = root(10, b"IFCWALL", ELEMENT), root(20, b"IFCBUILDINGSTOREY", STOREY)
    links = contains(30, b"#10,#10,#010", 20) + contains(31, b"#10", 20)
    source = build(wall + storey + links)[0]

    def run(rules, body=source):
        ran = call(args, b"T4\n" + "".join(r + "\n" for r in rules).encode() + b"\n", body)
        assert ran.returncode == 0, (rules, ran.returncode)
        head, *lines = ran.stdout.decode().splitlines()
        assert head == "T"
        return lines

    # Rows: SET counts two referring instances, BAG all four occurrences.
    assert run([f"{contained} 0 {UNBOUNDED} 1", f"{contained} 0 {UNBOUNDED} 0", f"{contained} 4 4 0",
                f"{contained} 0 3 0", f"{contained} 5 {UNBOUNDED} 0", f"{contained} 2 2 1"]) == [
        "I 0 10 2 1", "I 0 20 0 1", "I 1 10 4 1", "I 1 20 0 1", "I 2 10 4 1", "I 2 20 0 0",
        "I 3 10 4 0", "I 3 20 0 1", "I 4 10 4 0", "I 4 20 0 0", "I 5 10 2 1", "I 5 20 0 0"]
    # Key canonicalisation: names lose zeros, enumerations fold, strings do not.
    walls = [b"#%d=IFCWALL(%s,$,%s,$,$,%s,$,$,%s);" % (n, gid(n), name, place, kind) for n, name, place, kind in (
        (1, b"'a'", b"#9", b".SOLIDWALL."), (2, b"'A'", b"#009", b".solidwall."), (3, b"'a'", b"#90", b"*"))]
    model = build(b"".join(walls) + b"#9=IFCLOCALPLACEMENT($,$);#90=IFCLOCALPLACEMENT($,$);")[0]
    wall_class = number["IFCWALL"]
    assert run([f"U {wall_class} 2", f"U {wall_class} 5", f"U {wall_class} 8", f"U {wall_class} 2 5"], model) == [
        "U 0 1 1 1", "U 0 2 2 1", "U 0 3 1 0", "U 1 1 1 1", "U 1 2 1 0", "U 1 3 3 1",
        "U 2 1 1 1", "U 2 2 1 0", "N 2 3", "U 3 1 1 1", "U 3 2 2 1", "U 3 3 3 1"]

    # The engine does not check value types, so one field can hold any literal.
    def equal(a, b):
        body = build(b"#1=IFCCARTESIANPOINT(%s);#2=IFCCARTESIANPOINT(%s);" % (a, b))[0]
        first, second = run([f"U {number['IFCCARTESIANPOINT']} 0"], body)
        assert first == "U 0 1 1 1" and second in ("U 0 2 1 0", "U 0 2 2 1"), (a, b, second)
        return second == "U 0 2 1 0"

    for a, b in ((b".t.", b".T."), (b".Solid_1.", b".SOLID_1."), (b'"0a"', b'"0A"'), (b"#1", b"#0001"),
                 (b".5e2", b".5e2"), (b"/* .x */ .t.", b".T. /* 'y */"), (b"'\\X\\41'", b"'A'")):
        assert equal(a, b), (a, b)
    # A leading dot alone makes a real, which stays exact like 0.5e2.
    for a, b in ((b".5e2", b".5E2"), (b"0.5e2", b"0.5E2"), (b"5.e2", b"5.E2"), (b"-.5e2", b"-.5E2"),
                 (b'"0a"', b'"0B"'), (b".T.", b".F."), (b"'.t.'", b"'.T.'"), (b"'#1'", b"'#01'"),
                 (b"'\"0a\"'", b"'\"0A\"'")):
        assert not equal(a, b), (a, b)

    # Only a real reference is a link. Strings and comments shield their text.
    value = f"I {number['IFCWALL']} {number['IFCPROPERTYSINGLEVALUE']} 2 0 0 0"
    for text, count in ((b"IFCLABEL('#10')", 0), (b"IFCLABEL('it''s #10')", 0), (b"$/* #10 */", 0),
                        (b"/* '#10 */IFCLABEL('x')", 0), (b"IFCLABEL('/*')/* #10 */", 0),
                        (b"#10", 1), (b"(#10,IFCLABEL('#10'),#010/* #10 */)", 2), (b"IFCLABEL('/*'),#10", 0)):
        body = build(wall + b"#11=IFCPROPERTYSINGLEVALUE('P',$,%s,$);" % text)[0]
        assert run([value], body) == [f"I 0 10 {count} {int(count == 0)}"], text
    # An unknown class or slot, or bounds that no count meets, make the whole
    # rule table invalid. IFCWALL has nine slots, counted from zero.
    product, relation = number["IFCPRODUCT"], number["IFCRELCONTAINEDINSPATIALSTRUCTURE"]
    bad = ["I 0 1 0 0 1 1", "I 1 0 0 0 1 1", f"I 1 {len(names) + 1} 0 0 1 1", f"I {len(names) + 1} 1 0 0 1 1",
           "I 754 543 4 5 2 1", f"{contained} 5 2 1", f"{contained} 1 0 0", f"{contained} {UNBOUNDED} 7 1",
           f"I {product} {relation} 6 0 1 1", f"I {product} {relation} {UNBOUNDED} 0 1 1",
           "U 0 1", f"U {len(names) + 1} 1", f"U {wall_class} 9", f"U {wall_class} 99", f"U {wall_class} 0 9",
           f"U {wall_class} 9 0"]
    for rule in bad:
        for table in (rule, f"{contained} 0 1 1\nU {wall_class} 0\n{rule}"):
            ran = call(args, f"T4\n{table}\n\n".encode(), source)
            assert (ran.returncode, ran.stdout) == (1, b""), table
    for rule in (f"{contained} 2 2 1", f"I {product} {relation} 5 0 0 1", f"U {wall_class} 8"):
        run([rule])
    for rule in ("I 1 1 0 0 1", "I 1 1 0 0 1 2", "U 1", "X 1 1", f"U 1 {2**32}", "U 1  2", "U 1 -1"):
        assert call(args, f"T4\n{rule}\n\n".encode(), source).returncode == 2, rule
    return "BAG, key canonicalisation and rule table controls passed"


def check_refusals(args):
    body = root(10, b"IFCWALL", ELEMENT)
    good4, good3 = (build(body, prefix=MODES[m][4])[0] for m in (b"4", b"3"))
    refused = {
        "IFC4X3 header under IFC4 rules": (b"4\n", good3),
        "IFC4 header under IFC4X3 rules": (b"3\n", good4),
        "unsupported schema": (b"4\n", good4.replace(b"(('IFC4'))", b"(('IFC2X3'))")),
        "two schema labels": (b"4\n", good4.replace(b"(('IFC4'))", b"(('IFC4','IFC4X3'))")),
        "missing schema": (b"4\n", good4.replace(b"FILE_SCHEMA(('IFC4'));\n", b"")),
        "missing parenthesis": (b"4\n", build(b"#1=IFCWALL($,$,$,$,$,$,$,$,$;")[0]),
        "truncated file": (b"4\n", good4[:-20]),
        "trailing bytes": (b"4\n", good4 + b"#1=IFCWALL();"),
        "dangling reference": (b"4\n", build(body + contains(30, b"#10", 99))[0]),
        "dangling reference without a rule": (b"4\n", build(b"#1=IFCDIRECTION(#5);")[0]),
        "duplicate instance name": (b"4\n", build(body + body)[0]),
        "unknown entity": (b"4\n", build(b"#1=IFCNOTANENTITY();")[0]),
        "empty file": (b"4\n", b""),
        "custom mode keeps the header check": (b"T4\n\n", good3),
    }
    for name, (prefix, source) in refused.items():
        ran = call(args, prefix, source)
        assert (ran.returncode, ran.stdout) == (1, b""), (name, ran.returncode, ran.stdout[:80])
    for request in (b"", b"4", b"5\n", b"4 \n", b"T4", b"T4\nI 1", b"T\n4\n"):
        ran = call(args, request, b"")
        assert (ran.returncode, ran.stdout) == (2, b""), request
    for mode, source in ((b"4\n", good4), (b"3\n", good3)):
        assert call(args, mode, source).returncode == 0
    return f"{len(refused)} refusals and the request grammar passed"


def check_model(args):
    source = args.model.read_bytes()
    times = []
    for _ in range(3):
        start = time.perf_counter()
        call(args, b"4\n", source)
        times.append(time.perf_counter() - start)
    _, failed, output = compare(args, b"4", source)
    lines = [line.split() for line in output.decode().splitlines()]
    slots = [x for x in lines if x[0] == "I"]
    keys = [x for x in lines if x[0] == "U"]
    links = sum(int(x[3]) for x in slots)
    result = (len(slots), links, len(keys), len({x[1] for x in keys}), len(failed))
    if args.model.name == "AC20-FZK-Haus.ifc":
        assert result[:3] == (119769, 7672, 1306) and result[4] == 0, result
    return (f"{args.model.name}: {result[0]} inverse slots, {result[1]} links, {result[2]} unique keys, "
            f"{result[4]} violations, byte-identical to relations.py, best of 3 runs {min(times):.3f} s")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("relcli", type=Path)
    cli.add_argument("--ifc-lite", type=Path, required=True, help="IFC-Lite checkout with a built codegen package")
    cli.add_argument("--schemas", type=Path, help="defaults to the schemas of the IFC-Lite checkout")
    cli.add_argument("--columns", type=Path, default=ROOT / "dist/ifc-columns")
    cli.add_argument("--objects", type=Path, default=ROOT / "dist/ifc-objects")
    cli.add_argument("--aggregate", type=Path, default=ROOT / "dist/ifc-aggregate")
    cli.add_argument("--model", type=Path, help="also compare one real IFC4 model")
    args = cli.parse_args()
    args.schemas = args.schemas or args.ifc_lite / "packages/codegen/schemas"
    # Time the model alone, before anything else competes for the processor.
    if args.model:
        print(check_model(args), flush=True)
    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        jobs = [pool.submit(check_tables, args, m) for m in MODES]
        jobs += [pool.submit(check_schema, args, m) for m in MODES]
        jobs += [pool.submit(check_custom, args), pool.submit(check_refusals, args)]
        jobs += [pool.submit(check_random, args, m, seed) for m in MODES for seed in range(4)]
        for job in jobs:
            print(job.result(), flush=True)
    print("All verified INVERSE and UNIQUE checks passed.")


if __name__ == "__main__":
    main()
