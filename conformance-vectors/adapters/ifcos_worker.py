#!/usr/bin/env python3
"""Run the stock ifcopenshell.validate.validate(path, logger, express_rules=True) on one file.

The only addition is a json_logger subclass that notes which Python exception
made a rule fail. IfcOpenShell reports a rule that is FALSE (AssertionError) and
a rule whose translated code crashed (any other exception) in the same way.
Runs inside the IfcOpenShell environment and prints one JSON document.
"""
import json
import re
import sys
import time

t0 = time.perf_counter()
import ifcopenshell  # noqa: E402
import ifcopenshell.validate as V  # noqa: E402

t_import = time.perf_counter() - t0
ID = re.compile(r"#(\d+)=")


class Logger(V.json_logger):
    def log(self, level, message, *args):
        super().log(level, message, *args)
        s = self.statements[-1]
        e = sys.exc_info()[1]
        s["exception"] = type(e).__name__ if e is not None else None


def ident(value):
    m = ID.match(str(value)) if value is not None else None
    return int(m[1]) if m else None


def main(path):
    log = Logger()
    out = {"version": ifcopenshell.version, "importSeconds": round(t_import, 4), "crash": None}
    t1 = time.perf_counter()
    try:
        V.validate(path, log, express_rules=True)
    except BaseException as e:  # a crash of the oracle is a result
        out["crash"] = f"{type(e).__name__}: {str(e)[:400]}"
    out["validateSeconds"] = round(time.perf_counter() - t1, 4)
    rows = []
    for s in log.statements:
        rows.append({"level": s["level"], "scope": s.get("type"), "id": ident(s.get("instance")),
                     "attribute": s.get("attribute"), "exception": s.get("exception"), "message": s["message"][:700]})
    out["statements"] = rows
    if len(sys.argv) == 4:  # also read one attribute, for the string vectors
        try:
            out["string"] = ifcopenshell.open(path).by_id(int(sys.argv[2]))[int(sys.argv[3])]
        except Exception as e:
            out["string"] = f"<{type(e).__name__}>"
    json.dump(out, sys.stdout)


main(sys.argv[1])
