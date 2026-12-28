"""Check every placement's homogeneous matrix using the Rattle composition kernel."""
import argparse
from fractions import Fraction as F
import json
from math import lcm
from pathlib import Path
import subprocess
import sys

from apply_frame import blocks
import placements
import radical
from typed_graph import DIST

BASE = 10**9
IDENTITY = tuple(F(i == j) for i in range(3) for j in range(4))
ZERO = (F(0),) * 12


def split(matrix):
    den = lcm(*(v.denominator for v in matrix))
    return den, list(blocks([int(v*den) for v in matrix], BASE))


def products(kernel, pairs):
    """Each right operand supplies its homogeneous weight as a thirteenth entry."""
    rows, weights = [], []
    out = [[F(0)] * 12 for _ in pairs]
    for index, (left, right) in enumerate(pairs):
        if len(left) != 12 or len(right) != 13:
            raise ValueError("invalid affine dimensions")
        r, first = split(left)
        s, second = split(right)
        for i, a in enumerate(first):
            for j, b in enumerate(second):
                rows.append(" ".join(map(str, a + b)) + "\n")
                weights.append((index, F(BASE**(i+j), r*s)))
    raw = subprocess.run([kernel], input="".join(rows).encode(), stdout=subprocess.PIPE, check=True).stdout
    lines = raw.splitlines(keepends=True)
    if len(lines) != len(rows):
        raise ValueError("incomplete matrix product")
    for line, (index, weight) in zip(lines, weights):
        nums = list(map(int, line.split()))
        if len(nums) != 12 or line != (" ".join(map(str, nums)) + "\n").encode():
            raise ValueError("invalid matrix response")
        for i, num in enumerate(nums):
            out[index][i] += weight * num
    return list(map(tuple, out))


def matrix(origin, axes):
    if len(origin) == 2:
        origin = (*origin, F(0))
        axes = (*((*col, F(0)) for col in axes), (F(0), F(0), F(1)))
    return tuple(col[i] for i in range(3) for col in (*axes, origin))


def symbolic(graph, kernel, ident):
    origin, axes, radicand, chain = radical.evaluate(graph, ident)
    a, b = IDENTITY, ZERO
    for step in chain:
        offset, basis, _ = radical._local(graph, step["axis"], radicand)
        c, d = (tuple(values) for values in zip(*matrix(offset, basis)))
        # (A+B/√n)(C+D/√n). Only C carries the unit homogeneous entry.
        ac, bd, ad, bc = products(kernel, [(a, (*c, 1)), (b, (*d, 0)), (a, (*d, 0)), (b, (*c, 1))])
        a = tuple(x + y/radicand for x, y in zip(ac, bd))
        b = tuple(x + y for x, y in zip(ad, bc))
    if tuple(zip(a, b)) != matrix(origin, axes):
        raise ValueError(f"symbolic composition disagreement at #{ident}")
    return {"placement": ident, "radicand": str(radicand), "steps": len(chain),
            "rational": list(map(str, a)), "coefficient": list(map(str, b))}


def chain_checks(kernel, resolved, expected):
    """Check whole chains with integral bases, digit by digit in translation.

    For fixed rotations the final translation is a linear function of all
    local translations. Keep the rotations unchanged on each digit plane.
    The evaluator stores parents first, the chain protocol acts child first.
    """
    pending = []
    rows = []
    result = {}
    for ident, item in resolved.items():
        frames = [matrix(step.relative_placement.origin, step.relative_placement.axes)
                  for step in reversed(item.chain)]
        if any(abs(x) > 1 or x.denominator != 1 for frame in frames
               for j, x in enumerate(frame) if j % 4 != 3):
            continue
        translations = [x for frame in frames for x in frame[3::4]]
        denominator = lcm(*(x.denominator for x in translations))
        result[ident] = list(expected[ident])
        result[ident][3::4] = [F(0)] * 3
        for i, digits in enumerate(blocks([int(x*denominator) for x in translations], BASE)):
            parts = iter(digits)
            values = [str(next(parts) if j % 4 == 3 else int(x)) for frame in frames
                      for j, x in enumerate(frame)]
            rows.append("C " + " ".join(values) + (" " if values else "") + "\n")
            pending.append((ident, F(BASE**i, denominator)))
    data = subprocess.run([kernel], input="".join(rows).encode(), stdout=subprocess.PIPE, check=True).stdout
    lines = data.splitlines(keepends=True)
    if len(lines) != len(pending):
        raise ValueError("missing placement chain results")
    for line, (ident, weight) in zip(lines, pending):
        values = list(map(int, line.split()))
        if len(values) != 12 or line != (" ".join(map(str, values)) + "\n").encode():
            raise ValueError("invalid placement chain output")
        for j, value in enumerate(values):
            if j % 4 == 3:
                result[ident][j] += value * weight
            elif value != expected[ident][j]:
                raise ValueError(f"chain basis mismatch at #{ident}")
    for ident, values in result.items():
        if tuple(values) != expected[ident]:
            raise ValueError(f"chain translation mismatch at #{ident}")
    return {"placements": len(result), "steps": sum(resolved[i].depth for i in result),
            "digit_planes": len(rows), "nonintegral_bases": sorted(set(resolved) - set(result))}


def audit(graph, kernel):
    report = placements.audit_placements(graph)
    resolved = report["results"]
    current = dict.fromkeys(resolved, IDENTITY)
    steps = 0
    for index in range(report["max_chain_depth"]):
        batch = {}
        for ident, result in resolved.items():
            if index < result.depth:
                frame = result.chain[index].relative_placement
                batch[ident] = (current[ident], (*matrix(frame.origin, frame.axes), 1))
        current.update(zip(batch, products(kernel, list(batch.values()))))
        steps += len(batch)
    for ident, result in resolved.items():
        if current[ident] != matrix(result.origin, result.axes):
            raise ValueError(f"matrix disagreement at #{ident}")
    extra = []
    for item in report["refusals"]:
        if item["code"] != "irrational_normalization":
            raise ValueError(item)
        extra.append(symbolic(graph, kernel, item["placement"]))
    return {"placements": len(current) + len(extra), "rational_steps": steps,
            "chains": chain_checks(kernel, resolved, current),
            "matrices": {i: list(map(str, m)) for i, m in current.items()}, "symbolic": extra}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--schema", type=Path, required=True)
    for name in ("columns", "objects", "compose"):
        cli.add_argument("--" + name, type=Path, default=DIST / ("ifc-" + name))
    args = cli.parse_args()
    try:
        graph = placements.load_graph(args.model.read_bytes(), args.schema, args.columns, args.objects)
        print(json.dumps(audit(graph, args.compose), indent=2))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
