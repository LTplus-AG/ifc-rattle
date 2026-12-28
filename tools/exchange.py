"""Additional exchange-format checks on successfully parsed files.

The header reader uses the same tokenization as the typed projection. It
requires a schema declaration but allows fragments without a FILE_NAME.
"""
import re

from typed_graph import TOKEN, values


def header_records(source):
    pos = 3 if source.startswith(b"\xef\xbb\xbf") else 0

    def token():
        nonlocal pos
        while True:
            start = pos
            if source.startswith(b";", pos):
                pos += 1
                return start, b";"
            if source[pos:pos+12].upper() == b"ISO-10303-21":
                pos += 12
                return start, b"ISO-10303-21"
            m = TOKEN.match(source, pos)
            if not m:
                raise ValueError(f"invalid header at byte {pos}")
            pos = m.end()
            if m.lastgroup != "skip":
                return start, m[0]

    def expect(literal):
        offset, raw = token()
        if raw.upper() != literal:
            raise ValueError(f"expected {literal!r} at byte {offset}")
        return offset

    for literal in (b"ISO-10303-21", b";", b"HEADER", b";"):
        expect(literal)
    while True:
        start, name = token()
        name = name.upper()
        if name == b"ENDSEC":
            expect(b";")
            return
        left = expect(b"(")
        depth = 1
        while depth:
            _, raw = token()
            depth += (raw == b"(") - (raw == b")")
        right = pos
        expect(b";")
        if name in (b"FILE_SCHEMA", b"FILE_NAME"):
            yield name, start, pos, values(source, left, right)


def strings(value):
    return value.kind == "list" and bool(value.data) and all(v.kind == "string" for v in value.data)


def header_issues(source, schema):
    seen = set()
    for name, start, end, fields in header_records(source):
        record = name.decode()
        if name in seen:
            yield ["duplicate_header", None, record, start, end]
        seen.add(name)
        if name == b"FILE_NAME":
            if len(fields) != 7:
                yield ["header_arity", None, record, start, end]
                continue
            for idx, field in enumerate(fields):
                attr = ("name", "time_stamp", "author", "organization", "preprocessor_version",
                        "originating_system", "authorization")[idx]
                if not (strings(field) if idx in (2, 3) else field.kind == "string"):
                    yield ["header_type", None, record + "." + attr, field.start, field.end]
        else:
            # Match the family selected explicitly by the caller. IFC4X3_ADD2
            # here does not assert identity with the pinned development schema.
            accepted = ({"IFC4", schema} if schema == "IFC4_ADD2_TC1"
                        else {"IFC4X3", "IFC4X3_ADD2", schema.upper()})
            if (len(fields) != 1 or not strings(fields[0]) or len(fields[0].data) != 1
                    or fields[0].data[0].data[1:-1].upper() not in accepted):
                yield ["header_schema", None, record, start, end]

    if b"FILE_SCHEMA" not in seen:
        yield ["missing_header", None, "FILE_SCHEMA"]


def exchange_issue(expr, base, value):
    if expr == "IFCGLOBALLYUNIQUEID" and value.kind == "string":
        if not re.fullmatch(r"'[0-3][0-9a-zA-Z_$]{21}'", value.data):
            return "global_id"
    if value.kind == "string":
        # The EXPRESS reader preserves the width when resolving aliases.
        width = re.fullmatch(r"STRING\((\d+)\)( FIXED)?", base)
        if width:
            body = value.data[1:-1]
            # TOKEN keeps escaped and non-ASCII source octets verbatim.
            # Their character count requires decoding the exchange encoding.
            if body.isascii() and "\\" not in body:
                size = len(body) - body.count("''")
                bound = int(width[1])
                if size > bound or (width[2] and size != bound):
                    return "string_width"
    if base == "REAL" and value.kind == "number" and re.fullmatch(r"[+-]?[0-9]+", value.data):
        return "integer_for_real"
    return None
