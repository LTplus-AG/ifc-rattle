"""Evaluate pinned entity expressions with checked logical reductions and exact comparisons."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction as F
import hashlib
import json
import operator
from pathlib import Path
import subprocess
import sys

from express_ast import rules, Unsupported, zero_constraint
from placements import exact_number, PlacementRefusal
from typed_graph import DIST, Graph
from global_rules import comparisons


@dataclass(frozen=True)
class Ref:
    id: int


@dataclass(frozen=True)
class Typed:
    name: str
    value: object


@dataclass(frozen=True)
class Truth:
    value: object
    code: str


def logical(x):
    if isinstance(x, Truth):
        return x
    if x is not True and x is not False and x is not None:
        raise Unsupported("expected LOGICAL")
    return Truth(x, "U" if x is None else "T" if x else "F")


def combine(op, a, b):
    x, y = logical(a), logical(b)
    if op == "AND":
        answer = False if False in (x.value, y.value) else None if None in (x.value, y.value) else True
    elif op == "OR":
        answer = True if True in (x.value, y.value) else None if None in (x.value, y.value) else False
    else:
        answer = None if None in (x.value, y.value) else x.value != y.value
    return Truth(answer, {"AND": "&", "OR": "|", "XOR": "^"}[op] + x.code + y.code)


def convert(v):
    if v.kind == "ref":
        return Ref(v.data)
    if v.kind == "number":
        try:
            return exact_number(v.data)
        except PlacementRefusal as exc:
            if exc.code != "precision_budget":
                raise
            # A comparison with zero never needs a power-of-ten expansion.
            value = Decimal(v.data)
            return ZeroTest(F((value > 0) - (value < 0)))
    if v.kind == "list":
        return tuple(convert(i) for i in v.data)
    if v.kind == "marker":
        if v.data == "*":
            raise Unsupported("unresolved derived marker")
        return None
    if v.kind == "typed":
        return Typed(v.data[0], convert(v.data[1]))
    if v.kind == "enum":
        key = v.data.upper()
        return {".T.": True, ".F.": False, ".U.": Truth(None, "U")}.get(key, key)
    if v.kind == "string":
        return v.data[1:-1].replace("''", "'")
    raise Unsupported("token " + v.kind)


def scalar(v):
    while isinstance(v, Typed):
        v = v.value
    return v.value if isinstance(v, Truth) else v


REL = {"=": operator.eq, "<>": operator.ne, ":=:": operator.eq, ":<>:": operator.ne,
       ">=": operator.ge, ">": operator.gt, "<": operator.lt, "<=": operator.le, "IN": lambda a, b: a in b}


def membership(needle, values):
    """Keep SELECT tags on both sides. A positive match dominates an absent member."""
    if scalar(needle) is None:
        return None
    unknown = False
    for candidate in values:
        if scalar(candidate) is None:
            unknown = True
        elif isinstance(scalar(candidate), ZeroTest) or isinstance(scalar(needle), ZeroTest):
            raise Unsupported("membership requires exact values, not just signs")
        elif candidate == needle:
            return True
    return None if unknown else False


DIMENSIONS = {"IFCCURVEDIM", "IFCPOINTDIM", "IFCPOINTLISTDIM", "IFCSEGMENTDIM"}
UNIQUE_NAMES = {"IFCUNIQUEPROPERTYNAME", "IFCUNIQUEQUANTITYNAMES",
                "IFCUNIQUEDEFINITIONNAMES", "IFCUNIQUEPROPERTYSETNAMES"}
STRICT_CALLS = DIMENSIONS | UNIQUE_NAMES | {
    "SIZEOF", "HIINDEX", "TYPEOF", "USEDIN", "IFCCONVERTDIRECTIONINTO2D", "IFCCORRECTUNITASSIGNMENT",
    "IFCSHAPEREPRESENTATIONTYPES", "IFCREPRESENTATIONITEM", "IFCGEOMETRICREPRESENTATIONITEM",
    "IFCDIRECTION", "IFCCROSSPRODUCT", "IFCDOTPRODUCT",
}


class Evaluator:
    def __init__(self, graph, schema, inverse, entity_inverses=None):
        self.g = graph
        self.rules, self.derived = rules(schema, graph)
        self.prefix = "IFC4." if graph.schema == "IFC4_ADD2_TC1" else graph.schema + "."
        self.inverse = inverse
        self.single = {(owner, spec.field_upper) for owner, specs in (entity_inverses or {}).items()
                       for spec in specs if spec.kind == "ENTITY"}
        self.attrs = {eid: {k.upper(): v for k, v in n.attributes.items()} for eid, n in graph.nodes.items()}
        self.bases = {}
        for key in graph.entities:
            chain = []
            current = key
            while current:
                chain.append(current)
                current = graph.entities[current]["parent"]
            self.bases[key] = tuple(chain)
        self.enums = {word for expr in graph.types.values() if expr.startswith("ENUMERATION")
                      for word in graph.choices(expr)}
        self.memo, self.active, self.reverse = {}, set(), {}
        self.reads = set()
        self.logic, self.compares, self.expected = [], [], []

    def record(self, value):
        t = logical(value)
        self.logic.append(t)
        return t.value

    def node(self, ref):
        if not isinstance(ref, Ref):
            raise Unsupported("expected instance")
        return self.g.nodes[ref.id]

    def isa(self, ref, name):
        return name in self.bases[self.node(ref).name]

    def field(self, ref, name):
        if ref is None:
            return None
        if isinstance(ref, dict):
            return ref[name]
        self.node(ref)
        key = ref.id, name
        self.reads.add(key)
        if key in self.memo:
            return self.memo[key]
        if key in self.active or len(self.active) >= 48:
            raise Unsupported("cyclic or excessively deep derivation")
        self.active.add(key)
        try:
            value = self.resolve(ref, name)
            self.memo[key] = value
            return value
        finally:
            self.active.remove(key)

    def resolve(self, ref, name):
        for entity in self.bases[self.node(ref).name]:
            if (entity, name) in self.derived:
                return self.eval(self.derived[entity, name], ref, {})
        if (ref.id, name) in self.inverse:
            refs = tuple(map(Ref, self.inverse[ref.id, name]))
            if (self.node(ref).name, name) in self.single:
                if len(refs) > 1:
                    raise Unsupported("non-unique single inverse")
                return refs[0] if refs else None
            return refs
        value = self.attrs[ref.id].get(name)
        if value is None:
            raise Unsupported(f"attribute {self.node(ref).name}.{name}")
        return convert(value)

    def evaluate_call(self, op, args, ref):
        if op == "EXISTS":
            return args[0] is not None
        if op == "NVL":
            return args[0] if args[0] is not None else args[1]
        if op == "IFCCORRECTLOCALPLACEMENT":
            axis, parent = args
            if parent is None:
                return True
            if not self.isa(parent, "IFCLOCALPLACEMENT"):
                return None
            if self.isa(axis, "IFCAXIS2PLACEMENT2D"):
                return True
            if self.isa(axis, "IFCAXIS2PLACEMENT3D"):
                dim = self.field(self.field(parent, "RELATIVEPLACEMENT"), "DIM")
                return None if dim is None else dim == 3
            return None
        if op == "IFCCORRECTDIMENSIONS":
            from schema_functions import correct_dimensions
            return correct_dimensions(self.g, ref.id)
        if op not in STRICT_CALLS:
            raise Unsupported("function " + op)
        if op == "TYPEOF" and args[0] is None:
            return frozenset()
        if any(x is None for x in args):
            return None
        if op in ("SIZEOF", "HIINDEX"):
            return len(args[0])
        if op == "TYPEOF":
            v, = args
            if isinstance(v, Ref):
                names = self.bases[self.node(v).name]
            elif isinstance(v, Typed):
                names = []
                while v.name in self.g.types:
                    names.append(v.name)
                    v = Typed(self.g.types[v.name], v.value)
            else:
                raise Unsupported("TYPEOF of untagged value")
            return frozenset(self.prefix + n for n in names)
        if op == "USEDIN":
            target, qualified = args
            if qualified not in self.reverse:
                prefix, owner, field = qualified.upper().split(".")
                if prefix + "." != self.prefix.upper():
                    raise Unsupported("foreign role")
                by_target = defaultdict(list)
                for eid, n in self.g.nodes.items():
                    if owner in self.bases[n.name]:
                        for attr, obj in n.edges():
                            if attr.upper() == field:
                                by_target[obj].append(Ref(eid))
                self.reverse[qualified] = by_target
            return tuple(self.reverse[qualified][self.node(target).id])
        if op in DIMENSIONS:
            from express_helpers import dimension
            return dimension(self, op, args[0])
        if op == "IFCCONVERTDIRECTIONINTO2D":
            ratios = self.field(args[0], "DIRECTIONRATIOS")
            if len(ratios) < 2:
                raise Unsupported("missing direction component")
            return {"DIRECTIONRATIOS": ratios[:2]}
        if op in UNIQUE_NAMES:
            from express_helpers import unique
            return unique(self, op, args[0])
        if op == "IFCCORRECTUNITASSIGNMENT":
            counts = Counter()
            for item in args[0]:
                if self.isa(item, "IFCMONETARYUNIT"):
                    counts["money"] += 1
                elif self.isa(item, "IFCNAMEDUNIT") or self.isa(item, "IFCDERIVEDUNIT"):
                    kind = self.field(item, "UNITTYPE")
                    if kind is not None and kind != ".USERDEFINED.":
                        counts[self.isa(item, "IFCNAMEDUNIT"), kind] += 1
            return all(c <= 1 for c in counts.values())
        if op == "IFCSHAPEREPRESENTATIONTYPES":
            from schema_functions import shape_types
            return shape_types(self.g, args[0], [self.node(n).id for n in args[1]])
        if op in ("IFCREPRESENTATIONITEM", "IFCGEOMETRICREPRESENTATIONITEM") and not args:
            return ()
        if op == "IFCDIRECTION":
            return {"DIRECTIONRATIOS": args[0]}
        if op in ("IFCCROSSPRODUCT", "IFCDOTPRODUCT"):
            a, b = (self.field(x, "DIRECTIONRATIOS") for x in args)
            if any(isinstance(x, ZeroTest) for x in (*a, *b)):
                raise Unsupported("product exceeds rational input budget")
            if len(a) != len(b) or len(a) not in (2, 3) or not any(a) or not any(b):
                return None
            if op == "IFCCROSSPRODUCT" and len(a) != 3:
                return None
            if op == "IFCCROSSPRODUCT":
                mag2 = sum((a[i-1]*b[i] - b[i-1]*a[i])**2 for i in range(3))
                return {"MAGNITUDE": ZeroTest(mag2)}
            return ZeroTest(sum(x*y for x, y in zip(a, b)))
        raise Unsupported("function " + op)

    def eval(self, tree, ref, env):
        op, *parts = tree
        def ev(t):
            return self.eval(t, ref, env)
        if op == "unsupported":
            raise Unsupported(parts[0])
        if op == "lit":
            return parts[0]
        if op == "name":
            name = parts[0]
            if name in env:
                return env[name]
            if name == "SELF":
                return ref
            if name in ("TRUE", "FALSE", "UNKNOWN"):
                return {"TRUE": True, "FALSE": False, "UNKNOWN": Truth(None, "U")}[name]
            if name in self.enums and name not in self.attrs[ref.id]:
                return "." + name + "."
            return self.field(ref, name)
        if op == "array":
            return tuple(map(ev, parts[0]))
        if op == "query":
            var, sequence, predicate = parts
            data = ev(sequence)
            if data is None:
                return None
            return tuple(x for x in data if self.record(self.eval(predicate, ref, {**env, var: x})) is True)
        if op == "call":
            name, params = parts
            # The frame evaluator reads the two source attributes itself. Use
            # it only for the exact DERIVE expression for IfcAxis2Placement3D.P.
            if (name == "IFCBUILDAXES" and params == (("name", "AXIS"), ("name", "REFDIRECTION"))
                    and self.isa(ref, "IFCAXIS2PLACEMENT3D") and not env):
                from placements import evaluate_axis_placement
                try:
                    axes = evaluate_axis_placement(self.g, ref.id).axes
                except PlacementRefusal as exc:
                    raise Unsupported(exc.code) from exc
                return tuple({"DIRECTIONRATIOS": axis} for axis in axes)
            if name == "NVL" and len(params) == 2:
                first = ev(params[0])
                return ev(params[1]) if first is None else first
            if name == "IFCCORRECTDIMENSIONS" and params == ((".", ("name", "SELF"), "UNITTYPE"),
                                                             (".", ("name", "SELF"), "DIMENSIONS")):
                return self.evaluate_call(name, (), ref)
            return self.evaluate_call(name, tuple(map(ev, params)), ref)
        if op == "unary":
            sign, arg = parts
            x = ev(arg)
            if sign == "NOT":
                t = logical(x)
                return Truth(None if t.value is None else not t.value, "!" + t.code)
            return None if x is None else x if sign == "+" else -x
        lhs, rhs = parts
        if op == "." and lhs[0] == "name" and self.g.types.get(lhs[1], "").startswith("ENUMERATION"):
            if rhs not in self.g.choices(self.g.types[lhs[1]]):
                raise Unsupported("unrecognized enumeration")
            return "." + rhs + "."
        a = ev(lhs)
        if op == "\\":
            return a if a is not None and self.isa(a, rhs) else None
        if op == ".":
            # Closed belongs to the tessellated branch of IfcBooleanOperand.
            if (rhs == "CLOSED" and lhs in (("name", "FIRSTOPERAND"), ("name", "SECONDOPERAND"))
                    and isinstance(a, Ref) and not self.isa(a, "IFCTESSELLATEDFACESET")):
                return None
            return self.field(a, rhs)
        b = ev(rhs)
        if op in ("AND", "OR", "XOR"):
            return combine(op, a, b)
        if op not in REL and op not in ("index", "||", "+", "-", "*", "/"):
            raise Unsupported("operator " + op)
        if op == "IN":
            if b is None:
                return None
            if not isinstance(b, (tuple, frozenset)):
                raise Unsupported("expected aggregate for IN")
            return membership(a, b)
        if op == "||":
            if a != ():
                raise Unsupported("operator ||")
            return b
        if op in ("=", "<>", ":=:", ":<>:") and isinstance(a, Typed) and isinstance(b, Typed):
            if a.name != b.name:
                return op in ("<>", ":<>:")
        a, b = scalar(a), scalar(b)
        if a is None or b is None:
            return None
        if op == "index":
            if b != int(b) or not 1 <= b <= len(a):
                return None
            return a[int(b)-1]
        if op == "*" and isinstance(a, (tuple, frozenset)) and isinstance(b, (tuple, frozenset)):
            return frozenset(a).intersection(b)
        if op in REL:
            if isinstance(a, ZeroTest):
                if b != 0 or op not in ("<>", ">", "<", ">=", "<=", "="):
                    raise Unsupported("sign-only value compared with a nonzero bound")
                a = a.value
            if isinstance(b, ZeroTest):
                if a != 0 or op not in ("<>", ">", "<", ">=", "<=", "="):
                    raise Unsupported("nonzero bound compared with a sign-only value")
                b = b.value
            result = REL[op](a, b)
            if type(a) in (int, F) and type(b) in (int, F):
                self.compares.append((a, b, True))
                self.compares.append((b, a, True))
                self.expected.append((op, result))
            return result
        if op in ("+", "-", "*", "/") and type(a) in (int, F) and type(b) in (int, F):
            return {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}[op](F(a), F(b))
        raise Unsupported("operator " + op)

    def audit(self, logic, big, shape_report=None):
        counts = Counter()
        details, issues, evidence = defaultdict(Counter), [], []
        for eid, node in self.g.nodes.items():
            for entity in self.bases[node.name]:
                for label, tree in self.rules.get(entity, {}).items():
                    key = entity + "." + label
                    self.reads.clear()
                    try:
                        value = self.record(self.eval(tree, Ref(eid), {}))
                        result = "unknown" if value is None else "pass" if value else "fail"
                        reason = ""
                    except (Unsupported, NotImplementedError, LookupError, TypeError, ArithmeticError) as exc:
                        result, reason = "unsupported", str(exc)
                    if key == "IFCSHAPEMODEL.WR11" and shape_report is not None:
                        verdict = "pass" if shape_report["rows"][eid][3] else "fail"
                        if result != verdict:
                            raise ValueError(f"WR11 interpreter disagreement at #{eid}")
                        result = verdict
                    counts[result] += 1
                    details[key][result] += 1
                    if result != "pass":
                        issues.append([eid, key, result, reason])
                        item = {"id": eid, "rule": key, "result": result,
                                "row": [node.start, node.end]}
                        if result != "unsupported":
                            item["logic"] = self.logic[-1].code
                        if key == "IFCSHAPEMODEL.WR11":
                            item["owners"] = {role: self.inverse[eid, role] for role in
                                              ("OFPRODUCTREPRESENTATION", "REPRESENTATIONMAP", "OFSHAPEASPECT")}
                        fields = {k: [v.start, v.end] for k, v in node.attributes.items()
                                  if (eid, k.upper()) in self.reads}
                        if fields:
                            item["fields"] = fields
                        constraint = zero_constraint(entity, tree, self.derived)
                        if constraint and constraint[0] in self.attrs[eid]:
                            token = self.attrs[eid][constraint[0]]
                            item["sign_test"] = [token.start, token.end, constraint[1]]
                        evidence.append(item)
        verified = comparisons(big, self.compares)
        for (op, wanted), lt, gt in zip(self.expected, verified[::2], verified[1::2]):
            if REL[op](int(gt) - int(lt), 0) != wanted:
                raise ValueError("comparison mismatch")
        data = "".join(t.code + "\n" for t in self.logic).encode()
        got = subprocess.run([logic], input=data, stdout=subprocess.PIPE, check=True).stdout
        expected = "".join(logical(t.value).code + "\n" for t in self.logic).encode()
        if got != expected:
            raise ValueError("logical interpreter disagreement")
        return {"schema": self.g.schema, "instances": len(self.g.nodes),
                "declared": sum(map(len, self.rules.values())), "exercised": len(details),
                "applications": sum(counts.values()), "counts": counts,
                "logical_checks": len(self.logic), "numeric_checks": len(verified),
                "by_rule": dict(sorted(details.items())), "issues": issues, "evidence": evidence}


@dataclass(frozen=True)
class ZeroTest:
    """Only comparison with zero is invariant under positive normalization."""
    value: F

    def __neg__(self):
        return ZeroTest(-self.value)

    def __eq__(self, other):
        # Guard generic and nested comparisons outside the explicit zero test.
        raise Unsupported("sign-only value cannot establish equality")

    def __hash__(self):
        raise Unsupported("sign-only value cannot establish uniqueness")


def evaluate(source, schema, columns, objects, aggregate, logic, big):
    graph = Graph._project(source, schema, columns, objects)
    return check_graph(graph, source, schema, aggregate, logic, big)


def check_graph(graph, source, schema, aggregate, logic, big, bind=None):
    graph.require_source(source)
    from relations import Relations
    relations = Relations(graph, schema)
    from ledger import shapes
    checked = shapes(source, graph, bind, relations.inverse) if bind else None
    report = Evaluator(graph, schema, relations.inverse, relations.entity_inverses).audit(logic, big, checked)
    if checked is not None:
        counts = report["by_rule"].get("IFCSHAPEMODEL.WR11", {})
        if sum(counts.values()) != checked["targets"] or counts.get("fail", 0) != checked["failed"]:
            raise ValueError("WR11 application coverage disagreement")
        report["wr11"] = checked
    report["source_sha256"] = hashlib.sha256(source).hexdigest()
    report["schema_sha256"] = relations.sha256
    report["relations"] = relations.check(aggregate)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--schema", type=Path, required=True)
    for name in ("columns", "objects", "aggregate", "logic", "big"):
        cli.add_argument("--" + name, type=Path, default=DIST / ("ifc-" + name))
    args = cli.parse_args()
    try:
        report = evaluate(args.model.read_bytes(), args.schema, args.columns, args.objects,
                          args.aggregate, args.logic, args.big)
        print(json.dumps(report, indent=2))
        sys.exit(int(bool(report["issues"] or report["relations"]["findings"])))
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
