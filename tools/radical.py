"""Exact 3D placement chains over a single quadratic extension.

Each component (a, b) means a + b / sqrt(n). The positive radicand n
is shared by the entire chain. Python constructs and checks the symbolic
basis. The Rattle affine kernel applies its two rational parts separately.
"""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys

import apply_frame
import placements as p
from typed_graph import DIST

ZERO = Fraction(0)
ONE = Fraction(1)


def _rational(vector):
    return tuple((v, ZERO) for v in vector)


def _add(a, b):
    return a[0] + b[0], a[1] + b[1]


def _mul(a, b, n):
    return a[0] * b[0] + a[1] * b[1] / n, a[0] * b[1] + a[1] * b[0]


def _linear(axes, vector, n):
    out = [(ZERO, ZERO)] * 3
    for col, scalar in zip(axes, vector):
        out = [_add(current, _mul(value, scalar, n)) for current, value in zip(out, col)]
    return tuple(out)


def _translate(origin, vector):
    return tuple(map(_add, origin, vector))


def orthonormal(axes, n):
    """Check the Gram matrix and handedness by independent coefficient identities."""
    if n <= 0 or len(axes) != 3 or any(len(col) != 3 for col in axes):
        return False
    a, b = zip(*(tuple(zip(*column)) for column in axes))
    for i in range(3):
        for j in range(3):
            if p.vec_dot(a[i], a[j]) + p.vec_dot(b[i], b[j]) / n != int(i == j):
                return False
            if p.vec_dot(a[i], b[j]) + p.vec_dot(b[i], a[j]) != 0:
                return False
    z = p.vec_add(p.vec_cross(a[0], a[1]), p.vec_scale(ONE / n, p.vec_cross(b[0], b[1])))
    z_coeff = p.vec_add(p.vec_cross(a[0], b[1]), p.vec_cross(b[0], a[1]))
    return z == a[2] and z_coeff == b[2]


def _local(graph, axis_id, n):
    """Reuse rational placement validation, extending only the normalization step."""
    node = p._require_schema_node(graph, axis_id)
    if node.name != "IFCAXIS2PLACEMENT3D":
        raise ValueError(f"#{axis_id} requires a 3D axis placement")
    try:
        frame = p.evaluate_axis_placement(graph, axis_id)
    except p.PlacementRefusal as error:
        if error.code != "irrational_normalization":
            raise
    else:
        return _rational(frame.origin), tuple(map(_rational, frame.axes)), n

    def direction(field):
        value, ident = p._read_ref_field(graph, node, field, optional=False)
        return p._read_direction(graph, ident, expected_dim=3, referrer=node,
                                 referrer_field=field, ref_span=(value.start, value.end))[0]

    _, location = p._read_ref_field(graph, node, "Location", optional=False)
    origin = p._read_point(graph, location, expected_dim=3)[0]
    axis = direction("Axis")
    length = p.exact_sqrt(p.vec_dot(axis, axis))
    if not length:
        raise ValueError(f"#{axis_id} requires a rational unit Z axis")
    z = p.vec_scale(ONE / length, axis)
    ref = direction("RefDirection")
    x = p.vec_sub(ref, p.vec_scale(p.vec_dot(ref, z), z))
    squared = p.vec_dot(x, x)
    if squared == 0:
        raise ValueError(f"#{axis_id} has collinear directions")
    if n is None:
        n = squared
    # A rescaled direction can yield a different but equivalent radicand.
    factor = p.exact_sqrt(n / squared)
    if factor is None:
        raise ValueError(f"#{axis_id} requires a second independent radical")
    x = p.vec_scale(factor, x)
    y = p.vec_cross(z, x)
    axes = (tuple((ZERO, v) for v in x), tuple((ZERO, v) for v in y), _rational(z))
    return _rational(origin), axes, n


def evaluate(graph, placement):
    """Compose from the outermost parent, preserving the original placement links."""
    links, seen = [], set()
    current = placement
    while current is not None:
        if current in seen:
            raise ValueError(f"placement cycle at #{current}")
        seen.add(current)
        node = p._require_schema_node(graph, current)
        if node.name != "IFCLOCALPLACEMENT":
            raise ValueError(f"#{current} requires a local placement")
        _, axis_id = p._read_ref_field(graph, node, "RelativePlacement", optional=False)
        links.append((current, axis_id))
        _, current = p._read_ref_field(graph, node, "PlacementRelTo", optional=True)

    origin = _rational((ZERO,) * 3)
    axes = tuple(_rational(tuple(Fraction(i == j) for j in range(3))) for i in range(3))
    n = None
    chain = []
    for ident, axis_id in reversed(links):
        offset, rotation, n = _local(graph, axis_id, n)
        origin = _translate(origin, _linear(axes, offset, n or ONE))
        axes = tuple(_linear(axes, col, n or ONE) for col in rotation)
        if not orthonormal(axes, n or ONE):
            raise ValueError(f"invalid composed frame at #{ident}")
        node = graph.nodes[ident]
        axis = graph.nodes[axis_id]
        chain.append({"placement": ident, "axis": axis_id, "span": [node.start, node.end],
                      "axis_span": [axis.start, axis.end]})
    return origin, axes, n or ONE, chain


def transform(graph, kernel, placement, point):
    origin, axes, n, chain = evaluate(graph, placement)
    coords, span, spans = p._read_point(graph, point, expected_dim=3)
    requests = []
    for i in (0, 1):
        offset = tuple(entry[i] for entry in origin)
        matrix = tuple(tuple(entry[i] for entry in col) for col in axes)
        requests.append((offset, matrix, coords))
    rational, coefficient = apply_frame.apply(kernel, requests)
    world = tuple(zip(rational, coefficient))
    if world != _translate(origin, _linear(axes, _rational(coords), n)):
        raise ValueError("affine kernel disagrees with the symbolic transform")

    def encode(vector):
        return [{"rational": str(a), "coefficient": str(b)} for a, b in vector]

    return {"placement": placement, "point": point, "chain": chain,
            "arithmetic": "rational + coefficient / sqrt(radicand)", "radicand": str(n),
            "origin": encode(origin), "axes": [encode(col) for col in axes],
            "point_span": list(span), "coordinate_spans": [list(pair) for pair in spans],
            "local_coordinates": list(map(str, coords)), "world_coordinates": encode(world)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("placement", type=int)
    cli.add_argument("point", type=int)
    cli.add_argument("--schema", type=Path, required=True)
    for name in ("columns", "objects", "frame"):
        cli.add_argument("--" + name, type=Path, default=DIST / ("ifc-" + name))
    args = cli.parse_args()
    graph = p.load_graph(args.model.read_bytes(), args.schema, args.columns, args.objects)
    print(json.dumps(transform(graph, args.frame, args.placement, args.point)))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
