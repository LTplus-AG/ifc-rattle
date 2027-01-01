#!/usr/bin/env python3
"""Head-to-head runner: the proved rattle-ifc binaries against ifcopenshell.validate.

  run_differential.py run      run both tools on the corpus and the crafted cases, cache raw results
  run_differential.py refresh  run rattle-ifc again on the models of the earlier runs, keep the ifcopenshell results
  run_differential.py timing   repeated timings on a fixed subset, two at a time
  run_differential.py analyze  compare the cached results, write scoreboard-data.json and discrepancies.md

Raw results go to --work (default /tmp/bsmart-work), keyed by the SHA-256 of the
model, the command and the program. `analyze` starts no validator.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LITE = ROOT.parent / "ifc-lite-rattle"
SCHEMAS = LITE / "packages/codegen/schemas"
DIST = ROOT / "dist"
FIXTURES = Path(os.environ.get("IFC_FIXTURES", Path.home() / "race-models/tests/models"))
CORPORA = {  # name: (directory, prefix of the public path)
    "ifc-lite-fixtures": (FIXTURES, "tests/models"),
    "ifc-lite-repository": (LITE, ""),
}
SKIP = {"node_modules", "dist", "target", ".git"}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def family(raw):
    """(declared FILE_SCHEMA name, family used to pick tables)."""
    head = re.sub(rb"/\*.*?\*/", b"", raw[:65536], flags=re.S)
    m = re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", head, re.I)
    name = m[1].decode("latin-1") if m else ""
    up = name.upper()
    fam = ("IFC4X3" if up.startswith("IFC4X3") else "IFC4X2" if up == "IFC4X2" else "IFC4X1" if up == "IFC4X1"
           else "IFC4" if up in ("IFC4", "IFC4_ADD1", "IFC4_ADD2", "IFC4_ADD2_TC1") else "IFC2X3" if up.startswith("IFC2X3") else "")
    return name, fam


def corpus():
    """Every distinct .ifc file of the local open corpora, by content."""
    seen = {}
    for name, (base, prefix) in CORPORA.items():
        if not base.is_dir():
            print(f"corpus {name} is not available at {base}", file=sys.stderr)
            continue
        for d, dirs, files in os.walk(base):
            dirs[:] = sorted(x for x in dirs if x not in SKIP)
            for f in sorted(files):
                if f.lower().endswith(".ifc"):
                    p = Path(d) / f
                    h = hashlib.sha256()
                    with p.open("rb") as fh:
                        while b := fh.read(1 << 20):
                            h.update(b)
                    seen.setdefault(h.hexdigest(), (name, str(Path(prefix) / p.relative_to(base)), p))
    return [(h, *v) for h, v in seen.items()]


def crafted():
    """The conformance vectors, and the cases that only make sense here."""
    vec = ROOT / "conformance-vectors"
    out = {}
    for base, prefix in ((vec / "cases", "conformance-vectors/cases"), (HERE / "cases", "scoreboard/cases")):
        for p in sorted(base.rglob("*.ifc")):
            out.setdefault(sha(p.read_bytes()), ("crafted", f"{prefix}/{p.relative_to(base)}", p))
    return [(h, *v) for h, v in out.items()]


def commands(fam, py):
    """tool -> (argv, request prefix or None). None passes the path as an argument."""
    exp = {"IFC4": "IFC4_ADD2_TC1", "IFC2X3": "IFC2X3_TC1"}.get(fam, fam)
    out = {"ifcopenshell": ([str(py), str(HERE / "ifcopenshell_worker.py")], None)}
    if not fam:
        return out
    text = (SCHEMAS / f"{exp}.exp").read_bytes()
    framed = lambda mode: mode + b"\n%d\n" % len(text) + text
    out["ifc-exptype"] = ([str(DIST / "ifc-exptype")], framed(b"C"))
    if fam in ("IFC4", "IFC4X3"):
        k = fam.lower()
        out["ifc-certify"] = ([str(DIST / "ifc-schema-check")], b"C4\n" if fam == "IFC4" else b"C3\n")
        out["ifc-where"] = ([str(DIST / "ifc-where")], (DIST / f"{k}.wherebin").read_bytes())
        out["ifc-type"] = ([str(DIST / "ifc-type")], (DIST / f"{k}.typebin").read_bytes())
    else:
        out["ifc-certify"] = ([str(DIST / "ifc-schema-check")], framed(b"E"))
        out["ifc-expwhere"] = ([str(DIST / "ifc-expwhere")], framed(b"E"))
    return out


SUITE = ("ifc-certify", "ifc-where", "ifc-type", "ifc-expwhere")  # exptype repeats ifc-type on IFC4 and IFC4X3


def spawn(argv, prefix, path, timeout, tmp):
    """Run one child with its input on disk. Returns (record, stdout bytes)."""
    with tempfile.TemporaryFile(dir=tmp) as fin, tempfile.TemporaryFile(dir=tmp) as fout, tempfile.TemporaryFile(dir=tmp) as ferr:
        if prefix is None:
            argv = [*argv, str(path)]
        else:
            fin.write(prefix)
            fin.write(path.read_bytes())
            fin.seek(0)
        # ru_maxrss survives fork and exec, so a direct child would report at least the peak of this process.
        # GNU time is small, forks once more, and reports the peak of its own child.
        rss = Path(tmp) / f"rss-{threading.get_ident()}"
        t = time.perf_counter()
        p = subprocess.Popen(["/usr/bin/time", "-q", "-f", "%M", "-o", str(rss), *argv], stdin=fin, stdout=fout, stderr=ferr, start_new_session=True)
        timed_out = threading.Event()

        def kill():
            timed_out.set()
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        timer = threading.Timer(timeout, kill)
        timer.start()
        _, status, ru = os.wait4(p.pid, 0)
        wall = time.perf_counter() - t
        timer.cancel()
        p.returncode = os.waitstatus_to_exitcode(status)
        peak = rss.read_text().split() if rss.is_file() else []
        rss.unlink(missing_ok=True)
        fout.seek(0)
        ferr.seek(0)
        rec = {"exit": p.returncode, "timeout": timed_out.is_set(), "wallSeconds": round(wall, 4),
               "cpuSeconds": round(ru.ru_utime + ru.ru_stime, 4), "maxRssKiB": int(peak[-1]) if peak else None,  # None after a kill
               "stderr": ferr.read()[-600:].decode("utf-8", "replace")}
        return rec, fout.read()


REDUCER = "|r2"  # part of the cache key of the rattle-ifc programs


def reduce_output(tool, out):
    """Keep every finding, count the rest. Raise REDUCER after a change here."""
    lines = out.decode("ascii", "replace").splitlines()
    if tool == "ifc-certify":
        return {"summary": lines[1] if len(lines) > 1 else "", "lines": [x for x in lines[2:] if not x.startswith("P ")]}
    if tool in ("ifc-where", "ifc-expwhere"):
        v = [x.split() for x in lines if x.startswith("V ")]
        return {"evaluated": len(v), "false": [[int(a), int(b)] for _, a, b, c in v if c == "0"],
                "unknown": [[int(a), int(b)] for _, a, b, c in v if c == "2"], "rules": sorted({int(a) for _, a, _, _ in v}),
                "coverage": next((x for x in lines if x.startswith("S ")), None), "skipped": [x[2:] for x in lines if x.startswith("K ")]}
    bad = []
    for x in lines:
        f = x.split()
        cells = f[4:]
        for i in range(0, len(cells), 4):
            if cells[i + 3] == "0":
                bad.append([int(f[1]), i // 4, int(cells[i]), int(cells[i + 1]), int(cells[i + 2])])
    return {"rows": len(lines), "bad": bad, "sha256": sha(out)}


@lru_cache(None)
def program(path):
    return sha(Path(path).read_bytes())


def one(job, cmds, args):
    h, corpus_name, label, path, tool = job
    argv, prefix = cmds[tool]
    key = sha(f"{h}|{tool}|{args.timeout}|{sha(prefix) if prefix else ''}|{program(argv[-1])}{'' if tool == 'ifcopenshell' else REDUCER}".encode())[:24]
    f = args.work / "raw" / f"{key}.json"
    if f.is_file():
        return tool, json.loads(f.read_text())
    rec, out = spawn(argv, prefix, path, args.timeout, args.work)
    if tool == "ifcopenshell":
        try:
            rec["result"] = json.loads(out)
        except ValueError:
            rec["result"] = None
    else:
        rec["result"] = reduce_output(tool, out) if rec["exit"] in (0, 1) and out else None
    f.write_text(json.dumps(rec))
    return tool, rec


def run(args):
    (args.work / "raw").mkdir(parents=True, exist_ok=True)
    before = os.getloadavg()
    t = time.time()
    models = ([] if args.no_crafted else crafted()) + ([] if args.only_crafted else corpus())
    table, jobs = {}, []
    per_family = {}
    for h, c, label, path in models:
        raw = path.read_bytes()
        if args.max_mb and len(raw) > args.max_mb * 1e6 or len(raw) < args.min_mb * 1e6:
            continue
        name, fam = family(raw)
        table[h] = {"sha256": h, "corpus": c, "path": label, "bytes": len(raw), "schema": name, "family": fam, "tools": {}}
        cmds = per_family.setdefault(fam, commands(fam, args.python))
        jobs += [((h, c, label, path, tool), cmds) for tool in cmds]
        del raw
    jobs.sort(key=lambda j: -table[j[0][0]]["bytes"])
    with ThreadPoolExecutor(args.jobs) as ex:
        fut = {ex.submit(one, j, c, args): j for j, c in jobs}
        for n, f in enumerate(as_completed(fut), 1):
            tool, rec = f.result()
            table[fut[f][0]]["tools"][tool] = rec
            if n % 300 == 0:
                print(f"{n}/{len(jobs)} {time.time() - t:.0f}s", flush=True)
    index = args.work / f"index-{args.name}.json"
    index.write_text(json.dumps({"host": host(), "programs": {p.name: program(str(p)) for p in sorted(DIST.iterdir()) if p.is_file()},
                                 "loadBefore": before, "loadAfter": os.getloadavg(), "jobs": args.jobs,
                                 "timeoutSeconds": args.timeout, "elapsed": time.time() - t, "models": list(table.values())}))
    print(f"{len(table)} models, {len(jobs)} runs in {time.time() - t:.0f}s -> {index}")


def refresh(args):
    """Replace the rattle-ifc results in every index. ifcopenshell is never started, and no model is added."""
    import compare
    for index in sorted(args.work.glob("index-*.json")):
        d = json.loads(index.read_text())
        args.timeout, before, t = d["timeoutSeconds"], os.getloadavg(), time.time()
        jobs, per_family = [], {}
        for m in d["models"]:
            path = compare.model_path(m)
            if sha(path.read_bytes()) != m["sha256"]:
                raise SystemExit(f"{m['path']} changed since the ifcopenshell run")
            cmds = per_family.setdefault(m["family"], {k: v for k, v in commands(m["family"], args.python).items() if k != "ifcopenshell"})
            m["tools"] = {"ifcopenshell": m["tools"]["ifcopenshell"]}
            jobs += [(m, path, tool, cmds) for tool in cmds]
        jobs.sort(key=lambda j: -j[0]["bytes"])
        with ThreadPoolExecutor(d["jobs"]) as ex:
            done = ex.map(lambda j: one((j[0]["sha256"], j[0]["corpus"], j[0]["path"], j[1], j[2]), j[3], args), jobs)
            for (m, *_), (tool, rec) in zip(jobs, done):
                m["tools"][tool] = rec
        d.setdefault("ifcopenshellRun", {k: d[k] for k in ("loadBefore", "loadAfter", "elapsed")})
        d |= {"host": host(), "programs": {p.name: program(str(p)) for p in sorted(DIST.iterdir()) if p.is_file()},
              "loadBefore": before, "loadAfter": os.getloadavg(), "elapsed": time.time() - t}
        tmp = index.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(index)
        print(f"{index.name}: {len(d['models'])} models, {len(jobs)} runs in {time.time() - t:.0f}s", flush=True)


def host():
    cpu = next((x.split(":")[1].strip() for x in open("/proc/cpuinfo") if x.startswith("model name")), "")
    return {"cpu": cpu, "logicalCpus": os.cpu_count(), "kernel": platform.release(), "python": platform.python_version()}


def timing(args):
    """Median of repeated runs on named models, two children at a time."""
    names = (HERE / "timing-models.txt").read_text().split("\n")
    by = {label: (h, c, label, p) for h, c, label, p in corpus()}
    jobs = []
    for n in filter(None, names):
        h, c, label, p = by[n]
        fam = family(p.read_bytes()[:65536])[1]
        cm = commands(fam, args.python)
        jobs += [(r, label, tool, cm[tool], p) for r in range(args.runs) for tool in cm if tool in SUITE + ("ifcopenshell",) or tool == "ifc-exptype" and "ifc-type" not in cm]
    old = json.loads((args.work / "timing.json").read_text()) if args.keep_ifcopenshell else None
    jobs = sorted((j for j in jobs if not old or j[2] != "ifcopenshell"), key=lambda j: j[0])
    before, rows = os.getloadavg(), {}
    with ThreadPoolExecutor(2) as ex:
        for (r, label, tool, _, _), (rec, _) in zip(jobs, ex.map(lambda j: spawn(*j[3], j[4], args.timeout, args.work), jobs)):
            rows.setdefault(label, {}).setdefault(tool, []).append(rec)
    out = {}
    for label, tools in rows.items():
        out[label] = {t: {"medianWallSeconds": round(statistics.median(x["wallSeconds"] for x in v), 4),
                          "medianCpuSeconds": None if any(x["timeout"] for x in v) else round(statistics.median(x["cpuSeconds"] for x in v), 4),
                          "maxRssKiB": max((x["maxRssKiB"] or 0 for x in v)), "timeout": any(x["timeout"] for x in v),
                          "wallSamples": [x["wallSeconds"] for x in v]} for t, v in tools.items()}
    extra = {}
    if old:  # the ifcopenshell samples come from the earlier run, with its own load
        for label, tools in out.items():
            tools["ifcopenshell"] = old["models"][label]["ifcopenshell"]
        extra["ifcopenshellRun"] = old.get("ifcopenshellRun") or {k: old[k] for k in ("loadBefore", "loadAfter", "runs")}
    (args.work / "timing.json").write_text(json.dumps(extra | {"host": host(), "runs": args.runs, "concurrency": 2, "timeoutSeconds": args.timeout,
                                                      "loadBefore": before, "loadAfter": os.getloadavg(), "models": out}))
    for k, v in out.items():
        print(k, {t: (x["medianWallSeconds"], x["timeout"]) for t, x in v.items()})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("run", "refresh", "timing", "analyze"))
    ap.add_argument("--work", type=Path, default=Path("/tmp/bsmart-work"))
    ap.add_argument("--python", type=Path, default=Path("/tmp/bsmart-venv/bin/python"), help="interpreter with ifcopenshell and pytest")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--min-mb", type=float, default=0)
    ap.add_argument("--max-mb", type=float, default=0)
    ap.add_argument("--only-crafted", action="store_true")
    ap.add_argument("--no-crafted", action="store_true")
    ap.add_argument("--keep-ifcopenshell", action="store_true", help="timing: measure only rattle-ifc again")
    ap.add_argument("--name", default="main", help="name of the index file")
    args = ap.parse_args()
    if args.command == "analyze":
        import analyze
        return analyze.main(args)
    return {"run": run, "refresh": refresh, "timing": timing}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
