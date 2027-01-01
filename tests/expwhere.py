"""Check the verified EXPRESS WHERE-rule compiler and its command line.

Part 1 runs the proof trial of expwhere, and that of expwherecli on top of it,
in a disposable workspace under the temporary directory. It uses the built
interfaces and contracts of all other crates in rattle-ifc-build/bazel-bin. Then
it breaks the source in one place at a time. Every such copy has to fail on a
goal of the function that was broken, not on a syntax error or a missing name.
W1 to W8 are the mutants that an earlier version of the specs let pass.

Part 2 compiles expwherecli without proofs and runs it. That shows what the code
does, but no theorem covers that program; the Bazel build makes the proved one.
It compares rules, bundles, metadata and verdicts with wherecli/compile_rules.py
and dist/ifc-where. Both of these share the recognizers' reading of EXPRESS, so
the hand-written cases at the end state the expected rules and verdicts instead.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
from queue import Queue
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BAZEL_BIN = ROOT.parent / "rattle-ifc-build/bazel-bin"
DEFAULT_IFC_LITE = Path(os.environ.get("IFC_LITE_ROOT", str(Path.home() / "build-workers/ifc-lite")))
DEFAULT_DIST = ROOT / "dist"

sys.path.insert(0, str(ROOT / "wherecli"))
sys.path.insert(0, str(ROOT / "tools"))

from compile_rules import RuleCompiler, run_wherecli  # noqa: E402

# By path: with tests/ on sys.path, tests/relations.py would hide tools/relations.py.
_spec = importlib.util.spec_from_file_location("wherevm_tests", ROOT / "tests/wherevm.py")
wherevm_tests = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wherevm_tests)

STDLIB = "../rattle+/library"
DEPS = ("binding/binding", "conformance/conformance", "expschema/lex/explex", "expschema/sign/expsign",
        "expschema/decl/expdecl", "expschema/flat/expflat", "expschema/header/expheader", "wherevm/wherevm")

# (what breaks, the function whose proof has to fail, before, after)
CONTROLS = [
    # The compiler from tree to bytecode
    ("exchange the opcodes of AND and OR", "lower_node",
     "out.push((tag - 100, 0u32, 0u32, 0u32, 0u32, Vec::new()));",
     "out.push((if tag == 104 { 4 } else { 105 - tag }, 0u32, 0u32, 0u32, 0u32, Vec::new()));"),
    ("write the opcode of a constant for NOT", "lower_node",
     "out.push((1u8, 0u32, 0u32, 0u32, 0u32, Vec::new()));", "out.push((0u8, 0u32, 0u32, 0u32, 0u32, Vec::new()));"),
    ("write the opcode of AND for XOR", "lower_node",
     "out.push((tag - 100, 0u32, 0u32, 0u32, 0u32, Vec::new()));",
     "out.push((if tag == 104 { 2 } else { tag - 100 }, 0u32, 0u32, 0u32, 0u32, Vec::new()));"),
    ("lower the left side of a binary node twice", "lower_node",
     "if !lower_node(plen, arena, nd.2 as usize, depth - 1, out) {", "if !lower_node(plen, arena, nd.1 as usize, depth - 1, out) {"),
    ("write opcode 0 for every leaf", "lower_node",
     "let ins: Instr = (tag - 100, nd.1, nd.2, nd.3, nd.4, copy_bytes(&nd.5));",
     "let ins: Instr = (0u8, nd.1, nd.2, nd.3, nd.4, copy_bytes(&nd.5));"),
    ("allow class 0", "valid_class", "cls > 0 && (cls as usize) < plen", "(cls as usize) < plen"),
    ("allow kind 6 in a dimension table", "valid_dim_table",
     "if !valid_class(plen, cls) || kind < 1 || kind > 5 { return false; }",
     "if !valid_class(plen, cls) || kind < 1 || kind > 6 { return false; }"),
    ("return no parents", "assemble",
     "Some((copy_bytes(&schema.2), table, parents, split.0,", "Some((copy_bytes(&schema.2), table, Vec::new(), split.0,"),
    ("evaluate a model of another schema", "compile_and_eval",
     "    if !expheader::matches(&schema.2, ifc_bytes) { return None; }",
     "    if expheader::matches(&schema.2, ifc_bytes) { return None; }"),
    # The eight that an earlier version of the specs let pass
    ("W1: return no rules, no skipped names and a total of 0", "assemble",
     "split.0, split.1, split.2, cs.len() as u32))", "Vec::new(), Vec::new(), Vec::new(), 0))"),
    ("W2: compile every rule to TRUE", "compile_clause",
     "        return lower_ast(parents.len(), &ast, top as usize);\n",
     "        let mut always: Vec<AstNode> = Vec::new();\n        always.push((100u8, 1, 0, 0, 0, Vec::new()));\n"
     "        return lower_ast(parents.len(), &always, 0);\n"),
    ("W3: exchange AND and OR between expression and tree", "connective",
     'if w == b"AND" { return 102; }\n    if w == b"OR" { return 103; }', 'if w == b"AND" { return 103; }\n    if w == b"OR" { return 102; }'),
    ("W4: return rules without metadata, skipped names and total", "assemble",
     "split.0, split.1, split.2, cs.len() as u32))", "split.0, Vec::new(), Vec::new(), 0))"),
    ("W5: encode every bundle as no bytes", "encode_bundle",
     'put_bytes(&mut out, b"---\\n");\n    Some(out)', 'put_bytes(&mut out, b"---\\n");\n    Some(Vec::new())'),
    ("W6: refuse every schema", "compile",
     "    assemble(exp_bytes, &schema, table, parents)\n}", "    assemble(exp_bytes, &schema, table, parents);\n    None\n}"),
    ("W7: refuse every model", "compile_and_eval",
     "    out.extend_from_bytes(&report);\n    Some(out)", "    out.extend_from_bytes(&report);\n    None"),
    ("W8: give every rule to class 1", "compile_sources", "rules.push((id, owner, prog));", "rules.push((id, 1, prog));"),
    # Their neighbours
    ("drop a clause that isn't compiled without naming it", "compile_sources",
     "            skipped.push(copy_bytes(&cs[i].1));\n",
     "            skipped.push(copy_bytes(&cs[i].1));\n            skipped.pop();\n"),
    ("point at another node than the root of a recognized tree", "graft",
     "    Some((base + root) as u32)\n}", "    Some(base as u32)\n}"),
    ("leave the negation out of a core predicate", "push_core",
     "    push_node(ast, (101u8, i, 0, 0, 0, Vec::new()))\n}\n\n/// The tag",
     "    push_node(ast, (102u8, i, i, 0, 0, Vec::new()))\n}\n\n/// The tag"),
    ("give AND the precedence of a comparison", "infix_bp",
     'tok_is_kw(toks, i, b"MOD") || tok_is_kw(toks, i, b"AND") { return 3; }',
     'tok_is_kw(toks, i, b"MOD") { return 3; }\n    if tok_is_kw(toks, i, b"AND") { return 1; }'),
    ("end an expression before an operator that still belongs to it", "parse_expr",
     "while infix_bp(toks, m) >= min {", "while infix_bp(toks, m) > min {"),
    ("end a declaration at `END_ENTITY junk`", "ends", "s.len() == 1 && tok_is_kw(s, 0, w)", "tok_is_kw(s, 0, w)"),
    ("write a backslash in a string once", "step_text",
     "if b == b'\\'' || b == b'\\\\' { out.push(b); }", "if b == b'\\'' { out.push(b); }"),
    ("read an attribute's name as an enumeration item", "item",
     "        if slot_of(slots, &es[i].3).is_some() { return None; }\n", ""),
    ("report skipped clauses as compiled", "coverage",
     "put_number(&mut out, bundle.3.len(), b' ');", "put_number(&mut out, bundle.6 as usize, b' ');"),
    ("evaluate without naming the skipped clauses", "coverage",
     '        put_bytes(&mut out, b"K ");\n        put_bytes(&mut out, k);\n        out.push(b\'\\n\');\n', "        let _k = k;\n"),
    ("write a bundle for a schema that wherecli can't check", "family", "    None\n}\n\nfn starts_with", "    Some(b'4')\n}\n\nfn starts_with"),
    # Opcodes 40 to 62: the form of an instruction
    ("allow a unique-name rule with a filter class outside the table", "valid_leaf_w1",
     "if op == 40 { return ins.3 == 0 || valid_class(plen, ins.3); }", "if op == 40 { return true; }"),
    ("allow a chain of edges without its four slots", "valid_leaf_w2",
     "valid_class(plen, ins.2) && ins.3 <= 2 && ins.5.len() == 4", "valid_class(plen, ins.2) && ins.3 <= 2"),
    ("allow a 2x2 minor that a 3x3 matrix doesn't have", "valid_leaf_w3", "ins.4 <= 8", "ins.4 <= 9"),
    ("allow an unknown opcode", "valid_leaf_w3", "&& valid_class(plen, ins.4) && ins.5.len() == 5;\n    }\n    false",
     "&& valid_class(plen, ins.4) && ins.5.len() == 5;\n    }\n    true"),
    # Sub and If
    ("allow a fifth selector of Sub", "lower_sub", "if nd.2 > 3 || nd.4 % 8 > 6", "if nd.2 > 4 || nd.4 % 8 > 6"),
    ("allow an eighth way to aggregate Sub", "lower_sub", "if nd.2 > 3 || nd.4 % 8 > 6", "if nd.2 > 3 || nd.4 % 8 > 7"),
    ("write a length for Sub that isn't that of its body", "lower_sub", "sub.len() as u32, nd.4, Vec::new()", "0, nd.4, Vec::new()"),
    ("exchange the lengths of THEN and ELSE", "lower_if",
     "(57u8, yes.len() as u32, no.len() as u32,", "(57u8, no.len() as u32, yes.len() as u32,"),
    ("exchange the branches of If", "lower_if",
     "    append_code(&mut code, yes);\n    append_code(&mut code, no);", "    append_code(&mut code, no);\n    append_code(&mut code, yes);"),
    ("lower the guard of If from its THEN branch", "lower_if",
     "nd.1 as usize, depth - 1, &mut guard)", "nd.2 as usize, depth - 1, &mut guard)"),
    ("leave the child of Sub and the ELSE branch where they were", "shifted",
     "let c = if nd.0 == 156 || nd.0 == 157 { nd.3.wrapping_add(base) } else { nd.3 };", "let c = nd.3;"),
    # From expressions to the new predicates
    ("compile a type name that no schema declares to TRUE", "core_binary",
     "return Some(leaf(false, 100, 0, 0, 0, Vec::new())); }\n        return typed", "return Some(leaf(false, 100, 1, 0, 0, Vec::new())); }\n        return typed"),
    ("take a declared type name for a misspelt one", "undefined", "== name && class_of(table, &misspelt) == 0", "== name"),
    ("drop the negation of `TYPEOF(x) <> TYPEOF(y)`", "same_type", "leaf(neg, 143,", "leaf(false, 143,"),
    ("read the width of a pixel texture twice", "area", "(150, x, y, z, 1,", "(150, x, y, y, 1,"),
    ("compare the shape of a list with that of another pair of lists", "shape_leaf", "if x != a || y != b { return None; }", "if x != a { return None; }"),
    ("read only the first half of a comparison of two shapes", "same_shape",
     "if !equal_sizes(es, l) || !equal_sizes(es, r) { return None; }", "if !equal_sizes(es, l) { return None; }"),
    ("compile IfcConsecutiveSegments to the test for a pixel format", "core", "Some(leaf(false, 148,", "Some(leaf(false, 150,"),
    ("compare a wrapped string with the mode for type names", "push_wrapped", "(142u8, node.1, 1, 0, 0, node.5)", "(142u8, node.1, 0, 0, 0, node.5)"),
    ("take the tag of another schema function", "call_tag", 'if w == b"IFCCORRECTDIMENSIONS" { return 153; }',
     'if w == b"IFCCORRECTDIMENSIONS" { return 154; }'),
    ("accept only the wrong trees for a schema function", "graft", "(tag != 0 && tree[root].0 != tag)", "(tag != 0 && tree[root].0 == tag)"),
    # A rule that reads an attribute which a subtype derives
    ("call every attribute one that a subtype derives", "rederives", "if !slots[i].2 && far[i].2 { return true; }", "return true;"),
    ("accept a constant for the subtype's instances", "chosen", " || ast[th].0 == 100 { return None; }", " { return None; }"),
    ("split a rule on a class that derives nothing", "compile_north",
     "    if !rederives(slots, &attrs(es, parents, c as usize, 128)) { return None; }\n", ""),
    ("take another tree for the instances of the other classes", "compile_north",
     "if chosen(ast, above as usize, c)?.2 != own { return None; }", "chosen(ast, above as usize, c)?;"),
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

    def __init__(self, build: Path, root: Path):
        self.root, self.work = root, root / "_main"
        self.work.mkdir(parents=True)
        for item in (build / "wherevm/wherevm.dev.runfiles").iterdir():
            if item.is_dir() and item.name != "_main":
                (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
        for item in build.iterdir():
            if item.is_dir() and item.name not in ("external", "expwhere", "expwherecli"):
                (self.work / item.name).symlink_to(item.resolve(), target_is_directory=True)
        for name in ("expwhere", "expwherecli"):
            shutil.copytree(ROOT / name, self.work / name)
        machine, schema = (theorem_options(build / p) for p in ("wherevm/wherevm.dev", "expschema/expschema.dev"))
        logic = dict.fromkeys(pair for pair in machine + schema if pair[0] in ("--logic", "--logic-hashes", "--checked-logic"))
        self.logic = [word for pair in logic for word in pair]
        self.library = [w for pair in machine if pair[0] == "--contracts" and pair[1].startswith("../") for w in pair]
        records = pick(machine, "--records")[1::2] + pick(schema, "--records")[1::2] + ["wherevm/wherevm.contracts.records"]
        self.records = [w for r in dict.fromkeys(records) for w in ("--records", r)]

    def rattle(self, *words: str, threads: int) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["../rattle+/rattle", words[0], "--threads", str(threads), *words[1:]], cwd=self.work,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=400)

    def interfaces(self, deps) -> list[str]:
        names = [f"{STDLIB}/core/core", *deps, f"{STDLIB}/std/std"]
        return [w for n in names for w in ("--interface", f"{n}.rti")]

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
        return self.trial("expwhere", "expwhere/src/lib.rt", DEPS, self.records, threads, *extra)

    def export(self, threads: int) -> None:
        """Write what the proof of expwherecli reads of expwhere."""
        source = "expwhere/src/lib.rt"
        for step in (["interface", "--crate-name", "expwhere", *self.interfaces(DEPS), "--output", "expwhere/expwhere.rti", source],
                     ["contracts", "--untracked", "--crate-name", "expwhere", *self.logic, *self.interfaces(DEPS),
                      *self.contracts(DEPS), *self.antt("expwhere", "specs", "--antt"),
                      "--output", "expwhere/expwhere.contracts", source]):
            result = self.rattle(*step, threads=threads)
            assert result.returncode == 0, result.stdout[:4000]


def check_sources() -> None:
    """No source or proof names a way around its proof."""
    for crate in ("expwhere", "expwherecli"):
        for path in sorted((ROOT / crate).rglob("*")):
            if path.suffix in (".rt", ".antt", ".bazel"):
                words = re.sub(r"//.*|--.*|^from .*", "", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
                found = re.findall(r"\b(axioms?|postulate|sorry|unsafe|assume|admit|unproved|proved)\b", words)
                assert not found, (path, found)


# What the prover says when an answer in proofs/ doesn't prove the goal of a changed function.
UNPROVED = ("`grind` found no proof", "`grind` stopped at its own limit", "`omega`: the goal does not follow")


def control(work: Workspace, index: int, threads: int) -> str:
    name, function, before, after = CONTROLS[index]
    original = (ROOT / "expwhere/src/lib.rt").read_text(encoding="utf-8")
    assert original.count(before) == 1, f"{name}: expected one mutation site"
    # The baseline proves every function. Here only the changed one matters.
    (work.work / "expwhere/src/lib.rt").write_text(original.replace(before, after), encoding="utf-8")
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
        place = re.search(r"--> expwhere/proofs/(\w+)\.antt:(\d+):", error)
        # An answer that proves another proposition than the goal: the contract asks for one term, the code gives another.
        other = "two types differ only where" in error and "(expected)" in error and "(found)" in error
        assert place and (other or any(text in error for text in UNPROVED)), reason
        proofs = (ROOT / f"expwhere/proofs/{place[1]}.antt").read_text(encoding="utf-8").splitlines()
        owner = next(line for line in reversed(proofs[:int(place[2])]) if re.match(r"\w", line))
        assert re.match(rf"(?:\w+ )*{function}\b", owner), reason
        found.append(f"proofs/{place[1]}.antt:{place[2]}")
    return f"  rejected in {function} ({', '.join(dict.fromkeys(found))}): {name}"


def client(base: Workspace, threads: int) -> str:
    base.export(threads)
    records = [*base.records, "--records", "expwhere/expwhere.contracts.records"]
    result = base.trial("expwherecli", "expwherecli/src/main.rt", ("support/support", "expwhere/expwhere"), records, threads)
    assert result.returncode == 0 and not result.stdout.strip(), result.stdout[:4000]
    return "Client trial: expwherecli passes on top of expwhere's contracts"


def check_proofs(build: Path, root: Path, jobs: int, threads: int) -> None:
    check_sources()
    base = Workspace(build, root / "baseline")
    result = base.library_trial(2 * threads)
    assert result.returncode == 0 and not result.stdout.strip(), result.stdout[:4000]
    print("Baseline trial: expwhere passes with 0 open goals, and no axiom is allowed", flush=True)
    # One workspace per job, one control at a time in each. The prover keeps there what a change doesn't touch.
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
        tasks = [pool.submit(client, base, threads)] + [pool.submit(run, i) for i in range(len(CONTROLS))]
        for task in tasks:
            print(task.result(), flush=True)
    print(f"Negative proof controls: {len(CONTROLS)}/{len(CONTROLS)} rejected on unproved goals", flush=True)


# ---- Programs

def build_expwherecli(bazel_bin: Path, out_bin: Path) -> Path:
    """Compile local expwherecli test executable in /tmp using prebuilt .rti files."""
    rattle = (bazel_bin / "wherevm/wherevm.dev.runfiles/rattle+/rattle").resolve()
    std_lib = (bazel_bin / "external/rattle+/library").resolve()

    def parse_deps(build_file: Path) -> list[str]:
        txt = build_file.read_text(encoding="utf-8")
        m = re.search(r"deps\s*=\s*\[([^\]]*)\]", txt, re.S)
        if not m:
            return []
        deps = []
        for s in re.findall(r'"([^"]+)"', m.group(1)):
            if s == "@rattle//library/std":
                deps.extend(["core", "std"])
            elif ":" in s:
                deps.append(s.split(":")[-1])
            else:
                deps.append(s.lstrip("/").split("/")[-1])
        return deps

    prebuilt = [
        ("core", std_lib / "core/core.rti", []),
        ("os", std_lib / "os/os.rti", ["core"]),
        ("access", std_lib / "access/access.rti", ["core"]),
        ("global", std_lib / "global/global.rti", ["core"]),
        ("alloc", std_lib / "alloc/alloc.rti", ["core", "global"]),
        ("heap", std_lib / "heap/heap.rti", ["core", "os", "access", "global", "alloc"]),
        ("std", std_lib / "std/std.rti", ["core", "os", "access", "global", "alloc", "heap"]),
    ]
    crate_dirs = [
        ("support", "support", "support/support.rti"),
        ("scanner", "scanner", "scanner/scanner.rti"),
        ("values", "values", "values/values.rti"),
        ("envelope", "envelope", "envelope/envelope.rti"),
        ("parser", "parser", "parser/parser.rti"),
        ("refs", "refs", "refs/refs.rti"),
        ("ids", "ids", "ids/ids.rti"),
        ("graph", "graph", "graph/graph.rti"),
        ("fields", "fields", "fields/fields.rti"),
        ("kinds", "kinds", "kinds/kinds.rti"),
        ("dispatch", "dispatch", "dispatch/dispatch.rti"),
        ("magnitude", "magnitude", "magnitude/magnitude.rti"),
        ("signs", "signs", "signs/signs.rti"),
        ("globalid", "globalid", "globalid/globalid.rti"),
        ("assessment", "assessment", "assessment/assessment.rti"),
        ("binding", "binding", "binding/binding.rti"),
        ("conformance", "conformance", "conformance/conformance.rti"),
        ("bignat", "bignat", "bignat/bignat.rti"),
        ("precision", "precision", "precision/precision.rti"),
        ("scale", "scale", "scale/scale.rti"),
        ("stepstr", "stepstr", "stepstr/stepstr.rti"),
        ("profile", "profile", "profile/profile.rti"),
        ("wire", "wire", "wire/wire.rti"),
        ("wherevm", "wherevm", "wherevm/wherevm.rti"),
        ("explex", "expschema/lex", "expschema/lex/explex.rti"),
        ("expsign", "expschema/sign", "expschema/sign/expsign.rti"),
        ("expgrammar", "expschema/grammar", "expschema/grammar/expgrammar.rti"),
        ("expdecl", "expschema/decl", "expschema/decl/expdecl.rti"),
        ("expflat", "expschema/flat", "expschema/flat/expflat.rti"),
        ("expheader", "expschema/header", "expschema/header/expheader.rti"),
    ]
    specs = []
    for name, rti, deps in prebuilt:
        specs.append(f"{name}={rti.resolve()}" + ("," + ",".join(deps) if deps else ""))
    for name, reldir, rti_rel in crate_dirs:
        deps = parse_deps(ROOT / reldir / "BUILD.bazel")
        specs.append(f"{name}={(bazel_bin / rti_rel).resolve()}" + ("," + ",".join(deps) if deps else ""))

    expwhere_deps = [
        "core", "std", "binding", "conformance",
        "explex", "expsign", "expdecl", "expflat", "expheader", "wherevm",
    ]
    specs.append(f"expwhere={ROOT / 'expwhere/src/lib.rt'}," + ",".join(expwhere_deps))
    specs.append(f"expwherecli={ROOT / 'expwherecli/src/main.rt'},core,std,support,expwhere")

    cmd = [
        str(rattle),
        "build",
        "--unproved",
        "-O3",
        "--threads",
        str(os.cpu_count() or 4),
        "--crate-name",
        "expwherecli",
        "--library-crates",
        "core,os,access,global,alloc,heap,std",
        "--output",
        str(out_bin),
    ] + specs
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
    assert p.returncode == 0, f"expwherecli build failed:\n{p.stdout}"
    return out_bin


def run_expwherecli(binary: Path, mode: str, exp_bytes: bytes, ifc_bytes: bytes = b"") -> tuple[int, bytes]:
    payload = mode.encode("ascii") + b"\n" + str(len(exp_bytes)).encode("ascii") + b"\n" + exp_bytes + ifc_bytes
    p = subprocess.run([str(binary)], input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    return p.returncode, p.stdout


def parse_report(raw: bytes) -> tuple[tuple[int, int], list[str], list[tuple[int, int, int]]]:
    """Split a report into its S line, the names of its K lines, and its V lines."""
    lines = raw.decode("ascii").split("\n")
    assert lines.pop() == "", "a report ends with a line feed"
    first = re.fullmatch(r"S (\d+) (\d+)", lines[0])
    assert first, lines[0]
    kinds = "".join(line[0] for line in lines[1:])
    assert re.fullmatch("K*V*", kinds), "K lines come before V lines"
    names = [line[2:] for line in lines[1:] if line[0] == "K"]
    verdicts = [tuple(map(int, re.fullmatch(r"V (\d+) (\d+) ([012])", line).groups())) for line in lines[1:] if line[0] == "V"]
    compiled, total = int(first[1]), int(first[2])
    assert compiled + len(names) == total, "a clause is neither compiled nor named"
    return (compiled, total), names, verdicts


WHEREBIN = {"IFC4_ADD2_TC1": "ifc4.wherebin", "IFC4X3": "ifc4x3.wherebin"}
# (WHERE clauses with a rule, WHERE clauses of entities)
COUNTS = {"IFC4_ADD2_TC1": (651, 652), "IFC4X3": (752, 752), "IFC2X3_TC1": (316, 339)}
SKIPPED = {"IFC4_ADD2_TC1": ["IFCTRANSFORMER.CorrectTypeAssigned"], "IFC4X3": []}


def test_schema_compilation(binary: Path, schemas_dir: Path, dist_dir: Path):
    """Rule counts of three schemas, and byte-for-byte parity of bundles and metadata on two."""
    for name, (compiled, total) in COUNTS.items():
        raw = (schemas_dir / f"{name}.exp").read_bytes()
        code, text = run_expwherecli(binary, "M", raw)
        assert code == 0, (name, code)
        meta = json.loads(text)
        assert (meta["compiled"], meta["total"], len(meta["rules"])) == (compiled, total, compiled), (name, meta["compiled"], meta["total"])
        assert compiled + len(meta["skipped"]) == total, name
        code, bundle = run_expwherecli(binary, "B", raw)
        if name not in WHEREBIN:
            # wherecli takes any bundle that isn't IFC4X3 for IFC4, so there is none for this schema.
            assert code == 1 and bundle == b"", f"{name}: mode B wrote a bundle that wherecli can't check"
            print(f"{name}: {compiled}/{total} rules in mode M, refused in mode B")
            continue
        assert code == 0, (name, code)
        assert meta["skipped"] == SKIPPED[name], (name, meta["skipped"])
        compiler = RuleCompiler(schemas_dir / f"{name}.exp")
        rules, stats = compiler.compile_all()
        assert (stats["compiled"], stats["total"]) == (compiled, total)
        assert bundle == compiler.encode_bundle(rules), f"{name}: the bundle differs from compile_rules.py"
        assert bundle == (dist_dir / WHEREBIN[name]).read_bytes(), f"{name}: the bundle differs from dist/{WHEREBIN[name]}"
        assert meta["rules"] == [{"id": r, "name": k, "ownerClass": c} for r, k, c, _ in rules], f"{name}: metadata differs"
        published = json.loads((dist_dir / WHEREBIN[name].replace(".wherebin", ".where.json")).read_text(encoding="utf-8"))
        assert (published["schema"].upper(), published["compiled"], published["total"], published["rules"]) == (
            meta["schema"].upper(), compiled, total, meta["rules"]), f"{name}: metadata differs from dist"
        used = {i[0] for *_, prog in rules for i in prog}
        print(f"{name}: {compiled}/{total} rules, {len(bundle)} bundle bytes equal to compile_rules.py and dist/{WHEREBIN[name]}, "
              f"{len(used)} opcodes, {sum(any(i[0] >= 40 for i in prog) for *_, prog in rules)} rules with opcodes 40 to 62")
    for name in ("IFC4X1", "IFC4X2"):
        assert run_expwherecli(binary, "B", (schemas_dir / f"{name}.exp").read_bytes()) == (1, b""), name


def test_ac20_parity(binary: Path, schemas_dir: Path, ac20: Path, dist_dir: Path):
    """Every verdict on AC20-FZK-Haus.ifc, and the clauses that the report says it didn't check."""
    schema, model = (schemas_dir / "IFC4_ADD2_TC1.exp").read_bytes(), ac20.read_bytes()
    meta = json.loads(run_expwherecli(binary, "M", schema)[1])
    names = {r["id"]: r["name"] for r in meta["rules"]}
    code, report = run_expwherecli(binary, "E", schema, model)
    assert code == 0, f"mode E failed on AC20 (rc={code})"
    counts, skipped, verdicts = parse_report(report)
    assert counts == COUNTS["IFC4_ADD2_TC1"] and skipped == meta["skipped"], "mode E hides a clause that it didn't check"

    code, expected = run_wherecli(dist_dir / "ifc-where", (dist_dir / WHEREBIN["IFC4_ADD2_TC1"]).read_bytes(), model)
    assert code == 0 and verdicts == expected, f"AC20: {len(verdicts)} verdicts differ from the {len(expected)} of ifc-where"
    totals = Counter(v for _, _, v in verdicts)
    fails = Counter(names[r] for r, _, v in verdicts if v == 0)
    assert (len(verdicts), len(fails), totals[0], totals[2]) == (39799, 5, 157, 0), (len(verdicts), dict(fails))
    print(f"AC20: {len(verdicts)} applications equal to dist/ifc-where ({totals[1]} hold, {totals[0]} fail in {len(fails)} rules, "
          f"{totals[2]} unknown), {len(skipped)} unchecked clauses named")


def test_ifc2x3(binary: Path, schemas_dir: Path, ifc_lite: Path):
    """IFC2X3 has no bundle, but mode E judges its models."""
    schema = (schemas_dir / "IFC2X3_TC1.exp").read_bytes()
    model = (ifc_lite / "tests/models/various/test.ifc").read_bytes()
    code, report = run_expwherecli(binary, "E", schema, model)
    assert code == 0, code
    counts, skipped, verdicts = parse_report(report)
    assert counts == COUNTS["IFC2X3_TC1"] and len(skipped) == 23 and verdicts
    print(f"IFC2X3 various/test.ifc: {len(verdicts)} applications in mode E, {len(skipped)} unchecked clauses named")


CORPUS = 22963  # applications
HAND_COMPUTED = (137, 821)  # rules, verdicts


def test_corpus_117_parity(binary: Path, schemas_dir: Path, ifc_lite: Path, dist_dir: Path):
    """Every verdict on all 117 files of the IFC-Lite parity corpus."""
    corpus = ifc_lite / "packages/validate/parity/corpus"
    entries = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    files = [("base-ifc4.ifc", "IFC4"), ("ifc4x3/base.ifc", "IFC4X3_ADD2")] + [
        (e["file"], e["schema"]) for e in entries
    ]
    assert len(files) == 117, f"expected 117 corpus files, got {len(files)}"

    schema_bytes = {
        "IFC4": (schemas_dir / "IFC4_ADD2_TC1.exp").read_bytes(),
        "IFC4X3_ADD2": (schemas_dir / "IFC4X3.exp").read_bytes(),
    }
    ref_bundles = {"IFC4": (dist_dir / "ifc4.wherebin").read_bytes(), "IFC4X3_ADD2": (dist_dir / "ifc4x3.wherebin").read_bytes()}

    accepted = 0
    refused = []
    total_apps = 0
    counts = Counter()

    def judge(item):
        ifc_raw = (corpus / item[0]).read_bytes()
        return (*run_expwherecli(binary, "E", schema_bytes[item[1]], ifc_raw),
                *run_wherecli(dist_dir / "ifc-where", ref_bundles[item[1]], ifc_raw))

    with ThreadPoolExecutor(8) as pool:
        judged = list(pool.map(judge, files))
    for (rel, rev), (rc_our, out_our, rc_ref, ref_verdicts) in zip(files, judged):
        assert rc_our == rc_ref, f"{rel}: return code mismatch (ours={rc_our}, ref={rc_ref})"
        if rc_our != 0:
            assert out_our == b"", f"{rel}: expected empty stdout on refusal"
            refused.append(rel)
            continue
        accepted += 1
        covered, _, our_verdicts = parse_report(out_our)
        assert covered == COUNTS["IFC4_ADD2_TC1" if rev == "IFC4" else "IFC4X3"], rel
        assert our_verdicts == ref_verdicts, f"{rel}: verdict mismatch vs dist/ifc-where"
        total_apps += len(our_verdicts)
        for _, _, v in our_verdicts:
            counts[v] += 1

    assert sorted(refused) == [
        "broken/wall-attribute-count.ifc",
        "ifc4x3/broken/wall-attribute-count.ifc",
    ], f"unexpected refused set: {refused}"
    assert total_apps == CORPUS, total_apps
    print(f"117-file corpus: {accepted} accepted, {len(refused)} refused for their attribute count, {total_apps} applications "
          f"equal to dist/ifc-where ({counts[1]} hold, {counts[0]} fail, {counts[2]} unknown)")


def test_refusals(binary: Path, schemas_dir: Path, ac20: Path, ifc_lite: Path):
    """A model of another schema and a malformed schema leave no output."""
    ifc4 = (schemas_dir / "IFC4_ADD2_TC1.exp").read_bytes()
    ifc4x3 = (schemas_dir / "IFC4X3.exp").read_bytes()
    ifc2x3 = (schemas_dir / "IFC2X3_TC1.exp").read_bytes()
    ac20_raw = ac20.read_bytes()
    x3_base = (ifc_lite / "packages/validate/parity/corpus/ifc4x3/base.ifc").read_bytes()

    # Cross-revision refusals
    for label, exp_b, ifc_b in (
        ("IFC4X3.exp + AC20(IFC4)", ifc4x3, ac20_raw),
        ("IFC2X3.exp + AC20(IFC4)", ifc2x3, ac20_raw),
        ("IFC4.exp + IFC4X3 base", ifc4, x3_base),
    ):
        rc, out = run_expwherecli(binary, "E", exp_b, ifc_b)
        assert rc == 1 and out == b"", f"cross-revision should fail: {label} -> rc={rc}"
    print("Cross-revision refusals: 3/3 rejected (rc=1, empty stdout)")

    # Malformed .exp refusals
    malformed = [
        b"",
        b"NOT_A_SCHEMA;",
        b"SCHEMA bad; ENTITY A SUBTYPE OF (Missing); END_ENTITY; END_SCHEMA;",
        b"SCHEMA cyc; ENTITY A SUBTYPE OF (B); END_ENTITY; ENTITY B SUBTYPE OF (A); END_ENTITY; END_SCHEMA;",
        b"SCHEMA unclosed; ENTITY A; (* unclosed comment END_ENTITY; END_SCHEMA;",
        b"SCHEMA badstr; ENTITY A; WHERE r: 'unterminated; END_ENTITY; END_SCHEMA;",
        b"SCHEMA dup; ENTITY A; END_ENTITY; ENTITY a; END_ENTITY; END_SCHEMA;",
    ]
    for bad in malformed:
        for mode in ("B", "M", "E"):
            rc, out = run_expwherecli(binary, mode, bad, ac20_raw if mode == "E" else b"")
            assert rc == 1 and out == b"", f"malformed .exp accepted in mode {mode}: {bad!r}"
    print(f"Malformed .exp refusals: {len(malformed)}x3 cases rejected (rc=1, empty stdout)")


HEADER = (b"ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\nFILE_NAME('','',(''),(''),'','','');\n"
          b"FILE_SCHEMA(('SYNTH'));\nENDSEC;\nDATA;\n")
P = "ENTITY P; X : REAL; Y : REAL; END_ENTITY; "
Q = r"ENTITY Q SUBTYPE OF (P); DERIVE SELF\P.X : REAL := 1.0; END_ENTITY; "
H = "ENTITY H; Ref : P; WHERE x : EXISTS(Ref.X); y : EXISTS(Ref.Y); END_ENTITY;"
X = "ENTITY A; X : REAL; END_ENTITY; "
COLOUR = "TYPE Colour = ENUMERATION OF (RED, GREEN); END_TYPE; "
B = "ENTITY B; r : A; END_ENTITY; ENTITY A; N : REAL; INVERSE q : SET [0:?] OF B FOR r; WHERE w : SIZEOF(q) >= 1; END_ENTITY; "


def sequence(kind: str) -> str:
    return f"ENTITY A; V : {kind} OF REAL; WHERE h : HIINDEX(V) = 3; i : V[1] > 0; END_ENTITY;"


# (what it shows, declarations, rows of a model, the verdicts that EXPRESS gives, clauses that must be skipped)
# 1 holds, 0 fails. The verdicts were worked out from ISO 10303-11 by hand, not from any program's output.
CASES = [
    ("M1: `END_ENTITY junk` doesn't end an entity",
     "ENTITY A; X: REAL; UNIQUE u : X; END_ENTITY junk; WHERE r: X > 0; END_ENTITY;", "#1=A(1.);#2=A(-1.);",
     {("A.r", 1): 1, ("A.r", 2): 0}, []),
    ("M1: `END_FUNCTION junk` doesn't end a function",
     "FUNCTION F(x : REAL) : REAL; END_FUNCTION junk; ENTITY G; WHERE z : TRUE; END_ENTITY; END_FUNCTION; "
     "ENTITY A; X: REAL; WHERE r: X > 0; END_ENTITY;", "#1=A(1.);", {("A.r", 1): 1}, []),
    ("M3: an attribute of a referenced class", P + H, "#1=P(1.,$);#2=H(#1);", {("H.x", 2): 1, ("H.y", 2): 0}, []),
    ("M3: a subclass of the referenced class derives the attribute, so its slot is `*`", P + Q + H,
     "#1=Q(*,1.);#2=H(#1);", {("H.y", 2): 1}, ["H.x"]),
    ("M3: a subclass derives an attribute of its own superclass", P.replace("END_ENTITY", "WHERE x : X > 0; y : Y > 0; END_ENTITY") + Q,
     "#1=P(1.,-1.);#2=Q(*,1.);", {("P.y", 1): 0, ("P.y", 2): 1}, ["P.x"]),
    ("M3: HIINDEX and an index of an ARRAY from 1", sequence("ARRAY [1:3]"), "#1=A((1.,2.,3.));#2=A((-1.,2.,3.));",
     {("A.h", 1): 1, ("A.i", 1): 1, ("A.h", 2): 1, ("A.i", 2): 0}, []),
    ("M3: HIINDEX of an ARRAY [0:2] is 2, and V[1] is its second element", sequence("ARRAY [0:2]"),
     "#1=A((-1.,2.,3.));", {}, ["A.h", "A.i"]),
    ("M3: a LIST always starts at 1", sequence("LIST [1:?]"), "#1=A((1.,2.,3.));#2=A((-1.,2.));",
     {("A.h", 1): 1, ("A.i", 1): 1, ("A.h", 2): 0, ("A.i", 2): 0}, []),
    ("M3: an enumeration item", COLOUR + "ENTITY A; Kind : Colour; WHERE r : Kind = RED; n : Kind <> RED; END_ENTITY;",
     "#1=A(.RED.);#2=A(.GREEN.);", {("A.r", 1): 1, ("A.n", 1): 0, ("A.r", 2): 0, ("A.n", 2): 1}, []),
    ("M3: an attribute hides an enumeration item of the same name",
     COLOUR + "ENTITY A; Kind : Colour; Red : Colour; WHERE r : Kind = RED; q : Kind = Colour.GREEN; END_ENTITY;",
     "#1=A(.GREEN.,.GREEN.);", {("A.q", 1): 1}, ["A.r"]),
    ("M3: an inverse role", B, "#1=A(1.);#2=B(#1);#3=A(1.);", {("A.w", 1): 1, ("A.w", 3): 0}, []),
    ("M3: a subclass redeclares an inverse role",
     B + r"ENTITY C SUBTYPE OF (A); INVERSE SELF\A.q : SET [1:?] OF B FOR r; WHERE v : SIZEOF(q) >= 1; END_ENTITY;",
     "#1=C(1.);#2=B(#1);#3=C(1.);", {("C.v", 1): 1, ("C.v", 3): 0}, ["A.w"]),
    ("L5: a STEP file doubles both backslash and apostrophe",
     r"ENTITY A; N : STRING; WHERE b : N = 'a\b'; q : N = 'it''s'; e : N <> ''; END_ENTITY;",
     r"#1=A('a\\b');#2=A('it''s');#3=A('');",
     {("A.b", 1): 1, ("A.q", 1): 0, ("A.e", 1): 1, ("A.b", 2): 0, ("A.q", 2): 1, ("A.e", 2): 1,
      ("A.b", 3): 0, ("A.q", 3): 0, ("A.e", 3): 0}, []),
    ("NOT, AND, OR, XOR, an interval, and AND before OR",
     "ENTITY A; X : REAL; Y : REAL; WHERE a : (X > 0) AND (Y > 0); o : (X > 0) OR (Y > 0); x : (X > 0) XOR (Y > 0); "
     "n : NOT (X > 0); m : (X > 0) OR (X < 0) AND (Y > 0); i : {0 < X <= 2}; END_ENTITY;",
     "#1=A(1.,-1.);#2=A(-1.,-1.);#3=A(3.,1.);",
     {("A.a", 1): 0, ("A.o", 1): 1, ("A.x", 1): 1, ("A.n", 1): 0, ("A.m", 1): 1, ("A.i", 1): 1,
      ("A.a", 2): 0, ("A.o", 2): 0, ("A.x", 2): 0, ("A.n", 2): 1, ("A.m", 2): 0, ("A.i", 2): 0,
      ("A.a", 3): 1, ("A.o", 3): 1, ("A.x", 3): 0, ("A.n", 3): 0, ("A.m", 3): 1, ("A.i", 3): 0}, []),
    ("AND binds more tightly than `>`, so this compares X with a LOGICAL",
     "ENTITY A; X : REAL; Y : REAL; WHERE a : X > 0 AND Y > 0; END_ENTITY;", "#1=A(1.,1.);", {}, ["A.a"]),
    ("the order of rules is that of classes and then of labels",
     "ENTITY Z; X : REAL; WHERE b : X > 0; a : X < 0; END_ENTITY; ENTITY A; X : REAL; WHERE c : X = 0; END_ENTITY;",
     "#1=Z(1.);#2=A(0.);", {("A.c", 2): 1, ("Z.a", 1): 0, ("Z.b", 1): 1}, []),
    ("an attribute of a referenced row, and UNKNOWN (2) without one", X + "ENTITY B; R : OPTIONAL A; WHERE p : R.X > 0; END_ENTITY;",
     "#1=A(1.);#2=A(-1.);#3=B(#1);#4=B(#2);#5=B($);", {("B.p", 3): 1, ("B.p", 4): 0, ("B.p", 5): 2}, []),
    ("a subclass of the referenced class derives that attribute", X
     + r"ENTITY D SUBTYPE OF (A); DERIVE SELF\A.X : REAL := 1.0; END_ENTITY; ENTITY B; R : A; WHERE p : R.X > 0; END_ENTITY;",
     "#1=A(1.);#2=B(#1);", {}, ["B.p"]),
    ("the first, the last and every row of a list", X + "ENTITY C; L : LIST [1:?] OF A; WHERE f : L[1].X > 0; l : L[SIZEOF(L)].X > 0; "
     "n : SIZEOF(QUERY(t <* L | t.X > 0)) = 1; e : SIZEOF(QUERY(t <* L | t.X <= 0)) = 0; END_ENTITY;",
     "#1=A(1.);#2=A(-1.);#3=C((#1,#2));#4=C((#2,#1,#1));#5=C((#1));",
     {("C.f", 3): 1, ("C.l", 3): 0, ("C.n", 3): 1, ("C.e", 3): 0, ("C.f", 4): 0, ("C.l", 4): 1, ("C.n", 4): 0, ("C.e", 4): 0,
      ("C.f", 5): 1, ("C.l", 5): 1, ("C.n", 5): 1, ("C.e", 5): 1}, []),
    ("a SELECT value: a string, and the name of its type",
     "TYPE L = STRING; END_TYPE; TYPE K = L; END_TYPE; TYPE M = REAL; END_TYPE; TYPE S = SELECT (K, L, M); END_TYPE; "
     "ENTITY A; V : S; WHERE r : V = 'it''s'; n : V <> 'it''s'; t : 'SYNTH.L' IN TYPEOF(V); END_ENTITY; "
     "ENTITY B; V : S; WHERE m : 'SYNTH.M' IN TYPEOF(V); p : V > 0; END_ENTITY;",
     "#1=A(L('it''s'));#2=A(K('x'));#3=B(M(1.));#4=B(M(-1.));",
     {("A.r", 1): 1, ("A.n", 1): 0, ("A.t", 1): 1, ("A.r", 2): 0, ("A.n", 2): 1, ("A.t", 2): 1,
      ("B.m", 3): 1, ("B.p", 3): 1, ("B.m", 4): 1, ("B.p", 4): 0}, []),
    ("TYPEOF(x) = TYPEOF(y)", X + "TYPE L = STRING; END_TYPE; TYPE M = REAL; END_TYPE; TYPE S = SELECT (L, M); END_TYPE; "
     "ENTITY B; V : S; W : S; WHERE s : TYPEOF(V) = TYPEOF(W); d : TYPEOF(V) <> TYPEOF(W); END_ENTITY;",
     "#1=B(M(1.),M(2.));#2=B(M(1.),L('a'));", {("B.s", 1): 1, ("B.d", 1): 0, ("B.s", 2): 0, ("B.d", 2): 1}, []),
    ("SIZEOF(x) = y * z", "ENTITY T; W : INTEGER; H : INTEGER; P : LIST [1:?] OF INTEGER; WHERE a : SIZEOF(P) = (W * H); b : (H * W) = SIZEOF(P); END_ENTITY;",
     "#1=T(1,2,(7,8));#2=T(2,2,(7,8));", {("T.a", 1): 1, ("T.b", 1): 1, ("T.a", 2): 0, ("T.b", 2): 0}, []),
    ("two lists of lists of the same shape, and a mix-up of three", "ENTITY T; P : LIST [1:?] OF LIST [1:?] OF REAL; Q : LIST [1:?] OF LIST [1:?] OF REAL; R : LIST [1:?] OF LIST [1:?] OF REAL; "
     "WHERE s : (SIZEOF(P) = SIZEOF(Q)) AND (SIZEOF(P[1]) = SIZEOF(Q[1])); m : (SIZEOF(P) = SIZEOF(Q)) AND (SIZEOF(P[1]) = SIZEOF(R[1])); END_ENTITY;",
     "#1=T(((1.,2.)),((3.,4.)),((1.)));#2=T(((1.,2.)),((3.)),((1.)));#3=T(((1.),(2.)),((3.)),((1.)));",
     {("T.s", 1): 1, ("T.s", 2): 0, ("T.s", 3): 0}, ["T.m"]),
    ("a type name that isn't declared has no value", X + "ENTITY B; R : A; WHERE o : ('SYNTH.IFCSWEPTDISCSOLID' IN TYPEOF(R)) OR ('SYNTH.A' IN TYPEOF(R)); "
     "u : 'SYNTH.IFCSWEPTDISCSOLID' IN TYPEOF(R); z : 'SYNTH.NOTHING' IN TYPEOF(R); END_ENTITY;",
     "#1=A(1.);#2=B(#1);", {("B.o", 2): 1, ("B.u", 2): 0}, ["B.z"]),
    ("the function of another schema that has the name of an IFC function",
     "FUNCTION IfcLoopHeadToTail(x : A) : BOOLEAN; RETURN (FALSE); END_FUNCTION; ENTITY A; EdgeList : LIST [0:?] OF A; WHERE h : IfcLoopHeadToTail(SELF); END_ENTITY;",
     "#1=A(());", {}, ["A.h"]),
]


def test_rule_semantics(binary: Path, schemas_dir: Path):
    """The hand-computed verdicts of tests/wherevm.py, from the schema text to the verdict in one run of mode E."""
    total = 0
    jobs = []
    for name, header in (("IFC4_ADD2_TC1", "IFC4"), ("IFC4X3", "IFC4X3_ADD2")):
        schema = (schemas_dir / f"{name}.exp").read_bytes()
        comp = RuleCompiler(schemas_dir / f"{name}.exp")
        ids = {r["name"]: r["id"] for r in json.loads(run_expwherecli(binary, "M", schema)[1])["rules"]}
        for rule, rows, want in wherevm_tests.rule_cases(comp.is_x3):
            jobs.append((schema, ids[rule], rule, wherevm_tests.make_ifc(wherevm_tests.render_rows(comp, rows), schema=header), want))
    with ThreadPoolExecutor(8) as pool:
        reports = list(pool.map(lambda j: run_expwherecli(binary, "E", j[0], j[3]), jobs))
    for (_, rule_id, rule, _, want), (code, report) in zip(jobs, reports):
        assert code == 0, f"{rule}: mode E refused the model"
        got = {row: v for r, row, v in parse_report(report)[2] if r == rule_id}
        assert {k: got.get(k) for k in want} == want, f"{rule}: {got}, by hand {want}"
        total += len(want)
    assert (len(jobs), total) == HAND_COMPUTED, (len(jobs), total)
    print(f"Rule semantics: {total} hand-computed verdicts on {len(jobs)} rules match in mode E")


def test_function_bodies(binary: Path, schemas_dir: Path):
    """A clause that calls a schema function is compiled only for the function body that its recognizer was written for.

    One token more in a body has to put its callers among the skipped clauses, and only clauses that can reach it.
    """
    def skipped(text: str) -> set[str]:
        code, meta = run_expwherecli(binary, "M", text.encode("latin-1"))
        assert code == 0, code
        return set(json.loads(meta)["skipped"])

    source = (ROOT / "expwhere/src/lib.rt").read_text(encoding="utf-8")
    known = re.findall(r'if eq_bytes\(name, b"(IFC\w+)"\) \{ return if code == ', source)
    assert len(known) == 28 and len(set(known)) == 28, len(known)
    text = (schemas_dir / "IFC4_ADD2_TC1.exp").read_text(encoding="latin-1")
    before = skipped(text)
    layout = re.sub(r"(?m)^(FUNCTION \w+)$", r"\1 (* a remark *)", text)
    assert layout != text and skipped(layout) == before, "a remark changes what is compiled"

    def change(name: str) -> set[str]:
        changed, n = re.subn(rf"(?ims)(^FUNCTION {name}\b.*?)(^END_FUNCTION)", r"\1  SKIP;\n\2", text)
        assert n == 1, name
        return skipped(changed) - before

    with ThreadPoolExecutor(8) as pool:
        lost = dict(zip(known, pool.map(change, known)))
    assert all(lost.values()), [f for f, rules in lost.items() if not rules]
    print(f"Function bodies: a change of any of {len(known)} functions leaves its {min(map(len, lost.values()))} to "
          f"{max(map(len, lost.values()))} clauses skipped, {len(set().union(*lost.values()))} clauses in all")


# IFC2X3 clauses that say what an IFC4 clause with hand-computed verdicts in tests/wherevm.py says
SAME_TEXT = {
    "IFCAXIS2PLACEMENT3D.WR4": "IFCAXIS2PLACEMENT3D.AxisToRefDirPosition",
    "IFCCOMPLEXPROPERTY.WR22": "IFCCOMPLEXPROPERTY.WR22",
    "IFCCOMPOSITECURVE.WR41": "IFCCOMPOSITECURVE.CurveContinuous",
    "IFCCURVESTYLE.WR11": "IFCCURVESTYLE.MeasureOfWidth",
    "IFCDERIVEDUNIT.WR1": "IFCDERIVEDUNIT.WR1",
    "IFCEDGELOOP.WR1": "IFCEDGELOOP.IsClosed",
    "IFCEDGELOOP.WR2": "IFCEDGELOOP.IsContinuous",
    "IFCEXTRUDEDAREASOLID.WR31": "IFCEXTRUDEDAREASOLID.ValidExtrusionDirection",
    "IFCFILLAREASTYLE.WR11": "IFCFILLAREASTYLE.MaxOneColour",
    "IFCFILLAREASTYLE.WR13": "IFCFILLAREASTYLE.ConsistentHatchStyleDef",
    "IFCLOCALPLACEMENT.WR21": "IFCLOCALPLACEMENT.WR21",
    "IFCPATH.WR1": "IFCPATH.IsContinuous",
    "IFCPIXELTEXTURE.WR24": "IFCPIXELTEXTURE.SizeOfPixelList",
    "IFCPROPERTYBOUNDEDVALUE.WR21": "IFCPROPERTYBOUNDEDVALUE.SameUnitUpperLower",
    "IFCPROPERTYENUMERATION.WR01": "IFCPROPERTYENUMERATION.WR01",
    "IFCPROPERTYLISTVALUE.WR31": "IFCPROPERTYLISTVALUE.WR31",
    "IFCPROPERTYSET.WR32": "IFCPROPERTYSET.UniquePropertyNames",
    "IFCRELASSIGNS.WR1": "IFCRELASSIGNS.WR1",
    "IFCREVOLVEDAREASOLID.WR31": "IFCREVOLVEDAREASOLID.AxisStartInXY",
    "IFCREVOLVEDAREASOLID.WR32": "IFCREVOLVEDAREASOLID.AxisDirectionInXY",
    "IFCTABLE.WR1": "IFCTABLE.WR1",
    "IFCTABLE.WR2": "IFCTABLE.WR1",
    "IFCTABLE.WR3": "IFCTABLE.WR2",
    "IFCTEXTSTYLEFONTMODEL.WR31": "IFCTEXTSTYLEFONTMODEL.MeasureOfFontSize",
    "IFCTOPOLOGYREPRESENTATION.WR23": "IFCTOPOLOGYREPRESENTATION.WR23",
    "IFCTRIMMEDCURVE.WR41": "IFCTRIMMEDCURVE.Trim1ValuesConsistent",
    "IFCTRIMMEDCURVE.WR42": "IFCTRIMMEDCURVE.Trim2ValuesConsistent",
    "IFCUNITASSIGNMENT.WR01": "IFCUNITASSIGNMENT.WR01",
}


def ratios(i, *xs):
    return (i, "IfcCartesianPoint", {"Coordinates": "(" + ",".join(f"{x:.1f}" for x in xs) + ")"})


# The other IFC2X3 clauses that call a function or read several rows: (clause, rows, verdicts by hand)
IFC2X3_CASES = [
    ("IFC2DCOMPOSITECURVE.WR1", [
        (1, "IfcCompositeCurveSegment", {"Transition": ".CONTINUOUS."}), (2, "IfcCompositeCurveSegment", {"Transition": ".DISCONTINUOUS."}),
        (3, "Ifc2DCompositeCurve", {"Segments": "(#1,#1)"}), (4, "Ifc2DCompositeCurve", {"Segments": "(#1,#2)"})], {3: 1, 4: 0}),
    ("IFCPROPERTYENUMERATEDVALUE.WR1", [
        (1, "IfcPropertyEnumeration", {"EnumerationValues": "(IFCLABEL('a'),IFCLABEL('b'))"}),
        (2, "IfcPropertyEnumeratedValue", {"EnumerationValues": "(IFCLABEL('b'))", "EnumerationReference": "#1"}),
        (3, "IfcPropertyEnumeratedValue", {"EnumerationValues": "(IFCLABEL('b'),IFCLABEL('c'))", "EnumerationReference": "#1"}),
        (4, "IfcPropertyEnumeratedValue", {"EnumerationValues": "(IFCLABEL('c'))"})], {2: 1, 3: 0, 4: 1}),
    ("IFCPROPERTYTABLEVALUE.WR2", [
        (1, "IfcPropertyTableValue", {"DefiningValues": "(IFCLABEL('a'),IFCLABEL('b'))"}),
        (2, "IfcPropertyTableValue", {"DefiningValues": "(IFCLABEL('a'),IFCREAL(1.))"})], {1: 1, 2: 0}),
    ("IFCPROPERTYTABLEVALUE.WR3", [
        (1, "IfcPropertyTableValue", {"DefinedValues": "(IFCREAL(2.),IFCREAL(1.))"}),
        (2, "IfcPropertyTableValue", {"DefinedValues": "(IFCLABEL('a'),IFCREAL(1.))"})], {1: 1, 2: 0}),
    ("IFCRATIONALBEZIERCURVE.WR2", [
        ratios(1, 0, 0), ratios(2, 1, 0),
        (3, "IfcRationalBezierCurve", {"ControlPointsList": "(#1,#2)", "WeightsData": "(1.,2.)"}),
        (4, "IfcRationalBezierCurve", {"ControlPointsList": "(#1,#2)", "WeightsData": "(1.,0.)"}),
        (5, "IfcRationalBezierCurve", {"ControlPointsList": "(#1,#2)", "WeightsData": "(1.,-2.)"})], {3: 1, 4: 0, 5: 0}),
    ("IFCRELASSOCIATESMATERIAL.WR22", [
        (1, "IfcWall", {}), (2, "IfcWallType", {}), (3, "IfcProject", {}),
        (4, "IfcRelAssociatesMaterial", {"RelatedObjects": "(#1,#2)"}),
        (5, "IfcRelAssociatesMaterial", {"RelatedObjects": "(#1,#3)"})], {4: 1, 5: 0}),
    ("IFCSTRUCTURALSURFACEMEMBERVARYING.WR62", [
        ratios(1, 0, 0),
        (2, "IfcShapeRepresentation", {"Items": "(#1)"}), (3, "IfcShapeRepresentation", {"Items": "(#1,#1)"}),
        (4, "IfcShapeAspect", {"ShapeRepresentations": "(#2,#2)"}), (5, "IfcShapeAspect", {"ShapeRepresentations": "(#2,#3)"}),
        (6, "IfcStructuralSurfaceMemberVarying", {"VaryingThicknessLocation": "#4"}),
        (7, "IfcStructuralSurfaceMemberVarying", {"VaryingThicknessLocation": "#5"})], {6: 1, 7: 0}),
    ("IFCSTRUCTUREDDIMENSIONCALLOUT.WR31", [
        (1, "IfcAnnotationTextOccurrence", {"Name": "'unit text'"}), (2, "IfcAnnotationTextOccurrence", {"Name": "'other'"}),
        (3, "IfcAnnotationCurveOccurrence", {"Name": "'other'"}),
        (4, "IfcStructuredDimensionCallout", {"Contents": "(#1,#3)"}), (5, "IfcStructuredDimensionCallout", {"Contents": "(#1,#2)"})], {4: 1, 5: 0}),
]


def schema_fields(raw: bytes) -> dict[str, list[tuple[str, bool]]]:
    """The attributes of each entity in the order of a STEP row, and whether the entity derives them."""
    text = re.sub(r"\(\*.*?\*\)", " ", raw.decode("latin-1"), flags=re.DOTALL)
    own = {}
    for name, body in re.findall(r"^ENTITY (\w+)(.*?)^END_ENTITY", text, re.DOTALL | re.MULTILINE):
        parent = re.search(r"SUBTYPE OF \((\w+)\)", body)
        parts = re.split(r"^\s*(DERIVE|INVERSE|UNIQUE|WHERE)\b", body.split(";", 1)[1], flags=re.MULTILINE)
        derived = "".join(parts[i + 1] for i in range(1, len(parts), 2) if parts[i] == "DERIVE")
        own[name.upper()] = (parent and parent[1].upper(), re.findall(r"^\s*(\w+)\s*:(?!=)", parts[0], re.MULTILINE),
                             {x.upper() for x in re.findall(r"SELF\\\w+\.(\w+)\s*:", derived)})

    def fields(name):
        parent, names, derived = own[name]
        return [(n, d or n.upper() in derived) for n, d in (fields(parent) if parent else [])] + [(n, False) for n in names]

    return {name: fields(name) for name in own}


def test_ifc2x3_semantics(binary: Path, schemas_dir: Path):
    """Hand-computed verdicts for every IFC2X3 clause that calls a function or reads several rows."""
    schema = (schemas_dir / "IFC2X3_TC1.exp").read_bytes()
    fields = schema_fields(schema)
    ids = {r["name"]: r["id"] for r in json.loads(run_expwherecli(binary, "M", schema)[1])["rules"]}
    ifc4 = {rule: (rows, want) for rule, rows, want in wherevm_tests.rule_cases(False)}
    cases = [(rule, *ifc4[same]) for rule, same in SAME_TEXT.items()] + IFC2X3_CASES
    total = 0

    def judge(case):
        rule, rows, want = case
        lines = []
        for ident, entity, values in rows:
            entity = entity.replace("IfcAdvancedFace", "IfcFaceSurface")  # its supertype, which IFC2X3 has
            names = {n.upper(): v for n, v in values.items()}
            assert set(names) <= {n.upper() for n, _ in fields[entity.upper()]}, (rule, entity)
            lines.append(f"#{ident}={entity.upper()}({','.join('*' if d else names.get(n.upper(), '$') for n, d in fields[entity.upper()])});")
        code, report = run_expwherecli(binary, "E", schema, wherevm_tests.make_ifc(lines, schema="IFC2X3"))
        return code, {row: v for r, row, v in parse_report(report)[2] if r == ids[rule]} if code == 0 else None

    with ThreadPoolExecutor(8) as pool:
        for (rule, _, want), (code, got) in zip(cases, pool.map(judge, cases)):
            assert code == 0, f"{rule}: mode E refused the model"
            assert {k: got.get(k) for k in want} == want, f"{rule}: {got}, by hand {want}"
            total += len(want)
    print(f"IFC2X3 semantics: {total} hand-computed verdicts on {len(cases)} rules match in mode E")


def test_hand_written(binary: Path):
    """Verdicts that were worked out by hand, on schemas that separate right from wrong readings."""
    for name, declarations, rows, wanted, skipped in CASES:
        schema = f"SCHEMA SYNTH; {declarations} END_SCHEMA;".encode("ascii")
        code, text = run_expwherecli(binary, "M", schema)
        assert code == 0, name
        meta = json.loads(text)
        ids = {r["id"]: r["name"] for r in meta["rules"]}
        model = HEADER + rows.replace(";", ";\n").encode("ascii") + b"ENDSEC;\nEND-ISO-10303-21;\n"
        code, report = run_expwherecli(binary, "E", schema, model)
        assert code == 0, (name, code)
        counts, unchecked, verdicts = parse_report(report)
        found = {(ids[r], row): v for r, row, v in verdicts}
        assert found == wanted and len(verdicts) == len(wanted), f"{name}: {found}"
        assert unchecked == meta["skipped"] == skipped, f"{name}: skipped {unchecked}"
        assert counts == (len(ids), len(ids) + len(skipped)), name
        if name.startswith("the order"):
            assert list(ids.values()) == ["A.c", "Z.a", "Z.b"], ids
        print(f"  as worked out by hand: {name}")
    print(f"Hand-written schemas: {len(CASES)}/{len(CASES)}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("--bazel-bin", type=Path, default=DEFAULT_BAZEL_BIN)
    cli.add_argument("--ifc-lite", type=Path, default=DEFAULT_IFC_LITE)
    cli.add_argument("--dist", type=Path, default=DEFAULT_DIST)
    cli.add_argument("--skip-proofs", action="store_true")
    cli.add_argument("--jobs", type=int, default=6, help="proof trials that run at once")
    cli.add_argument("--threads", type=int, default=4, help="threads of each trial")
    args = cli.parse_args()

    schemas = args.ifc_lite / "packages/codegen/schemas"
    ac20 = args.ifc_lite / "apps/viewer/public/_fixtures/AC20-FZK-Haus.ifc"
    with tempfile.TemporaryDirectory(prefix="expwhere-") as tmp:
        binary = build_expwherecli(args.bazel_bin, Path(tmp) / "expwherecli")
        test_schema_compilation(binary, schemas, args.dist)
        test_ac20_parity(binary, schemas, ac20, args.dist)
        test_ifc2x3(binary, schemas, args.ifc_lite)
        test_corpus_117_parity(binary, schemas, args.ifc_lite, args.dist)
        test_refusals(binary, schemas, ac20, args.ifc_lite)
        test_hand_written(binary)
        test_rule_semantics(binary, schemas)
        test_ifc2x3_semantics(binary, schemas)
        test_function_bodies(binary, schemas)
        if not args.skip_proofs:
            check_proofs(args.bazel_bin, Path(tmp) / "proofs", args.jobs, args.threads)
    print("ALL expwhere/expwherecli CHECKS PASSED")


if __name__ == "__main__":
    main()
