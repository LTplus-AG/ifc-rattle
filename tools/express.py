"""Read the declaration subset of the buildingSMART IFC4 and IFC4X3 schemas.

IFC EXPRESS schemas copyright buildingSMART International Limited. The schema
texts remain local. This loader extracts the positional STEP layout, including
inherited slots redeclared in DERIVE. It does not evaluate EXPRESS constraints.
"""

import re
from pathlib import Path

_NAME = r"[A-Za-z][A-Za-z_0-9]*"
_NAMES = rf"{_NAME}(?:\s*,\s*{_NAME})*"
# Hide literals as well as comments so quoted semicolons and keywords in
# ignored expressions cannot split a declaration.
_SKIP = re.compile(r"'(?:''|[^'])*'|--[^\n]*|\(\*.*?\*\)", re.S)
_BLOCK = re.compile(rf"(ENTITY|TYPE|FUNCTION|RULE)\s+({_NAME})\b(.*?)\bEND_\1\s*;", re.S | re.I)
_HEADER = re.compile(
    rf"(?:(ABSTRACT)\s*)?(?:SUPERTYPE\s+OF\s*\(\s*ONEOF\s*\(\s*{_NAMES}\s*\)\s*\)\s*)?"
    rf"(?:SUBTYPE\s+OF\s*\(\s*({_NAME})\s*\))?", re.I
)
_FIELD = re.compile(rf"({_NAME})\s*:\s*(OPTIONAL\s+)?(.+)", re.S | re.I)
_DERIVED = re.compile(rf"SELF\s*\\\s*({_NAME})\s*\.\s*({_NAME})\s*:\s*(.+?)\s*:=\s*.+", re.S | re.I)
_AGGREGATE = re.compile(r"(LIST|ARRAY|SET|BAG)\s*\[\s*(\d+)\s*:\s*(\d+|\?)\s*\]\s*OF\s+(UNIQUE\s+)?(.+)")
_CHOICES = re.compile(rf"(SELECT|ENUMERATION OF)\s*\(\s*({_NAMES})\s*\)")
_SCALARS = {"REAL", "NUMBER", "BOOLEAN", "LOGICAL", "INTEGER", "BINARY", "STRING"}


def _expression(raw, references):
    text = " ".join(raw.upper().split())
    if match := _AGGREGATE.fullmatch(text):
        kind, lo, hi, unique, item = match.groups()
        return f"{kind} [{lo}:{hi}] OF {unique or ''}{_expression(item, references)}"
    if match := _CHOICES.fullmatch(text):
        kind, names = match.groups()
        items = [name.strip() for name in names.split(",")]
        if kind == "SELECT":
            references.update(items)
        return f"{kind} ({', '.join(items)})"
    if re.fullmatch(_NAME, text):
        if text not in _SCALARS:
            references.add(text)
        return text
    if match := re.fullmatch(r"(STRING|BINARY)\s*\(\s*(\d+)\s*\)( FIXED)?", text):
        kind, size, fixed = match.groups()
        return f"{kind}({size}){fixed or ''}"
    raise ValueError(f"unsupported type expression {text!r}")


def _entity(name, header, body, references):
    base = _HEADER.fullmatch(header.strip())
    if not base:
        raise ValueError(f"{name}: unsupported inheritance {header!r}")
    abstract, parent = base.groups()
    fields, overrides = [], {}
    section = "EXPLICIT"
    for part in body.split(";"):
        part = part.strip()
        if not part:
            continue
        if marker := re.match(r"(DERIVE|INVERSE|UNIQUE|WHERE)\b", part, re.I):
            section = marker[1].upper()
            part = part[marker.end():].strip()
        if section == "EXPLICIT":
            field = _FIELD.fullmatch(part)
            if not field:
                raise ValueError(f"{name}: unsupported explicit attribute {part!r}")
            attr, optional, raw = field.groups()
            fields.append((attr, _expression(raw, references), bool(optional), False))
        elif section == "DERIVE" and re.match(r"SELF\b", part, re.I):
            field = _DERIVED.fullmatch(part)
            if not field:
                raise ValueError(f"{name}: invalid redeclaration {part!r}")
            owner, attr, raw = field.groups()
            key = owner.upper(), attr.upper()
            if key in overrides:
                raise ValueError(f"{name}: duplicate redeclaration {key}")
            overrides[key] = _expression(raw, references)
    return parent and parent.upper(), bool(abstract), fields, overrides


def load(path: Path) -> tuple[dict, dict]:
    """Return entities with flattened fields and normalized type definitions.

    Keys, parent names and type expressions are uppercase. A field tuple holds
    its spelling, type, original optionality and derived flag, in that order.
    A derived slot takes the STEP marker * even if it was initially optional.
    """
    return parse(path.read_bytes(), path)


def parse(raw: bytes, path: Path) -> tuple[dict, dict]:
    """Read exactly the bytes hashed by the graph adapter."""
    text = _SKIP.sub(" ", raw.decode("utf-8-sig")).strip()
    schema = re.fullmatch(rf"SCHEMA\s+{_NAME}\s*;(.*)END_SCHEMA\s*;", text, re.I | re.S)
    if not schema:
        raise ValueError(f"{path}: expected a single EXPRESS schema")
    declarations, types, references = {}, {}, set()
    source = schema[1].strip()
    pos = 0
    while pos < len(source):
        block = _BLOCK.match(source, pos)
        if not block:
            raise ValueError(f"unsupported declaration near {source[pos:pos + 80]!r}")
        pos = re.compile(r"\s*").match(source, block.end()).end()
        kind, name, definition = block.groups()
        kind, key = kind.upper(), name.upper()
        if kind in {"RULE", "FUNCTION"}:
            continue
        if key in declarations or key in types:
            raise ValueError(f"duplicate declaration {name}")
        header, sep, body = definition.partition(";")
        if not sep or (body.strip() and not body.rstrip().endswith(";")):
            raise ValueError(f"{name}: unterminated declaration")
        if kind == "TYPE":
            if not header.strip().startswith("=") or (body.strip() and not re.match(r"\s*WHERE\b", body, re.I)):
                raise ValueError(f"{name}: unsupported type declaration")
            types[key] = _expression(header.strip()[1:], references)
        else:
            declarations[key] = (name, *_entity(name, header, body, references))

    unknown = references - declarations.keys() - types.keys()
    if unknown:
        raise ValueError(f"unknown types {sorted(unknown)}")

    entities, slots, visiting = {}, {}, set()

    def flatten(key):
        if key in entities:
            return
        if key in visiting:
            raise ValueError(f"cyclic inheritance at {key}")
        if key not in declarations:
            raise ValueError(f"unknown parent {key}")
        visiting.add(key)
        name, parent, abstract, own, overrides = declarations[key]
        fields, positions = [], {}
        if parent:
            flatten(parent)
            fields.extend(entities[parent]["fields"])
            positions.update(slots[parent])
        for slot, expr in overrides.items():
            if slot not in positions:
                raise ValueError(f"{name}: unknown inherited slot {slot}")
            index = positions[slot]
            attr, _, optional, _ = fields[index]
            fields[index] = (attr, expr, optional, True)
        names = {field[0].upper() for field in fields}
        for field in own:
            attr = field[0].upper()
            if attr in names:
                raise ValueError(f"{name}: duplicate attribute {attr}")
            positions[key, attr] = len(fields)
            names.add(attr)
            fields.append(field)
        entities[key] = dict(name=name, parent=parent, abstract=abstract, fields=fields)
        slots[key] = positions
        visiting.remove(key)

    for key in declarations:
        flatten(key)
    return entities, types
