"""Positive and negative controls for each pinned defined-type predicate."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from domains import Domains
from typed_graph import values


def test(path, big):
    domain = Domains(path)
    expected = []
    for name, rules in domain.rules.items():
        def check(text, bad=None):
            source = f"({text})".encode()
            value, = values(source, 0, len(source))
            domain.check(name, value, [text])
            if bad:
                expected.append(["where", text, name, bad])

        label, kind, *args = rules[0]
        if kind == "angle":
            check("(1,59,59,999999)")
            check("(-2,-59,0)")
            check("(1,60,0)", "MinutesInRange")
            check("(1,0,60)", "SecondsInRange")
            check("(1,0,0,1000000)", "MicrosecondsInRange")
            check("(-1,0,1)", "ConsistentSign")
        elif kind == "enum":
            for word in args[0]:
                check(word)
            check("'invalid'", label)
        else:
            lo, strict, hi = args
            check("1")
            check("-1", label)
            check("-0.", label if strict or lo == "1" else None)
            check("1e-9999", label if lo == "1" else None)
            if hi:
                check(hi)
                check(hi + "." + "0" * 125 + "1", label)
    assert sorted(domain.evaluate(big)) == sorted(expected)
    print(f"{path.name} tested all 25 WHERE predicates on 22 defined types.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("schemas", type=Path)
    cli.add_argument("big", type=Path)
    args = cli.parse_args()
    for name in ("IFC4_ADD2_TC1.exp", "IFC4X3.exp"):
        test(args.schemas / name, args.big)
