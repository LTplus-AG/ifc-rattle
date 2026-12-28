"""Check physical attribute slot layouts with the Rattle layout binary.

Projects every row through typed_graph.Graph._project and the explicitly
selected pinned EXPRESS schema, batches exact ASCII layout vectors to the
Rattle layoutcli executable, cross-checks every verdict against an independent
interpretation, rejects unknown entities, and fails closed on any protocol,
process, or cross-check disagreement.
"""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

import typed_graph

DIST = typed_graph.DIST
DEFAULT_LAYOUT = DIST / "ifc-layout"
_DIGITS = re.compile(r"[012]*")


def slot_digits(fields):
    """Encode flattened EXPRESS fields as ASCII slot digits ('0'/'1'/'2').

    0 = required explicit, 1 = optional explicit, 2 = inherited DERIVE.
    A redeclared DERIVE slot always takes '2' even if originally optional.
    """
    out = []
    for _, _, optional, derived in fields:
        if derived:
            out.append("2")
        elif optional:
            out.append("1")
        else:
            out.append("0")
    return "".join(out)


def actual_digits(args):
    """Encode parsed top-level STEP arguments as ASCII actual digits ('0'/'1'/'2').

    0 = present value, 1 = omitted '$', 2 = derived '*'.
    """
    out = []
    for value in args:
        if value.kind == "marker":
            if value.data == "$":
                out.append("1")
            elif value.data == "*":
                out.append("2")
            else:
                raise ValueError(f"unexpected STEP marker {value.data!r}")
        else:
            out.append("0")
    return "".join(out)


def allows(slot, actual):
    """Independent truth table for one (slot, actual) digit pair."""
    if slot == "0":
        return actual == "0"
    if slot == "1":
        return actual in ("0", "1")
    if slot == "2":
        return actual == "2"
    raise ValueError(f"invalid slot digit {slot!r}")


def independent_ok(slots, actual):
    """Independent layout verdict on an ASCII (slots, actual) digit pair."""
    if not _DIGITS.fullmatch(slots) or not _DIGITS.fullmatch(actual):
        raise ValueError(f"invalid layout vector ({slots!r}, {actual!r})")
    return len(slots) == len(actual) and all(allows(s, a) for s, a in zip(slots, actual))


def encode_batch(pairs):
    """Encode (slots, actual) pairs into exact ASCII '<slots> <actual>\\n' bytes."""
    payload = bytearray()
    for slots, actual in pairs:
        if not _DIGITS.fullmatch(slots) or not _DIGITS.fullmatch(actual):
            raise ValueError(f"invalid layout vector ({slots!r}, {actual!r})")
        payload.extend(slots.encode("ascii"))
        payload.append(32)
        payload.extend(actual.encode("ascii"))
        payload.append(10)
    return bytes(payload)


def run_layout(binary, pairs):
    """Batch pairs through the Rattle layout binary and parse exact verdicts."""
    payload = encode_batch(pairs)
    result = subprocess.run([binary], input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        suffix = f": {detail}" if detail else ""
        raise ValueError(f"layout binary exited {result.returncode}{suffix}")
    out = result.stdout
    expected_len = 2 * len(pairs)
    if len(out) != expected_len:
        raise ValueError(
            f"layout output length mismatch: expected {expected_len} bytes for "
            f"{len(pairs)} rows, got {len(out)}"
        )
    verdicts = []
    for index in range(len(pairs)):
        chunk = out[2 * index:2 * index + 2]
        if chunk == b"0\n":
            verdicts.append(True)
        elif chunk == b"1\n":
            verdicts.append(False)
        else:
            raise ValueError(f"malformed layout verdict at row {index + 1}: {chunk!r}")
    return verdicts


def row_findings(node, fields):
    """Independent diagnostic interpretation of one known entity's slot layout."""
    args = list(node.attributes.values())
    here = {"id": node.id, "entity": node.name, "field": None, "span": [node.start, node.end]}
    issues = []
    if len(args) != len(fields):
        issues.append({
            **here,
            "code": "arity",
            "expected": len(fields),
            "actual": len(args),
            "message": f"#{node.id} {node.name} expects {len(fields)} fields, got {len(args)}",
        })
    for index, ((field, expr, optional, derived), value) in enumerate(zip(fields, args)):
        if derived:
            if not (value.kind == "marker" and value.data == "*"):
                actual = value.data if value.kind == "marker" else value.kind
                issues.append({
                    **here,
                    "field": field,
                    "index": index,
                    "slot": "derived",
                    "span": [value.start, value.end],
                    "code": "derived_marker",
                    "expected": "derived *",
                    "actual": actual,
                    "message": f"#{node.id} {node.name}.{field} at {value.start} expected "
                               f"derived *, got {actual}",
                })
        elif value.kind == "marker":
            if value.data == "$":
                if not optional:
                    issues.append({
                        **here,
                        "field": field,
                        "index": index,
                        "slot": "required",
                        "span": [value.start, value.end],
                        "code": "required",
                        "expected": expr,
                        "actual": "$",
                        "message": f"#{node.id} {node.name}.{field} at {value.start} expected "
                                   f"{expr}, got $",
                    })
            elif value.data == "*":
                slot_kind = "optional" if optional else "required"
                expected = f"optional {expr} or $" if optional else expr
                issues.append({
                    **here,
                    "field": field,
                    "index": index,
                    "slot": slot_kind,
                    "span": [value.start, value.end],
                    "code": "unexpected_derived",
                    "expected": expected,
                    "actual": "*",
                    "message": f"#{node.id} {node.name}.{field} at {value.start} expected "
                               f"{expected}, got *",
                })
            else:
                raise ValueError(f"#{node.id} {node.name}.{field}: unexpected marker {value.data!r}")
    return issues


def report(
    source,
    schema,
    columns=DIST / "ifc-columns",
    objects=DIST / "ifc-objects",
    layout=DEFAULT_LAYOUT,
):
    """Check every projected row's physical slot layout and return a JSON report."""
    graph = typed_graph.Graph._project(source, Path(schema), Path(columns), Path(objects))
    entries = []
    pairs = []
    for node in graph.nodes.values():
        spec = graph.entities.get(node.name)
        if spec is None:
            entries.append((node, None, None, None))
            continue
        fields = spec["fields"]
        args = list(node.attributes.values())
        slots = slot_digits(fields)
        actual = actual_digits(args)
        entries.append((node, fields, slots, actual))
        pairs.append((slots, actual))

    verdicts = iter(run_layout(Path(layout), pairs))
    findings = []
    checked = 0
    unknown = 0
    passed = 0
    failed = 0

    for node, fields, slots, actual in entries:
        if fields is None:
            unknown += 1
            failed += 1
            findings.append({
                "id": node.id,
                "entity": node.name,
                "field": None,
                "span": [node.start, node.end],
                "code": "unknown_entity",
                "message": f"#{node.id} unknown entity {node.name}",
            })
            continue
        checked += 1
        binary_ok = next(verdicts)
        vector_ok = independent_ok(slots, actual)
        if binary_ok != vector_ok:
            raise ValueError(
                f"layout disagreement at #{node.id} {node.name} ({slots!r} vs {actual!r}): "
                f"binary={int(not binary_ok)} independent={int(not vector_ok)}"
            )
        issues = row_findings(node, fields)
        if binary_ok != (len(issues) == 0):
            raise ValueError(
                f"diagnostic disagreement at #{node.id} {node.name}: "
                f"binary_ok={binary_ok}, findings={len(issues)}"
            )
        if binary_ok:
            passed += 1
        else:
            failed += 1
            findings.extend(issues)

    if next(verdicts, None) is not None:
        raise ValueError("unconsumed layout verdicts")
    if checked + unknown != len(graph.nodes) or passed + failed != len(graph.nodes):
        raise ValueError("layout summary count invariant failed")
    if failed != len({item["id"] for item in findings}):
        raise ValueError("failing instance count disagrees with findings")

    return {
        "schema": graph.schema,
        "instances": len(graph.nodes),
        "checked": checked,
        "unknown": unknown,
        "passed": passed,
        "failed": failed,
        "classes": len({node.name for node in graph.nodes.values()}),
        "fields": sum(len(node.attributes) for node in graph.nodes.values()),
        "violations": len(findings),
        "findings": findings,
    }


def check(
    source,
    schema,
    columns=DIST / "ifc-columns",
    objects=DIST / "ifc-objects",
    layout=DEFAULT_LAYOUT,
):
    """Fail closed with ValueError if any row fails layout checks or is unknown."""
    result = report(source, schema, columns, objects, layout)
    if result["violations"] or result["failed"] or result["unknown"]:
        raise ValueError(result["findings"][0]["message"])
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path, help="IFC-SPF file to check")
    cli.add_argument("--schema", type=Path, required=True, help="pinned EXPRESS file to apply explicitly")
    cli.add_argument("--columns", type=Path, default=DIST / "ifc-columns")
    cli.add_argument("--objects", type=Path, default=DIST / "ifc-objects")
    cli.add_argument("--layout", type=Path, default=DEFAULT_LAYOUT)
    args = cli.parse_args()
    try:
        result = report(args.model.read_bytes(), args.schema, args.columns, args.objects, args.layout)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}))
        return 1
    print(json.dumps(result))
    return int(bool(result["violations"] or result["failed"] or result["unknown"]))


if __name__ == "__main__":
    sys.exit(main())
