"""Check the verified Model View Definition checker, its command line and its profiles.

Part 1 runs the proof trial of mvdvm, and that of mvdcli on top of it, in a disposable
workspace under the temporary directory, against the built crates in
rattle-ifc-build/bazel-bin. Then it breaks the source in one place at a time. Every such
copy has to fail on a goal of the function that was broken, not on a syntax error or a
missing name.

Part 2 compiles mvdcli without proofs and runs it. That shows what the code does, but no
theorem covers that program; the Bazel build makes the proved one. Hand-written models state
their expected verdicts, a second reader in Python recomputes the verdicts of real models,
and an audit compares the view that each real model claims with the verdict on that view.
Every concept of a discipline profile has to pass in a valid hand-written model, and every
mandatory one has to fail in a broken one.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import nullcontext
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from queue import Queue
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BAZEL_BIN = ROOT.parent / "rattle-ifc-build/bazel-bin"
DEFAULT_SCHEMAS = ROOT.parent / "ifc-lite-rattle/packages/codegen/schemas"
DEFAULT_IFC_LITE = Path(os.environ.get("IFC_LITE_ROOT", str(Path.home() / "build-workers/ifc-lite")))
DEFAULT_MODELS = [DEFAULT_IFC_LITE / "tests/models",
                  ROOT.parent / "ifc-lite-rattle/apps/landing/public/world/model/terrace.ifc"]

sys.path.insert(0, str(ROOT / "mvdcli"))
import profiles  # noqa: E402
from unsupported import answered  # noqa: E402

STDLIB = "../rattle+/library"
DEPS = tuple(f"{d}/{d}" for d in ("binding", "conformance", "envelope", "fields", "kinds", "parser", "refs", "scanner",
                                  "stepstr", "wire"))

# (what breaks, the function whose proof has to fail, before, after)
CONTROLS = [
    # The header
    ("report no claim without reading the header", "extract_view_def", "    first_claim(&texts)\n}", "    let _t = first_claim(&texts);\n    None\n}"),
    ("read the claim from FILE_NAME", "extract_view_def", 'header_strings(bytes, b"FILE_DESCRIPTION")', 'header_strings(bytes, b"FILE_NAME")'),
    ("read the next statement from the end of the last one's arguments", "find_statement", "        pos = end;\n", "        pos = j;\n"),
    ("return the arguments of a statement without their first byte", "find_statement", "if hit { return Some((i, j)); }", "if hit { return Some((i + 1, j)); }"),
    ("take the text after `ViewDefinition` without `[`", "claim_at", "if cps[open] != 91 { return None; }", "if cps[open] != 91 { return until_close(cps, open); }"),
    ("end a claim at `)`", "until_close", "if cps[i] == 93 { return Some(out); }", "if cps[i] == 41 { return Some(out); }"),
    ("read a claim only at the start of a string", "claim", "        if found.is_some() { return found; }\n        i += 1;",
     "        if found.is_some() { return found; }\n        i = cps.len();"),
    ("call every profile the one that is claimed", "selects", "    any_listed(claims, &view_names(cps))\n", "    let _n = any_listed(claims, &view_names(cps));\n    true\n"),
    ("accept a file that names two schemas", "schema_matches", "if texts.len() != 1 { return false; }", "if texts.len() != 1 { return texts.len() > 1; }"),
    # The graph
    ("lose the row number of an instance", "build_index", "buckets[slot].push((node.0, k));", "buckets[slot].push((node.0, 0));"),
    ("count classes from zero", "class_id", "index as u32 + 1", "index as u32"),
    ("take a string that can't be decoded for an empty one", "describe", "return (2, Vec::new());", "return (1, Vec::new());"),
    # The machine
    ("skip the hop of FollowInverse", "scatter", "out[k] = plus(out[k], m);", "out[k] = plus(out[k], (0, 0));"),
    ("read the hop of FollowInverse from another row", "follow_inverse", ".2, at(column, r));", ".2, at(column, 0));"),
    ("follow relations of every class", "follow_inverse", "if isa(parents, t.1, class) && (slot as usize)", "if isa(parents, t.1, t.1) && (slot as usize)"),
    ("overwrite the count of a row that two relations reach", "scatter", "out[k] = plus(out[k], m);", "out[k] = m;"),
    ("follow only what the last reference finds", "follow_attr", "total = plus(total, at(column, k));", "total = at(column, k);"),
    ("ignore the class in FilterClass", "value", "if !isa(parents, t.1, ins.1) { return (0, 0); }\n        ", ""),
    ("call a missing slot absent", "attr_exists", "{ return 2; }\n    if t.2[slot as usize].0 == 0", "{ return 0; }\n    if t.2[slot as usize].0 == 0"),
    ("call a blank name filled in", "attr_str_non_empty", "if f.1.len() > 0 { 1 } else { 0 }", "1"),
    ("accept any referenced class", "attr_type_of", "if isa(parents, class_at(things, f.2[0]), class) { 1 } else { 0 }", "1"),
    ("exchange `at least` and `at most`", "compare", "if op == 1 { return at_least(m, k); }", "if op == 1 { return at_most(m, k); }"),
    ("let an unknown side make AND false", "tri_and", "{ 1 } else { 2 }", "{ 1 } else { 0 }"),
    ("run a program without its last instruction's result", "execute", "        columns.push(next);\n", "        if columns.len() + 1 < program.len() { columns.push(next); }\n"),
    # Verdicts
    ("drop the check for excluded classes", "violations", "if among(parents, t.1, excluded) || (", "if ("),
    ("drop the check for allowed classes", "violations", " || (allowed.len() > 0 && !among(parents, t.1, allowed))", ""),
    ("exchange Mandatory and Excluded", "decide", "if usage == 0 { return holds; }\n    if usage == 1 {", "if usage == 1 { return holds; }\n    if usage == 0 {"),
    ("pass a root whose applicability is unknown", "decide", "if applies == 2 { return 2; }", "if applies == 2 { return 1; }"),
    ("don't report that a required root is missing", "file_check", "    out.push((c.0, 0, tri_and(at_least(m, c.5), high)));\n",
     "    let _v = tri_and(at_least(m, c.5), high);\n"),
    ("evaluate only the first concept", "check_concepts", "        out.append(&mut each);\n", "        out.append(&mut each);\n        return out;\n"),
    ("exit with success in spite of a failed check", "judge", "(out, xs.len() > 0 || tally(&cs, 0) > 0)", "(out, xs.len() > 0)"),
    # Validation
    ("accept a profile without validating it", "check", "if !valid_bundle(b) { return None; }", "if !valid_bundle(b) { return Some((Vec::new(), false)); }"),
    ("don't validate the parents", "valid_bundle", "    valid_parents(&b.2, b.1.len())\n        && ", "    "),
    ("don't validate the program", "valid_bundle", "        && valid_program(&b.1, &b.2, &b.7)\n", ""),
    ("allow an operand that isn't computed yet", "valid_instr", "if op == 1 { return (ins.1 as usize) < i; }", "if op == 1 { return (ins.1 as usize) <= i; }"),
    ("allow an unknown opcode", "valid_instr", "op == 10 || op == 11 || op == 12 || op == 14\n", "op >= 10\n"),
    ("allow class 0", "valid_class", "class > 0 && (class as usize)", "(class as usize)"),
    ("allow a fifth usage", "valid_concept", "c.4 <= 3", "c.4 <= 4"),
    ("allow a chain of parents without an end", "valid_parents", "if class > 0 && !isa(parents, class, class) { return false; }", ""),
    ("accept a row with a missing attribute", "valid_rows", "if n.4 != 0 && n.4 != 2 { return false; }", "if n.4 == 3 { return false; }"),
    # Input and output
    ("accept input without the magic number", "read_bundle", "    if magic != 1297499185 { return None; }\n", ""),
    ("hide the number of failures", "put_summary", "    out = put_number(out, tally(cs, 0));\n", "    out = put_number(out, 0);\n"),
    ("let a claim end its line", "put_text", "if c >= 32 && c <= 126 && c != 92 {", "if c <= 126 && c != 92 {"),
    ("exit with success for input that can't be judged", "run", "None => (Vec::new(), 2),", "None => (Vec::new(), 0),"),
]


# ---- Proofs

class Workspace:
    """The runfiles of a proof trial: links to built crates and a copy of the two crates under test."""

    def __init__(self, build: Path, root: Path):
        self.root, self.work = root, root / "_main"
        self.work.mkdir(parents=True)
        for item in (build / "wherevm/wherevm.dev.runfiles").iterdir():
            if item.is_dir() and item.name != "_main":
                (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
        for item in build.iterdir():
            if item.is_dir() and item.name not in ("external", "mvdvm", "mvdcli"):
                (self.work / item.name).symlink_to(item.resolve(), target_is_directory=True)
        for name in ("mvdvm", "mvdcli"):
            shutil.copytree(ROOT / name, self.work / name)
        script = (build / "wherevm/wherevm.dev").read_text(encoding="utf-8")
        words = shlex.split(next(line for line in script.splitlines() if " theorem " in line))
        pairs = [(a, b) for a, b in zip(words, words[1:]) if a.startswith("--")]
        self.logic = [w for p in pairs if p[0] in ("--logic", "--logic-hashes", "--checked-logic") for w in p]
        self.library = [w for p in pairs if p[0] == "--contracts" and p[1].startswith("../") for w in p]
        self.records = [w for p in pairs if p[0] == "--records" for w in p]

    def rattle(self, *words: str, threads: int) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["../rattle+/rattle", words[0], "--threads", str(threads), *words[1:]], cwd=self.work,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)

    def interfaces(self, deps) -> list[str]:
        return [w for n in (f"{STDLIB}/core/core", *deps, f"{STDLIB}/std/std") for w in ("--interface", f"{n}.rti")]

    def contracts(self, deps) -> list[str]:
        return self.library + [w for d in deps for w in ("--contracts", f"{d}.contracts")]

    def antt(self, crate: str, folder: str, option: str) -> list[str]:
        return [w for p in sorted((self.work / crate / folder).glob("*.antt"))
                for w in (option, f"{p.name}={p.relative_to(self.work)}")]

    def trial(self, crate: str, source: str, deps, records, threads: int, *extra) -> subprocess.CompletedProcess[str]:
        # No option allows an axiom.
        return self.rattle("theorem", "--untracked", "--trial", "--output", str(self.root / f"{crate}.theorem"),
                           "--crate-name", crate, *self.logic, *self.interfaces(deps), *self.contracts(deps), *records,
                           *self.antt(crate, "specs", "--spec"), *self.antt(crate, "proofs", "--antt"),
                           *extra, source, threads=threads)

    def library_trial(self, threads: int, *extra: str) -> subprocess.CompletedProcess[str]:
        return self.trial("mvdvm", "mvdvm/src/lib.rt", DEPS, self.records, threads, *extra)

    def export(self, threads: int) -> None:
        """Write what the proof of mvdcli reads of mvdvm."""
        source = "mvdvm/src/lib.rt"
        for step in (["interface", "--crate-name", "mvdvm", *self.interfaces(DEPS), "--output", "mvdvm/mvdvm.rti", source],
                     ["contracts", "--untracked", "--crate-name", "mvdvm", *self.logic, *self.interfaces(DEPS),
                      *self.contracts(DEPS), *self.antt("mvdvm", "specs", "--antt"),
                      "--output", "mvdvm/mvdvm.contracts", source]):
            result = self.rattle(*step, threads=threads)
            assert result.returncode == 0, result.stdout[:4000]


def check_sources() -> None:
    """No source or proof names a way around its proof."""
    for crate in ("mvdvm", "mvdcli"):
        for path in sorted((ROOT / crate).rglob("*")):
            if path.suffix in (".rt", ".antt", ".bazel"):
                words = re.sub(r"//.*|--.*|^from .*", "", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
                found = re.findall(r"\b(axioms?|postulate|sorry|unsafe|assume|admit|unproved|proved)\b", words)
                assert not found, (path, found)


# What the prover says when an answer in proofs/ doesn't prove the goal of a changed function.
UNPROVED = ("`grind` found no proof", "`grind` stopped at its own limit", "`omega`: the goal does not follow",
            "found no value for it at which it proves the later fields")


def control(work: Workspace, index: int, threads: int) -> str:
    name, function, before, after = CONTROLS[index]
    original = (ROOT / "mvdvm/src/lib.rt").read_text(encoding="utf-8")
    assert original.count(before) == 1, f"{name}: expected one mutation site, found {original.count(before)}"
    (work.work / "mvdvm/src/lib.rt").write_text(original.replace(before, after), encoding="utf-8")
    result = work.library_trial(threads, "--only", function, "--no-callees")
    found = []
    errors = re.split(r"^(?=error: )", result.stdout, flags=re.MULTILINE)[1:]
    assert result.returncode == 1 and errors, f"{name}: not rejected\n{result.stdout[:3000]}"
    for error in errors:
        # A syntax or type error in the source, or a missing name, would show nothing about the contracts.
        reason = f"{name}: rejected for another reason\n{error[:3000]}"
        if error.startswith(f"error: `{function}` has goals that its tactic doesn't prove"):
            goals = re.findall(r"^    goal ([^, ]+)", error, re.MULTILINE)
            assert goals, reason
            found += goals
            continue
        place = re.search(r"--> mvdvm/proofs/(\w+)\.antt:(\d+):", error)
        # An answer that proves another proposition than the goal: the contract asks for one term, the code gives another.
        other = "two types differ only where" in error and "(expected)" in error and "(found)" in error
        assert place and (other or any(text in error for text in UNPROVED)), reason
        lines = (ROOT / f"mvdvm/proofs/{place[1]}.antt").read_text(encoding="utf-8").splitlines()
        owner = next(line for line in reversed(lines[:int(place[2])]) if re.match(r"\w", line))
        assert re.match(rf"(?:\w+ )*{function}\b", owner), reason
        found.append(f"proofs/{place[1]}.antt:{place[2]}")
    return f"  rejected in {function} ({', '.join(dict.fromkeys(found))}): {name}"


def client(base: Workspace, threads: int) -> str:
    base.export(threads)
    records = [*base.records, "--records", "mvdvm/mvdvm.contracts.records"]
    result = base.trial("mvdcli", "mvdcli/src/main.rt", ("support/support", "mvdvm/mvdvm"), records, threads)
    assert result.returncode == 0 and not result.stdout.strip(), result.stdout[:4000]
    return "Client trial: mvdcli passes on top of mvdvm's contracts"


def check_proofs(build: Path, root: Path, jobs: int, threads: int, shard: tuple[int, int]) -> None:
    check_sources()
    chosen = range(shard[0] - 1, len(CONTROLS), shard[1])

    def library() -> str:
        result = Workspace(build, root / "baseline").library_trial(2 * threads)
        assert result.returncode == 0 and not result.stdout.strip(), result.stdout[:4000]
        return "Baseline trial: mvdvm passes with 0 open goals, and no axiom is allowed"

    free = Queue()
    for job in range(jobs):
        free.put(Workspace(build, root / f"job-{job}"))

    def run(index: int) -> str:
        work = free.get()
        try:
            return control(work, index, threads)
        finally:
            free.put(work)

    with ThreadPoolExecutor(jobs) as pool:
        first = [pool.submit(library), pool.submit(lambda: client(Workspace(build, root / "client"), threads))] if shard[0] == 1 else []
        tasks = first + [pool.submit(run, i) for i in chosen]
        failures = []
        for task in tasks:
            try:
                print(task.result(), flush=True)
            except AssertionError as error:
                failures.append(str(error))
    assert not failures, "\n\n".join(failures)
    print(f"Negative proof controls: {len(chosen)}/{len(chosen)} rejected on unproved goals (of {len(CONTROLS)} in all)", flush=True)


# ---- The program without proofs

def build_mvdcli(bazel_bin: Path, out: Path) -> Path:
    rattle = (bazel_bin / "wherevm/wherevm.dev.runfiles/rattle+/rattle").resolve()
    std = (bazel_bin / "external/rattle+/library").resolve()
    library = {"core": [], "os": ["core"], "access": ["core"], "global": ["core"], "alloc": ["core", "global"],
               "heap": ["core", "os", "access", "global", "alloc"], "std": ["core", "os", "access", "global", "alloc", "heap"]}

    def deps(crate: str) -> list[str]:
        text = (ROOT / crate / "BUILD.bazel").read_text(encoding="utf-8")
        found = re.search(r"deps\s*=\s*\[([^\]]*)\]", text, re.DOTALL)
        labels = re.findall(r'"([^"]+)"', found[1]) if found else []
        return [x for label in labels for x in (["core", "std"] if label.startswith("@") else [re.split("[/:]", label)[-1]])]

    order: list[str] = []

    def visit(crate: str) -> None:
        for d in deps(crate):
            if d not in library and d not in order: visit(d)
        order.append(crate)

    visit("mvdcli")
    crates = [",".join([f"{n}={(std / n / f'{n}.rti').resolve()}", *ds]) for n, ds in library.items()]
    own = {"mvdvm": ROOT / "mvdvm/src/lib.rt", "mvdcli": ROOT / "mvdcli/src/main.rt"}
    for n in sorted(order, key=own.__contains__):  # Interfaces come before sources.
        crates.append(",".join([f"{n}={own.get(n) or (bazel_bin / n / f'{n}.rti').resolve()}", *deps(n)]))
    result = subprocess.run([str(rattle), "build", "--unproved", "-O3", "--threads", "8", "--crate-name", "mvdcli",
                             "--library-crates", ",".join(library), "--output", str(out), *crates],
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
    assert result.returncode == 0, result.stdout[:4000]
    return out


class Report:
    def __init__(self, raw: bytes):
        lines = raw.decode("ascii").split("\n")
        assert lines.pop() == "", "a report ends with a line feed"
        assert re.fullmatch("HMX*C*S", "".join(line[:1] for line in lines)), lines[:4]
        assert lines[0].startswith("H ") and all(re.fullmatch(r"[XCS]( \d+)+", line) for line in lines[2:])
        self.claim = lines[0][2:]
        self.profile, matched = lines[1][2:].rsplit(" ", 1)
        self.matched = {"0": False, "1": True}[matched]
        numbers = [(line[0], tuple(map(int, line[2:].split()))) for line in lines[2:]]
        self.excluded = [n for kind, n in numbers if kind == "X"]
        self.checks = [n for kind, n in numbers if kind == "C"]
        self.summary = numbers[-1][1]
        verdicts = Counter(v for _, _, v in self.checks)
        assert set(verdicts) <= {0, 1, 2, 3}
        assert self.summary[1:] == (len(self.excluded), len(self.checks), verdicts[0], verdicts[2]), "the summary disagrees"

    def failed(self) -> dict[int, list[int]]:
        found = defaultdict(list)
        for concept, entity, verdict in self.checks:
            if verdict == 0: found[concept].append(entity)
        return dict(found)


def judge(binary: Path, bundle: bytes, model: bytes) -> tuple[int, Report | None]:
    result = subprocess.run([str(binary)], input=bundle + model, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    assert not result.stderr, result.stderr[:1000]
    if result.returncode == 2:
        assert not result.stdout, "no report goes with status 2"
        return 2, None
    report = Report(result.stdout)
    assert result.returncode == int(bool(report.excluded or report.failed())), "the status disagrees with the report"
    return result.returncode, report


# ---- Hand-written models

HEADER = "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(({claim}),'2;1');\nFILE_NAME('','',(''),(''),'','','');\nFILE_SCHEMA(({schema}));\nENDSEC;\nDATA;\n"


def base_model(schema: str) -> dict[int, str]:
    """A project with a building, a storey, a wall with a body, properties, a type and a material."""
    old = schema == "IFC2X3"
    owner = "#90" if old else "$"
    tail = {"IFC2X3": "$", "IFC4": "$,$", "IFC4X3_ADD2": "$,$"}[schema]
    rows = {
        1: f"IFCPROJECT('p',{owner},'Project',$,$,$,$,(#2,#3),#5)",
        2: "IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#7,$)",
        3: "IFCGEOMETRICREPRESENTATIONCONTEXT($,'Plan',2,1.E-5,#7,$)",
        4: "IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.)",
        5: "IFCUNITASSIGNMENT((#4))",
        6: "IFCCARTESIANPOINT((0.,0.,0.))",
        7: "IFCAXIS2PLACEMENT3D(#6,$,$)",
        8: "IFCLOCALPLACEMENT($,#7)",
        10: f"IFCBUILDING('b',{owner},'Building',$,$,#8,$,$,.ELEMENT.,$,$,$)",
        11: f"IFCBUILDINGSTOREY('s',{owner},'Storey',$,$,#8,$,$,.ELEMENT.,0.)",
        12: f"IFCRELAGGREGATES('ra',{owner},$,$,#1,(#10))",
        13: f"IFCRELAGGREGATES('rb',{owner},$,$,#10,(#11))",
        20: f"IFCWALL('w',{owner},'Wall',$,$,#8,#22,{tail})",
        21: f"IFCRELCONTAINEDINSPATIALSTRUCTURE('rc',{owner},$,$,(#20),#11)",
        22: "IFCPRODUCTDEFINITIONSHAPE($,$,(#23))",
        23: "IFCSHAPEREPRESENTATION(#2,'Body','SweptSolid',(#24))",
        24: "IFCEXTRUDEDAREASOLID(#25,#7,#28,3.)",
        25: "IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,#26)",
        26: "IFCPOLYLINE((#6,#27,#6))",
        27: "IFCCARTESIANPOINT((1.,0.,0.))",
        28: "IFCDIRECTION((0.,0.,1.))",
        30: f"IFCPROPERTYSET('ps',{owner},'Pset_WallCommon',$,(#31))",
        31: "IFCPROPERTYSINGLEVALUE('IsExternal',$,IFCBOOLEAN(.T.),$)",
        32: f"IFCRELDEFINESBYPROPERTIES('rp',{owner},$,$,(#20),#30)",
        33: f"IFCELEMENTQUANTITY('q',{owner},'Qto_WallBaseQuantities',$,$,(#34))",
        34: "IFCQUANTITYLENGTH('Length',$,$,1.)" if old else "IFCQUANTITYLENGTH('Length',$,$,1.,$)",
        35: f"IFCRELDEFINESBYPROPERTIES('rq',{owner},$,$,(#20),#33)",
        40: f"IFCWALLTYPE('t',{owner},'Type',$,$,$,$,$,$,.STANDARD.)",
        41: f"IFCRELDEFINESBYTYPE('rt',{owner},$,$,(#20),#40)",
        42: "IFCMATERIAL('Concrete')" if old else "IFCMATERIAL('Concrete',$,$)",
        43: f"IFCRELASSOCIATESMATERIAL('rm',{owner},$,$,(#20),#42)",
    }
    if old:
        rows |= {90: "IFCOWNERHISTORY(#91,#94,$,.ADDED.,$,$,$,0)", 91: "IFCPERSONANDORGANIZATION(#92,#93,$)",
                 92: "IFCPERSON($,'x',$,$,$,$,$,$)", 93: "IFCORGANIZATION($,'x',$,$,$)", 94: "IFCAPPLICATION(#93,'1','x','x')"}
    return rows


def alignment_rows() -> dict[int, str]:
    return {
        50: "IFCBRIDGE('br',$,'Bridge',$,$,#8,$,$,.ELEMENT.,$)",
        51: "IFCBRIDGEPART('bp',$,'Deck',$,$,#8,$,$,.ELEMENT.,.LONGITUDINAL.,$)",
        52: "IFCRELAGGREGATES('r1',$,$,$,#50,(#51))",
        53: "IFCRELAGGREGATES('r2',$,$,$,#1,(#50,#54))",
        54: "IFCALIGNMENT('al',$,'Axis',$,$,#8,$,$)",
        55: "IFCRELNESTS('r3',$,$,$,#54,(#56))",
        56: "IFCALIGNMENTHORIZONTAL('ah',$,$,$,$,#8,$)",
        57: "IFCRELNESTS('r4',$,$,$,#56,(#58))",
        58: "IFCALIGNMENTSEGMENT('as',$,$,$,$,#8,$,#59)",
        59: "IFCALIGNMENTHORIZONTALSEGMENT($,$,#60,0.,0.,0.,1.,$,.LINE.)",
        60: "IFCCARTESIANPOINT((0.,0.))",
    }


SHAPE = "IFCPRODUCTDEFINITIONSHAPE($,$,(#23))"


def hvac_rows(old: bool) -> dict[int, str]:
    """A duct with two ports that feeds an air terminal with one, in an air conditioning system."""
    o = "#90" if old else "$"
    duct, terminal = ("FLOWSEGMENT", "FLOWTERMINAL") if old else ("DUCTSEGMENT", "AIRTERMINAL")
    kind, port = ("", "") if old else (",$", ",.DUCT.,.AIRCONDITIONING.")
    rows = {
        100: f"IFCSYSTEM('sy',{o},'Supply air',$,$)" if old else "IFCDISTRIBUTIONSYSTEM('sy',$,'Supply air',$,$,$,.AIRCONDITIONING.)",
        101: f"IFCRELASSIGNSTOGROUP('g1',{o},$,$,(#110,#111),$,#100)",
        110: f"IFC{duct}('d1',{o},'Duct',$,$,#8,#112,'D-1'{kind})",
        111: f"IFC{terminal}('d2',{o},'Terminal',$,$,#8,#113,'T-1'{kind})",
        112: SHAPE, 113: SHAPE,
        114: f"IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',{o},$,$,(#110,#111),#11)",
        115: f"IFCDUCTSEGMENTTYPE('t1',{o},'Duct type',$,$,$,$,$,$,.RIGIDSEGMENT.)",
        116: f"IFCAIRTERMINALTYPE('t2',{o},'Terminal type',$,$,$,$,$,$,.DIFFUSER.)",
        117: f"IFCRELDEFINESBYTYPE('r1',{o},$,$,(#110),#115)",
        118: f"IFCRELDEFINESBYTYPE('r2',{o},$,$,(#111),#116)",
        119: f"IFCPROPERTYSET('s1',{o},'Pset_DuctSegmentTypeCommon',$,(#31))",
        120: f"IFCRELDEFINESBYPROPERTIES('r3',{o},$,$,(#110,#111),#119)",
        130: f"IFCDISTRIBUTIONPORT('p1',{o},'In',$,$,#8,$,.SINK.{port})",
        131: f"IFCDISTRIBUTIONPORT('p2',{o},'Out',$,$,#8,$,.SOURCE.{port})",
        132: f"IFCDISTRIBUTIONPORT('p3',{o},'In',$,$,#8,$,.SINK.{port})",
        133: f"IFCRELCONNECTSPORTS('k1',{o},$,$,#131,#132,$)",
    }
    if old:
        return rows | {134 + i: f"IFCRELCONNECTSPORTTOELEMENT('n{i}',{o},$,$,#{a},#{b})" for i, (a, b) in enumerate(((130, 110), (131, 110), (132, 111)))}
    return rows | {
        134: "IFCRELNESTS('n1',$,$,$,#110,(#130,#131))", 135: "IFCRELNESTS('n2',$,$,$,#111,(#132))",
        102: "IFCBUILDINGSYSTEM('bs',$,'Facade',$,$,.OUTERSHELL.,$)", 103: "IFCRELASSIGNSTOGROUP('g2',$,$,$,(#20),$,#102)",
    }


STRUCT_CLASSES = {"BEAM": "$", "COLUMN": "$", "SLAB": "$", "FOOTING": "$", "PILE": "$,$", "MEMBER": "$", "PLATE": "$",
                  "REINFORCINGBAR": "$,$,$,$,$,$", "REINFORCINGMESH": "$,$,$,$,$,$,$,$,$,$"}


def structural_rows() -> dict[int, str]:
    """One member of each class: #100 to #108, with its property set 30 further and the relation to that 60 further."""
    sets = {"REINFORCINGBAR": "ReinforcingBar", "REINFORCINGMESH": "ReinforcingMesh"}
    rows = {100 + i: f"IFC{c}('m{i}',$,'{c}',$,$,#8,#22,$,{tail})" for i, (c, tail) in enumerate(STRUCT_CLASSES.items())}
    rows |= {130 + i: f"IFCPROPERTYSET('q{i}',$,'Pset_{sets.get(c, c.capitalize())}Common',$,(#191))" for i, c in enumerate(STRUCT_CLASSES)}
    rows |= {160 + i: f"IFCRELDEFINESBYPROPERTIES('r{i}',$,$,$,(#{100 + i}),#{130 + i})" for i in range(len(STRUCT_CLASSES))}
    members = ",".join(f"#{100 + i}" for i in range(len(STRUCT_CLASSES)))
    return rows | {
        190: f"IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,({members}),#11)",
        191: "IFCPROPERTYSINGLEVALUE('LoadBearing',$,IFCBOOLEAN(.T.),$)",
        192: "IFCBEAMTYPE('t1',$,'Type',$,$,$,$,$,$,.BEAM.)",
        193: f"IFCRELDEFINESBYTYPE('r9',$,$,$,({members}),#192)",
        194: "IFCMATERIALPROFILESET('Set',$,(#195),$)", 195: "IFCMATERIALPROFILE('P',$,#42,#25,$,$)",
        196: "IFCRELASSOCIATESMATERIAL('a1',$,$,$,(#100,#101),#194)",
        197: "IFCMATERIALCONSTITUENTSET('Set',$,(#198))", 198: "IFCMATERIALCONSTITUENT('C',$,#42,$,$)",
        # The others take the material of their type.
        199: "IFCRELASSOCIATESMATERIAL('a2',$,$,$,(#192),#197)",
    }


def analysis_rows() -> dict[int, str]:
    return {
        100: "IFCSTRUCTURALANALYSISMODEL('sm',$,'Frame',$,$,.LOADING_3D.,$,(#120),$,#8)",
        101: "IFCRELASSIGNSTOGROUP('g1',$,$,$,(#110,#111,#112),$,#100)",
        110: "IFCSTRUCTURALCURVEMEMBER('cm',$,'Beam',$,$,#8,#115,.RIGID_JOINED_MEMBER.,#28)",
        111: "IFCSTRUCTURALSURFACEMEMBER('su',$,'Plate',$,$,#8,#115,.SHELL.,0.2)",
        112: "IFCSTRUCTURALPOINTCONNECTION('pc',$,'Support',$,$,#8,#115,$,$)",
        113: "IFCRELCONNECTSSTRUCTURALMEMBER('k1',$,$,$,#110,#112,$,$,$,$)",
        114: "IFCRELCONNECTSSTRUCTURALMEMBER('k2',$,$,$,#111,#112,$,$,$,$)",
        115: "IFCPRODUCTDEFINITIONSHAPE($,$,(#116))", 116: "IFCTOPOLOGYREPRESENTATION(#2,'Reference','Vertex',(#117))",
        117: "IFCVERTEXPOINT(#6)",
        120: "IFCSTRUCTURALLOADCASE('lc',$,'Wind',$,$,.LOAD_CASE.,.VARIABLE_Q.,.WIND_W.,$,$,$)",
        121: "IFCSTRUCTURALPOINTACTION('ac',$,'Push',$,$,#8,#115,#122,.GLOBAL_COORDS.,.F.)",
        122: "IFCSTRUCTURALLOADSINGLEFORCE($,1.,$,$,$,$,$)",
        123: "IFCRELASSIGNSTOGROUP('g2',$,$,$,(#121,#124),$,#120)",
        124: "IFCSTRUCTURALLOADGROUP('lg',$,'Part',$,$,.LOAD_GROUP.,.VARIABLE_Q.,.WIND_W.,$,$)",
        125: "IFCRELASSIGNSTOGROUP('g3',$,$,$,(#121),$,#124)",
    }


def architecture_rows() -> dict[int, str]:
    rows = {
        100: "IFCOPENINGELEMENT('o1',$,'Hole',$,$,#8,#22,$,.OPENING.)", 101: "IFCRELVOIDSELEMENT('v1',$,$,$,#20,#100)",
        102: "IFCOPENINGELEMENT('o2',$,'Hole',$,$,#8,#22,$,.OPENING.)", 103: "IFCRELVOIDSELEMENT('v2',$,$,$,#20,#102)",
        104: "IFCDOOR('do',$,'Door',$,$,#8,#22,'D-1',2.,1.,$,$,$)", 105: "IFCRELFILLSELEMENT('f1',$,$,$,#100,#104)",
        106: "IFCWINDOW('wi',$,'Window',$,$,#8,#22,'W-1',1.,1.,$,$,$)", 107: "IFCRELFILLSELEMENT('f2',$,$,$,#102,#106)",
        108: "IFCSPACE('sp',$,'101',$,$,#8,#22,'Office',.ELEMENT.,.INTERNAL.,$)", 109: "IFCRELAGGREGATES('a1',$,$,$,#11,(#108))",
        110: "IFCSTAIR('st',$,'Stair',$,$,#8,$,$,$)", 111: "IFCSTAIRFLIGHT('sf',$,'Flight',$,$,#8,#22,$,$,$,$,$,$)",
        112: "IFCRELAGGREGATES('a2',$,$,$,#110,(#111))",
        113: "IFCRAMP('ra1',$,'Ramp',$,$,#8,$,$,$)", 114: "IFCRAMPFLIGHT('rf',$,'Flight',$,$,#8,#22,$,$)",
        115: "IFCRELAGGREGATES('a3',$,$,$,#113,(#114))",
        116: "IFCROOF('ro',$,'Roof',$,$,#8,#22,$,$)", 117: "IFCCURTAINWALL('cw',$,'Curtain',$,$,#8,#22,$,$)",
    }
    return rows | {118: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#104,#106,#110,#113,#116,#117),#11)"}


def boundary_rows() -> dict[int, str]:
    return {
        100: "IFCSPACE('sp',$,'101',$,$,#8,#22,'Office',.ELEMENT.,.INTERNAL.,$)", 101: "IFCRELAGGREGATES('a1',$,$,$,#11,(#100))",
        102: "IFCRELSPACEBOUNDARY2NDLEVEL('b1',$,'2ndLevel','2a',#100,#20,#104,.PHYSICAL.,.EXTERNAL.,$,$)",
        103: "IFCRELSPACEBOUNDARY('b2',$,'2ndLevel','2a',#100,#106,#104,.VIRTUAL.,.INTERNAL.)",
        104: "IFCCONNECTIONSURFACEGEOMETRY(#105,$)", 105: "IFCCURVEBOUNDEDPLANE(#107,#26,())",
        106: "IFCVIRTUALELEMENT('ve',$,'Gap',$,$,#8,$,$)", 107: "IFCPLANE(#7)",
        108: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#106),#11)",
        110: "IFCZONE('zo',$,'Zone 1',$,$,$)", 111: "IFCRELASSIGNSTOGROUP('g1',$,$,$,(#100),$,#110)",
    }


def quantity_rows() -> dict[int, str]:
    return {
        33: "IFCELEMENTQUANTITY('q',$,'Qto_WallBaseQuantities',$,'BaseQuantities',(#34,#100,#101,#102,#103,#104))",
        100: "IFCQUANTITYAREA('Area',$,$,1.,$)", 101: "IFCQUANTITYVOLUME('Volume',$,$,1.,$)",
        102: "IFCQUANTITYWEIGHT('Weight',$,$,1.,$)", 103: "IFCQUANTITYCOUNT('Count',$,$,1.,$)",
        104: "IFCPHYSICALCOMPLEXQUANTITY('Layer',$,(#34),'layer',$,$)",
        110: "IFCDUCTSEGMENT('d1',$,'Duct',$,$,#8,#22,$,$)", 111: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#110),#11)",
        # Quantities of the type
        112: "IFCELEMENTQUANTITY('q2',$,'Qto_DuctSegmentBaseQuantities',$,'BaseQuantities',(#34))",
        113: "IFCDUCTSEGMENTTYPE('t1',$,'Duct type',$,$,(#112),$,$,$,.RIGIDSEGMENT.)", 114: "IFCRELDEFINESBYTYPE('r1',$,$,$,(#110),#113)",
    }


def handover_rows() -> dict[int, str]:
    return {
        12: "IFCRELAGGREGATES('ra',$,$,$,#1,(#100))", 100: "IFCSITE('si',$,'Site',$,$,#8,$,$,.ELEMENT.,$,$,$,$,$)",
        101: "IFCRELAGGREGATES('rs',$,$,$,#100,(#10))",
        102: "IFCSPACE('sp',$,'101',$,$,#8,#22,'Office',.ELEMENT.,.INTERNAL.,$)", 103: "IFCRELAGGREGATES('a1',$,$,$,#11,(#102))",
        104: "IFCZONE('zo',$,'Zone 1',$,$,$)", 105: "IFCRELASSIGNSTOGROUP('g1',$,$,$,(#102),$,#104)",
        106: "IFCSYSTEM('sy',$,'Heating',$,$)", 107: "IFCRELASSIGNSTOGROUP('g2',$,$,$,(#112),$,#106)",
        108: "IFCCLASSIFICATION($,$,$,'Uniclass',$,$,$)", 109: "IFCCLASSIFICATIONREFERENCE($,'Pr_60','Services',#108,$,$)",
        110: "IFCRELASSOCIATESCLASSIFICATION('k1',$,$,$,(#112),#109)",
        111: "IFCRELASSOCIATESCLASSIFICATION('k2',$,$,$,(#1),#108)",
        112: "IFCBOILER('bo',$,'Boiler',$,$,#8,#22,'B-1',$)", 113: "IFCFURNITURE('fu',$,'Desk',$,$,#8,#22,'F-1',$)",
        114: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#112,#113),#102)",
        115: "IFCBOILERTYPE('t1',$,'Boiler type',$,$,$,$,$,$,.WATER.)", 116: "IFCRELDEFINESBYTYPE('r1',$,$,$,(#112),#115)",
    }


def infrastructure_rows() -> dict[int, str]:
    return alignment_rows() | {
        55: "IFCRELNESTS('r3',$,$,$,#54,(#56,#110))",
        100: "IFCPROJECTEDCRS('EPSG:2056',$,$,$,$,$,$)", 101: "IFCMAPCONVERSION(#2,#100,1.,2.,3.,$,$,$)",
        110: "IFCALIGNMENTVERTICAL('av',$,$,$,$,#8,$)", 111: "IFCRELNESTS('r5',$,$,$,#110,(#112))",
        112: "IFCALIGNMENTSEGMENT('a2',$,$,$,$,#8,$,#113)",
        113: "IFCALIGNMENTVERTICALSEGMENT($,$,0.,1.,0.,0.,0.,$,.CONSTANTGRADIENT.)",
        114: "IFCREFERENT('re',$,'0+000',$,$,#116,$,.STATION.)", 115: "IFCRELNESTS('r6',$,$,$,#54,(#114))",
        116: "IFCLINEARPLACEMENT($,#117,$)", 117: "IFCAXIS2PLACEMENTLINEAR(#118,$,$)",
        118: "IFCPOINTBYDISTANCEEXPRESSION(IFCLENGTHMEASURE(0.),$,$,$,#26)",
    }


# What a valid model of each discipline adds to the common one. Every discipline concept passes somewhere in it.
DISCIPLINES = {
    "IFC4_RV_1_2_MEP": hvac_rows(False), "IFC2X3_CV_2_0_MEP": hvac_rows(True), "IFC4_RV_1_2_STRUCT": structural_rows(),
    "IFC4_SAV": analysis_rows(), "IFC4_RV_1_2_ARCH": architecture_rows(), "IFC4_SPACE_BOUNDARY": boundary_rows(),
    "IFC4_QTO": quantity_rows(), "IFC4_FM_HANDOVER": handover_rows(), "IFC4X3_INFRA": infrastructure_rows(),
}


def write(rows: dict[int, str], schema: str, claim: str) -> bytes:
    data = "".join(f"#{i}={row};\n" for i, row in rows.items() if row)
    return (HEADER.format(claim=claim, schema=f"'{schema}'") + data + "ENDSEC;\nEND-ISO-10303-21;\n").encode("ascii")


RV = "'ViewDefinition [ReferenceView_V1.2]'"
# (profile, name, changed rows, excluded instances, failed concepts with their instances)
CASES = [
    ("IFC4_RV_1_2", "claims RV 1.2 but clips a body with a half space",
     {23: "IFCSHAPEREPRESENTATION(#2,'Body','Clipping',(#70))", 70: "IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#24,#71)",
      71: "IFCHALFSPACESOLID(#72,.F.)", 72: "IFCPLANE(#7)"}, {70, 71}, {43: [23]}),
    ("IFC4_RV_1_2", "Boolean result", {70: "IFCBOOLEANRESULT(.UNION.,#24,#24)"}, {70}, {}),
    ("IFC4_RV_1_2", "CSG solid of a block", {70: "IFCCSGSOLID(#71)", 71: "IFCBLOCK(#7,1.,1.,1.)"}, {70, 71}, {}),
    ("IFC4_RV_1_2", "advanced Brep", {70: "IFCADVANCEDBREP(#71)", 71: "IFCCLOSEDSHELL(())"}, {70}, {}),
    ("IFC4_RV_1_2", "surface curve swept solid", {70: "IFCSURFACECURVESWEPTAREASOLID(#25,#7,#26,0.,1.,#72)", 72: "IFCPLANE(#7)"}, {70}, {}),
    ("IFC4_RV_1_2", "standard case of a wall", {20: "IFCWALLSTANDARDCASE('w',$,'Wall',$,$,#8,#22,$,$)"}, {20}, {}),
    ("IFC4_RV_1_2", "no project", {1: "", 12: "", 10: "", 13: "", 11: "", 21: "", 20: "", 32: "", 35: "", 41: "", 43: ""}, set(), {10: [0]}),
    ("IFC4_RV_1_2", "two projects", {70: "IFCPROJECT('p2',$,'Project',$,$,$,$,(#2),#5)", 71: "IFCRELAGGREGATES('rz',$,$,$,#70,(#10))"},
     set(), {10: [0]}),
    ("IFC4_RV_1_2", "no units", {5: "IFCUNITASSIGNMENT(())"}, set(), {11: [1]}),
    ("IFC4_RV_1_2", "context only of the type `model`", {2: "IFCGEOMETRICREPRESENTATIONCONTEXT($,'model',3,1.E-5,#7,$)"}, set(), {12: [1]}),
    ("IFC4_RV_1_2", "context in two dimensions", {2: "IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',2,1.E-5,#7,$)"}, set(), {12: [1]}),
    ("IFC4_RV_1_2", "building not below the project", {12: ""}, set(), {13: [1], 21: [10]}),
    ("IFC4_RV_1_2", "wall in no storey", {21: ""}, set(), {20: [20]}),
    ("IFC4_RV_1_2", "wall as part of an assembly", {21: "IFCRELCONTAINEDINSPATIALSTRUCTURE('rc',$,$,$,(#70),#11)",
     70: "IFCELEMENTASSEMBLY('ea',$,$,$,$,#8,$,$,$,$)", 71: "IFCRELAGGREGATES('rz',$,$,$,#70,(#20))"}, set(), {}),
    ("IFC4_RV_1_2", "flight contained beside its ramp", {21: "IFCRELCONTAINEDINSPATIALSTRUCTURE('rc',$,$,$,(#20,#70,#71),#11)",
     70: "IFCRAMP('r',$,$,$,$,#8,$,$,$)", 71: "IFCRAMPFLIGHT('f',$,$,$,$,#8,$,$,$)", 72: "IFCRELAGGREGATES('rz',$,$,$,#70,(#71))"},
     set(), {22: [71]}),
    ("IFC4_RV_1_2", "top building placed relative to something",
     {10: "IFCBUILDING('b',$,'Building',$,$,#70,$,$,.ELEMENT.,$,$,$)", 70: "IFCLOCALPLACEMENT(#8,#7)"}, set(), {23: [10]}),
    ("IFC4_RV_1_2", "property set without a name", {30: "IFCPROPERTYSET('ps',$,'',$,(#31))"}, set(), {30: [30]}),
    ("IFC4_RV_1_2", "property set without properties", {30: "IFCPROPERTYSET('ps',$,'Pset',$,())"}, set(), {30: [30]}),
    ("IFC4_RV_1_2", "quantity set without quantities", {33: "IFCELEMENTQUANTITY('q',$,'Qto',$,$,())"}, set(), {31: [33]}),
    ("IFC4_RV_1_2", "shape without a placement", {20: "IFCWALL('w',$,'Wall',$,$,$,#22,$,$)"}, set(), {40: [20]}),
    ("IFC4_RV_1_2", "grid placement", {20: "IFCWALL('w',$,'Wall',$,$,#70,#22,$,$)", 70: "IFCGRIDPLACEMENT(#71,$)",
     71: "IFCVIRTUALGRIDINTERSECTION((),(0.))"}, set(), {41: [20]}),
    ("IFC4_RV_1_2", "representation without an identifier", {23: "IFCSHAPEREPRESENTATION(#2,$,'SweptSolid',(#24))"}, set(), {42: [23]}),
    ("IFC4_RV_1_2", "wall without a type and a material", {41: "", 43: ""}, set(), {}),
    ("IFC4_RV_1_2", "type and material without names", {40: "IFCWALLTYPE('t',$,$,$,$,$,$,$,$,.STANDARD.)", 42: "IFCMATERIAL('',$,$)"},
     set(), {51: [40], 61: [42]}),
    ("IFC4_DTV_1_1", "clips a body with a half space",
     {23: "IFCSHAPEREPRESENTATION(#2,'Body','Clipping',(#70))", 70: "IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#24,#71)",
      71: "IFCHALFSPACESOLID(#72,.F.)", 72: "IFCPLANE(#7)"}, set(), {}),
    ("IFC4_DTV_1_1", "wall in no storey", {21: ""}, set(), {20: [20]}),
    ("IFC4_DTV_1_1", "layer set without layers", {70: "IFCMATERIALLAYERSET((),'Set',$)"}, set(), {62: [70]}),
    ("IFC4X3_RV", "Boolean clipping", {70: "IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#24,#71)", 71: "IFCHALFSPACESOLID(#72,.F.)",
     72: "IFCPLANE(#7)"}, {70, 71}, {}),
    ("IFC4X3_RV", "bridge below nothing", {53: "IFCRELAGGREGATES('r2',$,$,$,#1,(#54))"}, set(), {21: [50], 70: [50]}),
    ("IFC4X3_RV", "alignment without a horizontal layout", {55: ""}, set(), {81: [54], 82: [56]}),
    ("IFC4X3_RV", "horizontal layout without segments", {57: ""}, set(), {82: [56]}),
    ("IFC4X3_RV", "segment without design parameters", {58: "IFCALIGNMENTSEGMENT('as',$,$,$,$,#8,$,$)"}, set(), {85: [58]}),
    ("IFC4X3_RV", "alignment in a storey only", {53: "IFCRELAGGREGATES('r2',$,$,$,#1,(#50))",
     70: "IFCRELCONTAINEDINSPATIALSTRUCTURE('rd',$,$,$,(#54),#11)"}, set(), {80: [54]}),
    ("IFC2X3_CV_2_0", "wall in no storey", {21: ""}, set(), {20: [20]}),
]

# (what is wrong, changes to the valid model, failed concepts): an empty row is left out.
MEP4, MEP2 = "IFC4_RV_1_2_MEP", "IFC2X3_CV_2_0_MEP"
DISCIPLINE_CASES = {
    MEP4: [
        ("no connection between duct and terminal", {133: ""}, {112: [110, 111]}),
        ("no distribution system", {100: "", 101: ""}, {100: [0]}),
        ("only a general system", {100: "IFCSYSTEM('sy',$,'Supply air',$,$)"}, {100: [0]}),
        ("system without a name", {100: "IFCDISTRIBUTIONSYSTEM('sy',$,'',$,$,$,.HEATING.)"}, {100: [100]}),
        ("system without members", {101: ""}, {101: [100]}),
        ("system without a type", {100: "IFCDISTRIBUTIONSYSTEM('sy',$,'S',$,$,$,$)"}, {102: [100]}),
        ("system of the type NOTDEFINED", {100: "IFCDISTRIBUTIONSYSTEM('sy',$,'S',$,$,$,.NOTDEFINED.)"}, {102: [100]}),
        ("system of a type that IFC4 doesn't have", {100: "IFCDISTRIBUTIONSYSTEM('sy',$,'S',$,$,$,.DOMESTICWATER.)"}, {102: [100]}),
        ("system of the type USERDEFINED without a text", {100: "IFCDISTRIBUTIONSYSTEM('sy',$,'S',$,$,$,.USERDEFINED.)"}, {102: [100]}),
        ("system of the type USERDEFINED with a text", {100: "IFCDISTRIBUTIONSYSTEM('sy',$,'S',$,'Slurry',$,.USERDEFINED.)"}, {}),
        *[(f"system of the type {t}", {100: f"IFCDISTRIBUTIONSYSTEM('sy',$,'S',$,$,$,.{t}.)"}, {}) for t in
          ("HEATING", "VENTILATION", "DOMESTICCOLDWATER", "DRAINAGE", "ELECTRICAL", "FIREPROTECTION")],
        ("building system without a name, members or a type", {102: "IFCBUILDINGSYSTEM('bs',$,$,$,$,$,$)", 103: ""},
         {103: [102], 104: [102], 105: [102]}),
        ("port nested in nothing", {135: ""}, {110: [132]}),
        ("port only attached the way of IFC2X3", {135: "IFCRELCONNECTSPORTTOELEMENT('n2',$,$,$,#132,#111)"}, {110: [132]}),
        ("port without a flow direction", {130: "IFCDISTRIBUTIONPORT('p1',$,'In',$,$,#8,$,$,.DUCT.,$)"}, {111: [130]}),
        ("port with the flow direction NOTDEFINED", {130: "IFCDISTRIBUTIONPORT('p1',$,'In',$,$,#8,$,.NOTDEFINED.,.DUCT.,$)"}, {111: [130]}),
        ("connection with one end", {133: "IFCRELCONNECTSPORTS('k1',$,$,$,#131,$,$)"}, {112: [110, 111], 114: [133]}),
        ("duct without a placement", {110: "IFCDUCTSEGMENT('d1',$,'Duct',$,$,$,#112,'D-1',$)"}, {40: [110], 120: [110]}),
        ("duct without a shape", {110: "IFCDUCTSEGMENT('d1',$,'Duct',$,$,#8,$,'D-1',$)"}, {120: [110]}),
        ("duct without a type", {117: ""}, {121: [110], 122: [110]}),
        ("duct that states its own type", {117: "", 110: "IFCDUCTSEGMENT('d1',$,'Duct',$,$,#8,#112,'D-1',.RIGIDSEGMENT.)"}, {121: [110]}),
        ("type NOTDEFINED", {115: "IFCDUCTSEGMENTTYPE('t1',$,'Duct type',$,$,$,$,$,$,.NOTDEFINED.)"}, {122: [110]}),
        ("type NOTDEFINED, stated by the duct", {115: "IFCDUCTSEGMENTTYPE('t1',$,'Duct type',$,$,$,$,$,$,.NOTDEFINED.)",
         110: "IFCDUCTSEGMENT('d1',$,'Duct',$,$,#8,#112,'D-1',.RIGIDSEGMENT.)"}, {}),
        ("duct without properties", {120: "IFCRELDEFINESBYPROPERTIES('r3',$,$,$,(#111),#119)"}, {123: [110]}),
        ("empty property set", {119: "IFCPROPERTYSET('s1',$,'Pset_DuctSegmentTypeCommon',$,())"}, {30: [119], 123: [110, 111]}),
        ("duct in no storey", {114: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#111),#11)"}, {20: [110]}),
    ],
    MEP2: [
        ("port attached to nothing", {136: ""}, {110: [132]}),
        ("port only nested, the way of IFC4", {136: "IFCRELNESTS('n2',#90,$,$,#111,(#132))"}, {110: [132]}),
        ("no connection between duct and terminal", {133: ""}, {112: [110, 111]}),
        ("no system", {100: "", 101: ""}, {100: [0]}),
        ("only an analysis model", {100: "IFCSTRUCTURALANALYSISMODEL('sy',#90,'S',$,$,.LOADING_3D.,$,$,$)"}, {100: [0]}),
        ("system without members", {101: ""}, {101: [100]}),
        ("port without a flow direction", {130: "IFCDISTRIBUTIONPORT('p1',#90,'In',$,$,#8,$,$)"}, {111: [130]}),
        ("connection with one end", {133: "IFCRELCONNECTSPORTS('k1',#90,$,$,#131,$,$)"}, {112: [110, 111], 114: [133]}),
        ("duct without a shape", {110: "IFCFLOWSEGMENT('d1',#90,'Duct',$,$,#8,$,'D-1')"}, {120: [110]}),
        ("duct without a type", {117: ""}, {121: [110], 122: [110]}),
        ("type NOTDEFINED", {115: "IFCDUCTSEGMENTTYPE('t1',#90,'Duct type',$,$,$,$,$,$,.NOTDEFINED.)"}, {122: [110]}),
        ("duct and terminal without properties", {120: ""}, {123: [110, 111]}),
        ("duct in no storey", {114: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',#90,$,$,(#111),#11)"}, {20: [110]}),
    ],
    "IFC4_RV_1_2_STRUCT": [
        ("no structural member", {**{i: "" for i in (*range(100, 109), *range(160, 169), 190, 193, 196)},
         20: "IFCBUILDINGELEMENTPROXY('w',$,'X',$,$,#8,#22,$,$)"}, {200: [0]}),
        ("beam without a shape", {100: "IFCBEAM('m0',$,'Beam',$,$,#8,$,$,$)"}, {200: [100]}),
        ("beam without a material", {196: "IFCRELASSOCIATESMATERIAL('a1',$,$,$,(#101),#194)", 199: ""}, {201: [100, *range(102, 109)]}),
        ("beam with a material list", {196: "IFCRELASSOCIATESMATERIAL('a1',$,$,$,(#100),#200)", 199: "", 200: "IFCMATERIALLIST((#42))"},
         {201: list(range(100, 109))}),
        ("no type", {193: "", 196: "IFCRELASSOCIATESMATERIAL('a1',$,$,$,(" + ",".join(f"#{i}" for i in range(100, 109)) + "),#194)"},
         {202: list(range(100, 109))}),
        ("empty material sets", {194: "IFCMATERIALPROFILESET('Set',$,(),$)", 197: "IFCMATERIALCONSTITUENTSET('Set',$,$)"}, {203: [194], 204: [197]}),
        ("no common property sets", {**{i: "" for i in range(160, 169)}, 32: ""},
         {210: [100], 211: [101], 212: [102], 213: [20], **{210 + i: [99 + i] for i in range(4, 10)}}),
        ("common property set of another class", {130: "IFCPROPERTYSET('q0',$,'Pset_ColumnCommon',$,(#191))"}, {210: [100]}),
        ("empty common property set", {130: "IFCPROPERTYSET('q0',$,'Pset_BeamCommon',$,())"}, {30: [130], 210: [100]}),
    ],
    "IFC4_SAV": [
        ("no analysis model", {100: "", 101: ""}, {300: [0], 310: [110, 111], 334: [120]}),
        ("analysis model without a name and a type", {100: "IFCSTRUCTURALANALYSISMODEL('sm',$,$,$,$,.NOTDEFINED.,$,(#120),$,#8)"}, {300: [100], 302: [100]}),
        ("analysis model without members", {101: "IFCRELASSIGNSTOGROUP('g1',$,$,$,(#112),$,#100)"}, {301: [100], 310: [110, 111]}),
        ("curve member without a placement", {110: "IFCSTRUCTURALCURVEMEMBER('cm',$,'Beam',$,$,$,#115,.CABLE.,#28)"}, {40: [110], 311: [110]}),
        ("surface member without a representation", {111: "IFCSTRUCTURALSURFACEMEMBER('su',$,'Plate',$,$,#8,$,.SHELL.,0.2)"}, {311: [111]}),
        ("curve member without a connection", {113: ""}, {312: [110]}),
        ("connection without a member", {113: "", 114: ""}, {312: [110, 111], 320: [112]}),
        ("load groups without a name, content or a type", {124: "IFCSTRUCTURALLOADGROUP('lg',$,$,$,$,.NOTDEFINED.,.VARIABLE_Q.,.WIND_W.,$,$)",
         125: ""}, {330: [124], 331: [124], 332: [124]}),
        ("load case of another type", {120: "IFCSTRUCTURALLOADCASE('lc',$,'Wind',$,$,.LOAD_GROUP.,.VARIABLE_Q.,.WIND_W.,$,$,$)"}, {333: [120]}),
        ("load case that acts on no model", {100: "IFCSTRUCTURALANALYSISMODEL('sm',$,'Frame',$,$,.LOADING_3D.,$,$,$,#8)"}, {334: [120]}),
    ],
    "IFC4_RV_1_2_ARCH": [
        ("opening that voids nothing", {101: ""}, {400: [100]}),
        ("orphan door", {105: "", 118: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#106,#110,#113,#116,#117),#11)"}, {20: [104], 401: [104]}),
        ("orphan window", {107: "", 118: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#104,#110,#113,#116,#117),#11)"}, {20: [106], 402: [106]}),
        ("contained door without an opening", {105: ""}, {}),
        # The Reference View asks for the containment even if the door fills an opening.
        ("door that only fills its opening", {118: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#106,#110,#113,#116,#117),#11)"}, {20: [104]}),
        ("space below the building", {109: "IFCRELAGGREGATES('a1',$,$,$,#10,(#108))"}, {410: [108]}),
        ("space without a long name", {108: "IFCSPACE('sp',$,'101',$,$,#8,#22,$,.ELEMENT.,.INTERNAL.,$)"}, {411: [108]}),
        ("space without a name", {108: "IFCSPACE('sp',$,'',$,$,#8,#22,'Office',.ELEMENT.,.INTERNAL.,$)"}, {411: [108]}),
        ("stair and ramp without parts", {112: "", 115: "", 118: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#104,#106,#110,#111,#113,#114,#116,#117),#11)"},
         {420: [110], 421: [113], 424: [111], 425: [114]}),
        ("roof and curtain wall without a shape", {116: "IFCROOF('ro',$,'Roof',$,$,#8,$,$,$)", 117: "IFCCURTAINWALL('cw',$,'Curtain',$,$,#8,$,$,$)"},
         {422: [116], 423: [117]}),
    ],
    "IFC4_SPACE_BOUNDARY": [
        ("no space boundary", {102: "", 103: ""}, {500: [0]}),
        ("no connection geometry", {102: "IFCRELSPACEBOUNDARY2NDLEVEL('b1',$,'2ndLevel','2a',#100,#20,$,.PHYSICAL.,.EXTERNAL.,$,$)"}, {503: [102]}),
        ("no space", {102: "IFCRELSPACEBOUNDARY2NDLEVEL('b1',$,'2ndLevel','2a',$,#20,#104,.PHYSICAL.,.EXTERNAL.,$,$)"}, {500: [102]}),
        ("boundary of no kind", {102: "IFCRELSPACEBOUNDARY2NDLEVEL('b1',$,'2ndLevel','2a',#100,#20,#104,.NOTDEFINED.,.NOTDEFINED.,$,$)"},
         {501: [102], 502: [102]}),
        ("physical boundary without an element", {102: "IFCRELSPACEBOUNDARY2NDLEVEL('b1',$,'2ndLevel','2a',#100,$,#104,.PHYSICAL.,.EXTERNAL.,$,$)"},
         {504: [102]}),
        ("physical boundary with a virtual element", {102: "IFCRELSPACEBOUNDARY2NDLEVEL('b1',$,'2ndLevel','2a',#100,#106,#104,.PHYSICAL.,.EXTERNAL.,$,$)"},
         {504: [102]}),
        ("virtual boundary with a wall", {103: "IFCRELSPACEBOUNDARY('b2',$,'2ndLevel','2a',#100,#20,#104,.VIRTUAL.,.INTERNAL.)"}, {505: [103]}),
        ("zone without a name and spaces", {110: "IFCZONE('zo',$,$,$,$,$)", 111: "IFCRELASSIGNSTOGROUP('g1',$,$,$,(#20),$,#110)"}, {510: [110], 511: [110]}),
    ],
    "IFC4_QTO": [
        ("no quantity set", {33: "", 35: "", 104: "", 112: "", 113: "IFCDUCTSEGMENTTYPE('t1',$,'T',$,$,$,$,$,$,.RIGIDSEGMENT.)"},
         {600: [0], 620: [20], 621: [110]}),
        ("empty quantity set", {33: "IFCELEMENTQUANTITY('q',$,'Qto_WallBaseQuantities',$,'BaseQuantities',())"}, {31: [33], 620: [20]}),
        ("quantity set that nothing uses", {35: ""}, {600: [33], 620: [20]}),
        ("quantity without a name", {100: "IFCQUANTITYAREA('',$,$,1.,$)"}, {610: [100]}),
        ("quantity without a value", {103: "IFCQUANTITYCOUNT('Count',$,$,$,$)"}, {610: [103]}),
        ("empty complex quantity", {104: "IFCPHYSICALCOMPLEXQUANTITY('Layer',$,(),'layer',$,$)"}, {611: [104]}),
        ("duct without quantities", {113: "IFCDUCTSEGMENTTYPE('t1',$,'T',$,$,$,$,$,$,.RIGIDSEGMENT.)", 112: ""}, {621: [110]}),
    ],
    "IFC4_FM_HANDOVER": [
        ("no classification", {109: "", 110: "", 111: ""}, {720: [0]}),
        ("classification reference without a code and a name", {109: "IFCCLASSIFICATIONREFERENCE('x',$,'',#108,$,$)"}, {720: [110]}),
        ("boiler without a tag", {112: "IFCBOILER('bo',$,'Boiler',$,$,#8,#22,$,$)"}, {730: [112]}),
        ("desk without a name", {113: "IFCFURNITURE('fu',$,$,$,$,#8,#22,'F-1',$)"}, {730: [113]}),
        ("no space", {102: "", 103: "", 104: "", 105: "", 114: "IFCRELCONTAINEDINSPATIALSTRUCTURE('c1',$,$,$,(#112,#113),#11)"}, {703: [0]}),
        ("space without a long name", {102: "IFCSPACE('sp',$,'101',$,$,#8,#22,$,.ELEMENT.,.INTERNAL.,$)"}, {704: [102]}),
        ("no site", {12: "IFCRELAGGREGATES('ra',$,$,$,#1,(#10))", 100: "", 101: ""}, {700: [0], 701: [10]}),
        ("space below the building", {103: "IFCRELAGGREGATES('a1',$,$,$,#10,(#102))"}, {703: [102]}),
        ("storey below the site", {13: "IFCRELAGGREGATES('rb',$,$,$,#100,(#11))"}, {702: [11]}),
        ("zone and system without a name and members", {104: "IFCZONE('zo',$,$,$,$,$)", 105: "", 106: "IFCSYSTEM('sy',$,$,$,$)", 107: ""},
         {710: [104], 711: [104], 712: [106], 713: [106]}),
        ("type without a name", {115: "IFCBOILERTYPE('t1',$,$,$,$,$,$,$,$,.WATER.)"}, {51: [115]}),
    ],
    "IFC4X3_INFRA": [
        ("no map conversion", {101: ""}, {801: [0]}),
        ("no projected CRS", {100: "", 101: "IFCMAPCONVERSION(#2,$,1.,2.,3.,$,$,$)"}, {800: [0], 801: [101]}),
        ("projected CRS without a name", {100: "IFCPROJECTEDCRS($,$,$,$,$,$,$)"}, {800: [100]}),
        ("map conversion from a CRS", {101: "IFCMAPCONVERSION(#100,#100,1.,2.,3.,$,$,$)"}, {801: [101]}),
        ("no alignment", {i: "" for i in (53, 54, 55, 56, 57, 58, 59, 110, 111, 112, 113, 114, 115)} | {53: "IFCRELAGGREGATES('r2',$,$,$,#1,(#50))"},
         {810: [0]}),
        ("alignment without a name", {54: "IFCALIGNMENT('al',$,$,$,$,#8,$,$)"}, {810: [54]}),
        ("alignment without a horizontal layout", {55: "IFCRELNESTS('r3',$,$,$,#54,(#110))"}, {81: [54], 82: [56]}),
        ("vertical layout without segments", {111: ""}, {83: [110]}),
        ("referent nested in nothing", {115: ""}, {820: [114]}),
        ("linear placement without a distance", {117: "IFCAXIS2PLACEMENTLINEAR(#6,$,$)"}, {830: [116]}),
        ("bridge part below nothing", {52: ""}, {21: [51], 71: [51]}),
    ],
}
# (profile, changes, concept, instance): an optional concept that then doesn't apply, and never fails.
OPTIONAL_CASES = [
    (MEP4, {}, 113, 130), (MEP4, {101: "IFCRELASSIGNSTOGROUP('g1',$,$,$,(#111),$,#100)"}, 124, 110),
    (MEP2, {}, 113, 130), (MEP2, {101: "IFCRELASSIGNSTOGROUP('g1',#90,$,$,(#111),$,#100)"}, 124, 110),
    ("IFC4_RV_1_2_STRUCT", {191: "IFCPROPERTYSINGLEVALUE('LoadBearing',$,IFCBOOLEAN(.F.),$)"}, 220, 100),
    ("IFC4_RV_1_2_ARCH", {105: ""}, 403, 104), ("IFC4_RV_1_2_ARCH", {107: ""}, 404, 106),
    ("IFC4_SPACE_BOUNDARY", {103: "IFCRELSPACEBOUNDARY('b2',$,$,$,#100,#106,#104,.VIRTUAL.,.INTERNAL.)"}, 506, 103),
    ("IFC4_SPACE_BOUNDARY", {100: "IFCSPACE('sp',$,'101',$,$,#8,#22,'O',.ELEMENT.,.INTERNAL.,$)", 101: "IFCRELAGGREGATES('a1',$,$,$,#11,(#100,#120))",
                             120: "IFCSPACE('s2',$,'102',$,$,#8,#22,'O',.ELEMENT.,.INTERNAL.,$)"}, 507, 120),
    ("IFC4_QTO", {112: "IFCELEMENTQUANTITY('q2',$,'Q',$,$,(#34))"}, 601, 112),
    ("IFC4_FM_HANDOVER", {}, 731, 113), ("IFC4X3_INFRA", {55: "IFCRELNESTS('r3',$,$,$,#54,(#56))", 110: "", 111: ""}, 811, 54),
]
SCHEMA_OF = {name: {"IFC2X3_TC1": "IFC2X3", "IFC4_ADD2_TC1": "IFC4", "IFC4X3": "IFC4X3_ADD2"}[p[0]] for name, p in profiles.PROFILES.items()}


def model_of(profile: str, changes: dict[int, str] | None = None, claim: str = RV) -> bytes:
    rows = base_model(SCHEMA_OF[profile])
    if profile == "IFC4X3_RV": rows |= alignment_rows()
    return write(rows | DISCIPLINES.get(profile, {}) | (changes or {}), SCHEMA_OF[profile], claim)


def test_cases(binary: Path, bundles: dict[str, bytes]) -> None:
    for profile in ("IFC4_RV_1_2", "IFC4_DTV_1_1", "IFC4X3_RV", "IFC2X3_CV_2_0"):
        status, report = judge(binary, bundles[profile], model_of(profile))
        assert status == 0 and not report.summary[4], (profile, report and (report.excluded, report.failed()))
    for profile, name, changes, excluded, failed in CASES:
        status, report = judge(binary, bundles[profile], model_of(profile, changes))
        assert report, (profile, name, "refused")
        seen = ({i for i, _ in report.excluded}, report.failed())
        assert status == int(bool(excluded or failed)) and seen == (excluded, failed), (profile, name, seen)
    print(f"Hand-written models: 4 valid ones pass, and {len(CASES)} changes give the expected verdicts")


def test_disciplines(binary: Path, bundles: dict[str, bytes], schemas: Path) -> None:
    """Each discipline concept passes in a valid model, and each mandatory one fails in some broken model."""
    assert len(bundles) == 14
    for profile, bundle in bundles.items():
        # Status 2 without a report would mean that valid_bundle refused the profile.
        assert judge(binary, bundle, model_of(profile))[0] < 2, (profile, "refused")
    print(f"Profiles: mvdvm accepts all {len(bundles)} bundles")
    for profile, cases in DISCIPLINE_CASES.items():
        own = {c[0]: c[4] for c in profiles.build(schemas, profile).concepts if c[0] >= 100}
        status, report = judge(binary, bundles[profile], model_of(profile))
        assert status == 0 and not report.summary[4], (profile, report.excluded, report.failed(), report.summary)
        passed = {c for c, entity, v in report.checks if v == 1 and entity}
        assert set(own) <= passed, (profile, "never applied", set(own) - passed)
        failing = set()
        for name, changes, failed in cases:
            status, report = judge(binary, bundles[profile], model_of(profile, changes))
            assert report, (profile, name, "refused")
            assert not report.excluded and report.failed() == failed and status == bool(failed), (profile, name, report.excluded, report.failed())
            failing |= set(failed)
        mandatory = {c for c, usage in own.items() if usage == profiles.MANDATORY}
        assert mandatory <= failing, (profile, "never failed", mandatory - failing)
        broken = sum(bool(c[2]) for c in cases)
        print(f"  {profile}: the valid model passes, {broken} broken ones fail as expected, {len(cases) - broken} other variants pass; "
              f"{len(mandatory)} mandatory and {len(own) - len(mandatory)} optional concepts of its own")
    for profile, changes, concept, entity in OPTIONAL_CASES:
        status, report = judge(binary, bundles[profile], model_of(profile, changes))
        assert status == 0 and (concept, entity, 3) in report.checks, (profile, concept, report.failed())
    optional = {(name, c[0]) for name in DISCIPLINES for c in profiles.build(schemas, name).concepts if c[0] >= 100 and c[4] == profiles.OPTIONAL}
    assert {(p, c) for p, _, c, _ in OPTIONAL_CASES} == optional
    print(f"  {len(OPTIONAL_CASES)} optional concepts don't fail a model that lacks them")


# (strings of FILE_DESCRIPTION, H line, whether it names IFC4_RV_1_2)
CLAIMS = [
    (RV, "ReferenceView_V1.2", True),
    ("'ViewDefinition[ReferenceView_V1-2]'", "ReferenceView_V1-2", True),
    ("'ViewDefinition   [CoordinationView, ReferenceView_V1.2]'", "CoordinationView, ReferenceView_V1.2", True),
    ("'Comment','x ViewDefinition [ReferenceView_V1.2] y'", "ReferenceView_V1.2", True),
    ("'ViewDefinition [CoordinationView_V2.0]'", "CoordinationView_V2.0", False),
    ("'ViewDefinition [ReferenceView_V1.20]'", "ReferenceView_V1.20", False),
    ("'ViewDefinition []'", "", False),
    ("'ViewDefinition [ReferenceView_V1.2'", "NONE", False),
    ("'ViewDefinition ReferenceView_V1.2'", "NONE", False),
    ("'viewdefinition [ReferenceView_V1.2]'", "NONE", False),
    ("''", "NONE", False),
    ("$", "NONE", False),
    ("'ViewDefinition [NONE]'", r"\;NONE", False),
    ("'ViewDefinition [\\X2\\00E9\\X0\\]'", r"\ 233;", False),
    ("/* 'ViewDefinition [CoordinationView]' */ 'ViewDefinition [ReferenceView_V1.2]'", "ReferenceView_V1.2", True),
    ("'It''s ViewDefinition [ReferenceView_V1.2]'", "ReferenceView_V1.2", True),
]


def test_claims(binary: Path, bundles: dict[str, bytes]) -> None:
    for claim, line, matched in CLAIMS:
        status, report = judge(binary, bundles["IFC4_RV_1_2"], model_of("IFC4_RV_1_2", claim=claim))
        assert (status, report.claim, report.matched) == (0, line, matched), (claim, report.claim, report.matched)
    print(f"Header claims: {len(CLAIMS)} forms are read as expected")


# ---- Every instruction, on programs of its own

def test_opcodes(binary: Path, schemas: Path) -> None:
    """One concept for each wall: the expected truth of every opcode on known attributes."""
    s = profiles.Schema(schemas, "IFC4_ADD2_TC1")
    bad = {20: "IFCWALL('w',$,'\\X2\\00\\X0\\',$,'',#8,#22,$,.SOLIDWALL.)"}
    seen = set()
    for name, make, expected in [
        ("Const 0", lambda g: g.add(0, 0), 0), ("Const 1", lambda g: g.add(0, 1), 1), ("Const 2", lambda g: g.add(0, 2), 2),
        ("Not", lambda g: g.negate(g.add(0, 0)), 1), ("Not of unknown", lambda g: g.negate(g.add(0, 2)), 2),
        ("And", lambda g: g.every(g.add(0, 1), g.add(0, 2)), 2), ("And with false", lambda g: g.every(g.add(0, 0), g.add(0, 2)), 0),
        ("Or", lambda g: g.some(g.add(0, 0), g.add(0, 2)), 2), ("Or with true", lambda g: g.some(g.add(0, 1), g.add(0, 2)), 1),
        ("Implies", lambda g: g.implies(g.add(0, 1), g.add(0, 0)), 0), ("Implies from false", lambda g: g.implies(g.add(0, 0), g.add(0, 2)), 1),
        ("Implies from unknown", lambda g: g.implies(g.add(0, 2), g.add(0, 0)), 2),
        ("FollowAttr", lambda g: g.follow("Wall", "Representation", g.isa("ProductDefinitionShape")), 1),
        ("FollowAttr to nothing", lambda g: g.follow("Wall", "OwnerHistory"), 0),
        ("FollowAttr past the row", lambda g: g.add(5, 30, g.always()), 2),
        ("FollowInverse", lambda g: g.back("RelContainedInSpatialStructure", "RelatedElements"), 1),
        ("FollowInverse of a superclass", lambda g: g.back("RelDefines", "Name"), 0),
        ("FollowInverse without a match", lambda g: g.back("RelNests", "RelatedObjects"), 0),
        ("FilterClass", lambda g: g.isa("Element"), 1), ("FilterClass of another", lambda g: g.isa("Slab"), 0),
        ("Where", lambda g: g.where(g.add(0, 2), g.add(0, 1)), 2), ("Where not", lambda g: g.where(g.add(0, 0), g.add(0, 1)), 0),
        *[(f"CountCmp {op}", lambda g, op=op: g.count(op, 2, g.back("RelDefinesByProperties", "RelatedObjects")), e)
          for op, e in enumerate((1, 1, 1, 0, 0, 0))],
        *[(f"CountCmp {op} of 3", lambda g, op=op: g.count(op, 3, g.back("RelDefinesByProperties", "RelatedObjects")), e)
          for op, e in enumerate((0, 0, 1, 0, 1, 1))],
        ("AttrExists", lambda g: g.given("Wall", "GlobalId"), 1), ("AttrExists of $", lambda g: g.given("Wall", "OwnerHistory"), 0),
        ("AttrExists past the row", lambda g: g.add(10, 30), 2),
        ("AttrStrEq", lambda g: g.text("Wall", "GlobalId", "w"), 1), ("AttrStrEq of another", lambda g: g.text("Wall", "GlobalId", "W"), 0),
        ("AttrStrEq of a broken string", lambda g: g.text("Wall", "Name", "w"), 2),
        ("AttrStrNonEmpty", lambda g: g.named("Wall", "GlobalId"), 1), ("AttrStrNonEmpty of ''", lambda g: g.named("Wall", "ObjectType"), 0),
        ("AttrStrNonEmpty of a broken string", lambda g: g.named("Wall", "Name"), 2),
        ("AttrTypeOf", lambda g: g.refers("Wall", "ObjectPlacement", "ObjectPlacement"), 1),
        ("AttrTypeOf another", lambda g: g.refers("Wall", "ObjectPlacement", "GridPlacement"), 0),
        ("AttrTokenEq", lambda g: g.token("Wall", "PredefinedType", ".SOLIDWALL."), 1),
        ("AttrTokenEq of another", lambda g: g.token("Wall", "PredefinedType", ".solidwall."), 0),
    ]:
        for usage, verdicts in enumerate(((0, 1, 2), (1, 0, 2), (3, 1, 2), (3, 3, 3))):
            p = profiles.Profile("T", s, ["IFC4"], [])
            p.concept(1, name, "Wall", p.program.always(), make(p.program), usage)
            seen |= {i[0] for i in p.program.code}
            _, report = judge(binary, p.encode(), model_of("IFC4_RV_1_2", bad))
            assert report.checks == [(1, 20, verdicts[expected])], (name, usage, report.checks)
        p = profiles.Profile("T", s, ["IFC4"], [])
        p.concept(1, name, "Wall", make(p.program), p.program.always())
        _, report = judge(binary, p.encode(), model_of("IFC4_RV_1_2", bad))
        assert report.checks == [(1, 20, (3, 1, 2)[expected])], (name, "applicability", report.checks)
    assert seen == set(range(15)), seen
    # A closed list of allowed classes
    p = profiles.Profile("T", s, ["IFC4"], [], allowed=["Wall", "Root"])
    _, report = judge(binary, p.encode(), model_of("IFC4_RV_1_2"))
    kept = {i for i, row in base_model("IFC4").items() if re.match(r"IFC(PROJECT|BUILD|REL|WALL|PROPERTYSET|ELEMENTQ)", row)}
    assert {i for i, _ in report.excluded} == set(base_model("IFC4")) - kept
    print("Instructions: all 15 give the expected truth values under all 4 usages, and a list of allowed classes works")


def test_refusals(binary: Path, bundles: dict[str, bytes], schemas: Path) -> None:
    """Broken profiles and models: status 2 and no report."""
    good, model = bundles["IFC4_RV_1_2"], model_of("IFC4_RV_1_2")
    s = profiles.Schema(schemas, "IFC4_ADD2_TC1")
    table, parents, wall, last = s.table(), s.parents(), s.cls("Wall"), len(s.names)

    def bundle(names=("IFC4",), table=table, parents=parents, allowed=(), excluded=(), program=((0, 1, 0, 0, ()),),
               concepts=((1, wall, 0, 0, 0, 0, profiles.UNBOUNDED),)) -> bytes:
        return profiles.encode((names, table, parents, "T", [], allowed, excluded, program, concepts))

    assert judge(binary, bundle(), model)[0] == 0
    one = (0, 1, 0, 0, ())
    loop = list(parents)
    loop[wall] = wall
    cases = {
        "nothing": (b"", b""), "no profile": (b"", model), "no model": (good, b""),
        "other magic": (b"MVD2" + good[4:], model),
        **{f"profile cut at {n}": (good[:n], model) for n in (3, 4, 100, len(good) // 2, len(good) - 1)},
        "byte between profile and model": (good + b"x", model),
        "length beyond the input": (good[:4] + b"\xff\xff\xff\xff" + good[8:], model),
        "no parent for the last class": (bundle(parents=parents[:-1]), model),
        "a loop of parents": (bundle(parents=loop), model),
        "a parent outside the table": (bundle(parents=[*parents[:-1], last + 1]), model),
        "a root that isn't class 0": (bundle(parents=[1, *parents[1:]]), model),
        "excluded class 0": (bundle(excluded=(0,)), model), "excluded class outside": (bundle(excluded=(last + 1,)), model),
        "allowed class outside": (bundle(allowed=(last + 1,)), model),
        "opcode 15": (bundle(program=((15, 0, 0, 0, ()),)), model), "opcode 256": (bundle(program=((256, 0, 0, 0, ()),)), model),
        "constant 3": (bundle(program=((0, 3, 0, 0, ()),)), model),
        "operand of itself": (bundle(program=((1, 0, 0, 0, ()),)), model),
        "operand that comes later": (bundle(program=(one, (2, 0, 2, 0, ()), one)), model),
        "inverse of class 0": (bundle(program=(one, (6, 0, 0, 0, ()))), model),
        "inverse of a slot that the relation lacks": (bundle(program=(one, (6, s.cls("RelAggregates"), 6, 0, ()))), model),
        "filter class outside": (bundle(program=(one, (7, last + 1, 0, 0, ()))), model),
        "comparison 6": (bundle(program=(one, (9, 6, 0, 0, ()))), model),
        "count without an upper end": (bundle(program=(one, (9, 0, profiles.UNBOUNDED, 0, ()))), model),
        "type class 0": (bundle(program=((13, 0, 0, 0, ()),)), model),
        "no program": (bundle(program=()), model),
        "concept of class 0": (bundle(concepts=((1, 0, 0, 0, 0, 0, 1),)), model),
        "applicability outside the program": (bundle(concepts=((1, wall, 1, 0, 0, 0, 1),)), model),
        "requirement outside the program": (bundle(concepts=((1, wall, 0, 1, 0, 0, 1),)), model),
        "usage 4": (bundle(concepts=((1, wall, 0, 0, 4, 0, 1),)), model),
        "least number above the greatest": (bundle(concepts=((1, wall, 0, 0, 0, 2, 1),)), model),
        "abstract flag 2": (good.replace(struct.pack(">I", 8) + b"0" * 8 + struct.pack(">I", 0),
                                         struct.pack(">I", 8) + b"0" * 8 + struct.pack(">I", 2), 1), model),
        "model of another schema": (good, model.replace(b"('IFC4')", b"('IFC2X3')")),
        "model of two schemas": (good, model.replace(b"('IFC4')", b"('IFC4','IFC4')")),
        "unknown entity": (good, model.replace(b"IFCWALL(", b"IFCWALLX(")),
        "reference to no instance": (good, model.replace(b"(#20),#11", b"(#99),#11")),
        "two instances with one ID": (good, model.replace(b"#40=", b"#41=")),
        "attribute missing": (good, model.replace(b"IFCDIRECTION((0.,0.,1.))", b"IFCDIRECTION()")),
        "attribute too many": (good, model.replace(b"((0.,0.,1.))", b"((0.,0.,1.),1)")),
        "text cut off": (good, model[:-40]),
    }
    for name, (profile, source) in cases.items():
        status = judge(binary, profile, source)[0]
        assert status == 2, (name, status)
    for source in (b"\0" + model, model.replace(b"DATA;", b"DATA;/*/ */")):
        assert answered(subprocess.run([str(binary)], input=good + source, capture_output=True, timeout=60))
    print(f"Refusals: {len(cases)} broken profiles and models give status 2 and no report")


# ---- Real models

TOKEN = re.compile(rb"'(?:[^']|'')*'|/\*.*?\*/|\"[^\"]*\"|[(),;]|[^'/\"(),;\s]+|/", re.DOTALL)


def read_model(raw: bytes) -> dict[int, tuple[str, list]]:
    """A second reader, only for this test: ID -> (entity, attributes). A list is a tuple."""
    rows, body = {}, raw[re.search(rb"\bDATA\s*;", raw).end():]
    stack, typed, word, name, ident = [], [], False, None, None
    for m in TOKEN.finditer(body):
        t = m[0]
        if t[:2] == b"/*": continue
        if ident is None:
            if t == b"ENDSEC": break
            if t == b";": continue
            if head := re.fullmatch(rb"#(\d+)=?([A-Za-z]\w*)?", t):
                ident, name = int(head[1]), head[2]
            continue
        if not stack:
            if t == b"(": stack = [[]]
            elif t == b";": ident = name = None
            elif w := re.fullmatch(rb"=?(\w+)?", t): name = w[1] or name
            continue
        if t == b"(":
            # A typed value such as IFCLABEL('x') is one attribute.
            typed.append(word)
            stack.append([])
        elif t == b")" and len(stack) > 1:
            top = tuple(stack.pop())
            stack[-1].append((stack[-1].pop(), top) if typed.pop() else top)
        elif t == b")":
            rows[ident] = (name.decode().upper(), stack.pop())
        elif t != b",": stack[-1].append(t)
        word = bool(re.fullmatch(rb"[A-Za-z_]\w*", t))
    return rows


def refs_of(value) -> list[int]:
    if isinstance(value, tuple): return [r for v in value for r in refs_of(v)]
    return [int(value[1:])] if isinstance(value, bytes) and re.fullmatch(rb"#\d+", value) else []


def second_opinion(raw: bytes, schema: profiles.Schema, excluded: list[int]) -> tuple[set, dict[int, set[int]]]:
    """Excluded instances, and failures of some concepts, computed without the checker's machine."""
    rows = read_model(raw)
    chain = {}

    def isa(name: str, cls: str) -> bool:
        if name not in chain:
            chain[name], e = set(), name
            while e:
                chain[name].add(e)
                e = schema.entities[e]["parent"]
        return ("IFC" + cls).upper() in chain[name]

    bad = {schema.names[c - 1] for c in excluded}
    found = {i for i, (n, _) in rows.items() if isa(n, "Root") + 1 and chain[n] & bad}
    linked = defaultdict(set)
    fails = {c: set() for c in (20, 21, 30, 31, 40, 42, 51, 61)}
    for n, args in rows.values():
        for rel, slot in (("RelContainedInSpatialStructure", 4), ("RelAggregates", 5), ("RelNests", 5)):
            if isa(n, rel): linked[rel].update(refs_of(args[slot]))
    parts = linked["RelAggregates"] | linked["RelNests"]
    blank = (b"$", b"*", b"''")
    for i, (n, a) in rows.items():
        if isa(n, "Element") and not isa(n, "FeatureElement") and i not in linked["RelContainedInSpatialStructure"] | parts: fails[20].add(i)
        if isa(n, "SpatialStructureElement") and i not in linked["RelAggregates"]: fails[21].add(i)
        if isa(n, "PropertySet") and (a[2] in blank or not refs_of(a[4])): fails[30].add(i)
        if isa(n, "ElementQuantity") and (a[2] in blank or not refs_of(a[5])): fails[31].add(i)
        if isa(n, "Product") and a[6] not in blank and a[5] in blank: fails[40].add(i)
        if isa(n, "ShapeRepresentation") and (a[1] in blank or a[2] in blank or a[0] in blank): fails[42].add(i)
        if isa(n, "TypeObject") and a[2] in blank: fails[51].add(i)
        if isa(n, "Material") and a[0] in blank: fails[61].add(i)
    return found, fails


@lru_cache
def rules_of(schemas: Path, name: str) -> tuple[profiles.Schema, list[int]]:
    p = profiles.build(schemas, name)
    return p.schema, p.excluded


def compare(job) -> tuple[str, bool]:
    path, name, schemas, excluded, failed = job
    found, fails = second_opinion(Path(path).read_bytes(), *rules_of(schemas, name))
    assert found == excluded, (path, name, "excluded", sorted(found ^ excluded)[:9])
    for concept, ids in fails.items():
        assert ids == set(failed.get(concept, ())), (path, name, concept, sorted(ids ^ set(failed.get(concept, ())))[:9])
    return path, True


def family(claim: str) -> str:
    names = re.split(r"[ ,;]+", claim)
    for label, pattern in (("DTV", r"Design_?Transfer_?View.*"), ("RV", r"(Alignment-?[Bb]ased)?ReferenceView.*"), ("CV", r"CoordinationView.*")):
        if any(re.fullmatch(pattern, n) for n in names): return label
    return "none" if claim in ("NONE", "") else "other"


VIEW = {("IFC4", "RV"): "IFC4_RV_1_2", ("IFC4", "DTV"): "IFC4_DTV_1_1", ("IFC4X3", "RV"): "IFC4X3_RV", ("IFC2X3", "CV"): "IFC2X3_CV_2_0"}
OF_SCHEMA = {"IFC4": ("IFC4_RV_1_2", "IFC4_RV_1_2_SUBSET", "IFC4_DTV_1_1"), "IFC4X3": ("IFC4X3_RV",), "IFC2X3": ("IFC2X3_CV_2_0",)}


def test_real_models(binary: Path, bundles: dict[str, bytes], schemas: Path, sources: list[Path], jobs: int, audit: Path | None) -> None:
    found = [path for source in sources for path in (sorted(source.rglob("*.ifc")) if source.is_dir() else [source])]
    with ThreadPoolExecutor(jobs) as pool:
        digests = pool.map(lambda path: hashlib.sha256(path.read_bytes()).digest() if path.stat().st_size else None, found)
        files = list({digest: path for path, digest in reversed(list(zip(found, digests))) if digest}.values())

    def run(path: Path) -> list[dict]:
        raw = path.read_bytes()
        text = re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", raw)
        name = text[1].decode("latin-1") if text else ""
        schema = {"IFC4": "IFC4", "IFC4X3": "IFC4X3", "IFC4X3_ADD2": "IFC4X3", "IFC2X3": "IFC2X3"}.get(name)
        rows = []
        for profile in OF_SCHEMA.get(schema, ()):
            status, r = judge(binary, bundles[profile], raw)
            rows.append({"path": str(path), "schema": schema, "profile": profile, "status": status, "size": len(raw)} | (
                {"claim": r.claim, "family": family(r.claim), "matched": r.matched, "rows": r.summary[0], "excluded": sorted({i for i, _ in r.excluded}),
                 "classes": dict(Counter(profiles_names[profile][c - 1] for _, c in r.excluded)),
                 "failed": {str(k): v for k, v in r.failed().items()}, "unknown": r.summary[4]} if r else {}))
        return rows or [{"path": str(path), "schema": name, "profile": None, "status": None, "size": len(raw)}]

    profiles_names = {n: profiles.Schema(schemas, profiles.PROFILES[n][0]).names for n in bundles}
    with ThreadPoolExecutor(jobs) as pool:
        results = [row for rows in pool.map(run, files) for row in rows]
    judged = [r for r in results if r["status"] in (0, 1)]
    assert judged, "no model could be judged"
    small = [r for r in sorted(judged, key=lambda r: -r["size"]) if r["size"] < 2_000_000 and r["profile"] != "IFC4_RV_1_2_SUBSET"]
    with ProcessPoolExecutor(jobs) as pool:
        agreed = list(pool.map(compare, [(r["path"], r["profile"], schemas, set(r["excluded"]),
                                          {int(k): v for k, v in r["failed"].items()}) for r in small], chunksize=1))
    print(f"Second reader: the excluded instances and 8 concepts agree in {len(agreed)} runs over {len({r['path'] for r in small})} real models")

    print("Header MVD claim and verified verdict:")
    models = {r["path"] for r in results}
    print(f"  {len(models)} models: {len({r['path'] for r in judged})} judged, "
          f"{len({r['path'] for r in results if r['status'] == 2})} refused (status 2), "
          f"{len({r['path'] for r in results if r['status'] is None})} of another schema")
    for (schema, label), profile in VIEW.items():
        claimed = [r for r in judged if (r["schema"], r["family"], r["profile"]) == (schema, label, profile)]
        clean = sum(r["status"] == 0 for r in claimed)
        shapes = sum(bool(r["excluded"]) for r in claimed)
        why = Counter(k for r in claimed for k in r["failed"])
        print(f"  {schema} that claims {label}: {len(claimed)} models, {clean} pass {profile}, {shapes} hold excluded classes, "
              f"{sum(r['matched'] for r in claimed)} name this version; failed concepts {dict(why.most_common())}")
    for profile in dict.fromkeys(r["profile"] for r in judged):
        every = [r for r in judged if r["profile"] == profile]
        print(f"  {profile}, whatever the claim: {sum(r['status'] == 0 for r in every)}/{len(every)} pass")
    if audit: audit.write_text(json.dumps(results, indent=1), encoding="utf-8")


# ---- Real models of each discipline

def discipline_opinion(raw: bytes, schema: profiles.Schema, profile: str) -> dict[int, set[int]]:
    """Failures of some discipline concepts, computed from the attributes without the checker's machine."""
    rows = read_model(raw)
    chain: dict[str, set] = {}

    def isa(i: int, *classes: str) -> bool:
        name = rows[i][0]
        if name not in chain:
            chain[name], e = set(), name
            while e:
                chain[name].add(e)
                e = schema.entities[e]["parent"]
        return any(("IFC" + c).upper() in chain[name] for c in classes)

    def all_of(*classes: str) -> list[int]:
        return [i for i in rows if isa(i, *classes)]

    def attr(i: int, field: str):
        return rows[i][1][[f[0] for f in schema.entities[rows[i][0]]["fields"]].index(field)]

    def pairs(rel: str, start: str, end: str) -> dict[int, set[int]]:
        """Which instances the relations of this class lead to, from each instance."""
        found = defaultdict(set)
        for r in all_of(rel):
            for a in refs_of(attr(r, start)): found[a].update(refs_of(attr(r, end)))
        return found

    def blank(i: int, field: str) -> bool:
        return attr(i, field) in (b"$", b"*", b"''")

    def lacks(roots: list[int], links: dict[int, set[int]], *classes: str) -> set[int]:
        return {i for i in roots if not any(isa(k, *classes) for k in links[i])}

    whole, group = pairs("RelAggregates", "RelatedObjects", "RelatingObject"), pairs("RelAssignsToGroup", "RelatedObjects", "RelatingGroup")
    kinds = pairs("RelDefinesByType", "RelatedObjects", "RelatingType")
    sets = pairs("RelDefinesByProperties", "RelatedObjects", "RelatingPropertyDefinition")

    def described(i: int, cls: str, field: str) -> bool:
        """A set of this class with content, on the occurrence or its type."""
        own = sets[i] | {k for t in kinds[i] for k in refs_of(attr(t, "HasPropertySets"))}
        return any(isa(k, cls) and refs_of(attr(k, field)) for k in own)

    if profile.endswith("_MEP"):
        ports = all_of("DistributionPort")
        joined = set().union(*(refs_of(attr(r, a)) for r in all_of("RelConnectsPorts") if refs_of(attr(r, "RelatingPort")) and refs_of(attr(r, "RelatedPort"))
                               for a in ("RelatingPort", "RelatedPort")))
        old = profile == MEP2
        owner = pairs("RelConnectsPortToElement", "RelatingPort", "RelatedElement") if old else pairs("RelNests", "RelatedObjects", "RelatingObject")
        owned = pairs("RelConnectsPortToElement", "RelatedElement", "RelatingPort") if old else pairs("RelNests", "RelatingObject", "RelatedObjects")
        elements = all_of("DistributionElement")
        return {110: lacks(ports, owner, "Element", "ElementType"),
                111: {i for i in ports if attr(i, "FlowDirection") not in (b".SOURCE.", b".SINK.", b".SOURCEANDSINK.")},
                112: {i for i in elements if (own := {k for k in owned[i] if isa(k, "Port")}) and not own & joined},
                121: lacks(elements, kinds, "DistributionElementType"),
                123: {i for i in elements if not described(i, "PropertySet", "HasProperties")}}
    if profile == "IFC4_RV_1_2_STRUCT":
        return {202: lacks(all_of(*profiles.STRUCTURAL), kinds, "ElementType")}
    if profile == "IFC4_SAV":
        members = all_of("StructuralMember")
        return {310: lacks(members, group, "StructuralAnalysisModel"),
                311: {i for i in members if blank(i, "ObjectPlacement") or blank(i, "Representation")},
                312: lacks(members, pairs("RelConnectsStructuralMember", "RelatingStructuralMember", "RelatedStructuralConnection"), "StructuralConnection")}
    unnamed = {i for i in all_of("Space") if blank(i, "Name") or blank(i, "LongName")}
    if profile == "IFC4_RV_1_2_ARCH":
        return {400: lacks(all_of("OpeningElement"), pairs("RelVoidsElement", "RelatedOpeningElement", "RelatingBuildingElement"), "Element"),
                410: lacks(all_of("Space"), whole, "BuildingStorey", "Space"), 411: unnamed}
    if profile == "IFC4_SPACE_BOUNDARY":
        every = all_of("RelSpaceBoundary")
        return {503: {i for i in every if blank(i, "ConnectionGeometry")},
                504: {i for i in every if attr(i, "PhysicalOrVirtualBoundary") == b".PHYSICAL."
                      and not any(isa(k, "Element") and not isa(k, "VirtualElement") for k in refs_of(attr(i, "RelatedBuildingElement")))}}
    if profile == "IFC4_QTO":
        parts = pairs("RelAggregates", "RelatingObject", "RelatedObjects")
        return {620: {i for i in all_of("BuildingElement") if not parts[i] and not described(i, "ElementQuantity", "Quantities")},
                621: {i for i in all_of("DistributionFlowElement") if not parts[i] and not described(i, "ElementQuantity", "Quantities")}}
    if profile == "IFC4_FM_HANDOVER":
        assets = all_of("DistributionElement", "FurnishingElement", "TransportElement", "Door", "Window")
        return {701: lacks(all_of("Building"), whole, "Site", "Building") or ({0} if not all_of("Building") else set()),
                704: unnamed, 730: {i for i in assets if blank(i, "Name") or blank(i, "Tag")}}
    assert profile == "IFC4X3_INFRA"
    return {801: {i for i in all_of("MapConversion") if not any(isa(k, "GeometricRepresentationContext") for k in refs_of(attr(i, "SourceCRS")))
                  or not any(isa(k, "ProjectedCRS") for k in refs_of(attr(i, "TargetCRS")))} or ({0} if not all_of("MapConversion") else set()),
            820: lacks(all_of("Referent"), pairs("RelNests", "RelatedObjects", "RelatingObject"), "LinearPositioningElement")}


def compare_discipline(job) -> int:
    path, name, schemas, failed = job
    fails = discipline_opinion(Path(path).read_bytes(), rules_of(schemas, name)[0], name)
    for concept, ids in fails.items():
        assert ids == set(failed.get(str(concept), ())), (path, name, concept, sorted(ids ^ set(failed.get(str(concept), ())))[:9])
    return len(fails)


OF_DISCIPLINE = {"IFC4": [n for n in DISCIPLINES if n.startswith("IFC4_")], "IFC2X3": [MEP2], "IFC4X3": ["IFC4X3_INFRA"]}
LARGE = 40_000_000


def test_discipline_models(binary: Path, bundles: dict[str, bytes], schemas: Path, sources: list[Path], jobs: int, audit: Path | None) -> None:
    """Which real models hold objects of a discipline, and how these models do."""
    found = [p for source in sources for p in (sorted(q for q in source.rglob("*") if q.suffix.lower() == ".ifc") if source.is_dir() else [source])]
    found = [p for p in found if p.stat().st_size]
    with ThreadPoolExecutor(jobs) as pool:
        digests = pool.map(lambda path: hashlib.sha256(path.read_bytes()).digest(), found)
        files = {digest: path for path, digest in reversed(list(zip(found, digests)))}.values()
    tasks = []
    for path in files:
        with path.open("rb") as stream: text = re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", stream.read(100_000))
        name = text[1].decode("latin-1") if text else ""
        tasks += [(path, profile) for profile in OF_DISCIPLINE.get({"IFC4X3_ADD2": "IFC4X3"}.get(name, name), ())]
    # A column of counts for each instruction and row takes gigabytes for a large model: only a few of them at once.
    few = BoundedSemaphore(5)

    def run(task) -> dict:
        path, profile = task
        size = path.stat().st_size
        with few if size > LARGE else nullcontext():
            status, r = judge(binary, bundles[profile], path.read_bytes())
        row = {"path": str(path), "profile": profile, "status": status, "size": size}
        if not r: return row
        own = Counter(c for c, entity, v in r.checks if c >= 100 and entity and v != 3)
        return row | {"claim": r.claim, "matched": r.matched, "excluded": len(r.excluded), "applied": {str(k): n for k, n in own.items()},
                      "failed": {str(k): v for k, v in r.failed().items()}, "unknown": r.summary[4]}

    with ThreadPoolExecutor(jobs) as pool:
        rows = list(pool.map(run, sorted(tasks, key=lambda t: -t[0].stat().st_size)))
    judged = [r for r in rows if r["status"] < 2]
    small = [r for r in judged if r["size"] < 2_000_000]
    with ProcessPoolExecutor(jobs) as pool:
        counts = list(pool.map(compare_discipline, [(r["path"], r["profile"], schemas, r["failed"]) for r in small]))
    print(f"Second reader: {sum(counts)} verdict sets of discipline concepts agree in {len(counts)} runs over {len({r['path'] for r in small})} real models")
    print("Discipline profiles on real models, whatever the claim:")
    for profile in DISCIPLINES:
        every = [r for r in judged if r["profile"] == profile]
        holds = [r for r in every if r["applied"]]
        good = [r for r in holds if not any(int(c) >= 100 for c in r["failed"])]
        why = Counter(int(c) for r in holds for c in r["failed"])
        print(f"  {profile}: {len(every)} judged, {len(holds)} hold objects that its own concepts check; of these {len(good)} meet all of its own "
              f"concepts and {sum(r['status'] == 0 for r in holds)} pass the profile; models by failed concept {dict(why.most_common())}")
    if audit: audit.with_suffix(".disciplines.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bazel-bin", type=Path, default=DEFAULT_BAZEL_BIN)
    parser.add_argument("--schemas", type=Path, default=DEFAULT_SCHEMAS)
    parser.add_argument("--models", type=Path, action="append", help="a model or a directory, instead of the default corpus")
    parser.add_argument("--part", choices=("proofs", "cases", "corpus", "views", "disciplines", "all"), default="all",
                        help="corpus is views and disciplines, which can also run side by side")
    parser.add_argument("--jobs", type=int, default=9)
    parser.add_argument("--shard", default="1/1", help="I/N: run only every Nth proof control, from the Ith on")
    parser.add_argument("--threads", type=int, default=3)
    parser.add_argument("--audit", type=Path, help="write the result of every real model to this JSON file")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="mvdvm-") as folder:
        root = Path(folder)
        if args.part in ("proofs", "all"):
            check_proofs(args.bazel_bin.resolve(), root, args.jobs, args.threads, tuple(map(int, args.shard.split("/"))))
        if args.part != "proofs":
            binary = build_mvdcli(args.bazel_bin.resolve(), root / "mvdcli")
            bundles = {name: profiles.build(args.schemas, name).encode() for name in profiles.PROFILES}
            assert bundles == {name: profiles.build(args.schemas, name).encode() for name in profiles.PROFILES}, "not deterministic"
            if args.part in ("cases", "all"):
                test_cases(binary, bundles)
                test_disciplines(binary, bundles, args.schemas)
                test_claims(binary, bundles)
                test_opcodes(binary, args.schemas)
                test_refusals(binary, bundles, args.schemas)
        if args.part in ("corpus", "views", "disciplines", "all"):
            sources = [p for p in args.models or DEFAULT_MODELS if p.exists()]
            if args.part != "disciplines": test_real_models(binary, bundles, args.schemas, sources, args.jobs, args.audit)
            if args.part != "views": test_discipline_models(binary, bundles, args.schemas, sources, args.jobs, args.audit)
    print("All checks passed" if args.part == "all" and args.shard == "1/1" else "These checks passed")


if __name__ == "__main__":
    main()
