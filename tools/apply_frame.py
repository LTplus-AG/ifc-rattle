"""Apply each local placement to a point with the integer affine kernel.

Python resolves the graph, constructs rational bases, encodes each output
row with an exact common denominator and checks against independent composition.
"""
import argparse
from fractions import Fraction
import json
from math import lcm
from pathlib import Path
import subprocess
import sys

from placements import PlacementRefusal, load_graph, transform_point
from typed_graph import DIST


def blocks(values, base):
    """Split a signed integer vector without propagating sign across columns."""
    if any(values):
        while any(values):
            yield [(-1 if n < 0 else 1) * (abs(n) % base) for n in values]
            values = [(-1 if n < 0 else 1) * (abs(n) // base) for n in values]
    else:
        yield list(values)


def apply(kernel, requests):
    """Apply rational transforms by decomposing integer matrices into base-10^9 blocks."""
    base = 10**9
    lines, weights, dimensions = [], [], []
    for index, (origin, axes, point) in enumerate(requests):
        n = len(origin)
        if n not in (2, 3) or len(point) != n or len(axes) != n or any(len(a) != n for a in axes):
            raise ValueError("incompatible dimensions")
        dimensions.append(n)
        p = lcm(*(v.denominator for v in point))
        r = lcm(*(v.denominator for col in (*axes, origin) for v in col))
        matrix = []
        for i, offset in enumerate(origin):
            matrix += [int(col[i] * r) for col in axes] + [0] * (3 - n) + [int(offset * r) * p]
        matrix += [0] * (12 - len(matrix))
        vector = [int(v * p) for v in point] + [0] * (3 - n)
        for j, m in enumerate(blocks(matrix, base)):
            for k, v in enumerate(blocks(vector, base)):
                # Translation already includes p. Apply it exactly once per matrix block.
                if k:
                    m = m.copy()
                    m[3::4] = [0, 0, 0]
                lines.append(" ".join(map(str, m + v + [1])) + "\n")
                weights.append((index, Fraction(base ** (j + k), p * r)))
    raw = subprocess.run([kernel], input="".join(lines).encode(), stdout=subprocess.PIPE, check=True).stdout
    outputs = raw.splitlines(keepends=True)
    if len(outputs) != len(lines):
        raise ValueError("incomplete transformation")
    answers = [[Fraction(0)] * n for n in dimensions]
    for line, (idx, weight) in zip(outputs, weights):
        nums = list(map(int, line.split()))
        if len(nums) != 3 or line != (" ".join(map(str, nums)) + "\n").encode():
            raise ValueError("malformed transformation")
        for i in range(dimensions[idx]):
            answers[idx][i] += nums[i] * weight
    return [tuple(row) for row in answers]


def transform(graph, kernel, placement, point):
    try:
        oracle = transform_point(graph, placement, point)
    except PlacementRefusal as error:
        if error.code != "irrational_normalization":
            raise
        import radical
        return radical.transform(graph, kernel, placement, point)
    result = oracle.placement_result
    coords = oracle.local_coordinates
    for step in reversed(result.chain):
        local = step.relative_placement
        if len(coords) == 2 and local.dimension == 3:
            coords = (*coords, Fraction(0))
        coords, = apply(kernel, [(local.origin, local.axes, coords)])
    if coords != oracle.world_coordinates:
        raise ValueError("placement traversal disagrees with composed transform")
    return oracle.to_dict()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("placement", type=int)
    cli.add_argument("point", type=int)
    cli.add_argument("--schema", type=Path, required=True)
    for name in ("columns", "objects", "frame"):
        cli.add_argument("--" + name, type=Path, default=DIST / ("ifc-" + name))
    args = cli.parse_args()
    try:
        g = load_graph(args.model.read_bytes(), args.schema, args.columns, args.objects)
        print(json.dumps(transform(g, args.frame, args.placement, args.point)))
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
