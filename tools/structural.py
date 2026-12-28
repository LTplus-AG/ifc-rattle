"""Compile pinned EXPRESS field checks to batches for the three Rattle interpreters.

The Python front end selects the schema and maps textual values to type tags.
The Rattle kernels check layouts, type membership and aggregate constraints.
"""
import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
import re
import subprocess
import sys

from domains import Domains
from exchange import exchange_issue, header_issues
from layouts import actual_digits, independent_ok, run_layout, slot_digits
from typed_graph import DIST, Graph

GROUP = re.compile(r"(ARRAY|LIST|BAG|SET) \[([0-9]+):([0-9]+|\?)\] OF (UNIQUE )?(.+)")
MAX = (1 << 32) - 1


def identity(v):
    """Equality classes for parsed values. STEP strings retain their lexical escapes."""
    if v.kind == "list":
        data = tuple(identity(item) for item in v.data)
    elif v.kind == "typed":
        data = (v.data[0], identity(v.data[1]))
    elif v.kind == "number":
        data = Decimal(v.data)
    elif v.kind in ("binary", "enum"):
        data = v.data.upper()
    else:
        data = v.data
    return (v.kind, data)


def decisions(binary, rows, header=()):
    def encode(xs):
        return (" ".join(map(str, xs)) + "\n").encode("ascii")
    payload = (encode(header) if header else b"") + b"".join(map(encode, rows))
    raw = subprocess.run([binary], input=payload, stdout=subprocess.PIPE, check=True).stdout
    if len(raw) != len(rows) * 2 or not re.fullmatch(rb"(?:[01]\n)*", raw):
        raise ValueError(f"incomplete or malformed response from {binary}")
    return [c == 48 for c in raw[::2]]


class Checks:
    def __init__(self, graph, domains=None, *, source=None):
        self.domains = domains
        self.g = graph
        self.parents = [0]
        self.names = {}
        for name in graph.entities:
            self.tag(name)
        for name, info in graph.entities.items():
            if info["parent"]:
                self.parents[self.names[name]] = self.names[info["parent"]]
        self.parents[self.tag("@integer")] = self.tag("@number")
        self.rules = []
        self.groups = []
        self.counts = Counter()
        if source is not None:
            graph.require_source(source)
        self.exchange = source is not None
        self.issues = list(header_issues(source, graph.schema)) if self.exchange else []

    def tag(self, name):
        if name not in self.names:
            self.names[name] = len(self.parents)
            self.parents.append(0)
        return self.names[name]

    def unwrap(self, expr):
        seen = set()
        while expr in self.g.types:
            if expr in seen:
                raise ValueError("recursive type alias")
            seen.add(expr)
            expr = self.g.types[expr]
        return expr

    def alternatives(self, expr):
        if not expr.startswith("SELECT"):
            yield expr
            return
        for item in self.g.choices(expr):
            definition = self.unwrap(item)
            if definition.startswith("SELECT"):
                yield from self.alternatives(definition)
            else:
                yield item

    def add(self, node, field, expr, v):
        here = [node.id, field, v.start, v.end]
        if self.domains:
            declared = expr
            while declared in self.g.types:
                self.domains.check(declared, v, here)
                declared = self.g.types[declared]
        declared_type = expr
        expr = self.unwrap(expr)
        if self.exchange:
            issue = exchange_issue(declared_type, expr, v)
            if issue:
                self.issues.append([issue, *here])
        group = GROUP.fullmatch(expr)
        if group and v.kind == "list":
            kind, low, high, unique, child = group.groups()
            lo, hi = int(low), MAX if high == "?" else int(high)
            if kind == "ARRAY":
                lo = hi = hi - lo + 1
            if len(v.data) > MAX:
                raise ValueError("aggregate exceeds u32 bound")
            distinct = kind == "SET" or bool(unique)
            keys = {}
            ids = [keys.setdefault(identity(item), len(keys)) for item in v.data] if distinct else [0] * len(v.data)
            accepted = lo <= len(ids) <= hi and (not distinct or len(set(ids)) == len(ids))
            self.groups.append(([lo, hi, int(distinct), *ids], here, accepted))
            self.counts["aggregate"] += 1
            self.counts["distinct"] += int(distinct)
            for item in v.data:
                self.add(node, field, child, item)
            return
        if expr.startswith("SELECT"):
            self.counts["select"] += 1
            members = list(self.alternatives(expr))
            if v.kind == "typed":
                name, wrapped = v.data
                options = ["@" + n for n in members if n in self.g.types]
                self.rule("wrapper", "@" + name, options, here, "@" + name in options)
                if name in self.g.types:
                    self.add(node, field, name, wrapped)
                return
            choices = [n for n in members if n in self.g.entities]
        elif expr in self.g.entities:
            choices = [expr]
        elif expr.startswith("ENUMERATION"):
            choices = ["." + name + "." for name in self.g.choices(expr)]
        elif expr in ("LOGICAL", "BOOLEAN"):
            choices = [".T.", ".F."] + ([".U."] if expr == "LOGICAL" else [])
        else:
            scalar = expr.partition("(")[0].lower()
            choices = ["@number" if scalar == "real" else "@" + scalar]
        if v.kind == "ref":
            actual = self.g.nodes[v.data].name
        elif v.kind == "enum":
            actual = v.data.upper()
        elif v.kind == "number" and re.fullmatch(r"[+-]?[0-9]+", v.data):
            actual = "@integer"
        else:
            actual = "@" + v.kind
        self.rule(v.kind, actual, choices, here, self.g.matches(v, expr))

    def rule(self, kind, actual, choices, here, expected):
        self.counts[kind] += 1
        # The reserved tag cannot be an actual entity or a scalar.
        self.rules.append(([self.tag(actual), *(self.tag(s) for s in (choices or ["!empty"]))], here, expected))

    def evaluate(self, layout, conform, aggregate, big=DIST / 'ifc-big'):
        pairs, ids = [], []
        for n in self.g.nodes.values():
            if n.name not in self.g.entities:
                raise ValueError(f"unknown entity #{n.id} {n.name}")
            info = self.g.entities[n.name]
            if info["abstract"]:
                self.issues.append(["abstract", n.id])
            fields = info["fields"]
            args = list(n.attributes.values())
            pairs.append((slot_digits(fields), actual_digits(args)))
            ids.append(n.id)
            for (name, expr, _, _), v in zip(fields, args):
                if v.kind != "marker":
                    self.add(n, name, expr, v)
        layout_results = run_layout(layout, pairs)
        if len(layout_results) != len(pairs):
            raise ValueError("missing layout result")
        for eid, pair, ok in zip(ids, pairs, layout_results):
            if ok != independent_ok(*pair):
                raise ValueError(f"layout disagreement at #{eid}")
            if not ok:
                self.issues.append(["layout", eid])
        for label, binary, checks, header in (("type", conform, self.rules, self.parents),
                                              ("aggregate", aggregate, self.groups, ())):
            got = decisions(binary, [row for row, _, _ in checks], header)
            for verdict, (_, here, expected) in zip(got, checks):
                if verdict != expected:
                    raise ValueError(f"{label} disagreement at {here}")
                if not verdict:
                    self.issues.append([label, *here])
        if self.domains:
            self.issues.extend(self.domains.evaluate(big))
            self.counts["type_where"] = sum(self.domains.counts.values())
        return {"schema": self.g.schema, "instances": len(ids), "type_checks": len(self.rules),
                "counts": dict(self.counts), "findings": self.issues}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--schema", type=Path, required=True)
    for name in ("columns", "objects", "layout", "conform", "aggregate", "big"):
        cli.add_argument("--" + name, type=Path, default=DIST / ("ifc-" + name))
    args = cli.parse_args()
    try:
        graph = Graph._project(args.model.read_bytes(), args.schema, args.columns, args.objects)
        report = Checks(graph, Domains(args.schema)).evaluate(args.layout, args.conform, args.aggregate, args.big)
        print(json.dumps(report))
        sys.exit(int(bool(report["findings"])))
    except (OSError, ValueError, ArithmeticError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
