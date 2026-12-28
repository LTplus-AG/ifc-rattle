#!/usr/bin/env python3
"""Replay the review mutants that the committed suites do not contain.

Two adversarial reviews produced wrong programs that an earlier version of the
contracts accepted: V1 to V5 for `placement` and C1a to C1c for `reftypes`.
tests/mutations.py holds V2 and V3. This script runs all eight against the
current contracts, in disposable copies. It never writes to the repository.

A mutant counts as rejected only if the unchanged crate passes its trial, the
mutated one exits 1, and every error is a proof failure: an open goal of a
contract, or a type error in proofs/Lib.antt. A source error does not count.
A rejection means that the committed proof fails, not that no proof exists. The
report therefore says how it fails, strongest first:
  goal     an obligation of a contract stays open
  mismatch a handwritten proof has the wrong type for the changed program
  fact     a handwritten proof names a fact that the changed program lacks

usage: review_mutants.py [--bazel-bin DIR] [--jobs N] [--threads N] [--json OUT]
"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
MUTANTS = [
    ("V1", "placement", "refuse every loadable file with code 9", "evaluate",
     "    evaluate_loaded(bytes, &rows, sorted, target_id)\n",
     "    let _lost = evaluate_loaded(bytes, &rows, sorted, target_id);\n    Err(9)\n"),
    ("V2", "placement", "drop the minus sign of a decimal", "parse_decimal",
     "Some((-val, norm_exp))", "Some((val, norm_exp))"),
    ("V3", "placement", "exchange X and Y of every point", "read_point",
     "align_point(d0, d1, d2)", "align_point(d1, d0, d2)"),
    ("V4", "placement", "ignore PlacementRelTo", "walk_chain", "cur = parent_opt;", "cur = None;"),
    ("V5", "placement", "exchange Axis and RefDirection", "eval_axis_placement",
     "build_basis_3d(z, ref_vec)?", "build_basis_3d(ref_vec, z)?"),
    ("C1a", "reftypes", "accept any payload of a SELECT wrapper", "accepts",
     "            return accepts(bytes.split_at(b).0.split_at(a).1, index, parents, domains, child, fuel - 1);\n",
     "            let _lost = accepts(bytes.split_at(b).0.split_at(a).1, index, parents, domains, child, fuel - 1);\n"
     "            return true;\n"),
    ("C1b", "reftypes", "accept every generic aggregate", "accepts",
     "            let Some(spans) = fields::split(bytes) else { return false; };\n",
     "            if fuel > 0 { return true; }\n"
     "            let Some(spans) = fields::split(bytes) else { return false; };\n"),
    ("C1c", "reftypes", "refuse every SELECT value", "decide_cell",
     "    if marker(token) { return true; }\n",
     "    if marker(token) { return true; }\n"
     "    if (domain as usize) < domains.len() && domains[domain as usize].0 == 3 { return false; }\n"),
]


def workspace(bazel_bin, crate, root):
    """Link the built dependencies of CRATE and copy its sources."""
    runfiles = bazel_bin / crate / f"{crate}.dev.runfiles"
    work = root / "_main"
    work.mkdir(parents=True)
    for item in runfiles.iterdir():
        if item.is_dir() and item.name != "_main":
            (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
    shutil.copytree(ROOT / crate, work / crate)
    for item in (runfiles / "_main").iterdir():
        if item.name != crate:
            (work / item.name).symlink_to(item.resolve(), target_is_directory=item.is_dir())
    return work


def trial(bazel_bin, crate, threads, function=None, before=None, after=None):
    with tempfile.TemporaryDirectory(prefix="rattle-review-") as temp:
        root = Path(temp)
        work = workspace(bazel_bin, crate, root)
        source = work / crate / "src/lib.rt"
        if before is not None:
            text = source.read_text(encoding="utf-8")
            if text.count(before) != 1:
                raise SystemExit(f"{crate}: expected one site for {before!r}, found {text.count(before)}")
            source.write_text(text.replace(before, after), encoding="utf-8")
        start = time.monotonic()
        run = subprocess.run([str(bazel_bin / crate / f"{crate}.dev"), "--threads", str(threads),
                              *(["--only", function, "--no-callees"] if function else [])], cwd=work,
                             text=True, timeout=600, env=dict(os.environ, RATTLE_DEV_STATE=str(root / "dev")),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return run.returncode, run.stdout, time.monotonic() - start


def evidence(output, crate, function):
    """The proof failures in OUTPUT, or [] if any error is of another kind."""
    found = []
    for error in re.split(r"^error: ", output, flags=re.MULTILINE)[1:]:
        if re.match(r"`\w+` has goals that its tactic doesn't prove", error):
            found += [f"{error.split('`')[1]}: {g}" for g in re.findall(r"^    goal ([^, ]+)", error, re.MULTILINE)]
        elif re.search(rf"--> {crate}/proofs/Lib\.antt:\d+", error):
            found.append("proofs/Lib.antt: " + error.splitlines()[0][:110])
        else:
            return []
    return found


def strength(goals):
    if any(not g.startswith("proofs/Lib.antt: ") for g in goals):
        return "goal"
    return "fact" if all("has no field" in g for g in goals) else "mismatch"


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("--bazel-bin", type=Path, default=ROOT / "bazel-bin")
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--threads", type=int, default=4)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    bazel_bin = args.bazel_bin.resolve()
    for crate in ("placement", "reftypes"):
        if not (bazel_bin / crate / f"{crate}.dev").is_file():
            raise SystemExit(f"Build //{crate}:{crate}.dev first")

    failed, report = [], []
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        base = {c: pool.submit(trial, bazel_bin, c, args.threads) for c in ("placement", "reftypes")}
        runs = [(m, pool.submit(trial, bazel_bin, m[1], args.threads, m[3], m[4], m[5])) for m in MUTANTS]
        for crate, job in base.items():
            code, out, secs = job.result()
            if code or f"{crate} passes its trial" not in out:
                raise SystemExit(f"Baseline of {crate} failed ({code})\n{out[:2000]}")
            print(f"baseline {crate}: passes ({secs:.0f} s)", flush=True)
        for (label, crate, what, function, _, _), job in runs:
            code, out, secs = job.result()
            goals = evidence(out, crate, function)
            ok = code == 1 and bool(goals)
            report.append({"id": label, "crate": crate, "function": function, "mutation": what,
                           "rejected": ok, "strength": strength(goals) if ok else None, "evidence": goals})
            print(f"{label} {'rejected (' + strength(goals) + ')' if ok else 'NOT REJECTED (' + str(code) + ')'} in {crate}::{function}: {what}"
                  f" ({secs:.0f} s)\n    " + "\n    ".join(goals[:4] or [out[:1500]]), flush=True)
            if not ok:
                failed.append(label)
    if args.json:
        args.json.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"{len(MUTANTS) - len(failed)}/{len(MUTANTS)} review mutants rejected")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
