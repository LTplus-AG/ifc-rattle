"""Cross-check the affine numerator kernel and every resolved placement chain."""
import argparse
from fractions import Fraction
from pathlib import Path
import random
import subprocess
import sys

from real_model import data_body
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from apply_frame import apply, transform
from placements import audit_placements, load_graph, transform_coordinates


def check_kernel(binary):
    rng = random.Random(13003)
    lo, hi = -(1 << 31), (1 << 31) - 1
    a, b = -(1 << 63), (1 << 63) - 1
    tests = [[lo] * 12 + [a, a, a, b], [hi] * 12 + [b, b, b, b]]
    for _ in range(1000):
        tests.append([rng.randint(lo, hi) for _ in range(12)] +
                     [rng.randint(a, b) for _ in range(3)] + [rng.randint(1, b)])
    def encode(rows):
        return "".join(" ".join(map(str, row)) + "\n" for row in rows).encode()
    result = subprocess.run([binary], input=encode(tests), capture_output=True, check=True)
    expected = [[sum(x * y for x, y in zip(row[i:i+4], row[-4:])) for i in (0, 4, 8)] for row in tests]
    assert result.stdout == encode(expected)
    for bad in [[hi+1] * 16, [0] * 12 + [b+1] * 4, [0] * 16, [1] * 15]:
        result = subprocess.run([binary], input=encode([tests[0], bad]), capture_output=True)
        assert result.returncode == 1 and not result.stdout
    # Both operand widths exceed the machine representation. Contributions
    # from every block must survive and translation must be applied once.
    big = Fraction(10**74 + 1234, 17)
    point = (big, -big)
    origin = (big / 3, -big / 7)
    axes = ((Fraction(3, 5), Fraction(4, 5)), (Fraction(-4, 5), Fraction(3, 5)))
    assert apply(binary, [(origin, axes, point)]) == [(big / 3 + big * 7 / 5, -big / 7 + big / 5)]
    print("Affine kernel matched 1,002 integer transforms and rejected four malformed batches.")


def replay(graph, binary):
    audit = audit_placements(graph)
    resolved = audit.pop("results")
    wanted = {i: tuple(map(Fraction, range(1, p.local_dimension + 1))) for i, p in resolved.items()}
    actual = dict(wanted)
    for level in range(audit["max_chain_depth"]):
        pending = {}
        for i, coords in tuple(actual.items()):
            steps = resolved[i].chain
            if level >= len(steps):
                continue
            frame = steps[-1-level].relative_placement
            if len(coords) == 2 and frame.dimension == 3:
                coords = (*coords, Fraction(0))
            pending[i] = (frame.origin, frame.axes, coords)

        results = apply(binary, list(pending.values()))
        assert len(results) == len(pending)
        actual.update(zip(pending, results))
    for i, result in actual.items():
        assert result == transform_coordinates(resolved[i], wanted[i]), i
    assert len(actual) == 126 and audit["total_object_placements"] == 127
    assert [v["placement"] for v in audit["refusals"]] == [502]
    print(f'AC20 placement probes matched {len(actual)}, '
          f'placement refusals {audit["refusal_counts"]}, max depth {audit["max_chain_depth"]}.')


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("binary", "schema", "columns", "objects"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()
    check_kernel(args.binary)

    def load(path):
        return load_graph(path.read_bytes(), args.schema, args.columns, args.objects)
    graph = load(ROOT / "tests/examples/placement.ifc")
    result = transform(graph, args.binary, 200, 300)
    assert result["world_coordinates"] == ["7", "23", "34"]
    if args.model:
        data_body(args.model)
        replay(load(args.model), args.binary)
