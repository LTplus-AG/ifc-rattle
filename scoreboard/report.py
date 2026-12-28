"""Write scoreboard-data.json, discrepancies.md and reproducers/README.md."""
from datetime import date
import json
from pathlib import Path

import analyze as A

HERE = Path(__file__).resolve().parent
CLASS = {"A": "Error in the published schema", "B": "Defect or limit of ifcopenshell", "C": "Known limit of rattle-ifc", "D": "Left open by the standards"}


def pct(x):
    return "n/a" if x is None else f"{100 * x:.2f} %"


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "| " + " | ".join("---" if i == 0 else "---:" for i in range(len(head))) + " |"]
    return "\n".join(out + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


def read(p):
    return json.loads(p.read_text()) if p.is_file() else None


def write(args, meta, rows, groups):
    corpus, crafted = [r for r in rows if r["corpus"] != "crafted"], [r for r in rows if r["corpus"] == "crafted"]
    where = {"corpus": {r["file"] for r in corpus}, "crafted": {r["file"] for r in crafted}}
    order = sorted(groups, key=lambda k: (k[0], int(k[1:]) if k[1:].isdigit() else 0))
    cases = []
    for k in order:
        g = groups[k]
        cls, title, text, rep = A.TEXT.get(k, ("?", "Unclassified", "No entry explains these.", None))
        cases.append({"id": k, "class": cls, "title": title, "explanation": text, "findings": g["findings"], "corpusFiles": len(g["models"] & where["corpus"]),
                      "craftedFiles": len(g["models"] & where["crafted"]), "rules": dict(g["rules"].most_common()), "examples": g["examples"],
                      "reproducer": f"reproducers/{rep}" if rep else None})
    audit = read(HERE / "schema-audit.json")
    vec = {n: read(Path(f"/tmp/vec-{n}.json")) for n in ("rattle", "ios")}
    timing = read(args.work / "timing.json")
    fam = sorted({r["family"] for r in corpus})
    speed = {"note": "CPU seconds of one run per file on a shared machine. The rattle-ifc value is the sum of its separate programs, which each read the file again. "
                     "Every ifcopenshell run includes the start of Python and the loading of the rules, which dominates for small files. Files that hit the time limit or that one side did not check completely are left out.",
             "bySize": A.speed(corpus)}
    hit = [r for r in corpus if r["cost"]["ifcopenshell"]["timeout"] or r["cost"].get("rattle", {}).get("timeout")]
    data = {"format": 1, "date": date.today().isoformat(), "tools": {"rattle-ifc": {"programs": meta[0]["programs"]}, "ifcopenshell": {
        "version": "0.9.0.post1", "python": "3.12.14", "numpy": "2.5.5", "pytest": "9.2.0", "call": "ifcopenshell.validate.validate(file, logger, express_rules=True)"}},
        "runs": [{k: v for k, v in m.items() if k != "programs"} for m in meta], "agreement": {"corpus": A.aggregate(corpus), "crafted": A.aggregate(crafted),
                                                                     "corpusBySchema": {f or "none": A.aggregate([r for r in corpus if r["family"] == f]) for f in fam}},
        "speed": speed, "repeatedTiming": timing, "timeLimitHit": [{"file": r["file"], "timeLimitSeconds": r["timeLimitSeconds"], "bytes": r["bytes"], "cost": r["cost"]} for r in hit],
        "discrepancies": cases, "conformanceVectors": {("rattle-ifc" if n == "rattle" else "ifcopenshell"): v and v["counts"] for n, v in vec.items()},
        "schemaAudit": audit and [{"file": s["file"], "schema": s["schemaName"], "counts": s["counts"], "findingCounts": s["findingCounts"]}
                                  for s in (audit["schemas"] if isinstance(audit["schemas"], list) else audit["schemas"].values())],
        "files": rows}
    (HERE / "scoreboard-data.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (HERE / "discrepancies.md").write_text(markdown(data, cases), encoding="utf-8")
    (HERE / "reproducers" / "README.md").write_text(reproducers(), encoding="utf-8")
    n = sum(c["findings"] for c in cases if c["class"] == "?")
    print(f"{len(corpus)} corpus files, {len(crafted)} crafted files, {len(cases)} kinds of difference, {n} unclassified findings")
    return 1 if n else 0


def reproducers():
    from crafted_cases import REPRODUCERS
    rows = [[f"[`{n}.ifc`]({n}.ifc)", A.TEXT[n.split("-")[0]][1]] for n in REPRODUCERS]
    out = "| File | Shows |\n| --- | --- |\n" + "".join(f"| {a} | {b} |\n" for a, b in rows)
    return f"""# Reproducers

Small files for the differences of class A and B in [`discrepancies.md`](../discrepancies.md), for ifcopenshell 0.9.0.post1.

{out}
Run one with:

```sh
python -m ifcopenshell.validate --rules B1-instance-equality.ifc
```

B7 also needs `--json`. For B1, B4, B6 and B9 the defect is that ifcopenshell reports no issue. For B5 it reports the equal names but not the repeated instance.

`crafted_cases.py` copies these files from `cases/` and `conformance-vectors/cases/`.
"""


def markdown(d, cases):
    c, k = d["agreement"]["corpus"], d["agreement"]["crafted"]
    out = [f"""# Where rattle-ifc and ifcopenshell disagree

Both validators ran on {c['files']} open IFC files and {k['files']} files written for this comparison, on {d['date']}. The ifcopenshell version is {d['tools']['ifcopenshell']['version']}, with EXPRESS rules switched on. `run_differential.py analyze` writes this file and [`scoreboard-data.json`](scoreboard-data.json).

Many of the open files are small test fixtures of `ifc-lite`. They say little about typical project files.

## Agreement

""", table(["", "Open files", "Written files"], [
        ["Files", c["files"], k["files"]], ["Checked by both", c["compared"], k["compared"]],
        ["Same verdict, valid or invalid", f"{c['sameVerdict']} ({pct(c['verdictAgreement'])})", f"{k['sameVerdict']} ({pct(k['verdictAgreement'])})"],
        ["Same verdict, without the HEADER check", pct(c["verdictAgreementWithoutHeader"]), pct(k["verdictAgreementWithoutHeader"])],
        ["Only rattle-ifc finds an error", c["verdicts"].get("rattle-only-invalid", 0), k["verdicts"].get("rattle-only-invalid", 0)],
        ["Only ifcopenshell finds an error", c["verdicts"].get("ifcopenshell-only-invalid", 0), k["verdicts"].get("ifcopenshell-only-invalid", 0)],
        ["Findings of both", c["findingsInBoth"], k["findingsInBoth"]], ["Findings of rattle-ifc only", c["findingsRattleOnly"], k["findingsRattleOnly"]],
        ["Findings of ifcopenshell only", c["findingsIfcopenshellOnly"], k["findingsIfcopenshellOnly"]],
        ["WHERE verdicts of rattle-ifc", c["whereVerdicts"], k["whereVerdicts"]],
        ["of these, different from ifcopenshell", f"{c['whereVerdictsThatDiffer']} ({pct(c['whereVerdictsThatDiffer'] / c['whereVerdicts'])})", f"{k['whereVerdictsThatDiffer']}"]]),
        "\n\nThe written files target known weak points, so their agreement rate says nothing about normal use.\n\n### Open files by schema\n\n",
        table(["Schema", "Files", "Checked by both", "Same verdict", "Findings of both", "rattle-ifc only", "ifcopenshell only"],
              [[f, a["files"], a["compared"], pct(a["verdictAgreement"]), a["findingsInBoth"], a["findingsRattleOnly"], a["findingsIfcopenshellOnly"]] for f, a in d["agreement"]["corpusBySchema"].items()]),
        "\n\nifcopenshell stops with \"Unsupported schema\" for IFC4X1, IFC4X2, the release candidates of IFC4X3 and the schema name `IFC4X3` without `_ADD2`. Those files are not compared.\n\n## Classes\n\n",
        table(["Class", "Kinds", "Findings"], [[f"{a}: {t}", sum(x["class"] == a for x in cases), sum(x["findings"] for x in cases if x["class"] == a)] for a, t in CLASS.items()]
              + [["Unclassified", sum(x["class"] == "?" for x in cases), sum(x["findings"] for x in cases if x["class"] == "?")]])]
    for a, t in [*CLASS.items(), ("?", "Unclassified")]:
        mine = [x for x in cases if x["class"] == a]
        if not mine:
            continue
        out.append(f"\n\n## {a}: {t}\n")
        for x in mine:
            out.append(f"\n### {x['id']}: {x['title']}\n\n{x['explanation']}\n\n")
            out.append(f"{x['findings']} finding{'s' * (x['findings'] != 1)} in {x['corpusFiles']} open and {x['craftedFiles']} written files.")
            if x["reproducer"]:
                out.append(f" Reproducer: [`{Path(x['reproducer']).name}`]({x['reproducer']}).")
            top = list(x["rules"].items())[:6]
            out.append("\n\n" + "\n".join(f"- `{r}`: {n}" for r, n in top) + (f"\n- {len(x['rules']) - 6} more" if len(x["rules"]) > 6 else "") + "\n")
            out.append("\nExamples: " + ", ".join(f"`{e['file']}`" + (f" #{e['instance']}" if e["instance"] else "") for e in x["examples"][:3]) + "\n")
    out.append(cost(d))
    return "".join(out)


def cost(d):
    by, hit, rep = d["speed"]["bySize"], d["timeLimitHit"], d["repeatedTiming"]
    out = ["\n\n## Cost\n\nCPU seconds, one run per file, for the files that both tools checked to the end.\n\n",
           table(["File size", "Files", "rattle-ifc", "ifcopenshell", "Ratio of the sums", "Median ratio", "rattle-ifc slower"],
                 [[k, v["files"], v["rattleCpuSeconds"], v["ifcopenshellCpuSeconds"], v["totalCpuRatio"], v["medianCpuRatio"], v["rattleSlowerOn"]] for k, v in by.items()]),
           "\n\nA ratio above 1 means that rattle-ifc needs less CPU time. Two things explain the numbers:\n\n"
           "- ifcopenshell spends a few seconds per run on starting Python and loading the rules. For small files that is nearly all of its time.\n"
           "- The time of `ifc-where` and `ifc-expwhere` grows faster than the file size. For most files above 3 MB, rattle-ifc is slower.\n\n"
           f"The table leaves out {len(hit)} files, for which at least one program ran into the time limit:\n\n",
           table(["File", "MB", "Limit", "rattle-ifc", "ifcopenshell"], [[f"`{r['file']}`", round(r["bytes"] / 1e6, 1), f"{r['timeLimitSeconds']:.0f} s",
                 ", ".join(n for n, p in r["cost"]["rattle"]["programs"].items() if p["timeout"]) + " stopped" if r["cost"]["rattle"]["timeout"] else "finished",
                 "stopped" if r["cost"]["ifcopenshell"]["timeout"] else "finished"] for r in sorted(hit, key=lambda r: r["bytes"])])]
    if rep:
        rows = []
        for f, t in rep["models"].items():
            a, o = [v for k, v in t.items() if k != "ifcopenshell"], t["ifcopenshell"]
            cpu = sum(v["medianCpuSeconds"] for v in a)
            rows.append([f"`{Path(f).name}`", round(cpu, 2), round(o["medianCpuSeconds"], 2), round(o["medianCpuSeconds"] / cpu, 1),
                         round(max(v["maxRssKiB"] for v in a) / 1024), round(o["maxRssKiB"] / 1024)])
        out.append(f"\n\nMedian of {rep['runs']} runs, two programs at a time:\n\n" + table(["File", "rattle-ifc CPU s", "ifcopenshell CPU s", "Ratio", "rattle-ifc peak MiB", "ifcopenshell peak MiB"], rows))
    return "".join(out) + "\n\nThe machine was shared. The load during each run is in `runs` and `repeatedTiming` in the data file.\n"
