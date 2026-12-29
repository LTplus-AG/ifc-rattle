#!/usr/bin/env python3
"""Write tables/differential_placeholder.tex from scoreboard/scoreboard-data.json.

The differential scoreboard is produced by scoreboard/run_differential.py. Until it
exists, the section says that the comparison is not part of the paper yet. No number
is ever filled in here.

The scoreboard file needs one object for the paper:

  "paperTable": {
    "caption": "Verdicts of both validators on N open models",
    "columns": ["Schema", "Models", "Agree", "Differ"],
    "rows": [["IFC4", 120, 118, 2], ...],
    "note": "One or two plain sentences on the corpus and the comparison.",
    "speed": {the same four keys, optional: a second table with the cost}
  }

A file without it, or with a malformed one, is an error: the script then leaves the
old table alone and exits 1.

usage: render_scoreboard_table.py [--data FILE] [--out FILE] [--check] [--require]
"""
import argparse
import json
import re
from pathlib import Path

PAPER = Path(__file__).resolve().parents[1]
DATA = PAPER.parent / "scoreboard/scoreboard-data.json"
OUT = PAPER / "tables/differential_placeholder.tex"
HEAD = "% Written by scripts/render_scoreboard_table.py. Do not edit.\n"
PENDING = HEAD + ("A comparison with IfcOpenShell over a larger set of open models is being prepared with the runner in \\texttt{scoreboard/}. "
                  "Its results were not complete when this version was built, so we report none and base no claim on them.\n")
NUMBER = re.compile(r"-?[\d.]+")
ESCAPES = {"\\": "\\textbackslash{}", "&": "\\&", "%": "\\%", "$": "\\$", "#": "\\#", "_": "\\_", "{": "\\{", "}": "\\}",
           "<": "$<$", ">": "$>$", "~": "\\textasciitilde{}", "^": "\\textasciicircum{}"}


def cell(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise SystemExit(f"scoreboard: a cell must be a number or text, not {value!r}")
    if isinstance(value, int):
        return f"{value:,}".replace(",", "{,}")
    return "".join(ESCAPES.get(c, c) for c in str(value))


def block(table, label):
    """The note, then the table."""
    columns, rows = table.get("columns"), table.get("rows")
    if not columns or not rows or any(len(r) != len(columns) for r in rows):
        raise SystemExit(f"scoreboard: {label} needs columns, and rows of the same length")
    numeric = [all(NUMBER.fullmatch(str(r[i])) for r in rows) for i in range(len(columns))]
    spec = "".join("r" if x else "l" for x in numeric)
    body = "\n".join(" & ".join(map(cell, r)) + " \\\\" for r in rows)
    return (cell(table.get("note", "")) + "\n\n"
            "\\begin{table}[t]\n\\centering\\footnotesize\n\\caption{" + cell(table["caption"]) + "}\n\\label{" + label + "}\n"
            "\\begin{tabular}{" + spec + "}\n\\toprule\n" + " & ".join(map(cell, columns)) + " \\\\\n\\midrule\n" + body
            + "\n\\bottomrule\n\\end{tabular}\n\\end{table}\n")


def render(data):
    table = data.get("paperTable") if isinstance(data, dict) else None
    if not isinstance(table, dict):
        keys = sorted(data) if isinstance(data, dict) else type(data).__name__
        raise SystemExit(f"scoreboard-data.json has no paperTable object (see --help); found {keys}")
    out = HEAD + "Table~\\ref{tab:diff} compares both validators. " + block(table, "tab:diff")
    if "speed" in table:
        out += "\nTable~\\ref{tab:diffspeed} compares their cost. " + block(table["speed"], "tab:diffspeed")
    return out


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("--data", type=Path, default=DATA)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--check", action="store_true", help="fail if the table on disk is out of date")
    cli.add_argument("--require", action="store_true", help="fail if there is no scoreboard data")
    args = cli.parse_args()
    ready = args.data.is_file()
    if args.require and not ready:
        raise SystemExit(f"no scoreboard data at {args.data}")
    text = render(json.loads(args.data.read_text(encoding="utf-8"))) if ready else PENDING
    if args.check:
        if not args.out.is_file() or args.out.read_text(encoding="utf-8") != text:
            raise SystemExit("the differential table is out of date")
    else:
        args.out.write_text(text, encoding="utf-8")
    print("differential table: " + ("rendered from scoreboard data" if ready else "scoreboard data not available, pending text written"))


if __name__ == "__main__":
    main()
