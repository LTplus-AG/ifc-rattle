"""Specialize the two global RULE declarations in each pinned EXPRESS file."""
import argparse
from fractions import Fraction as F
import json
from pathlib import Path
import subprocess
import sys

from placements import evaluate_axis_placement, exact_number, load_graph, _require_schema_node
from structural import decisions
from typed_graph import DIST


def context(graph, ident):
    node = _require_schema_node(graph, ident)
    derived = node.name == "IFCGEOMETRICREPRESENTATIONSUBCONTEXT"
    if derived:
        parent = node.attributes["ParentContext"]
        if parent.kind != "ref" or any(node.attributes[key].data != "*" for key in
                                       ("WorldCoordinateSystem", "Precision")):
            raise ValueError(f"bad derived context at #{ident}")
        node = _require_schema_node(graph, parent.data)
    if node.name != "IFCGEOMETRICREPRESENTATIONCONTEXT":
        raise ValueError(f"unsupported context or subcontext parent at #{ident}")
    axis = node.attributes["WorldCoordinateSystem"]
    precision = node.attributes["Precision"]
    if axis.kind != "ref" or _require_schema_node(graph, axis.data).name not in (
            "IFCAXIS2PLACEMENT2D", "IFCAXIS2PLACEMENT3D"):
        raise ValueError(f"invalid WorldCoordinateSystem at #{ident}")
    if precision.kind == "number":
        epsilon = exact_number(precision.data)
    elif precision.kind == "marker" and precision.data == "$":
        # Subcontext DERIVE uses NVL before the comparison function's default.
        epsilon = F("1e-5") if derived else F("1e-6")
    else:
        raise ValueError(f"invalid Precision at #{ident}")
    return axis.data, epsilon


def comparisons(binary, tests):
    # Clear the positive denominators and translate both sides to naturals.
    requests, expected = [], []
    for a, b, strict in tests:
        x, y = a.numerator * b.denominator, b.numerator * a.denominator
        bias = -min(0, x, y)
        requests.append(f"{'T' if strict else 'L'} {x+bias} {y+bias}\n")
        expected.append(a < b if strict else a <= b)
    out = subprocess.run([binary], input="".join(requests).encode(),
                         stdout=subprocess.PIPE, check=True).stdout
    if out != b"".join(b"1\n" if ok else b"0\n" for ok in expected):
        raise ValueError("inconsistent global rule comparison")
    return [c == 49 for c in out[::2]]


def padded(v):
    return (*v, F(0)) if len(v) == 2 else v


def check_globals(graph, aggregate, big):
    unknown = next((n for n in graph.nodes.values() if n.name not in graph.entities), None)
    if unknown:
        raise ValueError(f"unknown entity at #{unknown.id}")
    projects = [n.id for n in graph.nodes.values() if graph.subtype(n.name, "IFCPROJECT")]
    contexts = [n.id for n in graph.nodes.values()
                if graph.subtype(n.name, "IFCGEOMETRICREPRESENTATIONCONTEXT")]
    single, = decisions(aggregate, [[0, 1, 0, *projects]])
    if single != (len(projects) <= 1):
        raise ValueError("inconsistent project count")
    checks, ends = [], []
    # Both schemas index the first extent member. Use STEP declaration order.
    # IFC4 ADD2 TC1 passes ap1.Location twice, IFC4X3 passes ap1 and ap2.
    first_twice = graph.schema == "IFC4_ADD2_TC1"
    frames = {}
    if contexts:
        a, p = context(graph, contexts[0])
        for ident in contexts[1:]:
            b, q = context(graph, ident)
            if a == b:
                continue
            for axis in (a, b):
                if axis not in frames:
                    frames[axis] = evaluate_axis_placement(graph, axis)
            left, right = frames[a], frames[b]
            checks.extend([(F(0), p, True), (p, F("1.001") * q, False),
                           (q, F("1.001") * p, False), (q, F(1), True)])
            for u, v in ((left.axes[0], right.axes[0]), (left.axes[1], right.axes[1]),
                         (left.origin, left.origin if first_twice else right.origin)):
                checks.extend((abs(x-y), p, True) for x, y in zip(padded(u), padded(v)))
            ends.append((ident, len(checks)))
    matches = comparisons(big, checks)
    failures, start = [], 0
    for ident, end in ends:
        if not all(matches[start:end]):
            failures.append(ident)
        start = end
    return {"schema": graph.schema, "projects": projects, "contexts_in_source_order": contexts,
            "location_arguments": ["ap1", "ap1" if first_twice else "ap2"],
            "comparisons": len(checks), "differing_contexts": failures,
            "rules": {"IfcSingleProjectInstance": single, "IfcRepresentationContextSameWCS": not failures}}


def source_rules(source, graph, aggregate, big, project):
    graph.require_source(source)
    if any(n != "IFCPROJECT" and graph.subtype(n, "IFCPROJECT") for n in graph.entities):
        raise ValueError("project subtype requires a new keyword proof")
    result = check_globals(graph, aggregate, big)
    verdict = subprocess.run([project], input=source, stdout=subprocess.PIPE)
    if verdict.stdout or verdict.returncode != (0 if result["rules"]["IfcSingleProjectInstance"] else 2):
        raise ValueError("source project check disagrees with the schema extent")
    result["project_source_checked"] = True
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--schema", type=Path, required=True)
    for name in ("columns", "objects", "aggregate", "big", "project"):
        cli.add_argument("--" + name, type=Path, default=DIST / ("ifc-" + name))
    args = cli.parse_args()
    try:
        source = args.model.read_bytes()
        model = load_graph(source, args.schema, args.columns, args.objects)
        result = source_rules(source, model, args.aggregate, args.big, args.project)
        print(json.dumps(result, indent=2))
        sys.exit(int(not all(result["rules"].values())))
    except (OSError, ValueError, KeyError, ArithmeticError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
