#!/usr/bin/env python3
"""Measure installed Rattle tools and IFC-Lite core on local STEP fixtures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
IFCLITE = Path.home() / "build-workers/ifc-lite"
AC20 = "ara3d/AC20-FZK-Haus.ifc"
RUNS = 5
SEED = 6367
DECLARED = re.compile(rb"\bFILE_SCHEMA\s*\(", re.I)
HEADER = re.compile(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", re.I)
DATA = re.compile(rb"\bDATA\s*;", re.I)
ENDSEC = re.compile(rb"\bENDSEC\s*;", re.I)
STEP_TOKEN = re.compile(rb"/\*.*?\*/|'(?:''|[^'])*'", re.S)

RUST = r'''
use ifc_lite_core::parser::{parse_entity, EntityScanner};
use std::io::{self, Read};

fn main() -> io::Result<()> {
    let parse = std::env::args().nth(1).as_deref() == Some("parse");
    let mut source = Vec::new();
    io::stdin().read_to_end(&mut source)?;
    let mut scan = EntityScanner::new(&source);
    let (mut records, mut parsed) = (0, 0);
    while let Some((_, _, start, end)) = scan.next_entity() {
        records += 1;
        parsed += usize::from(parse && parse_entity(&source[start..end]).is_ok());
    }
    println!("{records} {parsed}");
    Ok(())
}
'''
MANIFEST = '''
[package]
name = "ifc-lite-step-probe"
version = "0.1.0"
edition = "2024"

[dependencies]
ifc-lite-core = { path = %s, default-features = false }

[profile.release]
opt-level = 3
lto = true
codegen-units = 1
strip = true
panic = "abort"
overflow-checks = false
'''

SCOPES = {
    "ifc-scan": "DATA body only. Strict record framing and ASCII output of all row IDs/offsets.",
    "ifc-parse": "Whole-file exchange and argument grammar, with ASCII row trace.",
    "ifc-audit": "Whole-file parser, unique IDs and resolved local references. Exit status only. Count is inherited from the identical parser.",
    "ifc-bind": "Whole-file parser, unique IDs, references, matching IFC4/IFC4X3 header, positional schema ledger and ASCII output.",
    "typecli": "ifc-bind plus the type of every supplied slot against the compiled schema, with ASCII output of each verdict.",
    "rust-scan": "IFC-Lite EntityScanner on the whole input. Reports candidate count, with scanner recovery.",
    "rust-parse": "IFC-Lite EntityScanner then parse_entity for each candidate. Count excludes tokenization failures. No whole-file, graph or schema validation.",
}


def prepare(ifclite, output):
    """Build a small executable outside the IFC-Lite source tree."""
    root = ifclite.resolve()
    sha = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    pin = re.search(r'^channel\s*=\s*"([^"]+)"', (root / "rust-toolchain.toml").read_text(), re.M)[1]
    dirty = subprocess.check_output(
        ["git", "-C", root, "status", "--porcelain", "--", "rust/core", "Cargo.toml", "Cargo.lock",
         "rust-toolchain.toml", ".cargo"], text=True,
    ).strip()
    if dirty:
        raise ValueError(f"Rust source or toolchain differs from {sha}: {dirty}")
    env = dict(os.environ, RUSTUP_TOOLCHAIN=pin)
    for key in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC", "RUSTC_WRAPPER",
                "RUSTC_WORKSPACE_WRAPPER", "CARGO_BUILD_TARGET", "CARGO_BUILD_RUSTFLAGS",
                "CARGO_BUILD_TARGET_DIR"):
        env.pop(key, None)
    for key in list(env):
        if key.startswith("CARGO_PROFILE_RELEASE_"):
            del env[key]
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ifc-lite-step-", dir=output.parent) as d:
        build = Path(d)
        (build / "src").mkdir()
        (build / "src/main.rs").write_text(RUST)
        (build / "Cargo.toml").write_text(MANIFEST % json.dumps(str(root / "rust/core")))
        (build / "Cargo.lock").write_bytes((root / "Cargo.lock").read_bytes())
        # An ambient or configured target directory could supply another build's
        # binary, and would outlive this one.
        target = (build / "target").resolve()
        env["CARGO_TARGET_DIR"] = str(target)
        command = ["cargo", "build", "--release", "--offline", "--jobs", "4"]
        subprocess.run(command, cwd=build, env=env, check=True)
        binary = target / "release/ifc-lite-step-probe"
        output.write_bytes(binary.read_bytes())
        output.chmod(0o755)
        metadata = {"commit": sha, "checkout": str(root), "toolchain": pin, "command": command,
                    "profile": MANIFEST.split("[profile.release]\n")[1].strip(),
                    "rustc": subprocess.check_output(["rustc", "-vV"], cwd=build, env=env, text=True).strip(),
                    "cargo": subprocess.check_output(["cargo", "--version"], cwd=build, env=env, text=True).strip(),
                    "lock_sha256": hashlib.sha256((build / "Cargo.lock").read_bytes()).hexdigest(),
                    "binary_sha256": hashlib.sha256(output.read_bytes()).hexdigest()}
    output.with_suffix(".json").write_text(json.dumps(metadata, indent=2) + "\n")


def masks(source):
    """Blank comments, then also strings, preserving exact offsets.

    One pass matches both, so neither can open inside the other.
    """
    def blank(m):
        return b" " * len(m[0])
    plain = STEP_TOKEN.sub(lambda m: blank(m) if m[0].startswith(b"/*") else m[0], source)
    return plain, STEP_TOKEN.sub(blank, source)


def file_schema(plain, masked):
    """Return the name in the header's own FILE_SCHEMA record, wherever the header ends."""
    data = DATA.search(masked)
    found = DECLARED.search(masked, 0, data.start() if data else len(masked))
    header = HEADER.match(plain, found.start()) if found else None
    return header[1].upper() if header else b""


def data_body(source, masked):
    match = DATA.search(masked)
    if match is None:
        return None
    end = ENDSEC.search(masked, match.end())
    return source[match.end():end.start()] if end else None


def type_tables(schemas):
    """Compile the schema prefix that typecli reads before a model, by ifc-bind mode."""
    sys.path.insert(0, str(ROOT / "tests"))
    from reftypes import REVISIONS, compile_schema
    return {mode: compile_schema(schemas / name, mode == b"3")[0]
            for mode, name in zip((b"4", b"3"), REVISIONS)}


def measure(command, payload):
    with tempfile.TemporaryFile() as timing:
        t0 = time.perf_counter_ns()
        process = subprocess.run(
            ["/usr/bin/time", "-f", "%M", "-o", f"/proc/self/fd/{timing.fileno()}",
             *map(str, command)],
            input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            pass_fds=(timing.fileno(),),
        )
        elapsed = (time.perf_counter_ns() - t0) / 1e9
        timing.seek(0)
        rss = int(timing.read().splitlines()[-1])
    return process, elapsed, rss


def commands(source, bins, rust, tables):
    """Return the schema name and each tool's command, input and count of added prefix bytes."""
    plain, masked = masks(source)
    schema = file_schema(plain, masked)
    mode = {b"IFC4": b"4", b"IFC4_ADD2_TC1": b"4", b"IFC4X3": b"3",
            b"IFC4X3_ADD2": b"3", b"IFC4X3_DEV_923B0514": b"3"}.get(schema)
    body = data_body(source, masked)
    table = tables.get(mode, b"")
    return schema.decode("ascii", "replace"), {
        "ifc-scan": ([bins["ifc-scan"]], body, 0),
        "ifc-parse": ([bins["ifc-parse"]], source, 0),
        "ifc-audit": ([bins["ifc-audit"]], source, 0),
        "ifc-bind": ([bins["ifc-bind"]], None if mode is None else mode + b"\n" + source, 2),
        "typecli": ([bins["typecli"]], None if mode is None else table + source, len(table)),
        "rust-scan": ([rust, "scan"], source, 0),
        "rust-parse": ([rust, "parse"], source, 0),
    }


def outcome(name, process):
    if name.startswith("rust-"):
        if process.returncode:
            return process.returncode, None, None
        records, parsed = map(int, process.stdout.split())
        return 0, records if name == "rust-scan" else parsed, records
    if name == "ifc-audit":
        return process.returncode, None, None
    count = len(re.findall(rb"(?m)^R ", process.stdout))
    status = process.returncode
    if re.search(rb"(?m)^E ", process.stdout):
        status = 1
    return status, count, None


def benchmark(path, bins, rust, tables, order, count_only=False):
    source = path.read_bytes()
    schema, probes = commands(source, bins, rust, tables)
    samples = {name: [] for name in probes}
    signatures = {}
    active = [name for name, (_, payload, _) in probes.items() if payload is not None]
    order.shuffle(active)
    for name in active:
        command, payload, _ = probes[name]
        result = subprocess.run(command, input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        signatures[name] = outcome(name, result)
    for _ in range(0 if count_only else RUNS):
        order.shuffle(active)
        for name in active:
            command, payload, _ = probes[name]
            result, wall, rss = measure(command, payload)
            found = outcome(name, result)
            if found != signatures[name]:
                raise ValueError(f"unstable result for {path} {name}: {found} vs {signatures[name]}")
            samples[name].append((wall, rss))
    stats = {}
    for name, (_, payload, prefix) in probes.items():
        if payload is None:
            stats[name] = {"skipped": "unsupported schema" if name in ("ifc-bind", "typecli") else "no DATA body"}
            continue
        status, count, candidates = signatures[name]
        if name == "ifc-audit" and status == 0 and signatures["ifc-parse"][0] == 0:
            count = signatures["ifc-parse"][1]
        size = len(payload) - prefix
        stats[name] = {
            "status": status, "records": count, "candidates": candidates,
            "input_bytes": size,
        }
        if not count_only:
            elapsed = statistics.median(wall for wall, _ in samples[name])
            stats[name].update({
                "wall_s": elapsed, "mb_s": size / elapsed / 1_000_000,
                "records_s": count / elapsed if count is not None else None,
                "peak_rss_kib": max(rss for _, rss in samples[name]),
                "samples": [{"wall_s": wall, "peak_rss_kib": rss} for wall, rss in samples[name]],
            })
    reference = stats["ifc-parse"]
    for result in stats.values():
        result["parity"] = (
            result["records"] == reference["records"]
            if (reference["status"] == 0 and result.get("status") == 0
                and result["records"] is not None) else None
        )
    return {"bytes": len(source), "sha256": hashlib.sha256(source).hexdigest(),
            "schema": schema, "tools": stats}


def fixtures(corpus, selected, all_files, sample):
    if selected:
        return list(dict.fromkeys([(corpus / AC20).resolve(), *(p.resolve() for p in selected)]))
    if all_files:
        return sorted(corpus.rglob("*.ifc"))
    manifest = json.loads((ROOT / "dist/ifc-corpus.json").read_bytes())
    paths = [corpus / row["path"] for row in manifest["files"]]
    if sample:
        pool = sorted((p for p in paths if p != corpus / AC20), key=lambda p: (p.stat().st_size, str(p)))
        percentiles = {i * (len(pool) - 1) // 8 for i in range(9)}
        return [corpus / AC20, *(p for i, p in enumerate(pool) if i in percentiles)]
    return paths


def markdown(files, count_only=False):
    lines = [
        "| Cohort | Tool | Files | Median wall sum (s) | MB/s | Records/s | Peak RSS (KiB) | Count parity |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    all_files = list(files.values())
    ac20 = [item for name, item in files.items() if name.endswith("/" + AC20)]
    shared = [item for item in all_files
              if all(probe.get("status") == 0 and probe.get("parity") for probe in item["tools"].values())]
    for label, group in (("AC20", ac20), ("Selected corpus", all_files), ("Common accepted files", shared)):
        if not group:
            continue
        for name in SCOPES:
            rows = [file["tools"][name] for file in group]
            valid = [row for row in rows if row.get("status") == 0 and row["records"] is not None]
            parity = [row["parity"] for row in valid if row["parity"] is not None]
            if count_only or not valid:
                lines.append(
                    f"| {label} | {name} | {len(valid)}/{len(rows)} | — | — | — | — | "
                    f"{sum(parity)}/{len(parity)} |"
                )
                continue
            wall = sum(row["wall_s"] for row in valid)
            lines.append(
                f"| {label} | {name} | {len(valid)}/{len(rows)} | {wall:.6f} | "
                f"{sum(r['input_bytes'] for r in valid) / wall / 1e6:.2f} | "
                f"{sum(r['records'] for r in valid) / wall:,.0f} | "
                f"{max(r['peak_rss_kib'] for r in valid):,} | {sum(parity)}/{len(parity)} |"
            )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ifclite", type=Path, default=IFCLITE)
    parser.add_argument("--prepare-rust", type=Path, metavar="OUTPUT")
    parser.add_argument("--rust", type=Path)
    parser.add_argument("--rattle-bin", type=Path, default=ROOT / "dist")
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--typecli", type=Path, default=ROOT / "bazel-bin/typecli/typecli")
    parser.add_argument("--schemas", type=Path, help="directory of the pinned EXPRESS files that typecli's tables come from")
    parser.add_argument("--fixture", type=Path, action="append", default=[])
    parser.add_argument("--all", action="store_true", help="include all local IFCs, beyond the pinned 102-file corpus")
    parser.add_argument("--sample", action="store_true", help="sample the pinned corpus by file size")
    parser.add_argument("--count-only", action="store_true", help="single untimed count and rejection check")
    parser.add_argument("--json", type=Path, metavar="OUTPUT")
    args = parser.parse_args()
    if args.prepare_rust:
        prepare(args.ifclite, args.prepare_rust)
        return
    if args.rust is None or args.json is None:
        parser.error("measurement requires --rust and --json")
    rust = args.rust.resolve()
    rust_build = json.loads(rust.with_suffix(".json").read_text())
    if hashlib.sha256(rust.read_bytes()).hexdigest() != rust_build["binary_sha256"]:
        raise ValueError("Rust harness differs from the recorded build")
    bins = {key: args.rattle_bin / key for key in ("ifc-scan", "ifc-parse", "ifc-bind")}
    bins["ifc-audit"] = args.audit or args.rattle_bin / "ifc-check"
    bins["typecli"] = args.typecli
    bins = {key: path.resolve(strict=True) for key, path in bins.items()}
    corpus = args.ifclite / "tests/models"
    tables = type_tables(args.schemas or args.ifclite / "packages/codegen/schemas")
    order = random.Random(SEED)
    paths = fixtures(corpus, args.fixture, args.all, args.sample)
    start_load = os.getloadavg()
    files = {str(path): benchmark(path, bins, rust, tables, order, args.count_only) for path in paths}
    cpu = re.search(r"^model name\s*:\s*(.*)$", Path("/proc/cpuinfo").read_text(), re.M)
    report = {
        "method": {"runs": 0 if args.count_only else RUNS, "seed": SEED,
                   "preflight_runs_per_file_and_tool": 1,
                   "wall": "Process startup through stdout drain, median of 5 warm-cache runs",
                   "rss": "Maximum GNU time %M across the same five child runs, in KiB",
                   "cohort_totals": "Per-tool accepted files only. Per-file medians summed; see counts before comparing.",
                   "input": "Local files. Read before timing and passed via stdin, including CLI read and output costs.",
                   "comparison": "Counts compared to a successful ifc-parse. Rejection and skips are explicit.",
                   "cpu_affinity": sorted(os.sched_getaffinity(0)), "host": platform.node(),
                   "kernel": platform.release(), "cpu": cpu[1] if cpu else platform.machine(),
                   "load_average_before": start_load, "load_average_after": os.getloadavg()},
        "corpus": {"local_ifc_files": sum(1 for _ in corpus.rglob("*.ifc")), "selected_files": len(paths)},
        "scopes": SCOPES, "rust_build": rust_build,
        "rattle_binaries": {key: {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                            for key, path in bins.items()},
        "type_tables": {mode.decode(): {"bytes": len(table), "sha256": hashlib.sha256(table).hexdigest()}
                        for mode, table in tables.items()},
        "files": files,
    }
    args.json.write_text(json.dumps(report, indent=2) + "\n")
    print(markdown(files, args.count_only), end="")


if __name__ == "__main__":
    main()
