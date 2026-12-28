"""Replay a saved answer after changing only its polyline's second reference."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from replay import replay


def main(parser, segments):
    original = (ROOT / "tests/examples/segment.ifc").read_bytes()
    extra = b"#4=IFCCARTESIANPOINT((4.00,3.));"
    before = original.replace(b"ENDSEC;END-", extra + b"ENDSEC;END-")
    changed = before.replace(b"(#1,#2)", b"(#1,#4)")

    def measure(source):
        result = subprocess.run([segments], input=b"3 0\n" + source, check=True, stdout=subprocess.PIPE)
        assert replay(source, 3, 0, result.stdout, parser) == 25
        return result.stdout

    first = measure(original)
    assert first == measure(before) == b"S 3 0 25000000000000 1 78 80 81 83 2 108 110 111 113\n"
    second = measure(changed)
    assert second == b"S 3 0 25000000000000 1 78 80 81 83 4 138 142 143 145\n"
    for source, forged in [(changed, first), (before, second), (before, first.replace(b" 108 ", b" 109 ")),
                            (before, first.replace(b"250000", b"240000")), (before, first + first)]:
        try:
            replay(source, 3, 0, forged, parser)
        except ValueError as exc:
            assert "claim disagrees" in str(exc)
        else:
            raise AssertionError("accepted altered claim")
    print("Squared lengths both 25. Rejected stale endpoint claims in both directions, altered span, value and duplicate.")


if __name__ == "__main__":
    main(*sys.argv[1:])
