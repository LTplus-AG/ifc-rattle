"""Write scoreboard-data.json, discrepancies.md and reproducers/README.md."""
from collections import Counter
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
    base = read(HERE / "speed-baseline.json")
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
        "previousRun": base, "closed": A.CLOSED, "files": rows}
    data["paperTable"] = paper_table(data)
    (HERE / "scoreboard-data.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (HERE / "discrepancies.md").write_text(markdown(data, cases), encoding="utf-8")
    (HERE / "reproducers" / "README.md").write_text(reproducers(), encoding="utf-8")
    n = sum(c["findings"] for c in cases if c["class"] == "?")
    print(f"{len(corpus)} corpus files, {len(crafted)} crafted files, {len(cases)} kinds of difference, {n} unclassified findings")
    return 1 if n else 0


SIZES = {"below 10 kB": "< 10 kB", "10 kB to 100 kB": "10-100 kB", "100 kB to 1 MB": "100 kB-1 MB", "1 MB to 10 MB": "1-10 MB", "10 MB and more": "> 10 MB"}


def paper_table(d):
    """Input of paper/scripts/render_scoreboard_table.py. ASCII only."""
    c, x, by, old = d["agreement"]["corpus"], d["agreement"]["crafted"], d["speed"]["bySize"], d["previousRun"]["bySize"]
    rows = []
    for f, a in [*d["agreement"]["corpusBySchema"].items(), ("Total", c)]:
        if a["compared"]:
            same = round(a["verdictAgreementWithoutHeader"] * a["compared"])
            rows.append([f, a["compared"], same, a["compared"] - same, a["findingsInBoth"], a["findingsRattleOnly"], a["findingsIfcopenshellOnly"], a["whereVerdicts"], a["whereVerdictsThatDiffer"]])
    total, n = rows[-1], {k: [y for y in d["discrepancies"] if y["class"] == k] for k in "ABCD?"}
    if n["?"]:
        raise SystemExit("unclassified differences: " + str([y["examples"] for y in n["?"]]))
    hit = d["timeLimitHit"]
    done = sum(not r["cost"]["rattle"]["timeout"] for r in hit)
    kinds = ", ".join(f"{len(n[k])} {t}" for k, t in (("A", "schema errors"), ("B", "kinds of IfcOpenShell defect"), ("C", "limits of rattle-ifc")))
    kinds += f" and {len(n['D'])} points that the standards leave open"
    out = {
        "caption": f"Findings of rattle-ifc and ifcopenshell.validate 0.9.0.post1 on {c['compared']} open models. Agree and Diff count verdicts without HEADER checks, "
                   "Both to IfcOS findings, and the last two columns WHERE verdicts.",
        "columns": ["Schema", "Models", "Agree", "Diff", "Both", "Rattle", "IfcOS", "WHERE", "W. diff"], "rows": rows,
        "note": f"The verdicts agree on {total[2]} of {total[1]} models ({100 * total[2] / total[1]:.1f}%), and so do {100 * (total[7] - total[8]) / total[7]:.2f}% of {total[7]:,} WHERE verdicts. "
                f"The other {c['files'] - c['compared']} open models have an unsupported schema or ran into the time limit. "
                f"With {x['files']} written files, the differences come from {kinds}. "
                "Broken string escapes and values out of range inside a SELECT, which rattle-ifc missed at first, are now found.",
        "speed": {
            "caption": "CPU seconds by file size, for models that both validators checked completely. Ratios are ifcopenshell to rattle-ifc, before and after its WHERE check became linear.",
            "columns": ["File size", "Models", "Rattle (s)", "IfcOS (s)", "Before", "Now", "Median now"],
            "rows": [[t, by[k]["files"], f"{by[k]['rattleCpuSeconds']:.1f}", f"{by[k]['ifcopenshellCpuSeconds']:.1f}", f"{old[k]['totalCpuRatio']:.1f}", f"{by[k]['totalCpuRatio']:.1f}",
                      f"{by[k]['medianCpuRatio']:.1f}"] for k, t in SIZES.items() if k in by],
            "note": "Below 1 MB, starting Python and loading the rules dominates ifcopenshell. "
                    f"Of the {len(hit)} models above 20 MB, rattle-ifc finished {done} within 120 s and ifcopenshell none. The ifcopenshell times come from an earlier, busier run. "
                    f"Judging by a program whose algorithm did not change, this inflates the new ratios by a factor of about {d['previousRun']['loadCheck']['factor']:.1f}."}}
    if not json.dumps(out, ensure_ascii=False).isascii():
        raise SystemExit("paperTable is not ASCII")
    return out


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

B7 also needs `--json`. For B1, B4, B6, B9 and B10 the defect is that ifcopenshell reports no issue. For B5 it reports the equal names but not the repeated instance.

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


def state(row, side):
    if side == "ifcopenshell":
        return "stopped" if row["cost"]["ifcopenshell"]["timeout"] else "finished"
    p = row["cost"]["rattle"]["programs"]
    late = [n for n, x in p.items() if x["timeout"]]
    return ", ".join(late) + " stopped" if late else f"finished, {row['cost']['rattle']['cpu']:.1f} s CPU"


def cost(d):
    by, hit, rep, old = d["speed"]["bySize"], d["timeLimitHit"], d["repeatedTiming"], d["previousRun"]
    done = sum(not r["cost"]["rattle"]["timeout"] for r in hit)
    slow = Counter(n for r in hit for n, x in r["cost"]["rattle"]["programs"].items() if x["timeout"])
    out = ["\n\n## Limits closed since the previous run\n\n", "".join(f"- **{k}**: {t}\n" for k, t in d["closed"].items()),
           "\n\n## Cost\n\nSince v0.3.0 the program `ifc-certify` in these tables is called `ifc-schema-check`. "
           "CPU seconds, one run per file, for the files that both tools checked to the end. "
           "The ifcopenshell times are those of the previous run, and only rattle-ifc ran again.\n\n",
           table(["File size", "Files", "rattle-ifc before", "rattle-ifc now", "ifcopenshell", "Ratio before", "Ratio now", "Median ratio before", "Median ratio now", "rattle-ifc slower"],
                 [[k, v["files"], old["bySize"][k]["rattleCpuSeconds"], v["rattleCpuSeconds"], v["ifcopenshellCpuSeconds"], old["bySize"][k]["totalCpuRatio"], v["totalCpuRatio"],
                   old["bySize"][k]["medianCpuRatio"], v["medianCpuRatio"], v["rattleSlowerOn"]] for k, v in by.items()]),
           "\n\nA ratio above 1 means that rattle-ifc needs less CPU time. The first ratio divides the sums of all files in the row.\n\n"
           "- ifcopenshell spends a few seconds per run on starting Python and loading the rules. For small files that is nearly all of its time.\n"
           "- `ifc-where` and `ifc-expwhere` took quadratic time in the previous run. They now find instances and references through a table.\n"
           f"- The machine was also less busy in this run. `ifc-exptype`, whose algorithm did not change, needed {old['loadCheck']['cpuSecondsBefore']} s before and {old['loadCheck']['cpuSecondsNow']} s now "
           f"for the same files, a factor of {old['loadCheck']['factor']}. That part of the change in the ratios is not an improvement of rattle-ifc.\n\n"
           f"The table leaves out {len(hit)} files, for which at least one program ran into the time limit in this run. rattle-ifc finishes {done} of them, ifcopenshell "
           f"{sum(not r['cost']['ifcopenshell']['timeout'] for r in hit)}."
           + (" Programs of rattle-ifc that still stop: " + ", ".join(f"`{n}` on {k}" for n, k in slow.most_common()) + "." if slow else "") + "\n\n",
           table(["File", "MB", "Limit", "rattle-ifc before", "rattle-ifc now", "ifcopenshell"], [[f"`{r['file']}`", round(r["bytes"] / 1e6, 1), f"{r['timeLimitSeconds']:.0f} s",
                 ", ".join(old["timeLimitHit"].get(r["file"], [])) + " stopped", state(r, "rattle"), state(r, "ifcopenshell")] for r in sorted(hit, key=lambda r: r["bytes"])])]
    if rep:
        rows = []
        for f, t in rep["models"].items():
            a, o = [v for k, v in t.items() if k != "ifcopenshell"], t["ifcopenshell"]
            cpu = sum(v["medianCpuSeconds"] for v in a)
            was = sum(v["medianCpuSeconds"] for k, v in old["repeatedTiming"]["models"][f].items() if k != "ifcopenshell")
            rows.append([f"`{Path(f).name}`", round(was, 2), round(cpu, 2), round(o["medianCpuSeconds"], 2), round(o["medianCpuSeconds"] / was, 1), round(o["medianCpuSeconds"] / cpu, 1),
                         round(max(v["maxRssKiB"] for v in a) / 1024), round(o["maxRssKiB"] / 1024)])
        out.append(f"\n\nMedian of {rep['runs']} runs, two programs at a time:\n\n" + table(["File", "rattle-ifc before, CPU s", "rattle-ifc now, CPU s", "ifcopenshell CPU s", "Ratio before", "Ratio now",
                                                                                              "rattle-ifc peak MiB", "ifcopenshell peak MiB"], rows))
    return "".join(out) + "\n\nThe machine was shared. The load during each run is in `runs` and `repeatedTiming` in the data file.\n"
