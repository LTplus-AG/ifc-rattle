"""Independent adversarial test suite for IfcShapeModel.WR11 in ifc-bind.

Exercises both compiled schema families via the binary stdin protocol:
  - b"W4\\n" + unmodified IFC4 STEP file
  - b"W3\\n" + unmodified IFC4X3-family STEP file

Expected stdout on exit 0 (all and only IfcShapeModel subtype instances in
source order):
  b"W <id> <productCount> <mapCount> <aspectCount> <pass>\\n"
where pass == 1 iff (productCount == 1) XOR (mapCount == 1) XOR (aspectCount == 1),
else 0, counting distinct owner rows per role.

Exit status contract:
  - 0: valid selector, schema family, STEP syntax and graph (with findings or none)
  - 1: header/schema-family, graph, or syntax refusal, with empty stdout
  - 2: malformed selector, with empty stdout

Usage:
  python3 tests/wr11_adversarial.py PATH_TO_IFC_BIND
"""
import argparse
import os
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import sys

from unsupported import answered, unsupported

SEL_IFC4 = b"W4\n"
SEL_IFC4X3 = b"W3\n"
SELECTORS = (SEL_IFC4, SEL_IFC4X3)

SCHEMA_DIR = Path(os.environ.get("IFC_SCHEMAS", Path.home() / "build-workers/ifc-lite/packages/codegen/schemas"))
SCHEMA_FILES = {
    SEL_IFC4: "IFC4_ADD2_TC1.exp",
    SEL_IFC4X3: "IFC4X3.exp",
}

DEFAULT_HEADER = {
    SEL_IFC4: b"FILE_SCHEMA(('IFC4'));\n",
    SEL_IFC4X3: b"FILE_SCHEMA(('IFC4X3_ADD2'));\n",
}


@dataclass(frozen=True)
class EntitySpec:
    name: str
    parent: str | None
    abstract: bool
    explicit: tuple[tuple[str, str], ...]
    inverse: dict[str, tuple[str, str, str]]
    where: dict[str, str]


@dataclass(frozen=True)
class SchemaInfo:
    path: Path
    entities: dict[str, EntitySpec]
    full_attrs: dict[str, tuple[tuple[str, str], ...]]
    shape_targets: frozenset[str]
    product_owners: frozenset[str]
    map_owners: frozenset[str]
    aspect_owners: frozenset[str]
    role_slots: dict[int, int]


def _strip_express_comments(text: str) -> str:
    text = re.sub(r"\(\*.*?\*\)", " ", text, flags=re.S)
    text = re.sub(r"--[^\n]*", "", text)
    return text


def load_schema(path: Path) -> SchemaInfo:
    """Parse EXPRESS entity hierarchy, attributes, inverses, and WR11 from .exp."""
    raw = path.read_text(encoding="utf-8-sig")
    clean = _strip_express_comments(raw)
    entities: dict[str, EntitySpec] = {}
    for m in re.finditer(r"\bENTITY\s+(\w+)\b(.*?)\bEND_ENTITY\s*;", clean, re.S | re.I):
        ename = m.group(1).upper()
        body = m.group(2)
        first_semi = body.index(";")
        header = body[:first_semi]
        rest = body[first_semi + 1:]

        is_abs = bool(re.search(r"\bABSTRACT\b", header, re.I))
        sub_m = re.search(r"\bSUBTYPE\s+OF\s*\(\s*(\w+)\s*\)", header, re.I)
        parent = sub_m.group(1).upper() if sub_m else None

        sections = re.split(r"\b(DERIVE|INVERSE|WHERE|UNIQUE)\b", rest, flags=re.I)
        explicit_text = sections[0]
        sec_map: dict[str, str] = {}
        for idx in range(1, len(sections) - 1, 2):
            sec_map[sections[idx].upper()] = sections[idx + 1]

        explicit: list[tuple[str, str]] = []
        for stmt in explicit_text.split(";"):
            stmt = stmt.strip()
            if not stmt or ":" not in stmt:
                continue
            aname, atype = [part.strip() for part in stmt.split(":", 1)]
            if aname.upper().startswith("SELF\\"):
                continue
            explicit.append((aname, atype))

        inverses: dict[str, tuple[str, str, str]] = {}
        if "INVERSE" in sec_map:
            for stmt in sec_map["INVERSE"].split(";"):
                stmt = stmt.strip()
                if not stmt or ":" not in stmt:
                    continue
                im = re.match(
                    r"^(\w+)\s*:\s*(SET|BAG|LIST)?(?:\s*\[[^\]]*\])?\s*(?:OF\s+)?(\w+)\s+FOR\s+(\w+)$",
                    stmt,
                    re.I,
                )
                if im:
                    inv_name = im.group(1).upper()
                    agg = (im.group(2) or "SINGLE").upper()
                    owner = im.group(3).upper()
                    forward = im.group(4)
                    inverses[inv_name] = (agg, owner, forward)

        wheres: dict[str, str] = {}
        if "WHERE" in sec_map:
            for stmt in sec_map["WHERE"].split(";"):
                stmt = stmt.strip()
                if not stmt or ":" not in stmt:
                    continue
                wlabel, wexpr = [part.strip() for part in stmt.split(":", 1)]
                wheres[wlabel.upper()] = re.sub(r"\s+", " ", wexpr)

        entities[ename] = EntitySpec(
            name=ename,
            parent=parent,
            abstract=is_abs,
            explicit=tuple(explicit),
            inverse=inverses,
            where=wheres,
        )

    def lineage(name: str) -> list[str]:
        chain: list[str] = []
        cur: str | None = name
        while cur is not None:
            chain.append(cur)
            cur = entities[cur].parent
        chain.reverse()
        return chain

    full_attrs = {
        name: tuple(attr for anc in lineage(name) for attr in entities[anc].explicit)
        for name in entities
    }

    def closure(root: str) -> frozenset[str]:
        root_u = root.upper()
        return frozenset(name for name in entities if root_u in lineage(name))

    shape_targets = closure("IfcShapeModel")
    product_owners = closure("IfcProductRepresentation")
    map_owners = closure("IfcRepresentationMap")
    aspect_owners = closure("IfcShapeAspect")

    # Cross-check EXPRESS WR11 definition and inverse-to-forward slot positions.
    sm = entities["IFCSHAPEMODEL"]
    rep = entities["IFCREPRESENTATION"]
    assert "WR11" in sm.where, f"{path.name}: missing IfcShapeModel.WR11"
    wr11_expr = sm.where["WR11"].upper()
    for token in ("OFPRODUCTREPRESENTATION", "REPRESENTATIONMAP", "OFSHAPEASPECT", "XOR"):
        assert token in wr11_expr, f"{path.name}: unexpected WR11 expression: {sm.where['WR11']}"

    inv_prod = rep.inverse["OFPRODUCTREPRESENTATION"]
    inv_map = rep.inverse["REPRESENTATIONMAP"]
    inv_asp = sm.inverse["OFSHAPEASPECT"]
    assert inv_prod == ("SET", "IFCPRODUCTREPRESENTATION", "Representations"), inv_prod
    assert inv_map == ("SET", "IFCREPRESENTATIONMAP", "MappedRepresentation"), inv_map
    assert inv_asp == ("SET", "IFCSHAPEASPECT", "ShapeRepresentations"), inv_asp

    role_slots: dict[int, int] = {}
    for code, owners, forward in (
        (1, product_owners, "Representations"),
        (2, map_owners, "MappedRepresentation"),
        (3, aspect_owners, "ShapeRepresentations"),
    ):
        positions = set()
        for owner in owners:
            names = [a for a, _ in full_attrs[owner]]
            assert forward in names, f"{path.name}: {owner} missing {forward}"
            positions.add(names.index(forward))
        assert len(positions) == 1, f"{path.name}: inconsistent slot for {forward}: {positions}"
        role_slots[code] = next(iter(positions))

    assert shape_targets == frozenset({
        "IFCSHAPEMODEL",
        "IFCSHAPEREPRESENTATION",
        "IFCTOPOLOGYREPRESENTATION",
    }), (path.name, sorted(shape_targets))
    assert product_owners == frozenset({
        "IFCPRODUCTREPRESENTATION",
        "IFCPRODUCTDEFINITIONSHAPE",
        "IFCMATERIALDEFINITIONREPRESENTATION",
    }), (path.name, sorted(product_owners))
    assert map_owners == frozenset({"IFCREPRESENTATIONMAP"}), (path.name, sorted(map_owners))
    assert aspect_owners == frozenset({"IFCSHAPEASPECT"}), (path.name, sorted(aspect_owners))
    assert role_slots == {1: 2, 2: 1, 3: 0}, (path.name, role_slots)

    for non_shape in ("IFCREPRESENTATION", "IFCSTYLEMODEL", "IFCSTYLEDREPRESENTATION"):
        assert non_shape in entities and non_shape not in shape_targets

    return SchemaInfo(
        path=path,
        entities=entities,
        full_attrs=full_attrs,
        shape_targets=shape_targets,
        product_owners=product_owners,
        map_owners=map_owners,
        aspect_owners=aspect_owners,
        role_slots=role_slots,
    )


def load_all_schemas() -> dict[bytes, SchemaInfo]:
    schemas = {
        sel: load_schema(SCHEMA_DIR / fname)
        for sel, fname in SCHEMA_FILES.items()
    }
    # Verify revision-specific entities used in family tests.
    assert "IFCBEAMSTANDARDCASE" in schemas[SEL_IFC4].entities
    assert "IFCBEAMSTANDARDCASE" not in schemas[SEL_IFC4X3].entities
    for ent in ("IFCBRIDGE", "IFCALIGNMENTCANT"):
        assert ent not in schemas[SEL_IFC4].entities
        assert ent in schemas[SEL_IFC4X3].entities
    return schemas


# ---------------------------------------------------------------------------
# Independent minimal STEP parser + schema-driven WR11 oracle for self-check
# ---------------------------------------------------------------------------

def _skip_trivia(buf: bytes, i: int) -> int:
    n = len(buf)
    while i < n:
        b = buf[i]
        if b in (0x20, 0x09, 0x0A, 0x0B, 0x0C, 0x0D):
            i += 1
        elif b == 0x2F and i + 1 < n and buf[i + 1] == 0x2A:  # /*
            end = buf.find(b"*/", i + 2)
            assert end != -1, "unclosed comment in positive fixture"
            i = end + 2
        else:
            break
    return i


def _skip_string(buf: bytes, i: int) -> int:
    assert buf[i] == 0x27
    i += 1
    n = len(buf)
    while i < n:
        if buf[i] == 0x27:
            if i + 1 < n and buf[i + 1] == 0x27:
                i += 2
                continue
            return i + 1
        i += 1
    raise AssertionError("unclosed string in positive fixture")


def _split_top_fields(arg_slice: bytes) -> list[bytes]:
    """Split a parenthesized STEP argument list into top-level raw field slices."""
    i = _skip_trivia(arg_slice, 0)
    assert arg_slice[i:i + 1] == b"(", arg_slice
    i = _skip_trivia(arg_slice, i + 1)
    if arg_slice[i:i + 1] == b")":
        return []
    fields: list[bytes] = []
    start = i
    depth = 0
    n = len(arg_slice)
    while i < n:
        b = arg_slice[i]
        if b == 0x27:
            i = _skip_string(arg_slice, i)
            continue
        if b == 0x2F and i + 1 < n and arg_slice[i + 1] == 0x2A:
            end = arg_slice.find(b"*/", i + 2)
            assert end != -1
            i = end + 2
            continue
        if b == 0x28:
            depth += 1
            i += 1
            continue
        if b == 0x29:
            if depth == 0:
                fields.append(arg_slice[start:i].strip())
                return fields
            depth -= 1
            i += 1
            continue
        if b == 0x2C and depth == 0:
            fields.append(arg_slice[start:i].strip())
            i = _skip_trivia(arg_slice, i + 1)
            start = i
            continue
        i += 1
    raise AssertionError(f"unterminated argument group: {arg_slice!r}")


def _parse_single_ref(field: bytes) -> int:
    i = _skip_trivia(field, 0)
    assert field[i:i + 1] == b"#", f"expected single ref, got {field!r}"
    j = i + 1
    while j < len(field) and 0x30 <= field[j] <= 0x39:
        j += 1
    assert j > i + 1, f"empty ref id in {field!r}"
    rid = int(field[i + 1:j])
    assert _skip_trivia(field, j) == len(field), f"trailing tokens in single ref {field!r}"
    return rid


def _parse_ref_list(field: bytes) -> list[int]:
    items = _split_top_fields(field)
    assert len(items) >= 1, f"empty ref list in positive fixture: {field!r}"
    return [_parse_single_ref(item) for item in items]


def _extract_data_body(source: bytes) -> bytes:
    """Locate DATA section body after stripping BOM and skipping HEADER statements."""
    i = 3 if source.startswith(b"\xef\xbb\xbf") else 0
    n = len(source)

    def consume_word(pos: int, word: bytes) -> int:
        pos = _skip_trivia(source, pos)
        assert source[pos:pos + len(word)].upper() == word, (word, source[pos:pos + 32])
        pos = _skip_trivia(source, pos + len(word))
        assert source[pos:pos + 1] == b";", (word, source[pos:pos + 16])
        return pos + 1

    i = consume_word(i, b"ISO-10303-21")
    i = consume_word(i, b"HEADER")
    while i < n:
        i = _skip_trivia(source, i)
        j = i
        while j < n and (source[j:j + 1].isalnum() or source[j:j + 1] in (b"_", b"-")):
            j += 1
        kw = source[i:j].upper()
        if kw == b"ENDSEC":
            i = _skip_trivia(source, j)
            assert source[i:i + 1] == b";"
            i += 1
            break
        # Skip statement group + ';'
        i = _skip_trivia(source, j)
        assert source[i:i + 1] == b"("
        depth = 0
        while i < n:
            b = source[i]
            if b == 0x27:
                i = _skip_string(source, i)
            elif b == 0x2F and i + 1 < n and source[i + 1] == 0x2A:
                i = source.find(b"*/", i + 2) + 2
            elif b == 0x28:
                depth += 1
                i += 1
            elif b == 0x29:
                depth -= 1
                i += 1
                if depth == 0:
                    break
            else:
                i += 1
        i = _skip_trivia(source, i)
        assert source[i:i + 1] == b";"
        i += 1

    data_start = consume_word(i, b"DATA")

    # Walk backward from physical end for END-ISO-10303-21; and ENDSEC;
    def strip_tail(stop: int, tag: bytes) -> int:
        while stop > 0 and source[stop - 1] in (0x20, 0x09, 0x0A, 0x0B, 0x0C, 0x0D):
            stop -= 1
        assert stop > 0 and source[stop - 1] == 0x3B
        stop -= 1
        while stop > 0 and source[stop - 1] in (0x20, 0x09, 0x0A, 0x0B, 0x0C, 0x0D):
            stop -= 1
        start = stop - len(tag)
        assert source[start:stop].upper() == tag
        return start

    t1 = strip_tail(n, b"END-ISO-10303-21")
    data_end = strip_tail(t1, b"ENDSEC")
    return source[data_start:data_end]


def oracle_wr11(source: bytes, schema: SchemaInfo) -> bytes:
    """Validate positive fixture hygiene and compute expected WR11 output bytes."""
    body = _extract_data_body(source)
    rows: list[tuple[int, str, list[bytes]]] = []
    seen_ids: set[int] = set()
    i = 0
    n = len(body)
    while True:
        i = _skip_trivia(body, i)
        if i >= n:
            break
        assert body[i:i + 1] == b"#", body[i:i + 32]
        j = i + 1
        while j < n and 0x30 <= body[j] <= 0x39:
            j += 1
        rid = int(body[i + 1:j])
        assert 0 <= rid <= 0xFFFFFFFF and rid not in seen_ids, rid
        seen_ids.add(rid)
        i = _skip_trivia(body, j)
        assert body[i:i + 1] == b"="
        i = _skip_trivia(body, i + 1)
        k = i
        while k < n and (body[k:k + 1].isalnum() or body[k:k + 1] == b"_"):
            k += 1
        kw = body[i:k].decode("ascii").upper()
        assert kw in schema.entities, f"unknown entity {kw} in positive fixture ({schema.path.name})"
        i = _skip_trivia(body, k)
        assert body[i:i + 1] == b"("
        arg_start = i
        depth = 0
        while i < n:
            b = body[i]
            if b == 0x27:
                i = _skip_string(body, i)
            elif b == 0x2F and i + 1 < n and body[i + 1] == 0x2A:
                i = body.find(b"*/", i + 2) + 2
            elif b == 0x28:
                depth += 1
                i += 1
            elif b == 0x29:
                depth -= 1
                i += 1
                if depth == 0:
                    break
            else:
                i += 1
        arg_end = i
        i = _skip_trivia(body, i)
        assert body[i:i + 1] == b";"
        i += 1
        fields = _split_top_fields(body[arg_start:arg_end])
        expected_arity = len(schema.full_attrs[kw])
        assert len(fields) == expected_arity, (
            f"positive fixture row #{rid} {kw}: arity {len(fields)} != {expected_arity}"
        )
        rows.append((rid, kw, fields))

    # Collect owner sets per role (distinct owner row IDs) while enforcing well-formed role fields.
    prod_owners: dict[int, set[int]] = {}
    map_owners: dict[int, set[int]] = {}
    asp_owners: dict[int, set[int]] = {}
    for rid, kw, fields in rows:
        if kw in schema.product_owners:
            targets = _parse_ref_list(fields[schema.role_slots[1]])
            for tid in targets:
                assert tid in seen_ids, f"dangling ref #{tid} in positive fixture"
                prod_owners.setdefault(tid, set()).add(rid)
        elif kw in schema.map_owners:
            tid = _parse_single_ref(fields[schema.role_slots[2]])
            assert tid in seen_ids, f"dangling ref #{tid} in positive fixture"
            map_owners.setdefault(tid, set()).add(rid)
        elif kw in schema.aspect_owners:
            targets = _parse_ref_list(fields[schema.role_slots[3]])
            for tid in targets:
                assert tid in seen_ids, f"dangling ref #{tid} in positive fixture"
                asp_owners.setdefault(tid, set()).add(rid)

    out_lines: list[bytes] = []
    for rid, kw, _ in rows:
        if kw in schema.shape_targets:
            p = len(prod_owners.get(rid, ()))
            m = len(map_owners.get(rid, ()))
            a = len(asp_owners.get(rid, ()))
            passed = int(((p == 1) ^ (m == 1)) ^ (a == 1))
            out_lines.append(f"W {rid} {p} {m} {a} {passed}\n".encode("ascii"))
    return b"".join(out_lines)


# ---------------------------------------------------------------------------
# STEP file builders & test runner
# ---------------------------------------------------------------------------

def wrap_step(
    body: bytes,
    header: bytes,
    *,
    bom: bool = False,
    lower: bool = False,
    tail_ws: bytes = b"\n",
) -> bytes:
    prefix = b"\xef\xbb\xbf" if bom else b""
    if lower:
        head = prefix + b"iso-10303-21;\nheader;\n" + header + b"endsec;\ndata;\n"
        foot = b"endsec;\nend-iso-10303-21;" + tail_ws
    else:
        head = prefix + b"ISO-10303-21;\nHEADER;\n" + header + b"ENDSEC;\nDATA;\n"
        foot = b"ENDSEC;\nEND-ISO-10303-21;" + tail_ws
    return head + body + foot


def step_for(
    sel: bytes,
    body: bytes,
    *,
    header: bytes | None = None,
    bom: bool = False,
    lower: bool = False,
    tail_ws: bytes = b"\n",
) -> bytes:
    hdr = DEFAULT_HEADER[sel] if header is None else header
    return wrap_step(body, hdr, bom=bom, lower=lower, tail_ws=tail_ws)


def base_support() -> bytes:
    """Common valid support rows: #1 point, #2 placement, #3 context, #4 material."""
    return (
        b"#1=IFCCARTESIANPOINT((0.,0.,0.));\n"
        b"#2=IFCAXIS2PLACEMENT3D(#1,$,$);\n"
        b"#3=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#2,$);\n"
        b"#4=IFCMATERIAL('Steel',$,$);\n"
    )


def shape_row(
    rid: int,
    kind: bytes = b"IFCSHAPEREPRESENTATION",
    *,
    ctx: int = 3,
    ident: bytes = b"'Body'",
    rtype: bytes = b"'Brep'",
    items: bytes = b"(#1)",
) -> bytes:
    return f"#{rid}=".encode("ascii") + kind + f"(#{ctx},".encode("ascii") + ident + b"," + rtype + b"," + items + b");\n"


def prod_row(
    rid: int,
    refs: list[int],
    kind: bytes = b"IFCPRODUCTDEFINITIONSHAPE",
    *,
    name: bytes = b"$",
    desc: bytes = b"$",
    mat: int = 4,
) -> bytes:
    rlist = b"(" + b",".join(f"#{r}".encode("ascii") for r in refs) + b")"
    if kind.upper() == b"IFCMATERIALDEFINITIONREPRESENTATION":
        return f"#{rid}=".encode("ascii") + kind + b"(" + name + b"," + desc + b"," + rlist + f",#{mat});\n".encode("ascii")
    return f"#{rid}=".encode("ascii") + kind + b"(" + name + b"," + desc + b"," + rlist + b");\n"


def map_row(rid: int, target: int, *, origin: int = 2, kind: bytes = b"IFCREPRESENTATIONMAP") -> bytes:
    return f"#{rid}=".encode("ascii") + kind + f"(#{origin},#{target});\n".encode("ascii")


def aspect_row(
    rid: int,
    refs: list[int],
    *,
    name: bytes = b"'A'",
    desc: bytes = b"$",
    prod_def: bytes = b".T.",
    part_of: bytes = b"$",
    kind: bytes = b"IFCSHAPEASPECT",
) -> bytes:
    rlist = b"(" + b",".join(f"#{r}".encode("ascii") for r in refs) + b")"
    return (
        f"#{rid}=".encode("ascii")
        + kind
        + b"("
        + rlist
        + b","
        + name
        + b","
        + desc
        + b","
        + prod_def
        + b","
        + part_of
        + b");\n"
    )


def fmt_expected(entries: list[tuple[int, int, int, int, int]]) -> bytes:
    return b"".join(
        f"W {rid} {p} {m} {a} {passed}\n".encode("ascii")
        for rid, p, m, a, passed in entries
    )


class Runner:
    def __init__(self, executable: Path, schemas: dict[bytes, SchemaInfo]):
        self.exe = executable
        self.schemas = schemas
        self.accepted = 0
        self.refused = 0
        self.bad_selectors = 0

    def _run(self, payload: bytes) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [self.exe],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )

    def expect_ok(
        self,
        name: str,
        sel: bytes,
        source: bytes,
        expected: bytes,
    ) -> None:
        # Cross-check fixture & expected output against schema-derived oracle first.
        oracle_out = oracle_wr11(source, self.schemas[sel])
        if oracle_out != expected:
            raise AssertionError(
                f"test bug in {name} (sel={sel!r}): oracle={oracle_out!r} != expected={expected!r}"
            )
        res = self._run(sel + source)
        if res.returncode != 0 or res.stdout != expected:
            raise AssertionError(
                f"{name} (sel={sel!r}): expected exit 0 and {expected!r}, "
                f"got exit {res.returncode}, stdout={res.stdout!r}, stderr={res.stderr!r}\n"
                f"source={source!r}"
            )
        self.accepted += 1

    def expect_refuse(self, name: str, sel: bytes, source: bytes) -> None:
        res = self._run(sel + source)
        if not (answered(res) if unsupported(source) else res.returncode == 1 and res.stdout == b""):
            raise AssertionError(
                f"{name} (sel={sel!r}): expected exit 1 with empty stdout, or 65 if it isn't supported, "
                f"got exit {res.returncode}, stdout={res.stdout!r}, stderr={res.stderr!r}\n"
                f"source={source!r}"
            )
        self.refused += 1

    def expect_bad_selector(self, name: str, payload: bytes) -> None:
        res = self._run(payload)
        if res.returncode != 2 or res.stdout != b"":
            raise AssertionError(
                f"{name}: expected exit 2 with empty stdout, "
                f"got exit {res.returncode}, stdout={res.stdout!r}, stderr={res.stderr!r}\n"
                f"payload={payload[:64]!r}"
            )
        self.bad_selectors += 1


# ---------------------------------------------------------------------------
# Test groups
# ---------------------------------------------------------------------------

def test_selectors(run: Runner) -> None:
    """Malformed selectors exit 2 with no stdout; valid selector + empty file exits 1."""
    valid_ifc4 = step_for(SEL_IFC4, base_support() + shape_row(10) + prod_row(20, [10]))
    valid_ifc4x3 = step_for(SEL_IFC4X3, base_support() + shape_row(10) + prod_row(20, [10]))

    bad_cases = [
        ("empty_stdin", b""),
        ("single_W", b"W"),
        ("W4_no_nl", b"W4"),
        ("W3_no_nl", b"W3"),
        ("W_only_nl", b"W\n" + valid_ifc4),
        ("W5_unknown_rev", b"W5\n" + valid_ifc4),
        ("W2_unknown_rev", b"W2\n" + valid_ifc4),
        ("W0_unknown_rev", b"W0\n" + valid_ifc4),
        ("lower_w4", b"w4\n" + valid_ifc4),
        ("lower_w3", b"w3\n" + valid_ifc4x3),
        ("W4_crlf", b"W4\r\n" + valid_ifc4),
        ("W3_crlf", b"W3\r\n" + valid_ifc4x3),
        ("W4_space_sep", b"W4 " + valid_ifc4),
        ("W4_tab_nl", b"W4\t\n" + valid_ifc4),
        ("leading_space_W4", b" W4\n" + valid_ifc4),
        ("double_WW4", b"WW4\n" + valid_ifc4),
        ("double_W44", b"W44\n" + valid_ifc4),
        ("unknown_X4", b"X4\n" + valid_ifc4),
        ("bare_newline", b"\n" + valid_ifc4),
        ("bom_before_selector", b"\xef\xbb\xbfW4\n" + valid_ifc4),
        ("null_byte_selector", b"W4\x00" + valid_ifc4),
    ]
    for name, payload in bad_cases:
        run.expect_bad_selector(name, payload)

    # Valid selector with empty file body must exit 1 (syntax/envelope refusal), not 2.
    for sel in SELECTORS:
        run.expect_refuse("valid_selector_empty_file", sel, b"")


def test_three_way_xor_truth_table(run: Runner) -> None:
    """Exhaust all 27 combinations of (p, m, a) in {0, 1, 2}^3 plus higher counts."""
    combos: list[tuple[int, int, int]] = [
        (p, m, a) for p in (0, 1, 2) for m in (0, 1, 2) for a in (0, 1, 2)
    ] + [
        (3, 0, 0),
        (3, 1, 0),
        (3, 1, 1),
        (0, 3, 1),
        (1, 0, 3),
        (3, 3, 3),
        # Multi-digit decimal counts (>= 10)
        (10, 0, 0),
        (10, 1, 0),
        (0, 12, 1),
        (1, 0, 11),
    ]

    shape_kinds = (
        b"IFCSHAPEREPRESENTATION",
        b"IFCTOPOLOGYREPRESENTATION",
        b"IFCSHAPEMODEL",
    )
    prod_kinds = (
        b"IFCPRODUCTDEFINITIONSHAPE",
        b"IFCMATERIALDEFINITIONREPRESENTATION",
        b"IFCPRODUCTREPRESENTATION",
    )

    body_parts = [base_support()]
    expected: list[tuple[int, int, int, int, int]] = []
    next_owner = 1000
    for idx, (p, m, a) in enumerate(combos):
        sid = 100 + idx
        skind = shape_kinds[idx % len(shape_kinds)]
        body_parts.append(shape_row(sid, skind))
        for k in range(p):
            pkind = prod_kinds[(idx + k) % len(prod_kinds)]
            body_parts.append(prod_row(next_owner, [sid], pkind))
            next_owner += 1
        for _ in range(m):
            body_parts.append(map_row(next_owner, sid))
            next_owner += 1
        for _ in range(a):
            body_parts.append(aspect_row(next_owner, [sid]))
            next_owner += 1
        passed = int(((p == 1) ^ (m == 1)) ^ (a == 1))
        expected.append((sid, p, m, a, passed))

    # Sanity-check specific 3-way XOR expectations explicitly.
    exp_map = {combos[i]: expected[i][4] for i in range(len(combos))}
    assert exp_map[(0, 0, 0)] == 0
    assert exp_map[(1, 0, 0)] == 1
    assert exp_map[(0, 1, 0)] == 1
    assert exp_map[(0, 0, 1)] == 1
    assert exp_map[(1, 1, 0)] == 0
    assert exp_map[(1, 0, 1)] == 0
    assert exp_map[(0, 1, 1)] == 0
    assert exp_map[(1, 1, 1)] == 1  # 3-way XOR: T XOR T XOR T == T
    assert exp_map[(2, 1, 0)] == 1  # F XOR T XOR F == T
    assert exp_map[(2, 1, 1)] == 0  # F XOR T XOR T == F
    assert exp_map[(2, 2, 1)] == 1  # F XOR F XOR T == T
    assert exp_map[(2, 2, 2)] == 0  # F XOR F XOR F == F
    assert exp_map[(10, 1, 0)] == 1
    assert exp_map[(10, 0, 0)] == 0

    body = b"".join(body_parts)
    exp_bytes = fmt_expected(expected)
    for sel in SELECTORS:
        run.expect_ok("xor_truth_table_all_27_plus_multi_digit", sel, step_for(sel, body), exp_bytes)


def test_subtypes_and_exclusions(run: Runner) -> None:
    """Emit all and only IfcShapeModel subtypes; exclude non-subtypes and non-owner roles."""
    for sel in SELECTORS:
        # 1. Empty DATA section (plain and with trivia) -> exit 0, empty stdout.
        run.expect_ok("empty_data_plain", sel, step_for(sel, b""), b"")
        run.expect_ok(
            "empty_data_trivia",
            sel,
            step_for(sel, b" /* #10=IFCSHAPEREPRESENTATION(#3,'Body','Brep',(#1)); */ \t\r\n"),
            b"",
        )

        # 2. Non-shape representations owned by all three owner roles -> empty stdout!
        non_shapes_only = (
            base_support()
            + shape_row(10, b"IFCREPRESENTATION")
            + shape_row(11, b"IFCSTYLEMODEL")
            + shape_row(12, b"IFCSTYLEDREPRESENTATION")
            + prod_row(20, [10, 11, 12], b"IFCPRODUCTDEFINITIONSHAPE")
            + prod_row(21, [12], b"IFCMATERIALDEFINITIONREPRESENTATION")
            + prod_row(22, [10], b"IFCPRODUCTREPRESENTATION")
            + map_row(23, 10)
            + map_row(24, 12)
            + b"#25=IFCWALL('2O2Fr$t4X7Zf8NOew3FLOH',$,'W',$,$,$,#20,$,$);\n"
        )
        run.expect_ok("non_shape_representations_excluded", sel, step_for(sel, non_shapes_only), b"")

        # 3. All 6 IfcRepresentation subtypes mixed together: emit ONLY the 3 IfcShapeModel subtypes.
        all_six = (
            base_support()
            + shape_row(10, b"IFCREPRESENTATION")
            + shape_row(11, b"IFCSHAPEREPRESENTATION")
            + shape_row(12, b"IFCSTYLEMODEL")
            + shape_row(13, b"IFCTOPOLOGYREPRESENTATION", rtype=b"'Vertex'")
            + shape_row(14, b"IFCSTYLEDREPRESENTATION")
            + shape_row(15, b"IFCSHAPEMODEL")
            + prod_row(30, [10, 11, 12], b"IFCPRODUCTDEFINITIONSHAPE")
            + prod_row(31, [13, 14], b"IFCMATERIALDEFINITIONREPRESENTATION")
            + prod_row(32, [15], b"IFCPRODUCTREPRESENTATION")
        )
        run.expect_ok(
            "all_six_representation_subtypes",
            sel,
            step_for(sel, all_six),
            fmt_expected([(11, 1, 0, 0, 1), (13, 1, 0, 0, 1), (15, 1, 0, 0, 1)]),
        )

        # 4. Distinct Role 1 owner subtypes combine into productCount.
        mixed_prod_subtypes = (
            base_support()
            + shape_row(10, b"IFCSHAPEREPRESENTATION")
            + shape_row(11, b"IFCTOPOLOGYREPRESENTATION", rtype=b"'Vertex'")
            + prod_row(20, [10, 11], b"IFCPRODUCTDEFINITIONSHAPE")
            + prod_row(21, [10, 11], b"IFCMATERIALDEFINITIONREPRESENTATION")
            + prod_row(22, [11], b"IFCPRODUCTREPRESENTATION")
            + map_row(23, 10)
        )
        run.expect_ok(
            "mixed_product_representation_subtypes",
            sel,
            step_for(sel, mixed_prod_subtypes),
            fmt_expected([(10, 2, 1, 0, 1), (11, 3, 0, 0, 0)]),
        )

        # 5. Non-owner entities referencing shapes MUST NOT count in any role.
        non_owner_refs = (
            base_support()
            + shape_row(10, b"IFCSHAPEREPRESENTATION", items=b"(#1,#10)")  # self-reference in Items
            + shape_row(11, b"IFCTOPOLOGYREPRESENTATION", items=b"(#10)")  # cross-shape ref in Items
            + b"#20=IFCPRESENTATIONLAYERASSIGNMENT('L1',$,(#10,#11),$);\n"
            + b"#21=IFCPRESENTATIONLAYERWITHSTYLE('L2',$,(#10,#11),$,.T.,.F.,.F.,());\n"
            + b"#22=IFCWALL('2O2Fr$t4X7Zf8NOew3FLOH',$,'W',$,$,$,#10,$,$);\n"
            + b"#23=IFCLOCALPLACEMENT(#10,#11);\n"
            + prod_row(30, [11], b"IFCPRODUCTDEFINITIONSHAPE")
        )
        run.expect_ok(
            "non_owner_entities_do_not_count",
            sel,
            step_for(sel, non_owner_refs),
            fmt_expected([(10, 0, 0, 0, 0), (11, 1, 0, 0, 1)]),
        )

        # 6. No extra structural constraints assumed beyond WR11:
        #    missing GlobalId on IfcWall, negative IfcQuantityLength, omitted
        #    RepresentationIdentifier/RepresentationType on IfcShapeRepresentation,
        #    and IfcMaterialDefinitionRepresentation pointing to IfcShapeRepresentation.
        no_extra_constraints = (
            base_support()
            + shape_row(10, b"IFCSHAPEREPRESENTATION", ident=b"$", rtype=b"$")
            + prod_row(20, [10], b"IFCMATERIALDEFINITIONREPRESENTATION")
            + b"#21=IFCWALL($,$,$,$,$,$,$,$,$);\n"
            + b"#22=IFCQUANTITYLENGTH('len',$,$,-5.,$);\n"
        )
        run.expect_ok(
            "no_extra_structural_constraints",
            sel,
            step_for(sel, no_extra_constraints),
            fmt_expected([(10, 1, 0, 0, 1)]),
        )


def test_duplicate_references(run: Runner) -> None:
    """Reference repeated inside the same owner row counts once; distinct owners accumulate."""
    body = (
        base_support()
        + shape_row(10, b"IFCSHAPEREPRESENTATION")
        + shape_row(11, b"IFCTOPOLOGYREPRESENTATION", rtype=b"'Vertex'")
        + shape_row(12, b"IFCSHAPEREPRESENTATION")
        + shape_row(13, b"IFCSHAPEMODEL")
        + shape_row(14, b"IFCSHAPEREPRESENTATION")
        + shape_row(15, b"IFCSHAPEREPRESENTATION")
        # #10 repeated 3 times in ONE IfcProductDefinitionShape -> p=1 (not 3), pass=1.
        + prod_row(20, [10, 10, 10], b"IFCPRODUCTDEFINITIONSHAPE")
        # #11 repeated twice in ONE IfcMaterialDefinitionRepresentation (p=1) + ONE IfcShapeAspect (a=1)
        # -> (1, 0, 1, 0). An occurrence-counting bug yields (2, 0, 1, 1) -> wrong polarity!
        + prod_row(21, [11, 11], b"IFCMATERIALDEFINITIONREPRESENTATION")
        + aspect_row(22, [11])
        # #12 repeated 3 times in ONE IfcShapeAspect (a=1) + ONE IfcRepresentationMap (m=1)
        # -> (0, 1, 1, 0). An occurrence-counting bug yields (0, 1, 3, 1) -> wrong polarity!
        + aspect_row(23, [12, 12, 12])
        + map_row(24, 12)
        # #13 repeated in ONE IfcProductRepresentation (p=1), ONE IfcShapeAspect (a=1), + ONE map (m=1)
        # -> 3-way XOR (1, 1, 1, 1) with exact singleton counts.
        + prod_row(25, [13, 13], b"IFCPRODUCTREPRESENTATION")
        + aspect_row(26, [13, 13])
        + map_row(27, 13)
        # #14 owned by TWO distinct Role 1 owners (each repeating #14) and TWO distinct Role 3 owners
        # (each repeating #14) plus ONE Role 2 owner -> (2, 1, 2, 1).
        + prod_row(28, [14, 14], b"IFCPRODUCTDEFINITIONSHAPE")
        + prod_row(29, [14, 14, 14], b"IFCPRODUCTDEFINITIONSHAPE")
        + aspect_row(30, [14, 14])
        + aspect_row(31, [14, 14, 14])
        + map_row(32, 14)
        # #15 repeated across shared list with leading-zero aliases (#15, #015, #00015).
        + b"#33=IFCPRODUCTDEFINITIONSHAPE($,$,(#15,#015,#00015));\n"
    )
    expected = fmt_expected([
        (10, 1, 0, 0, 1),
        (11, 1, 0, 1, 0),
        (12, 0, 1, 1, 0),
        (13, 1, 1, 1, 1),
        (14, 2, 1, 2, 1),
        (15, 1, 0, 0, 1),
    ])
    for sel in SELECTORS:
        run.expect_ok("duplicate_refs_same_owner_vs_distinct", sel, step_for(sel, body), expected)


def test_wrong_attribute(run: Runner) -> None:
    """References to a shape in non-role slots of owner entities MUST NOT be counted."""
    # 1. Entity-typed non-role slots of owners:
    #    - IfcRepresentationMap[0] (MappingOrigin) vs [1] (MappedRepresentation)
    #    - IfcMaterialDefinitionRepresentation[3] (RepresentedMaterial) vs [2] (Representations)
    #    - IfcShapeAspect[4] (PartOfProductDefinitionShape) vs [0] (ShapeRepresentations)
    body_entity_slots = (
        base_support()
        + shape_row(10, b"IFCSHAPEREPRESENTATION")  # decoy target placed in wrong slots
        + shape_row(11, b"IFCSHAPEREPRESENTATION")  # legitimate target in right slots
        + shape_row(12, b"IFCTOPOLOGYREPRESENTATION", rtype=b"'Vertex'")  # right in prod, wrong in map
        + shape_row(13, b"IFCSHAPEREPRESENTATION")  # both wrong and right slot in same owner rows
        + map_row(20, 11, origin=10)
        + prod_row(21, [11], b"IFCMATERIALDEFINITIONREPRESENTATION", mat=10)
        + aspect_row(22, [11], part_of=b"#10")
        # #12: right Role 1 + wrong Role 2 (origin=#12) -> (1, 0, 0, 1), NOT (1, 1, 0, 0)!
        + prod_row(23, [12], b"IFCPRODUCTDEFINITIONSHAPE")
        + map_row(24, 11, origin=12)
        # #13: present in BOTH wrong slot and right slot of the same owner row -> counts once per role.
        + map_row(25, 13, origin=13)
        + prod_row(26, [13], b"IFCMATERIALDEFINITIONREPRESENTATION", mat=13)
        + aspect_row(27, [13], part_of=b"#13")
    )
    exp_entity_slots = fmt_expected([
        (10, 0, 0, 0, 0),
        (11, 1, 2, 1, 0),
        (12, 1, 0, 0, 1),
        (13, 1, 1, 1, 1),
    ])

    # 2. Non-role slots 0/1 of IfcProductRepresentation subtypes and slots 1/2/3 of IfcShapeAspect.
    body_other_slots = (
        base_support()
        + shape_row(10, b"IFCSHAPEREPRESENTATION")
        + shape_row(11, b"IFCSHAPEREPRESENTATION")
        + prod_row(20, [11], b"IFCPRODUCTDEFINITIONSHAPE", name=b"#10", desc=b"(#10)")
        + prod_row(21, [11], b"IFCPRODUCTREPRESENTATION", name=b"(#10)", desc=b"#10")
        + prod_row(22, [11], b"IFCMATERIALDEFINITIONREPRESENTATION", name=b"#10", desc=b"(#10)", mat=10)
        + aspect_row(23, [11], name=b"#10", desc=b"(#10)", prod_def=b"#10", part_of=b"#10")
    )
    exp_other_slots = fmt_expected([
        (10, 0, 0, 0, 0),
        (11, 3, 0, 1, 1),
    ])

    for sel in SELECTORS:
        run.expect_ok("wrong_attr_entity_slots", sel, step_for(sel, body_entity_slots), exp_entity_slots)
        run.expect_ok("wrong_attr_non_role_slots", sel, step_for(sel, body_other_slots), exp_other_slots)


def test_shielding_and_trivia(run: Runner) -> None:
    """String literals, block comments, escaped quotes, BOM, case folding, and STEP trivia."""
    for sel in SELECTORS:
        declared = b"ifc4x3_add2" if sel == SEL_IFC4X3 else b"ifc4_add2_tc1"
        header = (
            b"FILE_DESCRIPTION(('/* #999=IFCSHAPEREPRESENTATION(#3,''a'',''b'',(#1)); */'),'2;1');\n"
            b"FILE_NAME('FILE_SCHEMA((''IFC2X3'')); #998=IFCPRODUCTDEFINITIONSHAPE($,$,(#10));',"
            b"'2026-12-27',('a'),('b'),'c','d','e');\n"
            b"/* FILE_SCHEMA(('IFC2X3')); #997=IFCREPRESENTATIONMAP(#2,#10); */\n"
            b"FiLe_ScHeMa(( /* comment */ '" + declared + b"' /* comment */ ));\n"
        )

        body = (
            b"/* #900=IFCSHAPEREPRESENTATION(#3,'Body','Brep',(#1)); */\n"
            + base_support()
            # Shape #10: string decoys containing '/*', '*/', doubled quotes, fake owners, fake shapes
            + b"#0010 = IfcShapeRepresentation ( #3 , '/* #901=IFCSHAPEREPRESENTATION(#3,''a'',''b'',(#1));' , "
              b"'don''t count #10 */' , ( #1 ) ) ;\n"
            # Shape #20: lowercase keyword + comments between every token
            + b"/* pre */ #20 /* eq */ = /* kw */ ifctopologyrepresentation /* op */ "
              b"( /* c0 */ #3 , /* ' */ 'Body' , 'Vertex' , ( #1 ) /* cl */ ) /* semi */ ;\n"
            # Shape #30: mixed-case abstract IfcShapeModel
            + b"\t#30=iFcShApEmOdEl(#3,'/*','*/',(#1));\r\n"
            # Role 1 owner: strings with escaped quotes & fake #10 refs, comments INSIDE role list
            # including non-nesting /* /* #10 */ before real #20, and comment with single quote.
            + b"#40=ifcProductDefinitionShape("
              b"'#10 (#10) ''#10'' #902=IFCSHAPEREPRESENTATION(#3,''a'',''b'',(#1));',"
              b"'''#10'' /* not a comment */',"
              b"( /* #10 */ #20 /* , #10 */ , /* /* #10 */ #20 /** #10 ***/ ) );\n"
            # Role 2 owner: comments shielding #10 on both sides of real #30, plus leading zeros #0030
            + b"#41=iFcRePrEsEnTaTiOnMaP( /* #10 */ #2 /* #10 */ , /* #10 */ #0030 /* #10 */ );\n"
            # Role 3 owner: comments inside list shielding #10, string decoys in Name/Desc, real #20 twice
            + b"#42=IfcShapeAspect(( /* ' #10 */ #20 , /* #10 */ #020 /* #10 */ ),"
              b"'#10 (#10)','''#10''',.T.,$);\n"
            # Real Role 1 owner for #10 using leading-zero ref #010 and empty-ish escaped string ''''
            + b"#43=IFCMATERIALDEFINITIONREPRESENTATION('''','a''''b',(#010),#4);\n"
            # Commented-out owners that MUST be ignored
            + b"/* #44=IFCPRODUCTDEFINITIONSHAPE($,$,(#10,#20,#30));\n"
              b"   #45=IFCREPRESENTATIONMAP(#2,#10);\n"
              b"   #46=IFCSHAPEASPECT((#10,#30),$,$,.T.,$); */\n"
            # Unrelated entity holding string literal with ENDSEC; and fake shape/owner declarations
            + b"#47=IFCMATERIAL('#999=IFCSHAPEREPRESENTATION(#3,''a'',''b'',(#1)); ENDSEC; DATA;',$,$);\n"
        )

        # #10: owned by #43 only -> (1, 0, 0, 1)
        # #20: owned by #40 (p=1, repeated twice) and #42 (a=1, repeated twice) -> (1, 0, 1, 0)
        # #30: owned by #41 (m=1) -> (0, 1, 0, 1)
        expected = fmt_expected([
            (10, 1, 0, 0, 1),
            (20, 1, 0, 1, 0),
            (30, 0, 1, 0, 1),
        ])
        src = step_for(sel, body, header=header, bom=True, lower=True, tail_ws=b" \t\r\n")
        run.expect_ok("shielding_comments_strings_bom_case_trivia", sel, src, expected)


def test_declarations_and_ordering(run: Runner) -> None:
    """Out-of-order IDs, forward/backward/interleaved owners, u32 bounds, and ID prefix collisions."""
    # 1. Non-monotonic IDs including 0 and u32::MAX (4294967295), with forward, interleaved,
    #    and backward owners; owners also using ID 0 and u32::MAX-1.
    u32_max = 4294967295
    body_order = (
        # Forward owners declared BEFORE shapes and support rows!
        prod_row(0, [u32_max, 500], b"IFCPRODUCTDEFINITIONSHAPE")
        + map_row(u32_max - 1, 7)
        + aspect_row(999, [42, u32_max])
        # Shapes in scrambled non-monotonic source order
        + shape_row(u32_max, b"IFCSHAPEREPRESENTATION")
        + shape_row(500, b"IFCTOPOLOGYREPRESENTATION", rtype=b"'Vertex'")
        # Interleaved owner
        + map_row(501, u32_max)
        + shape_row(42, b"IFCSHAPEMODEL")
        + shape_row(7, b"IFCSHAPEREPRESENTATION")
        + shape_row(100000, b"IFCSHAPEREPRESENTATION")
        # Support rows declared AFTER shapes and owners
        + base_support()
        # Backward owners declared AFTER everything
        + prod_row(888, [42], b"IFCMATERIALDEFINITIONREPRESENTATION")
        + aspect_row(889, [7])
    )
    # Source order of shapes: u32_max, 500, 42, 7, 100000
    # - u32_max: prod(#0)=1, map(#501)=1, aspect(#999)=1 -> (1, 1, 1, 1)
    # - 500:     prod(#0)=1, map=0, aspect=0             -> (1, 0, 0, 1)
    # - 42:      prod(#888)=1, map=0, aspect(#999)=1     -> (1, 0, 1, 0)
    # - 7:       prod=0, map(#u32_max-1)=1, aspect(#889)=1 -> (0, 1, 1, 0)
    # - 100000:  (0, 0, 0, 0)
    exp_order = fmt_expected([
        (u32_max, 1, 1, 1, 1),
        (500, 1, 0, 0, 1),
        (42, 1, 0, 1, 0),
        (7, 0, 1, 1, 0),
        (100000, 0, 0, 0, 0),
    ])

    # 2. Shape with ID 0 (declared as #000) and owner with ID u32::MAX (declared as #004294967295),
    #    plus prefix-colliding IDs #10, #100, #1000, #11, #1 (note support uses #1-#4, so use #5/#50/#500/#5000).
    body_zero_and_prefix = (
        base_support()
        + b"#000=IFCSHAPEREPRESENTATION(#3,'Body','Brep',(#1));\n"
        + shape_row(5000)
        + shape_row(500)
        + shape_row(50)
        + shape_row(5)
        + f"#00{u32_max}=IFCPRODUCTDEFINITIONSHAPE($,$,(#00,#50));\n".encode("ascii")
        + b"#600=IFCREPRESENTATIONMAP(#2,#500);\n"
        + b"#601=IFCSHAPEASPECT((#0,#5000),$,$,.T.,$);\n"
    )
    # Source order: 0, 5000, 500, 50, 5
    # - 0:    prod(#u32_max)=1, aspect(#601)=1 -> (1, 0, 1, 0)
    # - 5000: aspect(#601)=1                   -> (0, 0, 1, 1)
    # - 500:  map(#600)=1                      -> (0, 1, 0, 1)
    # - 50:   prod(#u32_max)=1                 -> (1, 0, 0, 1)
    # - 5:    none (must not match #50/#500/#5000) -> (0, 0, 0, 0)
    exp_zero_and_prefix = fmt_expected([
        (0, 1, 0, 1, 0),
        (5000, 0, 0, 1, 1),
        (500, 0, 1, 0, 1),
        (50, 1, 0, 0, 1),
        (5, 0, 0, 0, 0),
    ])

    # 3. Single-line packed DATA section with no internal newlines.
    packed_body = (
        base_support() + shape_row(20) + shape_row(10) + prod_row(30, [10])
    ).replace(b"\n", b"")
    exp_packed = fmt_expected([(20, 0, 0, 0, 0), (10, 1, 0, 0, 1)])

    for sel in SELECTORS:
        run.expect_ok("out_of_order_forward_backward_u32_bounds", sel, step_for(sel, body_order), exp_order)
        run.expect_ok("zero_id_leading_zeros_and_prefix_collision", sel, step_for(sel, body_zero_and_prefix), exp_zero_and_prefix)
        run.expect_ok("single_line_packed_data", sel, step_for(sel, packed_body), exp_packed)


def test_schema_families(run: Runner) -> None:
    """Header schema family acceptance/refusal and IFC4 vs IFC4X3 revision-only entities."""
    common_body = base_support() + shape_row(10) + prod_row(20, [10])
    common_exp = fmt_expected([(10, 1, 0, 0, 1)])

    ifc4_labels = (b"IFC4", b"ifc4", b"Ifc4", b"IFC4_ADD2_TC1", b"iFc4_Add2_tc1")
    ifc4x3_labels = (
        b"IFC4X3",
        b"iFc4X3",
        b"IFC4X3_ADD2",
        b"ifc4x3_add2",
        b"IFC4X3_DEV_923B0514",
        b"ifc4x3_dev_923b0514",
    )
    unpinned_labels = (
        b"IFC2X3",
        b"IFC2X3_TC1",
        b"IFC4X1",
        b"IFC4X2",
        b"IFC4_ADD1",
        b"IFC4X3_RC1",
        b"IFC4X3_ADD1",
        b"IFC5",
        b"",
    )

    for lbl in ifc4_labels:
        src = wrap_step(common_body, b"FILE_SCHEMA(('" + lbl + b"'));\n")
        run.expect_ok(f"ifc4_label_{lbl.decode()}", SEL_IFC4, src, common_exp)
        run.expect_refuse(f"ifc4_label_refused_in_W3_{lbl.decode()}", SEL_IFC4X3, src)

    for lbl in ifc4x3_labels:
        src = wrap_step(common_body, b"FILE_SCHEMA(('" + lbl + b"'));\n")
        run.expect_ok(f"ifc4x3_label_{lbl.decode()}", SEL_IFC4X3, src, common_exp)
        run.expect_refuse(f"ifc4x3_label_refused_in_W4_{lbl.decode()}", SEL_IFC4, src)

    for lbl in unpinned_labels:
        src = wrap_step(common_body, b"FILE_SCHEMA(('" + lbl + b"'));\n")
        for sel in SELECTORS:
            run.expect_refuse(f"unpinned_label_{lbl.decode() or 'empty'}", sel, src)

    # Header FILE_SCHEMA structural attacks (missing, duplicate, multi-element, commented, stringified).
    for sel in SELECTORS:
        good = b"IFC4X3_ADD2" if sel == SEL_IFC4X3 else b"IFC4"
        bad = b"IFC4" if sel == SEL_IFC4X3 else b"IFC4X3_ADD2"
        good_stmt = b"FILE_SCHEMA(('" + good + b"'));\n"
        bad_stmt = b"FILE_SCHEMA(('" + bad + b"'));\n"
        bad_headers = [
            ("missing_file_schema", b""),
            ("duplicate_matching_schema", good_stmt + good_stmt),
            ("wrong_then_right_schema", bad_stmt + good_stmt),
            ("right_then_wrong_schema", good_stmt + bad_stmt),
            ("multi_schema_list", b"FILE_SCHEMA(('" + good + b"','IFC2X3'));\n"),
            ("duplicate_same_in_list", b"FILE_SCHEMA(('" + good + b"','" + good + b"'));\n"),
            ("empty_schema_list", b"FILE_SCHEMA(());\n"),
            ("unwrapped_schema_string", b"FILE_SCHEMA('" + good + b"');\n"),
            ("over_nested_schema_list", b"FILE_SCHEMA((('" + good + b"')));\n"),
            ("commented_good_schema_only", b"/* " + good_stmt + b" */\n"),
            ("commented_good_plus_wrong", b"/* " + good_stmt + b" */" + bad_stmt),
            ("stringified_good_plus_wrong", b"FILE_NAME('FILE_SCHEMA((''" + good + b"''));');\n" + bad_stmt),
        ]
        for hname, hdr in bad_headers:
            run.expect_refuse(f"header_{hname}", sel, wrap_step(common_body, hdr))

    # Revision-specific DATA entities alongside valid WR11 shapes:
    # 1. IFC4-only IfcBeamStandardCase
    beam_body = (
        common_body
        + b"#30=IFCBEAMSTANDARDCASE('2O2Fr$t4X7Zf8NOew3FLOH',$,$,$,$,$,#20,$,$);\n"
    )
    run.expect_ok("ifc4_only_beam_in_W4", SEL_IFC4, step_for(SEL_IFC4, beam_body), common_exp)
    run.expect_refuse("ifc4_only_beam_refused_in_W3", SEL_IFC4X3, step_for(SEL_IFC4X3, beam_body))

    # 2. IFC4X3-only IfcBridge and IfcAlignmentCant
    bridge_body = (
        common_body
        + b"#30=IFCBRIDGE('2O2Fr$t4X7Zf8NOew3FLOH',$,$,$,$,$,#20,$,$,$);\n"
        + b"#31=IFCALIGNMENTCANT('3O2Fr$t4X7Zf8NOew3FLOH',$,$,$,$,$,$,1.);\n"
    )
    run.expect_ok("ifc4x3_only_bridge_in_W3", SEL_IFC4X3, step_for(SEL_IFC4X3, bridge_body), common_exp)
    run.expect_refuse("ifc4x3_only_bridge_refused_in_W4", SEL_IFC4, step_for(SEL_IFC4, bridge_body))


def test_header_graph_and_syntax_refusals(run: Runner) -> None:
    """Envelope, syntax, duplicate ID, dangling ref, and unknown keyword -> exit 1, empty stdout."""
    # Prefix every body refusal with a valid shape + owner to assert atomic refusal (no partial W line!).
    valid_prefix = base_support() + shape_row(10) + prod_row(20, [10])
    deep_128 = b"(" * 128 + b"0." + b")" * 128

    envelope_bad = [
        ("no_magic", b"HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("no_header", b"ISO-10303-21;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("no_header_endsec", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("no_data", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;ENDSEC;END-ISO-10303-21;\n"),
        ("no_data_endsec", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;END-ISO-10303-21;\n"),
        ("no_end_magic", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;ENDSEC;\n"),
        ("trailing_garbage", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;ENDSEC;END-ISO-10303-21;X"),
        ("trailing_comment", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;ENDSEC;END-ISO-10303-21;/*c*/"),
        ("two_data_sections", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("reserved_data_in_header", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));DATA(1);ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("reserved_header_in_header", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));HEADER(1);ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n"),
        ("bad_header_syntax", b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));FILE_NAME('unclosed);ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n"),
    ]

    body_bad = [
        # Syntax errors (after valid_prefix so any non-atomic output would fail!)
        ("missing_hash", b"99=IFCCARTESIANPOINT((0.));\n"),
        ("missing_eq", b"#99 IFCCARTESIANPOINT((0.));\n"),
        ("missing_semi", b"#99=IFCCARTESIANPOINT((0.))\n"),
        ("empty_id", b"#=IFCCARTESIANPOINT((0.));\n"),
        ("negative_id", b"#-1=IFCCARTESIANPOINT((0.));\n"),
        ("overflow_u32_decl_id", b"#4294967296=IFCCARTESIANPOINT((0.));\n"),
        ("unclosed_string", b"#99=IFCMATERIAL('abc,$,$);\n"),
        ("unclosed_comment", b"#99=IFCCARTESIANPOINT((0.)); /* unclosed"),
        ("overlap_comment", b"#99=IFCCARTESIANPOINT(/*/(0.));\n"),
        ("unclosed_paren", b"#99=IFCCARTESIANPOINT((0.);\n"),
        ("trailing_comma", b"#99=IFCCARTESIANPOINT((0.),);\n"),
        ("leading_comma", b"#99=IFCCARTESIANPOINT(,(0.));\n"),
        ("bad_decimal_dot", b"#99=IFCCARTESIANPOINT((.));\n"),
        ("bad_decimal_exp", b"#99=IFCCARTESIANPOINT((1E));\n"),
        ("bad_decimal_sign", b"#99=IFCCARTESIANPOINT((--1.));\n"),
        ("bad_binary", b'#99=IFCCARTESIANPOINT("4");\n'),
        ("bad_enum_empty", b"#99=IFCCARTESIANPOINT(..);\n"),
        ("bad_enum_digits", b"#99=IFCCARTESIANPOINT(.123.);\n"),
        ("nesting_over_127", b"#99=IFCCARTESIANPOINT(" + deep_128 + b");\n"),
        ("stray_garbage", b"GARBAGE;\n"),
        # Duplicate IDs
        ("dup_shape_id", shape_row(10)),
        ("dup_owner_id", prod_row(20, [10])),
        ("dup_shape_vs_owner_id", prod_row(10, [10])),
        ("dup_leading_zero", b"#0010=IFCCARTESIANPOINT((0.));\n"),
        ("dup_zero_id", b"#0=IFCCARTESIANPOINT((0.));\n#00=IFCCARTESIANPOINT((1.));\n"),
        # Dangling references (in role slots, non-role slots, and unrelated entities)
        ("dangling_role1_product", b"#99=IFCPRODUCTDEFINITIONSHAPE($,$,(#999));\n"),
        ("dangling_role1_material", b"#99=IFCMATERIALDEFINITIONREPRESENTATION($,$,(#10,#999),#4);\n"),
        ("dangling_role2_map", b"#99=IFCREPRESENTATIONMAP(#2,#999);\n"),
        ("dangling_role3_aspect", b"#99=IFCSHAPEASPECT((#999),$,$,.T.,$);\n"),
        ("dangling_owner_non_role", b"#99=IFCREPRESENTATIONMAP(#999,#10);\n"),
        ("dangling_unrelated_entity", b"#99=IFCLOCALPLACEMENT($,#999);\n"),
        ("dangling_zero_ref", b"#99=IFCLOCALPLACEMENT($,#0);\n"),
        ("dangling_nested_typed", b"#99=IFCPROPERTYSINGLEVALUE('a',$,IFCLABEL((#999)),$);\n"),
        ("overflow_u32_ref_id", b"#99=IFCREPRESENTATIONMAP(#2,#4294967296);\n"),
        # Unknown entity keywords
        ("unknown_entity", b"#99=IFCNOTANENTITY();\n"),
        ("unknown_shape_suffix", b"#99=IFCSHAPEREPRESENTATION2(#3,'Body','Brep',(#1));\n"),
        ("unknown_owner_suffix", b"#99=IFCPRODUCTDEFINITIONSHAPE_EXTRA($,$,(#10));\n"),
        ("unknown_map_plural", b"#99=IFCREPRESENTATIONMAPS(#2,#10);\n"),
        ("unknown_aspect_plural", b"#99=IFCSHAPEASPECTS((#10),$,$,.T.,$);\n"),
    ]

    for sel in SELECTORS:
        for name, raw in envelope_bad:
            src = raw.replace(b"'IFC4'", b"'IFC4X3_ADD2'") if sel == SEL_IFC4X3 else raw
            run.expect_refuse(f"envelope_{name}", sel, src)
        for name, bad_tail in body_bad:
            run.expect_refuse(f"body_{name}", sel, step_for(sel, valid_prefix + bad_tail))


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("executable", type=Path, help="path to the ifc-bind binary")
    exe = cli.parse_args().executable.resolve()
    schemas = load_all_schemas()
    run = Runner(exe, schemas)

    test_selectors(run)
    test_three_way_xor_truth_table(run)
    test_subtypes_and_exclusions(run)
    test_duplicate_references(run)
    test_wrong_attribute(run)
    test_shielding_and_trivia(run)
    test_declarations_and_ordering(run)
    test_schema_families(run)
    test_header_graph_and_syntax_refusals(run)

    print(
        f"wr11 adversarial passed {run.accepted} accepted, "
        f"{run.refused} refused, and {run.bad_selectors} bad-selector cases "
        f"across both revisions."
    )


if __name__ == "__main__":
    main()
