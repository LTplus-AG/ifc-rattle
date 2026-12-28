"""Run structural, entity, inverse, uniqueness and global checks on the same bytes."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from entity_rules import check_graph
from global_rules import source_rules
from structural import Checks, Domains
from typed_graph import Graph, DIST
from ledger import read as read_ledger


def audit(source, schema, binary):
    graph = Graph._project(source, schema, binary("columns"), binary("objects"))
    from exchange import header_issues
    if any(v[0] == "header_schema" or v[2] == "FILE_SCHEMA" for v in header_issues(source, graph.schema)):
        raise ValueError("missing, duplicate or incompatible FILE_SCHEMA")
    tokens = read_ledger(source, graph, binary("bind"))
    big, aggregate = binary("big"), binary("aggregate")
    structural = Checks(graph, Domains(schema), source=source).evaluate(binary("layout"), binary("conform"), aggregate, big)
    entity = check_graph(graph, source, schema, aggregate, binary("logic"), big, binary("bind"))
    global_rules = source_rules(source, graph, aggregate, big, binary("project"))
    if sorted(v[1] for v in structural["findings"] if v[0] == "layout") != tokens["layout_errors"]:
        raise ValueError("source ledger and layout diagnostics disagree")
    if [v[1] for v in structural["findings"] if v[0] == "abstract"] != tokens["abstract_instances"]:
        raise ValueError("source ledger and abstract declarations disagree")
    # The two reports overlap. Never suppress a ledger failure, even when
    # the diagnostic front end has no matching explanation.
    explained = {(kind, eid, name, start, end)
                 for kind, eid, name, start, end, *_ in (v for v in structural["findings"] if len(v) >= 5)}
    failed_signs = {(item["id"], *item["sign_test"]) for item in entity["evidence"]
                    if item["result"] == "fail" and "sign_test" in item}
    overlap = {3: ("where",), 4: ("where",), 5: ("type",), 7: ("type", "global_id")}
    additional = []
    for witness in tokens["witnesses"]:
        eid, field, code = witness["id"], witness["field"], witness["verdict"]
        start, end = witness["span"]
        if code in (1, 2, 6) or any((kind, eid, field, start, end) in explained
                                    for kind in overlap[code]):
            continue
        if code == 4 and (eid, start, end, witness["policy"] in (51, 52)) in failed_signs:
            continue
        additional.append([eid, field, code])
    tokens["additional_findings"] = additional
    relations = entity["relations"]
    counts = entity["counts"]
    failed = (len(additional) + len(structural["findings"]) + counts["fail"] + len(relations["findings"]) +
              sum(not x for x in global_rules["rules"].values()))
    summary = {"scope": "Pinned EXPRESS subset. A clean run does not certify IFC compliance.",
               "wr11_source_checks": entity["wr11"]["targets"], "wr11_failures": entity["wr11"]["failed"],
               "schema": graph.schema, "schema_sha256": entity["schema_sha256"],
               "source_sha256": entity["source_sha256"], "instances": len(graph.nodes),
               "findings": failed, "entity_where": dict(counts),
               "structural": len(structural["findings"]), "relations": len(relations["findings"]),
               "global_rules": global_rules["rules"], "source_witnesses": len(tokens["witnesses"]),
               "ledger_fields": tokens["fields"], "additional_ledger_findings": len(additional)}
    return {"summary": summary, "structural": structural, "entity": entity,
            "global": global_rules, "witnesses": tokens}


def status(summary):
    if summary["entity_where"].get("unsupported"):
        return 3
    if summary["findings"]:
        return 1
    if summary["entity_where"].get("unknown"):
        return 3
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--schema", type=Path, required=True)
    parser.add_argument("--bin", type=Path, default=DIST)
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    try:
        report = audit(args.model.read_bytes(), args.schema, lambda name: args.bin / ("ifc-" + name))
        print(json.dumps(report["summary"] if args.summary else report, indent=2))
        sys.exit(status(report["summary"]))
    except (OSError, LookupError, ArithmeticError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
