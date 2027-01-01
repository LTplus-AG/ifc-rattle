"""Check the verified EXPRESS -> reftypes table compiler and its command line.

Part 1 runs the proof trial of exptype, and that of exptypecli on top of it, in
a disposable runfiles workspace under the temporary directory. Then it breaks
the source in one place at a time, and every such copy has to fail its proofs.

Part 2 compiles exptypecli without proofs and runs it. That shows what the code
does, but no theorem covers that program; the Bazel build makes the proved one.
Its tables are compared with the Python compiler of tests/reftypes.py, and its
verdicts with a typecli of the same checkout and with the structural oracle of tools/structural.py.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

import reftypes as rt
from parser import build as fixture

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUILD = ROOT.parent / "rattle-ifc-build/bazel-bin"
import express
import generate_policies
import typed_graph

CHECKER_DEPS = tuple(f"{d}/{d}" for d in ("aggregate", "binding", "bignat", "conformance", "dispatch", "fields", "kinds",
                                          "precision", "scanner", "values"))
LIBRARY = ("core", "os", "access", "global", "alloc", "heap", "std")
DEPS = ("binding/binding", "expschema/lex/explex", "expschema/sign/expsign", "expschema/decl/expdecl",
        "expschema/flat/expflat", "expschema/header/expheader", "ids/ids", "reftypes/reftypes", "wire/wire")
STDLIB = "../rattle+/library"
# (classes, slot domains, bytes of the table)
SCHEMAS = {
    "IFC2X3_TC1": (653, 563, 87464),
    "IFC4_ADD2_TC1": (776, 662, 110400),
    "IFC4X1": (801, 676, 112489),
    "IFC4X2": (816, 680, 115510),
    "IFC4X3": (876, 715, 129149),
}
# Every numeric type with bounds, read from the schemas by hand.
COMMON = {"POSITIVELENGTHMEASURE": ">0", "POSITIVERATIOMEASURE": ">0", "POSITIVEPLANEANGLEMEASURE": ">0",
          "HEATINGVALUEMEASURE": ">0", "NORMALISEDRATIOMEASURE": ">=0 <=1", "SPECULARROUGHNESS": ">=0 <=1",
          "PHMEASURE": ">=0 <=14", "DIMENSIONCOUNT": ">0 <=3", "MONTHINYEARNUMBER": ">=1 <=12"}
LATER = COMMON | {"NONNEGATIVELENGTHMEASURE": ">=0", "POSITIVEINTEGER": ">0", "CARDINALPOINTREFERENCE": ">0",
                  "DAYINMONTHNUMBER": ">=1 <=31", "DAYINWEEKNUMBER": ">=1 <=7"}
BOUNDED = {"IFC2X3_TC1": COMMON | {"DAYLIGHTSAVINGHOUR": ">=0 <=2", "HOURINDAY": ">=0 <24", "MINUTEINHOUR": ">=0 <=59",
                                   "SECONDINMINUTE": ">=0 <60"},
           "IFC4_ADD2_TC1": LATER, "IFC4X1": LATER, "IFC4X2": LATER, "IFC4X3": LATER}
# The model whose zero lengths rattle-ifc missed, by its path below the models. It is IFC2X3.
ZERO_LENGTHS = "various/01_BIMcollab_Example_ARC.ifc"
DIST_TABLES = {"IFC4_ADD2_TC1": "ifc4.typebin", "IFC4X3": "ifc4x3.typebin"}
# The oracle needs a graph that ifc-objects accepts, so ara3d/ISSUE_034_HouseZ.ifc can't be one of these.
IFC2X3_MODELS = ("ifcopenshell/1032-curve.ifc", "ifcopenshell/1030-sphere.ifc", "ifcopenshell/faceted_brep.ifc",
                 "ifcopenshell/928-column.ifc", "various/test.ifc", "various/test-colors.ifc",
                 "ara3d/Sample_entities.ifc", "ara3d/tested_sample_project.ifc",
                 "various/02_BIMcollab_Example_STR_random_C_ebkp.ifc")

# (what breaks, the function whose proof has to fail, before, after)
CONTROLS = [
    ("validate other tables than those that are returned", "build",
     "if !reftypes::valid(&table, &parents, &domains, &layout) { return None; }",
     "if !reftypes::valid(&table, &parents, &Vec::new(), &layout) { return None; }"),
    ("look for the schema's name in the schema and not in the model", "compile_and_check",
     "if !expheader::matches(&db.2, ifc_bytes) { return None; }",
     "if !expheader::matches(&db.2, exp_bytes) { return None; }"),
    ("make an ARRAY one element too short", "limits",
     "return Some((hi - lo + 1, hi - lo + 1, unique));", "return Some((hi - lo, hi - lo, unique));"),
    ("give ARRAY [lo:?] a length", "limits",
     'if has(s, 4, b"?") || hi - lo >= 4294967295 { return None; }', "if hi - lo >= 4294967295 { return None; }"),
    ("allow duplicates in a SET", "limits",
     'let unique = has(s, 0, b"SET") || has(s, 7, b"UNIQUE");', 'let unique = has(s, 7, b"UNIQUE");'),
    ("lower an entity-only SELECT to a SELECT with wrappers", "lower",
     "if names.len() == 0 { 1 } else { 3 }", "if names.len() == 0 { 3 } else { 1 }"),
    ("let .U. pass as a BOOLEAN", "scalar",
     'if w == b"BOOLEAN" { return Some(5); }', 'if w == b"BOOLEAN" { return Some(6); }'),
    ("drop the bounds of every type", "limited",
     "Some((d.0, bounds(types, Vec::new(), e, depth()), d.2, d.3))", "Some((d.0, Vec::new(), d.2, d.3))"),
    ("read SELF > 0. as SELF >= 0.", "relation", "return Some((0, i + 1));", "return Some((1, i + 1));"),
    ("read a <= SELF as SELF > a", "interval", "(lo * 4 + (p - 2),", "(lo * 4,"),
    ("drop the upper bound of an interval", "bound", "        out.push(a);\n        out.push(b);", "        out.push(a);\n        out.push(a);"),
    ("ignore the bounds of the types that a type is defined by", "bounds",
     "bounds(types, out, &rhs, fuel - 1)", "bounds(types, out, &Vec::new(), fuel - 1)"),
    ("apply a type's rules to every type", "stated", "if r.0 == *key { out = bound", "if r.0 == r.0 { out = bound"),
    ("keep the rules of a type under its first token", "step", "copy(&own.0), condition(s)", "at(s, 0), condition(s)"),
    ("ignore the type that a subclass redeclares", "extend",
     "out.push(retype(slot, &own.2));", "out.push(slot);"),
    ("put a class's own slots under the wrong class", "rows",
     "entry(src, table, ps, layout.len() + 1, st)?", "entry(src, table, ps, layout.len(), st)?"),
    ("remember a domain under its successor's index", "store",
     "st.1.push((tokens(e), n as u32));", "st.1.push((tokens(e), (n as u32).wrapping_add(1)));"),
    ("drop the high byte of a wire count", "word32",
     "out.push((n / 16777216 % 256) as u8);", "out.push(0);"),
    ("write the parent of the previous class", "wire_classes",
     "out = wire_class(out, e, parents[i], &layout[i - 1]);", "out = wire_class(out, e, parents[i - 1], &layout[i - 1]);"),
    ("leave the last row out of the report", "render",
     "while i < rs.len() {", "while i + 1 < rs.len() {"),
]


# ---- Proofs

def theorem_options(script: Path) -> list[tuple[str, str]]:
    """The option pairs of a dev script's theorem step."""
    words = shlex.split(next(line for line in script.read_text(encoding="utf-8").splitlines() if " theorem " in line))
    return [(a, b) for a, b in zip(words, words[1:]) if a.startswith("--")]


def pick(pairs, *names) -> list[str]:
    return [word for pair in pairs if pair[0] in names for word in pair]


class Workspace:
    """The runfiles of a proof trial: links to built crates and a copy of the two crates under test."""

    def __init__(self, build: Path, root: Path, source: str | None = None, checker_crate: Path | None = None):
        self.root, self.work = root, root / "_main"
        self.layouts = (build / "external/rattle+/library").resolve()
        self.work.mkdir(parents=True)
        for item in (build / "reftypes/reftypes.dev.runfiles").iterdir():
            if item.is_dir() and item.name != "_main":
                (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
        for item in build.iterdir():
            if item.is_dir() and item.name not in ("external", "reftypes", "exptype", "exptypecli"):
                (self.work / item.name).symlink_to(item, target_is_directory=True)
        for name in ("exptype", "exptypecli"):
            shutil.copytree(ROOT / name, self.work / name)
        # The proofs rest on this checkout's reftypes, which may be newer than the build.
        if checker_crate is None:
            shutil.copytree(ROOT / "reftypes", self.work / "reftypes")
        else:
            (self.work / "reftypes").symlink_to(checker_crate, target_is_directory=True)
        if source is not None:
            (self.work / "exptype/src/lib.rt").write_text(source, encoding="utf-8")
        schema, checker = (theorem_options(build / path) for path in ("expschema/expschema.dev", "reftypes/reftypes.dev"))
        self.logic = pick(schema, "--logic", "--logic-hashes", "--checked-logic")
        self.library = [w for pair in checker if pair[0] == "--contracts" and pair[1].startswith("../") for w in pair]
        records = pick(schema, "--records")[1::2] + pick(checker, "--records")[1::2] + ["reftypes/reftypes.contracts.records"]
        self.records = [w for r in dict.fromkeys(records) for w in ("--records", r)]

    def rattle(self, *words: str, threads: int) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["./../rattle+/rattle", words[0], "--threads", str(threads), *words[1:]], cwd=self.work,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=400)

    def options(self, deps) -> list[str]:
        """Interfaces and contracts of direct dependencies. No option allows an axiom."""
        interfaces = [f"{STDLIB}/core/core.rti", *(f"{d}.rti" for d in deps), f"{STDLIB}/std/std.rti"]
        return ([w for i in interfaces for w in ("--interface", i)] + self.library
                + [w for d in deps for w in ("--contracts", f"{d}.contracts")])

    def trial(self, crate: str, source: str, deps, records, threads: int, *extra) -> subprocess.CompletedProcess[str]:
        specs = [w for p in sorted((self.work / crate / "specs").glob("*.antt"))
                 for w in ("--spec", f"{p.name}={p.relative_to(self.work)}")]
        proofs = [w for p in sorted((self.work / crate / "proofs").glob("*.antt"))
                  for w in ("--antt", f"{p.name}={p.relative_to(self.work)}")]
        return self.rattle("theorem", "--untracked", "--trial", "--output", str(self.root / f"{crate}.theorem"),
                           "--crate-name", crate, *self.logic, *self.options(deps), *records, *specs, *proofs,
                           *extra, source, threads=threads)

    def library_trial(self, threads: int, *extra: str) -> subprocess.CompletedProcess[str]:
        return self.trial("exptype", "exptype/src/lib.rt", DEPS, self.records, threads, *extra)

    def export(self, crate: str, deps, threads: int) -> None:
        """Write what the proof of a client reads of this crate."""
        source = f"{crate}/src/lib.rt"
        interfaces = pick([tuple(p) for p in zip(*[iter(self.options(deps))] * 2)], "--interface")
        codegen = [w for n in ("core", "std") for w in ("--codegen-interface", f"{self.layouts}/{n}/{n}.rtc")]
        codegen += [w for d in deps for w in ("--codegen-interface", f"{d}.rtc") if (self.work / f"{d}.rtc").is_file()]
        for step in (["interface", "--crate-name", crate, *interfaces, "--output", f"{crate}/{crate}.rti", source],
                     ["contracts", "--library-crates", ",".join(LIBRARY), "--crate-name", crate, *codegen,
                      *self.logic, *self.options(deps), "--untracked", "--antt",
                      f"Lib.antt={crate}/specs/Lib.antt", "--output", f"{crate}/{crate}.contracts", source]):
            result = self.rattle(*step, threads=threads)
            assert result.returncode == 0, result.stdout[:4000]


def check_sources() -> None:
    """No source or proof names a way around its proof."""
    for crate in ("exptype", "exptypecli"):
        for path in sorted((ROOT / crate).rglob("*")):
            if path.suffix in (".rt", ".antt", ".bazel"):
                words = re.sub(r"//.*|--.*|^from .*", "", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
                found = re.findall(r"\b(axioms?|sorry|unsafe|assume|admit|unproved|proved)\b", words)
                assert not found, (path, found)


def control(build: Path, root: Path, index: int, threads: int, checker_crate: Path) -> str:
    name, function, before, after = CONTROLS[index]
    original = (ROOT / "exptype/src/lib.rt").read_text(encoding="utf-8")
    assert original.count(before) == 1, f"{name}: expected one mutation site"
    # The baseline proves every function. Here only the changed one matters.
    work = Workspace(build, root / f"control-{index}", original.replace(before, after), checker_crate)
    result = work.library_trial(threads, "--only", function, "--no-callees")
    proofs = (ROOT / "exptype/proofs/Lib.antt").read_text(encoding="utf-8").splitlines()
    found = []
    errors = re.split(r"^(?=error: )", result.stdout, flags=re.MULTILINE)[1:]
    assert result.returncode == 1 and errors, f"{name}: not rejected\n{result.stdout[:3000]}"
    for error in errors:
        # A syntax or type error, or a missing name, would show nothing about the contracts.
        reason = f"{name}: rejected for another reason\n{error[:3000]}"
        if error.startswith(f"error: `{function}` has goals that its tactic doesn't prove"):
            goals = re.findall(r"^    goal ([^, ]+)", error, re.MULTILINE)
            assert goals, reason
            found += goals
        else:
            place = re.search(r"--> exptype/proofs/Lib\.antt:(\d+):", error)
            assert place and ("`grind` found no proof" in error or "`grind` stopped at its own limit" in error), reason
            owner = next(line for line in reversed(proofs[:int(place[1])]) if re.match(r"\w", line))
            assert re.match(rf"(?:\w+ )*{function}\b", owner), reason
            found.append(f"proofs/Lib.antt:{place[1]}")
    return f"Negative control rejected in {function} ({', '.join(dict.fromkeys(found))}): {name}"


def client(base: Workspace, threads: int) -> str:
    base.export("exptype", DEPS, threads)
    records = [*base.records, "--records", "exptype/exptype.contracts.records"]
    result = base.trial("exptypecli", "exptypecli/src/main.rt", ("support/support", "exptype/exptype"), records, threads)
    assert result.returncode == 0 and not result.stdout.strip(), result.stdout[:4000]
    return "Client trial: exptypecli passes on top of exptype's contracts"


def check_proofs(build: Path, root: Path, jobs: int, threads: int) -> None:
    check_sources()
    base = Workspace(build, root / "baseline")
    base.export("reftypes", CHECKER_DEPS, threads)
    result = base.library_trial(2 * threads)
    assert result.returncode == 0 and not result.stdout.strip(), result.stdout[:4000]
    print("Baseline trial: exptype passes with 0 open goals, and no axiom is allowed", flush=True)

    with ThreadPoolExecutor(jobs) as pool:
        tasks = [pool.submit(client, base, threads)] + [pool.submit(control, build, root, i, threads, base.work / "reftypes") for i in range(len(CONTROLS))]
        for task in tasks:
            print(task.result(), flush=True)
    print(f"Negative proof controls: {len(CONTROLS)}/{len(CONTROLS)} rejected by AnTT", flush=True)


# ---- Programs

def compile_unproved(build: Path, root: Path) -> tuple[Path, Path]:
    """Compile exptypecli and typecli of this checkout with the built interfaces of the unchanged crates."""
    checker = ROOT / "reftypes/src/lib.rt"
    compiler, reader = root / "exptypecli", root / "typecli"
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda job: rt.compile_unproved(build, *job), (
            ("exptypecli", compiler, {"exptypecli": ROOT / "exptypecli/src/main.rt", "exptype": ROOT / "exptype/src/lib.rt",
                                      "reftypes": checker}),
            ("typecli", reader, {"typecli": ROOT / "typecli/src/main.rt", "reftypes": checker}))))
    return compiler, reader


def framed(mode: bytes, schema: bytes, model: bytes = b"") -> bytes:
    return mode + b"\n%d\n" % len(schema) + schema + model


def request(binary: Path, payload: bytes, expected: int = 0) -> bytes:
    result = subprocess.run([str(binary)], input=payload, stdout=subprocess.PIPE, timeout=120)
    assert result.returncode == expected, (result.returncode, expected, payload[:80])
    assert expected == 0 or not result.stdout, "a refusal left output"
    return result.stdout


def python_table(raw: bytes, x3: bool, bounded: bool = True) -> tuple[bytes, dict, tuple[int, int]]:
    """The table that tests/reftypes.py makes, without its restriction to two schemas."""
    rows, domains, classes, _ = rt.lower(*express.parse(raw, "schema"), generate_policies._compile(raw, "schema")[0],
                                         rt.type_bounds(raw) if bounded else None)
    return rt.assemble(rows, domains, x3), classes, (len(rows), len(domains))


def check_tables(binary: Path, raw: dict[str, bytes], dist: Path) -> tuple[dict[str, bytes], dict[str, dict]]:
    tables, names = {}, {}
    for key, source in raw.items():
        table = request(binary, framed(b"T", source))
        wanted, names[key], counts = python_table(source, key == "IFC4X3")
        assert table == wanted and (*counts, len(table)) == SCHEMAS[key], (key, counts, len(table), len(wanted))
        assert table == request(binary, framed(b"T", source)), key
        if key in DIST_TABLES:
            shipped = (dist / DIST_TABLES[key]).read_bytes()
            if shipped != table:
                assert shipped == python_table(source, key == "IFC4X3", bounded=False)[0], key
                print(f"dist/{DIST_TABLES[key]} was made before tables had bounds, and is otherwise equal", flush=True)
        tables[key] = table
        print(f"{key}: {counts[0]} classes, {counts[1]} domains, {len(table)} bytes, equal to the Python table", flush=True)
        found = rt.type_bounds(source)
        assert {name.removeprefix("IFC"): " ".join(f"{op}{n}" for op, n in pairs) for name, pairs in found.items()} == BOUNDED[key], (key, found)
        print(f"{key}: bounds of {len(found)} types: {', '.join(sorted(found))}", flush=True)
    # A schema with forms that no IFC slot uses, such as nested aggregates.
    entities = "".join(f"ENTITY PROBE{i}; X : {expr}; END_ENTITY;\n" for i, (expr, _, _) in enumerate(rt.PROBED))
    probes = (rt.PROBES + entities + "END_SCHEMA;\n").encode("ascii")
    assert request(binary, framed(b"T", probes)) == python_table(probes, False)[0]
    return tables, names


def check_verdicts(binary: Path, raw, tables, names, args) -> None:
    """Judge models in C mode with the oracle of tests/reftypes.py, and against typecli byte for byte."""
    prefixes = {key: framed(b"C", source) for key, source in raw.items()}
    by_prefix = {prefix: tables[key] for key, prefix in prefixes.items()}
    legacy = prefixes["IFC2X3_TC1"]
    original, equal = rt.run, Counter()

    def run(program, prefix, source):
        # typecli's header check only knows IFC4 and IFC4X3.
        if prefix != legacy:
            assert request(binary, prefix + source) == request(args.typecli, by_prefix[prefix] + source)
            equal["models"] += 1
        return original(program, prefix, source)

    rt.run = run
    # The oracle pins two schemas by digest. It only reads the declarations, so IFC2X3 can join them.
    typed_graph.SCHEMAS[hashlib.sha256(raw["IFC2X3_TC1"]).hexdigest()] = "IFC2X3_TC1"
    rt.policies = lambda path: generate_policies._compile(Path(path).read_bytes(), path)[0]
    options = argparse.Namespace(ifclite=args.ifclite, typecli=binary, columns=args.dist / "ifc-columns",
                                 objects=args.dist / "ifc-objects")
    schemas = [(args.schemas / f"{key}.exp", prefixes[key], names[key]) for key in DIST_TABLES]

    report = rt.compare((args.models / "ara3d/AC20-FZK-Haus.ifc").read_bytes(), *schemas[0], options)
    found = report["rows"], report["slots"], len(report["ledger"]), len(report["rejected"])
    assert found == (44249, 90166, 22, 8) and report["out_of_bounds"] == 8, found
    print("AC20: %d rows, %d slots, %d ledger findings, %d type failures" % found, flush=True)

    detected, where_only = rt.mutations(options, schemas)
    assert len(detected) == len(set(detected)) == 24, detected
    per = Counter("IFC4X3" if "ifc4x3" in name.lower() else "IFC4" for name in detected)
    print(f"Domain mutations: {len(detected)}/24 detected ({dict(per)}), {len(where_only)} WHERE-only accepted", flush=True)
    print(f"typecli: {equal['models']} reports are byte-identical", flush=True)

    schema = args.schemas / "IFC2X3_TC1.exp"
    for name in IFC2X3_MODELS:
        report = rt.compare((args.models / name).read_bytes(), schema, legacy, names["IFC2X3_TC1"], options)
        print(f"IFC2X3 {name}: {report['rows']} rows, {report['slots']} slots, {len(report['ledger'])} ledger findings, "
              f"{len(report['rejected'])} type failures, equal to the oracle", flush=True)


def check_bounds(binary: Path, raw: dict[str, bytes], args) -> None:
    """Values inside a SELECT, with verdicts written by hand, for every schema."""
    headers = {"IFC2X3_TC1": b"IFC2X3", "IFC4_ADD2_TC1": b"IFC4", "IFC4X1": b"IFC4X1", "IFC4X2": b"IFC4X2", "IFC4X3": b"IFC4X3_ADD2"}
    for key, schema in raw.items():
        cases = list(rt.wrapped_values(schema))
        rows = b"".join(b"#%d=IFCPROPERTYSINGLEVALUE('x',$,%s,$);" % (i, value.encode()) for i, (value, _) in enumerate(cases, 1))
        model = fixture(rows)[0].replace(b"(('IFC4'))", b"(('%s'))" % headers[key])
        report = rt.run(binary, framed(b"C", schema), model)
        for i, (value, accepted) in enumerate(cases, 1):
            assert report[i][2][2][3] == int(accepted), (key, value, report[i])
        names = {value.partition("(")[0] for value, _ in cases}
        print(f"{key}: {len(cases)} hand-written verdicts on NominalValue agree, for {len(names)} types", flush=True)
    model = (args.models / ZERO_LENGTHS).read_bytes()
    report = rt.run(binary, framed(b"C", raw["IFC2X3_TC1"]), model)
    failed = {i: [model[start:end] for start, end, _, ok in fields if not ok] for i, (_, _, fields) in report.items()}
    # Every other failure in this file is a SET with a duplicate.
    found = {i: values for i, values in failed.items() if values and not values[0].startswith(b"(")}
    # The ledger already had #124, by its own rule for IfcPositiveRatioMeasure.
    wanted = dict.fromkeys((46, 47, 48), [b"IFCPOSITIVELENGTHMEASURE(0.)"]) | {124: [b"IFCPOSITIVERATIOMEASURE(0.)"]}
    assert found == wanted, found
    print(f"{ZERO_LENGTHS}: IFCPOSITIVELENGTHMEASURE(0.) is refused in #46, #47 and #48", flush=True)


def check_refusals(binary: Path, raw: dict[str, bytes], args) -> None:
    def label(name: bytes) -> bytes:
        return fixture(b"#1=IFCCARTESIANPOINT((0.,0.));")[0].replace(b"(('IFC4'))", b"(('%s'))" % name)

    models = {"IFC2X3_TC1": label(b"IFC2X3"), "IFC4_ADD2_TC1": label(b"IFC4"), "IFC4X1": label(b"IFC4X1"),
              "IFC4X2": label(b"IFC4X2"), "IFC4X3": label(b"IFC4X3_ADD2")}
    pairs = [(a, b) for a in raw for b in models]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda p: request(binary, framed(b"C", raw[p[0]], models[p[1]]), int(p[0] != p[1])), pairs))
    ac20 = (args.models / "ara3d/AC20-FZK-Haus.ifc").read_bytes()
    for key in raw:
        if key != "IFC4_ADD2_TC1":
            request(binary, framed(b"C", raw[key], ac20), 1)
    print(f"Cross-revision: {len(pairs) - len(raw)} mismatched pairs and 4 on AC20 refused, {len(raw)} matching accepted")

    good = raw["IFC4_ADD2_TC1"]
    end = good.rindex(b"END_SCHEMA")
    bodies = (
        b"ENTITY A; x: Missing; END_ENTITY;", b"ENTITY A; x: SET [1:?] OF Missing; END_ENTITY;",
        b"ENTITY A; x: SET [2:1] OF REAL; END_ENTITY;", b"ENTITY A; x: ARRAY [2:1] OF REAL; END_ENTITY;",
        # An ARRAY has a length. An attribute is redeclared in DERIVE only.
        b"ENTITY A; x: ARRAY [0:?] OF REAL; END_ENTITY;", b"ENTITY A; x: ARRAY [1:?] OF REAL; END_ENTITY;",
        b"TYPE T = ARRAY [2:?] OF UNIQUE REAL; END_TYPE; ENTITY A; x: LIST [1:2] OF T; END_ENTITY;",
        b"ENTITY A; x: REAL; END_ENTITY; ENTITY B SUBTYPE OF (A); SELF\\A.x : INTEGER; END_ENTITY;",
        b"TYPE T = T; END_TYPE; ENTITY A; x: T; END_ENTITY;",
        b"TYPE T = U; END_TYPE; TYPE U = T; END_TYPE; ENTITY A; x: T; END_ENTITY;",
        b"TYPE T = SELECT (T); END_TYPE; ENTITY A; x: T; END_ENTITY;",
        b"TYPE T = LIST [1:?] OF T; END_TYPE; ENTITY A; x: T; END_ENTITY;",
        # A rule needs a label, and a text has no numeric bound.
        b"TYPE T = REAL; WHERE SELF > 0.; END_TYPE; ENTITY A; x: T; END_ENTITY;",
        b"TYPE T = STRING; WHERE WR1 : SELF > 0; END_TYPE; ENTITY A; x: T; END_ENTITY;",
        b"ENTITY A SUBTYPE OF (A); END_ENTITY;", b"ENTITY A SUBTYPE OF (B); END_ENTITY;",
        b"ENTITY A; END_ENTITY; ENTITY a; END_ENTITY;", b"ENTITY A; x: REAL; END_ENTITY",
    )
    schemas = [b"SCHEMA IFC4; " + body + b" END_SCHEMA;" for body in bodies]
    schemas += [b"", b"SCHEMA IFC4;", good[:end], good + b"(* open", good[:end] + b"ENTITY X; END_ENTITY;",
                good.replace(b"TYPE IfcLabel = STRING", b"TYPE IfcLabel = STRNG", 1)]
    schemas += [good[:end * i // 24] for i in range(1, 24)]
    assert len(set(schemas)) == len(schemas) and good not in schemas
    for body in (b"ENTITY A; x: REAL; END_ENTITY;", b"ENTITY A; x: ARRAY [1:3] OF REAL; END_ENTITY;",
                 b"ENTITY A; x: LIST [1:?] OF REAL; END_ENTITY;",
                 b"ENTITY A; x: REAL; END_ENTITY; ENTITY B SUBTYPE OF (A); DERIVE SELF\\A.x : INTEGER := 1; END_ENTITY;"):
        request(binary, framed(b"T", b"SCHEMA IFC4; " + body + b" END_SCHEMA;"))
    with ThreadPoolExecutor(4) as pool:
        for mode, model in ((b"T", b""), (b"C", models["IFC4_ADD2_TC1"])):
            list(pool.map(lambda s: request(binary, framed(mode, s, model), 1), schemas))
    request(binary, framed(b"C", good, ac20[:len(ac20) // 2]), 1)
    print(f"Malformed schemas: {len(schemas)} refused in both modes")

    broken = [b"", b"T", b"T\n", b"T\n\n", b"X\n0\n", b"t\n0\n", b"T 0\n", b"T\n5", b"T\n5\nabcd", b"T\n-1\n", b"T\n+1\na",
              b"T\n 1\na", b"T\n1x\na", b"T\n3\nabcd", b"C\n5\nabcd", b"C\n99999999999999999999999999\nabc",
              b"C\n18446744073709551617\nabc"]
    for payload in broken:
        request(binary, payload, 2)
    print(f"Framing errors: {len(broken)} refused with exit 2", flush=True)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("--bazel-bin", type=Path, default=DEFAULT_BUILD)
    cli.add_argument("--ifclite", type=Path, default=rt.IFCLITE)
    cli.add_argument("--dist", type=Path, default=ROOT / "dist")
    cli.add_argument("--binary", type=Path, help="run the checks of part 2 on this exptypecli, and skip its unproved build")
    cli.add_argument("--typecli", type=Path, help="the typecli to compare with, needed with --binary")
    cli.add_argument("--part", choices=("proofs", "runtime", "all"), default="all")
    cli.add_argument("--jobs", type=int, default=5, help="proof trials that run at once")
    cli.add_argument("--threads", type=int, default=4, help="threads of each trial")
    args = cli.parse_args()
    args.schemas = args.ifclite / "packages/codegen/schemas"
    args.models = args.ifclite / "tests/models"
    if args.binary and not args.typecli:
        cli.error("--binary needs --typecli")
    build = args.bazel_bin.resolve()
    for needed in ("expschema/expschema.dev", "reftypes/reftypes.dev"):
        if not (build / needed).is_file():
            raise SystemExit(f"Missing {build / needed}; build //expschema and //reftypes first")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="rattle-exptype-") as temp:
        root = Path(temp)
        if args.part != "runtime":
            check_proofs(build, root, args.jobs, args.threads)
        if args.part != "proofs":
            binary = args.binary
            if binary is None:
                binary, args.typecli = compile_unproved(build, root)
            raw = {key: (args.schemas / f"{key}.exp").read_bytes() for key in SCHEMAS}
            tables, names = check_tables(binary, raw, args.dist)
            check_bounds(binary, raw, args)
            check_verdicts(binary, raw, tables, names, args)
            check_refusals(binary, raw, args)
    print(f"All checks passed in {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()
