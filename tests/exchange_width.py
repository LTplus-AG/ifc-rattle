"""Check exchange widths on real string tokens and fully resolved type aliases."""
from pathlib import Path
from types import SimpleNamespace
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from exchange import exchange_issue
from structural import Checks
from typed_graph import Graph, values


def token(body):
    source = b"('" + body + b"')"
    result, = values(source, 0, len(source))
    return result


def issue(body, base="STRING(255)", name="IFCLABEL"):
    return exchange_issue(name, base, token(body))


assert issue(b"a" * 255) is None
assert issue(b"a" * 256) == "string_width"
assert issue(b"a" * 254 + b"''") is None
assert issue(b"a" * 255 + b"''") == "string_width"
assert issue(b"''" * 255) is None
assert issue(b"''" * 256) == "string_width"
assert issue(b"", "STRING(1)") is None
assert issue(b"", "STRING(1) FIXED") == "string_width"
assert issue(b"''", "STRING(1) FIXED") is None
assert issue(b"x''", "STRING(1) FIXED") == "string_width"
assert issue(b"a" * 256, "STRING", "IFCTEXT") is None
assert issue(b"a" * 254 + b"\\X2\\00E9\\X0\\") is None
assert issue(b"a" * 254 + "é".encode()) is None
assert issue(b"0" * 22, "STRING(22) FIXED", "IFCGLOBALLYUNIQUEID") is None
for gid in (b"0" * 21, b"4" * 22, b"1" * 23):
    assert issue(gid, "STRING(22) FIXED", "IFCGLOBALLYUNIQUEID") == "global_id"

# Exercise the exchange reporting path, including the source span.
graph = Graph.__new__(Graph)
graph.schema = "IFC4_ADD2_TC1"
graph.entities = {}
graph.types = {"IFCLANGUAGEID": "IFCIDENTIFIER", "IFCIDENTIFIER": "STRING(255)",
                               "IFCLABEL": "STRING(255)"}
graph.matches = lambda v, expr: True
graph._source = source = b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;"
for name in graph.types:
    check = Checks(graph, source=source)
    check.add(SimpleNamespace(id=17), "Name", name, token(b"x" * 256))
    assert check.issues == [["string_width", 17, "Name", 1, 259]], check.issues
print("Exchange STRING widths, aliases, apostrophes, fixed lengths, GUIDs and escape handling passed.")
