"""Check the source-level WR11 specialization against both pinned IFC-Lite schemas."""
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))

from express_ast import rules
from relations import load_schema_relations
from typed_graph import Graph


def check(path):
    graph = Graph(path)
    inverse = load_schema_relations(path, graph.entities, graph.schema)
    shape = "IFCSHAPEMODEL"
    clauses, _ = rules(path, graph)
    tree = clauses[shape]["WR11"]
    assert tree[0] == tree[1][0] == "XOR"
    attrs = {s.field_upper: s for s in inverse.entity_inverses[shape]}
    keywords = {}
    indices = {}
    for code, clause in enumerate((tree[1][1], tree[1][2], tree[2]), start=1):
        _, call, _ = clause
        expr, = call[2]
        attr = expr[-1]
        spec = attrs[attr]
        expected = (".", ("\\", ("name", "SELF"), spec.owner), attr) if spec.owner != shape else ("name", attr)
        assert clause == ("=", ("call", "SIZEOF", (expected,)), ("lit", 1)), clause
        assert spec.kind == "SET"
        keywords[code] = {key for key in graph.entities if graph.subtype(key, spec.ref_entity)}
        target = shape if code == 3 else "IFCREPRESENTATION"
        domain = target if code == 2 else "LIST [1:?] OF " + target
        for owner in keywords[code]:
            fields = graph.entities[owner]["fields"]
            index = fields.index((spec.for_attr, domain, False, False))
            assert indices.setdefault(code, index) == index
    keywords[4] = {key for key in graph.entities if graph.subtype(key, shape)}
    src = (HERE / "src/lib.rt").read_text()
    spec = (HERE / "specs/Lib.antt").read_text()
    literals = re.findall(r'kinds::same\(key, b"([A-Z]+)"\)', src)
    names = re.findall(r'^(Ifc\w+) = \[ ([0-9, ]+) \]', spec, re.M)
    assert len(names) == len(literals) == sum(map(len, keywords.values()))
    assert all(bytes(map(int, digits.split(","))).decode() == key.upper() for key, digits in names)
    assert {key.upper() for key, _ in names} == set(literals) == set.union(*keywords.values())
    for code, group in ((1, "product"), (4, "shape")):
        item = src.split("fn " + group + "(", 1)[1].split("\n}", 1)[0]
        assert set(re.findall(r'b"(IFC[A-Z]+)"', item)) == keywords[code]
        assert f"if {group}(key) {{ return {code}; }}" in src
    for code in (2, 3):
        key, = keywords[code]
        assert f'if kinds::same(key, b"{key}") {{ return {code}; }}' in src
    for code, index in indices.items():
        assert f"if code == {code} {{ return read(args, code, {index}); }}" in src
        assert f"(c ≡ {code}) × Read bs c {index} ids" in spec
    print(graph.schema, "WR11 matched", len(names), "class keywords and role slots", indices)


if __name__ == "__main__":
    for file in ("IFC4_ADD2_TC1.exp", "IFC4X3.exp"):
        check(Path(sys.argv[1]) / file)
