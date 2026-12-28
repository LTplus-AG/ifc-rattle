"""Project a verified IFC trace through an explicitly selected EXPRESS schema.

This optional adapter is tested Python. The Rattle proof covers the input
tables, graph integrity and geometry core, not the EXPRESS interpretation.
"""

import argparse
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import express

DIST = Path(__file__).resolve().parents[1] / "dist"
SCHEMAS = {
    "e0c50ac913c8617090dda3f7e24203ff0e13b30ec5fe2575941839a6edf3ac1c": "IFC4_ADD2_TC1",
    "f0e4d923af6e7a8be5490742c11662e48e1fd5dc1bf761f967cb5a62aa458555": "IFC4X3_DEV_923b0514",
}
TOKEN = re.compile(
    rb"(?P<skip>[ \t\r\n\v\f]+|/\*.*?\*/)|(?P<ref>#[0-9]+)|"
    rb"(?P<string>'(?:[^']|'')*')|(?P<binary>\"[0-9a-fA-F]+\")|"
    rb"(?P<enum>\.[A-Za-z][A-Za-z0-9_]*\.)|(?P<key>[A-Za-z][A-Za-z0-9_]*)|"
    rb"(?P<number>[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?)|"
    rb"(?P<marker>[*$])|(?P<punct>[(),])", re.S,
)
AGG = re.compile(r"(LIST|SET|BAG|ARRAY)\s*\[\s*(\d+)\s*:\s*(\d+|\?)\s*\]\s*OF\s+(?:UNIQUE\s+)?(.+)")


@dataclass(frozen=True)
class Value:
    kind: str
    start: int
    end: int
    data: object


def values(source, start, end):
    """Return exact scalar tokens and nested values with absolute byte ranges."""
    def tokens():
        pos = start
        while pos < end:
            m = TOKEN.match(source, pos, end)
            if not m:
                raise ValueError(f"unrecognized argument at byte {pos}")
            pos = m.end()
            if m.lastgroup != "skip":
                yield m

    stream = iter(tokens())

    def read(m):
        kind, raw = m.lastgroup, m[0]
        if raw == b"(":
            items = []
            item = next(stream)
            if item[0] != b")":
                while True:
                    items.append(read(item))
                    item = next(stream)
                    if item[0] == b")":
                        break
                    if item[0] != b",":
                        raise ValueError(f"expected separator at {item.start()}")
                    item = next(stream)
            return Value("list", m.start(), item.end(), items)
        if kind == "key":
            args = read(next(stream))
            if args.kind != "list" or len(args.data) != 1:
                raise ValueError(f"invalid type wrapper at {m.start()}")
            return Value("typed", m.start(), args.end, (raw.decode().upper(), args.data[0]))
        if kind == "punct":
            raise ValueError(f"unexpected delimiter at {m.start()}")
        # Do not convert decimals to floats or interpret STEP escape sequences.
        data = int(raw[1:].lstrip(b"0") or b"0") if kind == "ref" else raw.decode("latin1")
        return Value(kind, m.start(), m.end(), data)

    try:
        group = read(next(stream))
    except StopIteration as exc:
        raise ValueError(f"incomplete arguments at {start}") from exc
    if group.kind != "list" or next(stream, None) is not None:
        raise ValueError(f"invalid arguments at {start}")
    return group.data


def column_values(source, row):
    """Check each top-level token boundary against the verified field split."""
    parts = row.split(b" ")
    if (len(parts) < 6 or parts[0] != b"R" or len(parts) % 2 or
            not all(p.isdigit() and len(p) <= 20 and (p == b"0" or p[0] != 48) for p in parts[1:])):
        raise ValueError("invalid columns trace")
    ident, k, h, start, end, *spans = map(int, parts[1:])
    if not (start < k < h < end <= len(source) and source[start] == 35 and source[end - 1] == 59):
        raise ValueError(f"invalid record span at #{ident}")
    args = values(source, h, end - 1)
    if spans != [offset for item in args for offset in (item.start, item.end)]:
        raise ValueError(f"field span disagreement at #{ident}")
    return ident, k, h, start, end, args


def target_ids(value):
    if value.kind == "ref":
        yield value.data
    elif value.kind == "list":
        for child in value.data:
            yield from target_ids(child)
    elif value.kind == "typed":
        yield from target_ids(value.data[1])


@dataclass
class Entity:
    id: int
    name: str
    start: int
    end: int
    attributes: dict

    def edges(self):
        for field, value in self.attributes.items():
            for target in target_ids(value):
                yield field, target


class Graph:
    """Nodes are keyed by ID and edge order and multiplicity are retained."""
    def __init__(self, path):
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest not in SCHEMAS:
            raise ValueError("unrecognized schema digest, see docs/typed.md")
        self.schema = SCHEMAS[digest]
        self.entities, self.types = express.parse(raw, path)
        self.nodes = {}
        self._source = None

    def require_source(self, source):
        if self._source is None or self._source != source:
            raise ValueError("graph was not projected from these source bytes")

    def targets(self, instance):
        for field, target in self.nodes[instance].edges():
            yield field, self.nodes[target]

    def segment(self, instance, index=0):
        """Return a rational squared distance in local units with source spans."""
        line = self.nodes[instance]
        if line.name != "IFCPOLYLINE":
            raise ValueError(f"#{instance} is not a polyline")
        refs = line.attributes["Points"].data
        if not 0 <= index < len(refs) - 1:
            raise ValueError(f"segment {index} outside #{instance}")

        def exact(token):
            # Bound expansion before Fraction constructs a power of ten.
            if len(token) > 512:
                raise ValueError("coordinate exceeds query precision budget")
            try:
                decimal = Decimal(token)
            except InvalidOperation as exc:
                raise ValueError("coordinate exceeds query exponent budget") from exc
            if abs(decimal.as_tuple().exponent) > 512:
                raise ValueError("coordinate exceeds query exponent budget")
            return Fraction(decimal)

        ends = refs[index:index + 2]
        coords = [self.nodes[ref.data].attributes["Coordinates"].data for ref in ends]
        if len(coords[0]) != len(coords[1]):
            raise ValueError("incompatible point dimensions")
        squared = sum((exact(a.data) - exact(b.data)) ** 2 for a, b in zip(*coords))
        return {"polyline": instance, "segment": index, "squared_local": str(squared),
                "vertices": [{"point": ref.data, "reference": [ref.start, ref.end],
                              "coordinates": [[v.start, v.end] for v in row]}
                             for ref, row in zip(ends, coords)]}

    def subtype(self, actual, expected):
        while actual:
            if actual == expected:
                return True
            # An unknown target is itself a finding in a diagnostic run.
            actual = self.entities.get(actual, {}).get("parent")
        return False

    @staticmethod
    @lru_cache(maxsize=1024)
    def choices(expr):
        members = expr[expr.index("(") + 1:expr.rindex(")")].split(",")
        return tuple(m.strip() for m in members)

    def matches(self, value, expr):
        if expr in self.entities:
            return value.kind == "ref" and self.subtype(self.nodes[value.data].name, expr)
        if expr in self.types:
            return self.matches(value, self.types[expr])
        if expr.startswith("SELECT"):
            for member in self.choices(expr):
                if member in self.entities or self.types.get(member, "").startswith("SELECT"):
                    if self.matches(value, member):
                        return True
                elif value.kind == "typed" and value.data[0] == member:
                    return self.matches(value.data[1], member)
            return False
        if expr.startswith("ENUMERATION"):
            return value.kind == "enum" and value.data[1:-1].upper() in self.choices(expr)
        agg = AGG.fullmatch(expr)
        if agg:
            if value.kind != "list":
                return False
            kind, lo, hi, child_type = agg.groups()
            size = len(value.data)
            if kind == "ARRAY":
                if size != int(hi) - int(lo) + 1:
                    return False
            elif size < int(lo) or (hi != "?" and size > int(hi)):
                return False
            return all(self.matches(item, child_type) for item in value.data)
        if expr in ("BOOLEAN", "LOGICAL"):
            allowed = (".T.", ".F.", ".U.") if expr == "LOGICAL" else (".T.", ".F.")
            return value.kind == "enum" and value.data.upper() in allowed
        if expr == "INTEGER":
            return value.kind == "number" and bool(re.fullmatch(r"[+-]?[0-9]+", value.data))
        if expr in ("REAL", "NUMBER"):
            return value.kind == "number"
        if expr.startswith("STRING"):
            return value.kind == "string"
        if expr == "BINARY":
            return value.kind == "binary"
        raise ValueError(f"unsupported type expression {expr!r}")

    def findings(self):
        """Yield schema issues in source order, with half-open byte ranges."""
        for node in self.nodes.values():
            spec = self.entities.get(node.name)
            here = {"id": node.id, "entity": node.name, "field": None, "span": [node.start, node.end]}
            if spec is None:
                yield {**here, "code": "unknown_entity", "message": f"#{node.id} unknown entity {node.name}"}
                continue
            if spec["abstract"]:
                yield {**here, "code": "abstract_entity", "message": f"#{node.id} abstract entity {node.name}"}
            fields = spec["fields"]
            if len(node.attributes) != len(fields):
                yield {**here, "code": "arity", "expected": len(fields), "actual": len(node.attributes),
                       "message": f"#{node.id} {node.name} expects {len(fields)} fields, got {len(node.attributes)}"}
            for field, expr, optional, derived in fields:
                value = node.attributes.get(field)
                if value is None:
                    break  # The arity finding already covers an absent suffix.
                if derived:
                    ok = value.kind == "marker" and value.data == "*"
                elif value.kind == "marker":
                    ok = optional and value.data == "$"
                else:
                    ok = self.matches(value, expr)
                if not ok:
                    expected = "derived *" if derived else expr
                    actual = value.data if value.kind == "marker" else value.kind
                    if value.kind == "ref":
                        actual = f"#{value.data} {self.nodes[value.data].name}"
                    elif value.kind == "typed":
                        actual = value.data[0]
                    code = "derived_marker" if derived else "required" if actual == "$" else "type"
                    yield {**here, "field": field, "span": [value.start, value.end],
                           "code": code, "expected": expected, "actual": actual,
                           "message": f"#{node.id} {node.name}.{field} at {value.start} expected "
                                      f"{expected}, got {actual}"}

    def validate(self):
        first = next(self.findings(), None)
        if first:
            raise ValueError(first["message"])

    def summary(self):
        return {"schema": self.schema, "instances": len(self.nodes),
                "classes": len({n.name for n in self.nodes.values()}),
                "fields": sum(len(n.attributes) for n in self.nodes.values()),
                "references": sum(1 for n in self.nodes.values() for _ in n.edges())}

    @classmethod
    def read(cls, source, schema, columns=DIST / "ifc-columns", objects=DIST / "ifc-objects"):
        graph = cls._project(source, schema, columns, objects)
        graph.validate()
        return graph

    @classmethod
    def report(cls, source, schema, columns=DIST / "ifc-columns", objects=DIST / "ifc-objects"):
        """Collect every field violation without returning an invalid graph."""
        graph = cls._project(source, schema, columns, objects)
        findings = list(graph.findings())
        return {**graph.summary(), "violations": len(findings), "findings": findings}

    @classmethod
    def _project(cls, source, schema, columns, objects):
        graph = cls(schema)
        graph._source = source = bytes(source)
        trace = subprocess.run([columns], input=source, stdout=subprocess.PIPE, check=True).stdout
        if trace and not trace.endswith(b"\n"):
            raise ValueError("incomplete columns trace")
        rows = trace.splitlines()
        if rows and rows[-1].startswith(b"E "):
            raise ValueError(f"syntax error at byte {rows[-1][2:].decode()}")
        audited = subprocess.run([objects], input=source, stdout=subprocess.PIPE)
        if audited.returncode not in (0, 2):
            raise ValueError(f"graph or geometry check failed (status {audited.returncode})")
        projected = audited.stdout.splitlines()
        if len(projected) != len(rows):
            raise ValueError("inconsistent row counts")
        for row, line in zip(rows, projected):
            ident, k, h, start, end, args = column_values(source, row)
            name = source[k:h].decode().upper()
            fields = graph.entities.get(name, {}).get("fields", ())
            # Retain extra or unknown slots for projection checks and counts.
            attrs = {fields[i][0] if i < len(fields) else f"@{i + 1}": arg for i, arg in enumerate(args)}
            node = Entity(ident, name, start, end, attrs)
            # Cross-check every interpreter occurrence against the verified projection.
            tag = {"IFCCARTESIANPOINT": b"P", "IFCDIRECTION": b"D", "IFCPOLYLINE": b"L"}.get(name, b"U")
            expected = [tag, str(ident).encode()]
            if tag == b"U":
                expected.append(source[k:h])
            if tag in (b"P", b"D"):
                expected.extend(source[item.start:item.end] for item in args[0].data)
            else:
                expected.extend(str(target).encode() for _, target in node.edges())
            if b" ".join(expected) != line:
                raise ValueError(f"projection disagreement at #{ident}")
            graph.nodes[ident] = node
        return graph


def record(graph, node):
    def encode(value):
        data = value.data
        if value.kind == "typed":
            data = {"type": data[0], "value": encode(data[1])}
        elif value.kind == "list":
            data = [encode(item) for item in data]
        return {"span": [value.start, value.end], "kind": value.kind, "value": data}

    attrs = {}
    for name, expr, _, _ in graph.entities[node.name]["fields"]:
        attrs[name] = {"declared": expr, **encode(node.attributes[name])}
    return {"id": node.id, "entity": node.name, "span": [node.start, node.end], "attributes": attrs}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--schema", type=Path, required=True, help="pinned EXPRESS file to apply explicitly")
    cli.add_argument("--columns", type=Path, default=DIST / "ifc-columns")
    cli.add_argument("--objects", type=Path, default=DIST / "ifc-objects")
    cli.add_argument("--id", type=int, help="emit one instance after checking the whole graph")
    cli.add_argument("--segment", type=int, help="zero-based segment to measure on the selected polyline")
    cli.add_argument("--summary", action="store_true", help="only print counts")
    cli.add_argument("--report", action="store_true", help="emit JSON counts and all schema findings, exit 1 on violations")
    args = cli.parse_args()
    if args.report:
        if args.summary or args.id is not None or args.segment is not None:
            cli.error("--report cannot be combined with --summary, --id or --segment")
        try:
            report = Graph.report(args.model.read_bytes(), args.schema, args.columns, args.objects)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(json.dumps({"error": str(error)}))
            return 1
        print(json.dumps(report))
        return int(bool(report["violations"]))
    if args.segment is not None and (args.id is None or args.summary):
        cli.error("--segment requires --id and cannot be combined with --summary")
    graph = Graph.read(args.model.read_bytes(), args.schema, args.columns, args.objects)
    if args.summary:
        print(json.dumps(graph.summary()))
        return
    if args.id is not None and args.id not in graph.nodes:
        raise ValueError(f"no instance #{args.id}")
    if args.segment is not None:
        print(json.dumps(graph.segment(args.id, args.segment)))
        return
    nodes = graph.nodes.values() if args.id is None else [graph.nodes[args.id]]
    for node in nodes:
        print(json.dumps(record(graph, node), separators=(",", ":")))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
