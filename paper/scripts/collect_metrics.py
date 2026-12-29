#!/usr/bin/env python3
"""Compute every number in the paper from the repository, dist/ and the benchmark data.

Source counts come from the committed tree (git HEAD), so that edits in progress
cannot change them. Without a .git directory they come from the files on disk.

  collect_metrics.py                       write data/metrics.json and tables/*.tex
  collect_metrics.py --check               write nothing, exit 1 if anything differs
  collect_metrics.py --import-benchmark F  first reduce the raw benchmark report F to
                                           data/benchmark.json (no host name, no home paths)

Schemas are found through --schemas, $IFC_SCHEMAS or the values stored earlier in
data/metrics.json. They are needed only to ask dist/ifc-expwhere for its coverage.
"""
import argparse
import ast
from collections import OrderedDict
import hashlib
import io
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import tarfile
import tempfile

PAPER = Path(__file__).resolve().parents[1]
ROOT = PAPER.parent
TABLES = PAPER / "tables"
DATA = PAPER / "data"
SCHEMAS = ("IFC2X3_TC1", "IFC4_ADD2_TC1", "IFC4X1", "IFC4X2", "IFC4X3")
SKIP = {"paper", "standards", "dist", "docs", "tests", "tools", "scripts"}

# Crate, stage and one-line contract. Everything else in the table is counted.
STAGES = OrderedDict([
    ("Exchange syntax", ["scanner", "values", "envelope", "parser", "wire", "stepstr"]),
    ("Reference graph", ["ids", "refs", "graph", "lookup", "fields", "kinds"]),
    ("Schema compilers", ["expschema", "exptype", "expwhere"]),
    ("Field ledger", ["profile", "dispatch", "binding", "assessment", "signs", "globalid", "ledger"]),
    ("Declared types", ["reftypes", "conformance", "aggregate", "layout"]),
    ("Relations", ["inverses", "uniqueness", "project", "wr11", "roles", "sources", "chain"]),
    ("WHERE evaluation", ["wherevm", "logic"]),
    ("Exact arithmetic", ["bignat", "precision", "scale", "wide", "precise", "decimal", "fixed", "magnitude", "metric"]),
    ("Placement", ["placement", "compose", "frame"]),
    ("Certification", ["certify"]),
    ("Geometry queries", ["model", "shape", "dimensions", "segment", "exact"]),
    ("Single-token checks", ["negative", "positive", "required"]),
])


# ---- Sources

def tree(temp):
    """The committed tree, unpacked into TEMP, and its commit."""
    if (ROOT / ".git").exists():
        commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        data = subprocess.run(["git", "-C", str(ROOT), "archive", "HEAD"], check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            archive.extractall(temp, filter="data")
        return Path(temp), commit
    return ROOT, None


def strip(text, mark):
    """Lines that hold more than white space and a line comment."""
    return [line for line in text.splitlines() if line.strip() and not line.strip().startswith(mark)]


def generated(path):
    return "/src/" in f"/{path}" and bool(re.match(r"(ifc4|ifc4x3|relations4|relations4x3)\.rt$", path.name))


def sources(root):
    """Per top-level directory: targets, lines, contract clauses, declarations."""
    crates = {}
    for build in sorted(root.rglob("BUILD.bazel")):
        rel = build.parent.relative_to(root)
        if not rel.parts or rel.parts[0] in SKIP:
            continue
        rules = re.findall(r"^rattle_(library|binary)\(", build.read_text(encoding="utf-8"), re.MULTILINE)
        c = crates.setdefault(rel.parts[0], dict(libraries=0, binaries=0, code=0, generated=0, specs=0, proofs=0, ensures=0,
                                                 requires=0, spec_lemmas=0, proof_lemmas=0, definitions=0, total=0))
        c["libraries"] += rules.count("library")
        c["binaries"] += rules.count("binary")
    for path in sorted(root.rglob("*.rt")):
        rel = path.relative_to(root)
        if rel.parts[0] not in crates:
            continue
        c, text = crates[rel.parts[0]], path.read_text(encoding="utf-8")
        lines = strip(text, "//")
        c["generated" if generated(rel) else "code"] += len(lines)
        body = "\n".join(lines)
        c["ensures"] += len(re.findall(r"^\s*ensures\b", body, re.MULTILINE))
        c["requires"] += len(re.findall(r"^\s*requires\b", body, re.MULTILINE))
        if path.name == "lib.rt":
            c["total"] += "#![total]" in text
    for path in sorted(root.rglob("*.antt")):
        rel = path.relative_to(root)
        if rel.parts[0] not in crates:
            continue
        kind = "specs" if "specs" in rel.parts else "proofs"
        c, text = crates[rel.parts[0]], path.read_text(encoding="utf-8")
        lines = strip(text, "--")
        c[kind] += len(lines)
        c["definitions"] += sum(bool(re.match(r"(pub )?(abbrev|data|record)\b", line)) for line in lines)
        # A lemma is a top-level signature that is neither an abbreviation nor a data type.
        lemma = sum(bool(re.match(r"(pub )?(?!abbrev\b|data\b|record\b|mod\b|use\b|from\b|instance\b|ruleset\b)[^\s:(){}]+ :( |$)", line))
                    for line in lines)
        c["spec_lemmas" if kind == "specs" else "proof_lemmas"] += lemma
    return crates


def escapes(root):
    """Holes in proofs and opt-outs in build files. All of these should be zero."""
    out = dict(axiom=0, unproved=0, unsafe=0)
    for path in root.rglob("*"):
        if not path.is_file() or path.relative_to(root).parts[0] in SKIP:
            continue
        if path.suffix == ".antt":
            body = "\n".join(strip(path.read_text(encoding="utf-8"), "--"))
            out["axiom"] += len(re.findall(r"\b(axiom|postulate|sorry|admit)\b", body))
        elif path.suffix == ".rt":
            body = "\n".join(strip(path.read_text(encoding="utf-8"), "//"))
            out["unsafe"] += len(re.findall(r"\b(unsafe|extern)\b", body))
        elif path.name == "BUILD.bazel":
            text = path.read_text(encoding="utf-8")
            out["unproved"] += len(re.findall(r"proved\s*=\s*False|unproved|axioms\s*=|foreign", text))
    return out


# ---- Negative controls

def literal(node, names=None):
    """A literal that may also splice in a constant of the same file, as in ("op 43", "f", *FLIP)."""
    if isinstance(node, (ast.List, ast.Tuple)):
        out = []
        for item in node.elts:
            value = literal(item.value if isinstance(item, ast.Starred) else item, names)
            out.extend(value) if isinstance(item, ast.Starred) else out.append(value)
        return tuple(out) if isinstance(node, ast.Tuple) else out
    if isinstance(node, ast.Name) and names:
        return literal(names[node.id], names)
    return ast.literal_eval(node)


def constants(path):
    """Module-level NAME = value assignments."""
    return {t.id: node.value for node in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(node, ast.Assign)
            for t in node.targets if isinstance(t, ast.Name)}


def assigned(path, name):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    raise SystemExit(f"{path}: no {name}")


def mutants(root):
    """Every (suite, crate, name, function, before, after) that the test suites define."""
    tests, out = root / "tests", []

    def add(suite, crate, rows):
        for row in rows:
            name, function, before, after = row
            out.append((suite, crate, name, function, before, after))

    scanner = literal(assigned(tests / "mutations.py", "MUTATIONS"))
    controls = assigned(tests / "mutations.py", "CONTROLS")
    for key, value in zip(controls.keys, controls.values):
        rows = scanner if isinstance(value, ast.Name) else literal(value)
        add("mutations.py", literal(key), rows)
    for crate, rows in literal(assigned(tests / "step_extensions.py", "CONTROLS")).items():
        add("step_extensions.py", crate, rows)
    for name in ("WHEREVM_MUTATIONS", "NEW_OP_MUTATIONS", "INDEX_MUTATIONS"):
        add("wherevm.py", "wherevm", literal(assigned(tests / "wherevm.py", name), constants(tests / "wherevm.py")))
    add("exptype.py", "exptype", literal(assigned(tests / "exptype.py", "CONTROLS")))
    add("expwhere.py", "expwhere", literal(assigned(tests / "expwhere.py", "CONTROLS")))
    add("reftypes.py", "reftypes", literal(assigned(tests / "reftypes.py", "CONTROLS")))
    add("certify.py", "certify", literal(assigned(tests / "certify.py", "controls")))
    add("stepstr.py", "stepstr", literal(assigned(tests / "stepstr.py", "STEPSTR_MUTATIONS")))
    add("uniqueness_stepstr.py", "uniqueness", literal(assigned(tests / "uniqueness_stepstr.py", "CONTROLS")))
    return out


def recorded():
    """The control counts and commit in dist/verification.txt."""
    text = (ROOT / "dist/verification.txt").read_text(encoding="utf-8")
    line = next(line for line in text.splitlines() if "controls rejected" in line)
    pairs = [(int(a), int(b)) for a, b in re.findall(r"(\d+)/(\d+)", line.split("controls rejected")[0])]  # rule counts follow
    out = dict(commit=re.search(r"^Final commit ([0-9a-f]{40})", text, re.MULTILINE)[1],
               rejected=sum(a for a, _ in pairs), run=sum(b for _, b in pairs))
    # Suites that were run again because verification.txt has an old count for them.
    path = PAPER / "artifact/results/control-reruns.json"
    for again in json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []:
        if again["commit"] == out["commit"]:
            for key in ("rejected", "run"):
                out[key] += again[key] - again["recorded"]
    return out


# ---- Artifacts

def dist():
    sums, bad = (ROOT / "dist/SHA256SUMS").read_text(encoding="utf-8").split("\n"), []
    names = [line.split("  ")[1] for line in sums if line]
    for line in filter(None, sums):
        digest, name = line.split("  ")
        if hashlib.sha256((ROOT / "dist" / name).read_bytes()).hexdigest() != digest:
            bad.append(name)
    if bad:
        raise SystemExit(f"dist/ does not match SHA256SUMS: {bad}")
    return dict(binaries=sum(n.startswith("ifc-") for n in names), files=len(names))


def expwhere(directory, old):
    """What the shipped ifc-expwhere compiles of each schema."""
    if directory is None:
        if not old:
            raise SystemExit("Pass --schemas or set IFC_SCHEMAS: the coverage of ifc-expwhere has to be measured once")
        digest = hashlib.sha256((ROOT / "dist/ifc-expwhere").read_bytes()).hexdigest()
        if old["binary_sha256"] != digest or "bundles_equal" not in old:
            raise SystemExit("dist/ifc-expwhere has changed or was not measured fully: pass --schemas to measure its coverage again")
        return old
    out = dict(binary_sha256=hashlib.sha256((ROOT / "dist/ifc-expwhere").read_bytes()).hexdigest(), schemas={}, bundles_equal=True)
    for name, key in (("IFC4_ADD2_TC1", "ifc4"), ("IFC4X3", "ifc4x3")):
        source = (Path(directory) / f"{name}.exp").read_bytes()
        for tool, mode, kind in (("ifc-expwhere", b"B", "wherebin"), ("ifc-exptype", b"T", "typebin")):
            made = subprocess.run([str(ROOT / "dist" / tool)], input=mode + b"\n%d\n" % len(source) + source, capture_output=True, check=True).stdout
            out["bundles_equal"] &= made == (ROOT / f"dist/{key}.{kind}").read_bytes()
    for name in SCHEMAS:
        source = (Path(directory) / f"{name}.exp").read_bytes()
        run = subprocess.run([str(ROOT / "dist/ifc-expwhere")], input=b"M\n%d\n" % len(source) + source, capture_output=True, check=True)
        report = json.loads(run.stdout)
        out["schemas"][name] = dict(sha256=hashlib.sha256(source).hexdigest(), compiled=report["compiled"], total=report["total"])
        if report["compiled"] + len(report["skipped"]) != report["total"]:
            raise SystemExit(f"{name}: ifc-expwhere lost a clause")
    return out


def bundles():
    out = {}
    for key, name in (("IFC4", "ifc4"), ("IFC4X3", "ifc4x3")):
        d = json.loads((ROOT / f"dist/{name}.where.json").read_text(encoding="utf-8"))
        if len(d["rules"]) != d["compiled"]:
            raise SystemExit(f"{name}: rule count differs from the header")
        out[key] = dict(schema=d["schema"], compiled=d["compiled"], total=d["total"])
    return out


def ac20():
    load = lambda n: json.loads((ROOT / f"dist/{n}.json").read_text(encoding="utf-8"))
    audit, entities, parity, corpus = load("ac20-audit"), load("ac20-entities"), load("ifc-parity"), load("ifc-corpus")
    inventory = load("express-inventory")["schemas"]
    failed = {}
    for issue in entities["issues"]:
        rule = f"{issue['entity']}.{issue['rule']}" if isinstance(issue, dict) and "entity" in issue and "rule" in issue else str(issue)
        failed[rule] = failed.get(rule, 0) + 1
    s = audit["summary"]
    return dict(
        instances=s["instances"], fields=s["ledger_fields"], findings=s["findings"], structural=s["structural"],
        where_pass=s["entity_where"]["pass"], where_fail=s["entity_where"]["fail"], applications=entities["applications"],
        exercised=entities["exercised"], matched=parity["ac20"]["matched"], oracle=parity["ac20"]["oracle"],
        oracle_version=parity["oracle_version"], corpus_mutants=sum(parity["mutations"].values()), corpus_bases=len(parity["bases"]),
        mutation_outcomes=parity["mutations"], framing_files=len(corpus["files"]), framing_rows=corpus["matched_rows"],
        inventory={("IFC4" if "IFC4_" in k else "IFC4X3"): v["totals"] for k, v in inventory.items()},
        entities={("IFC4" if "IFC4_" in k else "IFC4X3"): v["blocks"]["ENTITY"] for k, v in inventory.items()})


def oracle():
    """The direct comparison with IfcOpenShell that scripts/compare_oracle.py recorded."""
    d = json.loads((DATA / "oracle.json").read_text(encoding="utf-8"))
    for name, digest in d["binaries"].items():
        if hashlib.sha256((ROOT / "dist" / name).read_bytes()).hexdigest() != digest:
            raise SystemExit(f"dist/{name} has changed: run scripts/compare_oracle.py again")
    return dict(oracle=d["oracle"], total=d["total"], ac20=d["ac20"])


# ---- Benchmark

def import_benchmark(path):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    keep = ("runs", "seed", "wall", "rss", "input", "comparison", "kernel", "cpu", "load_average_before", "load_average_after")
    files = {}
    for name, f in sorted(raw["files"].items()):
        short = name.split("/tests/models/")[-1]
        if short.startswith("/") or short in files:
            raise SystemExit(f"unexpected model path {name}")
        tools = {}
        for tool, r in f["tools"].items():
            if "status" not in r:
                tools[tool] = dict(skipped=r["skipped"])
                continue
            tools[tool] = {k: r[k] for k in ("status", "records", "input_bytes", "wall_s", "peak_rss_kib")}
            tools[tool]["samples_s"] = [s["wall_s"] for s in r.get("samples", [])]
        files[short] = dict(bytes=f["bytes"], sha256=f["sha256"], schema=f["schema"], tools=tools)
    build = {k: raw["rust_build"][k] for k in ("commit", "toolchain", "profile", "rustc", "lock_sha256", "binary_sha256")}
    out = dict(source_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), method={k: raw["method"][k] for k in keep},
               logical_cpus=len(raw["method"]["cpu_affinity"]), scopes=raw["scopes"], rust_build=build,
               rattle_binaries={k: v["sha256"] for k, v in raw["rattle_binaries"].items()}, files=files)
    DATA.mkdir(exist_ok=True)
    (DATA / "benchmark.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")


def cohort(files, names, tool):
    runs = [files[n]["tools"][tool] for n in names]
    size, wall = sum(r["input_bytes"] for r in runs), sum(r["wall_s"] for r in runs)
    # The same quotient for each of the five repetitions shows how stable the total is.
    spread = [size / sum(r["samples_s"][i] for r in runs) / 1e6 for i in range(5)] if all(len(r["samples_s"]) == 5 for r in runs) else []
    return dict(files=len(runs), records=sum(r["records"] or 0 for r in runs), bytes=size, wall_ms=wall * 1e3, mb_s=size / wall / 1e6,
                low=min(spread, default=None), high=max(spread, default=None),
                median_mb_s=statistics.median(r["input_bytes"] / r["wall_s"] / 1e6 for r in runs),
                peak_mib=max(r["peak_rss_kib"] for r in runs) / 1024)


def benchmark():
    b = json.loads((DATA / "benchmark.json").read_text(encoding="utf-8"))
    files = b["files"]
    ok = lambda n, t: files[n]["tools"][t].get("status") == 0
    both = [n for n in files if ok(n, "ifc-bind") and ok(n, "typecli")]
    large = [n for n in files if files[n]["bytes"] >= 1_000_000]
    out = dict(cpu=b["method"]["cpu"], kernel=b["method"]["kernel"], logical_cpus=b["logical_cpus"],
               load=[round(b["method"]["load_average_before"][0], 1), round(b["method"]["load_average_after"][0], 1)],
               runs=b["method"]["runs"], rust_commit=b["rust_build"]["commit"], rustc=b["rust_build"]["rustc"].splitlines()[0],
               bytes=sum(f["bytes"] for f in files.values()), cohorts={})
    for key, names, tools in (("all", list(files), ("ifc-scan", "ifc-parse", "ifc-audit", "rust-scan", "rust-parse")),
                              ("large", large, ("ifc-scan", "ifc-parse", "ifc-audit", "rust-scan", "rust-parse")),
                              ("bound", both, ("ifc-scan", "ifc-parse", "ifc-audit", "ifc-bind", "typecli", "rust-scan", "rust-parse"))):
        out["cohorts"][key] = {t: cohort(files, [n for n in names if ok(n, t)], t) for t in tools}
    faster = [n for n in files if files[n]["tools"]["ifc-parse"]["wall_s"] < files[n]["tools"]["rust-parse"]["wall_s"]]
    out["parse_faster_than_rust"] = len(faster)
    out["large_faster_than_rust"] = len(set(faster) & set(large))
    out["bind_refused"] = sum(files[n]["tools"]["ifc-bind"].get("status") not in (0, None) for n in files)
    out["bind_skipped"] = sum("skipped" in files[n]["tools"]["ifc-bind"] for n in files)
    out["records_agree"] = all(files[n]["tools"]["ifc-parse"]["records"] == files[n]["tools"]["rust-parse"]["records"] for n in files)
    shipped = dict((n, d) for d, n in (line.split("  ") for line in (ROOT / "dist/SHA256SUMS").read_text().splitlines()))
    alias = {"ifc-audit": "ifc-check", "typecli": "ifc-type"}
    out["changed_since"] = sorted(alias.get(k, k) for k, v in b["rattle_binaries"].items() if shipped.get(alias.get(k, k)) != v)
    return out


# ---- LaTeX

def n(value):
    return f"{value:,}".replace(",", "{,}")


def tt(text):
    return "\\texttt{" + text.replace("_", "\\_") + "}"


def table(spec, head, rows):
    return "\\begin{tabular}{" + spec + "}\n\\toprule\n" + head + " \\\\\n\\midrule\n" + "\n".join(rows) + "\n\\bottomrule\n\\end{tabular}\n"


def crates_table(m):
    crates, rows, seen = m["crates"], [], set()
    groups = list(STAGES.items())
    clis = sorted(k for k, v in crates.items() if v["binaries"])
    for stage, names in groups + [("Command-line programs", clis)]:
        missing = [x for x in names if x not in crates]
        if missing:
            raise SystemExit(f"unknown crates {missing}")
        seen |= set(names)
        total = lambda key: sum(crates[x][key] for x in names)
        count = total("libraries") + total("binaries")
        rows.append(" & ".join([stage, n(count), n(total("code")), n(total("specs")), n(total("proofs")), n(total("ensures")),
                                n(total("spec_lemmas") + total("proof_lemmas"))]) + " \\\\")
    if set(crates) - seen:
        raise SystemExit(f"crates without a stage: {sorted(set(crates) - seen)}")
    t = m["totals"]
    rows += ["\\midrule", " & ".join(["\\textbf{Total}", n(t["crates"]), n(t["code"]), n(t["specs"]), n(t["proofs"]), n(t["ensures"]),
                                      n(t["lemmas"])]) + " \\\\"]
    return table("lrrrrrr", "Stage & Crates & Code & Specs & Proofs & \\texttt{ensures} & Lemmas", rows)


def mutations_table(m):
    label = {"mutations.py": "Library crates", "wherevm.py": "\\texttt{wherevm}, opcodes 0--62", "expwhere.py": "\\texttt{expwhere} (incl.\\ W1--W8)",
             "exptype.py": "\\texttt{exptype}", "reftypes.py": "\\texttt{reftypes}, numeric ranges", "certify.py": "\\texttt{certify} (incl.\\ C1, C2, H1, M1)", "stepstr.py": "\\texttt{stepstr}",
             "uniqueness_stepstr.py": "\\texttt{uniqueness} with \\texttt{stepstr}", "step_extensions.py": "Exchange syntax extensions"}
    rows = [f"{label[s]} & {tt(s)} & {v['crates']} & {v['mutants']} \\\\" for s, v in m["mutants"]["suites"].items()]
    rows += ["\\midrule", f"\\textbf{{Total}} & & {m['mutants']['crates']} & {m['mutants']['total']} \\\\"]
    if m["mutants"]["review_total"]:
        rows.append(f"Review replay (V1--V5, C1a--c) & {tt('review_mutants.py')} & 2 & {m['mutants']['review_total']} \\\\")
    return table("llrr", "Target & Suite & Crates & Mutants", rows)


def benchmarks_table(m):
    names = {"ifc-scan": "\\texttt{ifc-scan}", "ifc-parse": "\\texttt{ifc-parse}", "ifc-audit": "\\texttt{ifc-check}", "ifc-bind": "\\texttt{ifc-bind}",
             "typecli": "\\texttt{ifc-type}", "rust-scan": "Rust scan", "rust-parse": "Rust parse"}
    rows = []
    title = {"all": "All files", "large": "Files of at least 1\\,MB", "bound": "Files accepted by all programs"}
    for key, tools in m["benchmark"]["cohorts"].items():
        rows.append(("\\midrule\n" if rows else "") + f"\\multicolumn{{7}}{{l}}{{\\emph{{{title[key]}}}}} \\\\")
        for tool, c in tools.items():
            rows.append(f"{names[tool]} & {c['files']} & {n(c['records']) if c['records'] else '--'} & {c['wall_ms']:.1f} & {c['mb_s']:.1f} & "
                        f"{c['low']:.0f}--{c['high']:.0f} & {c['peak_mib']:.1f} \\\\")
    return table("lrrrrrr", "Program & Files & Records & Time (ms) & MB/s & Range & RSS (MiB)", rows)


def where_table(m):
    rows, vm = [], m["wherevm"]
    for name, s in m["expwhere"]["schemas"].items():
        key = {"IFC4_ADD2_TC1": "IFC4", "IFC4X3": "IFC4X3"}.get(name)
        shipped = f"{vm[key]['compiled']}" if key else "--"
        rows.append(f"{name.replace('_', chr(92) + '_')} & {s['total']} & {shipped} & {s['compiled']} & {100 * s['compiled'] / s['total']:.1f}\\% \\\\")
    a, b = m["where_total"], m["expwhere_two"]
    rows += ["\\midrule", f"IFC4 and IFC4X3 & {n(a['total'])} & {n(a['compiled'])} & {n(b['compiled'])} & {100 * b['compiled'] / b['total']:.1f}\\% \\\\"]
    return table("lrrrr", "Schema & Clauses & Shipped bundle & \\texttt{expwhere} & Share", rows)


def expwhere_note(m):
    """What the verified compilers contribute to the released bundles, checked byte for byte when the schemas are at hand."""
    text = ("The released rule and type bundles for IFC4 and IFC4X3 are byte for byte the output of the verified \\texttt{expwhere} and "
            "\\texttt{exptype} for the published schemas. No Python program writes them any more. ")
    left = m["where_total"]["total"] - m["expwhere_two"]["compiled"]
    if not m["expwhere"].get("bundles_equal"):
        raise SystemExit("the bundles in dist/ are not the output of the verified compilers")
    return (text + f"{n(m['expwhere_two']['compiled'])} of {n(m['where_total']['total'])} entity clauses are compiled, and {left} is not. "
            "The theorem of \\texttt{expwhere} does not say which clauses it skips, and for clauses with quantifiers, inverse attributes or schema functions it "
            "says little about the meaning of the program. Tests cover these parts.\n")


def macros(m):
    t, a, b, o = m["totals"], m["ac20"], m["benchmark"]["cohorts"], m["oracle"]["total"]
    pct = lambda x, y: f"{100 * x / y:.1f}"
    v = OrderedDict(
        Commit=(m["commit"] or "unknown")[:7], Crates=n(t["crates"]), Libraries=n(t["libraries"]), Binaries=n(t["binaries"]), TotalCrates=n(t["total"]),
        CodeLines=n(t["code"]), GeneratedLines=n(t["generated"]), SpecLines=n(t["specs"]), ProofLines=n(t["proofs"]),
        ProofRatio=f"{(t['specs'] + t['proofs']) / t['code']:.1f}", Ensures=n(t["ensures"]), Requires=n(t["requires"]), Lemmas=n(t["lemmas"]),
        ProofLemmas=n(t["proof_lemmas"]), SpecLemmas=n(t["spec_lemmas"]), Definitions=n(t["definitions"]),
        Mutants=n(m["mutants"]["total"]), MutantsDistinct=n(m["mutants"]["distinct"]), MutantCrates=n(m["mutants"]["crates"]),
        ReviewMutants=n(m["mutants"]["review_total"]), WherevmMutants=n(m["mutants"]["suites"]["wherevm.py"]["mutants"]),
        ExpwhereMutants=n(m["mutants"]["suites"]["expwhere.py"]["mutants"]),
        WhereTotal=n(m["where_total"]["total"]), WhereCompiled=n(m["where_total"]["compiled"]),
        WhereFour=m["wherevm"]["IFC4"]["compiled"], WhereFourTotal=m["wherevm"]["IFC4"]["total"],
        WhereFourX=m["wherevm"]["IFC4X3"]["compiled"], WhereFourXTotal=m["wherevm"]["IFC4X3"]["total"],
        ExpwhereCompiled=n(m["expwhere_two"]["compiled"]), ExpwhereSkipped=n(m["expwhere_two"]["total"] - m["expwhere_two"]["compiled"]),
        ExpwherePercent=pct(m["expwhere_two"]["compiled"], m["expwhere_two"]["total"]),
        InverseFour=a["inventory"]["IFC4"]["ENTITY.INVERSE"], InverseFourX=a["inventory"]["IFC4X3"]["ENTITY.INVERSE"],
        EntitiesFour=a["entities"]["IFC4"], EntitiesFourX=a["entities"]["IFC4X3"],
        AcInstances=n(a["instances"]), AcFields=n(a["fields"]), AcMatched=n(m["oracle"]["ac20"]["matched"]), AcOracle=n(m["oracle"]["ac20"]["oracle"]),
        AcWhere=n(m["oracle"]["ac20"]["where"]), AcOther=n(m["oracle"]["ac20"]["fields"]),
        AcApplications=n(a["applications"]), AcPass=n(a["where_pass"]), AcExercised=n(a["exercised"]),
        OracleCached=n(o["cached"]), OracleCompared=n(o["compared"]), OracleRefused=n(o["refused"]), OracleApplications=n(o["applications"]),
        OracleAgree=n(o["agree"]), OracleDiffer=n(o["only_verified"] + o["only_oracle"]), OracleUndecided=n(o["oracle_undecided"]),
        OracleUnknown=n(o["unknown"]), CorpusFiles=n(o["corpus_files"]), CorpusMutants=n(a["corpus_mutants"]), CorpusCompared=n(o["corpus_compared"]),
        CorpusAgree=n(o["corpus_agree"]),
        BenchFiles=n(b["all"]["ifc-parse"]["files"]), BenchRecords=n(b["all"]["ifc-parse"]["records"]), BenchMB=f"{m['benchmark']['bytes'] / 1e6:.1f}",
        ParseSpeed=f"{b['all']['ifc-parse']['mb_s']:.1f}", ParseLow=f"{b['all']['ifc-parse']['low']:.0f}", ParseHigh=f"{b['all']['ifc-parse']['high']:.0f}",
        RustParseSpeed=f"{b['all']['rust-parse']['mb_s']:.1f}", RustScanSpeed=f"{b['all']['rust-scan']['mb_s']:.1f}",
        ScanSpeed=f"{b['all']['ifc-scan']['mb_s']:.1f}", CheckSpeed=f"{b['all']['ifc-audit']['mb_s']:.1f}",
        BindSpeed=f"{b['bound']['ifc-bind']['mb_s']:.1f}", TypeSpeed=f"{b['bound']['typecli']['mb_s']:.1f}",
        BoundFiles=n(b["bound"]["ifc-bind"]["files"]), BoundRecords=n(b["bound"]["ifc-bind"]["records"]),
        BoundParseSpeed=f"{b['bound']['ifc-parse']['mb_s']:.1f}", BoundRustParseSpeed=f"{b['bound']['rust-parse']['mb_s']:.1f}",
        LargeFiles=n(b["large"]["ifc-parse"]["files"]), LargeParseSpeed=f"{b['large']['ifc-parse']['mb_s']:.1f}",
        LargeRustParseSpeed=f"{b['large']['rust-parse']['mb_s']:.1f}", LargeFaster=n(m["benchmark"]["large_faster_than_rust"]),
        LargeShare=pct(b["large"]["ifc-parse"]["bytes"], m["benchmark"]["bytes"]),
        MedianParse=f"{b['all']['ifc-parse']['median_mb_s']:.1f}", MedianRustParse=f"{b['all']['rust-parse']['median_mb_s']:.1f}",
        ParseFaster=n(m["benchmark"]["parse_faster_than_rust"]), ParseRss=f"{b['all']['ifc-parse']['peak_mib']:.1f}",
        RustParseRss=f"{b['all']['rust-parse']['peak_mib']:.1f}", BindRss=f"{b['bound']['ifc-bind']['peak_mib']:.1f}",
        TypeRss=f"{b['bound']['typecli']['peak_mib']:.1f}", RustScanFactor=f"{b['all']['rust-scan']['mb_s'] / b['all']['ifc-scan']['mb_s']:.1f}",
        BenchLoadBefore=m["benchmark"]["load"][0], BenchLoadAfter=m["benchmark"]["load"][1], BenchCpus=m["benchmark"]["logical_cpus"],
        BindSkipped=m["benchmark"]["bind_skipped"], BindRefused=m["benchmark"]["bind_refused"])
    # Digits are not allowed in macro names, so the names are words.
    return "% Written by scripts/collect_metrics.py. Do not edit.\n" + "".join(f"\\newcommand{{\\{k}}}{{{x}}}\n" for k, x in v.items())


# ---- Main

def collect(schemas):
    metrics = DATA / "metrics.json"
    old = json.loads(metrics.read_text(encoding="utf-8")) if metrics.is_file() else {}
    with tempfile.TemporaryDirectory(prefix="metrics-") as temp:
        root, commit = tree(temp)
        crates, holes, found = sources(root), escapes(root), mutants(root)
    commit = commit or old.get("commit")
    keys = ("libraries", "binaries", "code", "generated", "specs", "proofs", "ensures", "requires", "spec_lemmas", "proof_lemmas", "definitions", "total")
    totals = {k: sum(c[k] for c in crates.values()) for k in keys}
    totals.update(crates=totals["libraries"] + totals["binaries"], lemmas=totals["spec_lemmas"] + totals["proof_lemmas"])
    if any(holes.values()):
        raise SystemExit(f"proof holes or opt-outs found: {holes}")
    suites = OrderedDict()
    for suite, crate, *_ in found:
        suites.setdefault(suite, dict(mutants=0, crates=set()))
        suites[suite]["mutants"] += 1
        suites[suite]["crates"].add(crate)
    record, review = recorded(), PAPER / "artifact/results/review-mutants.json"
    replay = json.loads(review.read_text(encoding="utf-8")) if review.is_file() else []
    if not all(r["rejected"] for r in replay):
        raise SystemExit("a review mutant was accepted")
    if commit == record["commit"] and not record["rejected"] == record["run"] == len(found):
        raise SystemExit(f"dist/verification.txt records {record}, the suites define {len(found)} controls")
    vm, ex = bundles(), expwhere(schemas, old.get("expwhere"))
    two = [ex["schemas"][s] for s in ("IFC4_ADD2_TC1", "IFC4X3")]
    total = lambda rows: dict(compiled=sum(r["compiled"] for r in rows), total=sum(r["total"] for r in rows))
    return dict(
        commit=commit, dist_commit=record["commit"], totals=totals, crates=crates, holes=holes,
        mutants=dict(total=len(found), distinct=len({(c, b, a) for _, c, _, _, b, a in found}), crates=len({c for _, c, *_ in found}),
                     recorded=record, review_total=len(replay),
                     suites={k: dict(mutants=v["mutants"], crates=len(v["crates"])) for k, v in suites.items()}),
        dist=dist(), wherevm=vm, where_total=total(list(vm.values())), expwhere=ex, expwhere_two=total(two), ac20=ac20(), oracle=oracle(), benchmark=benchmark())


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("--schemas", type=Path, default=os.environ.get("IFC_SCHEMAS"))
    cli.add_argument("--import-benchmark", type=Path)
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    if args.import_benchmark:
        import_benchmark(args.import_benchmark)
    m = collect(args.schemas)
    files = {DATA / "metrics.json": json.dumps(m, indent=1) + "\n", TABLES / "crates.tex": crates_table(m), TABLES / "mutations.tex": mutations_table(m),
             TABLES / "benchmarks.tex": benchmarks_table(m), TABLES / "where_coverage.tex": where_table(m),
             TABLES / "expwhere_note.tex": expwhere_note(m), TABLES / "macros.tex": macros(m)}
    stale = [p for p, text in files.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
    if args.check:
        if stale:
            raise SystemExit("out of date: " + ", ".join(str(p.relative_to(PAPER)) for p in stale))
    else:
        for path, text in files.items():
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding="utf-8")
    t, c = m["totals"], m["benchmark"]["cohorts"]
    print(f"commit {(m['commit'] or '?')[:7]}, dist/ built from {m['dist_commit'][:7]}")
    print(f"crates {t['crates']} ({t['libraries']} libraries, {t['binaries']} programs), #![total] in {t['total']}")
    print(f"lines: code {t['code']} (+ {t['generated']} generated tables), specs {t['specs']}, proofs {t['proofs']}")
    print(f"ensures {t['ensures']}, requires {t['requires']}, lemmas {t['lemmas']}, axioms and opt-outs {sum(m['holes'].values())}")
    print(f"mutants {m['mutants']['total']} ({m['mutants']['distinct']} distinct) in {m['mutants']['crates']} crates, review replay {m['mutants']['review_total']}")
    print(f"WHERE: wherevm {m['where_total']}, expwhere {m['expwhere_two']}")
    for name, tools in c.items():
        print(f"{name}: " + ", ".join(f"{k} {v['mb_s']:.1f}" for k, v in tools.items()) + " MB/s")
    if m["benchmark"]["changed_since"]:
        print("binaries that differ from the benchmarked ones: " + ", ".join(m["benchmark"]["changed_since"]))
    print("all outputs are up to date" if args.check else f"wrote {len(files)} files")


if __name__ == "__main__":
    main()
