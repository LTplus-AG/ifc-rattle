"""Compile EXPRESS WHERE-rule ASTs from tools/express_ast.py into wherevm bytecode.

Produces compact stdin bundles for `wherecli` and measures exact compilation
coverage across all entity WHERE clauses of IFC4 and IFC4X3.
"""
from __future__ import annotations

import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from express_ast import rules as parse_rules  # noqa: E402
from generate_policies import policies as schema_policies  # noqa: E402
from relations import load_schema_relations  # noqa: E402
from schema_functions import (  # noqa: E402
    SI_UNIT_DIMENSIONS,
    UNIT_TYPE_DIMENSIONS,
    _SIMPLE_REP_TYPES_BY_SCHEMA as SIMPLE_REP_TYPES,
)
from typed_graph import Graph, SCHEMAS  # noqa: E402

# Opcodes matching wherevm/src/lib.rt
OP_CONST = 0
OP_NOT = 1
OP_AND = 2
OP_OR = 3
OP_XOR = 4
OP_EXISTS = 5
OP_ENUM_EQ = 6
OP_STR_NON_EMPTY = 7
OP_STR_EQ = 8
OP_SIGN_CHECK = 9
OP_TYPE_OF = 10
OP_DEREF_EXISTS = 11
OP_DEREF_ENUM_EQ = 12
OP_DEREF_TYPE_OF = 13
OP_LIST_LEN_CMP = 14
OP_INV_COUNT_CMP = 15
OP_SELF_TYPE_OF = 16
OP_INV_FIRST_TYPE_OF = 17
OP_INV_FIRST_DEREF_TYPE_OF = 18
OP_SLOT_CONTAINS_SELF = 19
OP_REF_EQ = 20
OP_DEC_CMP_CONST = 21
OP_DEC_CMP_SCALED = 22
OP_DEC_LINEAR3 = 23
OP_LIST_QUERY_TYPE_OF = 24
OP_DEREF_LIST_QUERY_TYPE_OF = 25
OP_INV_DEREF_TYPE_OF_COUNT = 26
OP_INV_FIRST_LIST_QUERY_TYPE_OF = 27
OP_DEREF_DIM_CMP = 28
OP_DEREF_DIM_EQ_SLOT = 29
OP_LIST_QUERY_DIM_NEQ = 30
OP_SLOT_CONTAINS_REF = 31
OP_LIST_LEN_CMP_SLOT = 32
OP_DEREF_LIST_LEN_CMP = 33
OP_LIST_QUERY_SIGN = 34
OP_LIST_ELEM_SIGN = 35
OP_BLENGTH_MOD = 36
OP_LIST_QUERY_ENUM = 37
OP_SLOT_ENUM_EQ_DEREF = 38
OP_LIST_QUERY_TYPE_OF_DIFF = 39
OP_LIST_UNIQUE_STR = 40
OP_INV_UNIQUE_DEF_NAMES = 41
OP_WRAPPER_CHECK = 42
OP_SAME_TYPE_OF_SLOT = 43
OP_LIST_UNIFORM_TYPE_OF = 44
OP_LIST_SUBSET_DEREF_LIST = 45
OP_BSPLINE_PARAM_CHECK = 46
OP_NESTED_LIST_CHECK = 47
OP_CONSECUTIVE_SEGMENTS = 48
OP_EDGE_LIST_CHAIN = 49
OP_PIXEL_CHECK = 50
OP_LIST_DEREF_LIST_LEN_UNIFORM = 51
OP_LIST_ALL_IN_RANGE = 52
OP_CORRECT_DIMENSIONS = 53
OP_CORRECT_UNIT_ASSIGNMENT = 54
OP_SLOT_REF_EQ_DEREF = 55
OP_SUB = 56
OP_IF = 57
OP_PAIR_REF_EQ = 58
OP_SELF_DIM_CMP = 59
OP_WRAPPED_SIGN = 60
OP_MINOR_NEQ = 61
OP_BASIS_SURFACE = 62

# Comparison op codes: 0:=, 1:>=, 2:<=, 3:>, 4:<, 5:<>
CMP_CODE = {"=": 0, ">=": 1, "<=": 2, ">": 3, "<": 4, "<>": 5}
CMP_FLIP = {"=": "=", ">=": "<=", "<=": ">=", ">": "<", "<": ">", "<>": "<>"}

# Sign check modes: 0:>0, 1:>=0, 2:<0, 3:=0, 4:<=0, 5:<>0
SIGN_CODE = {">": 0, ">=": 1, "<": 2, "=": 3, "<=": 4, "<>": 5}


def ins(op: int, a: int = 0, b: int = 0, c: int = 0, d: int = 0, lit: bytes = b"") -> tuple:
    return (op, a, b, c, d, lit)


TRUE = [ins(OP_CONST, 1)]
FALSE = [ins(OP_CONST, 0)]
UNKNOWN = [ins(OP_CONST, 2)]
SELF = ("name", "SELF")

# Sub selectors, and the aggregation "conjunction of the verdicts"
ROW, FIRST, LAST, EVERY = 0, 1, 2, 3
ALL_TRUE = 6


def not_(p):
    return [ins(OP_NOT)] + p


def all_of(*ps):
    out = list(ps[-1])
    for p in reversed(ps[:-1]):
        out = [ins(OP_AND)] + p + out
    return out


def any_of(*ps):
    out = list(ps[-1])
    for p in reversed(ps[:-1]):
        out = [ins(OP_OR)] + p + out
    return out


def if_(guard, then, other):
    """EXPRESS IF: a guard that is FALSE or UNKNOWN selects `other`."""
    return [ins(OP_IF, len(then), len(other))] + guard + then + other


def sub(slot, sel, prog, agg=ALL_TRUE):
    return [ins(OP_SUB, slot, sel, len(prog), agg)] + prog


def at(slot, prog):
    """Run prog on the row that the slot refers to; UNKNOWN when there is none."""
    return sub(slot, ROW, prog)


def count(slot, cmp_op, n, prog):
    """Compare the number of listed rows on which prog is TRUE with n."""
    return sub(slot, EVERY, prog, CMP_CODE[cmp_op] + 8 * n)


def pack_u16_classes(cids: list[int]) -> bytes:
    out = bytearray()
    for cid in cids:
        assert 1 <= cid <= 65535, cid
        out.append((cid >> 8) & 0xFF)
        out.append(cid & 0xFF)
    return bytes(out)


def fraction_to_decimal_bytes(val: Fraction) -> bytes | None:
    """Format an exact finite terminating decimal as ASCII bytes, or None if non-terminating."""
    n, d = val.numerator, val.denominator
    neg = n < 0
    n = abs(n)
    p2 = p5 = 0
    rem = d
    while rem % 2 == 0:
        rem //= 2
        p2 += 1
    while rem % 5 == 0:
        rem //= 5
        p5 += 1
    if rem != 1:
        return None
    k = max(p2, p5)
    scaled = n * (2 ** (k - p2)) * (5 ** (k - p5))
    s = str(scaled)
    if k == 0:
        res = s
    else:
        if len(s) <= k:
            s = "0" * (k + 1 - len(s)) + s
        res = s[:-k] + "." + s[-k:]
    if neg and scaled != 0:
        res = "-" + res
    return res.encode("ascii")


class RuleCompiler:
    """Compile EXPRESS entity WHERE ASTs for one pinned schema into wherevm bytecode."""

    def __init__(self, schema_path: Path):
        self.schema_path = Path(schema_path)
        raw = self.schema_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest not in SCHEMAS:
            raise ValueError(f"{schema_path}: schema digest {digest} not pinned")
        self.digest = digest
        self.graph = Graph(self.schema_path)
        self.schema = self.graph.schema
        self.is_x3 = self.schema != "IFC4_ADD2_TC1"
        self.prefix = ("IFC4." if self.schema == "IFC4_ADD2_TC1" else self.schema + ".").upper()
        self.clauses, self.derived = parse_rules(self.schema_path, self.graph)
        self.rels = load_schema_relations(self.schema_path, self.graph.entities, self.schema)
        self.policy_map = schema_policies(self.schema_path)

        # Canonical sorted entity table (0-based index -> 1-based class ID = idx + 1)
        self.entity_names = sorted(self.graph.entities)
        self.class_id = {name: idx + 1 for idx, name in enumerate(self.entity_names)}

        # Explicit (non-derived) attribute slot index & declared type per entity
        self.slot_map: dict[tuple[str, str], int] = {}
        self.attr_type: dict[tuple[str, str], str] = {}
        for ent, info in self.graph.entities.items():
            for idx, (fname, declared, _opt, is_derived) in enumerate(info["fields"]):
                if not is_derived:
                    u = fname.upper()
                    self.slot_map[ent, u] = idx
                    self.attr_type[ent, u] = declared

        # Explicit attributes redeclared as DERIVE by any subtype (serialized as '*' on subtype rows)
        self.subtype_derived: set[tuple[str, str]] = set()
        for sub, dname in self.derived:
            cur = self.graph.entities[sub]["parent"]
            while cur:
                self.subtype_derived.add((cur, dname))
                cur = self.graph.entities[cur]["parent"]

        # Inverse specs per entity
        self.inv_map = {}
        for ent, specs in self.rels.entity_inverses.items():
            for sp in specs:
                self.inv_map[ent, sp.field_upper] = sp

        # Enumeration choices
        self.enums: dict[str, set[str]] = {}
        for tname, expr in self.graph.types.items():
            if expr.startswith("ENUMERATION"):
                self.enums[tname] = set(self.graph.choices(expr))
        self.all_enum_vals = {w for s in self.enums.values() for w in s}

        # Packed geometric dimension table (4 bytes per entry: cls_hi, cls_lo, kind, arg)
        # Specific subclasses are listed before superclasses.
        self.dim_table = self._build_dim_table()

    def _build_dim_table(self) -> bytes:
        entries: list[tuple[str, int, int | str]] = [
            ("IFCCARTESIANPOINT", 2, "COORDINATES"),
            ("IFCDIRECTION", 2, "DIRECTIONRATIOS"),
            ("IFCCARTESIANPOINTLIST2D", 1, 2),
            ("IFCCARTESIANPOINTLIST3D", 1, 3),
            ("IFCOFFSETCURVE2D", 1, 2),
            ("IFCOFFSETCURVE3D", 1, 3),
            ("IFCOFFSETCURVEBYDISTANCES", 1, 3),
            ("IFCGRADIENTCURVE", 1, 3),
            ("IFCSEGMENTEDREFERENCECURVE", 1, 3),
            ("IFCPCURVE", 1, 3),
            ("IFCPOLYNOMIALCURVE", 5, "COEFFICIENTSZ"),
            ("IFCPOINTONSURFACE", 1, 3),
            ("IFCPOINTBYDISTANCEEXPRESSION", 3, "BASISCURVE"),
            ("IFCPOINTONCURVE", 3, "BASISCURVE"),
            ("IFCLINE", 3, "PNT"),
            ("IFCCONIC", 3, "POSITION"),
            ("IFCSPIRAL", 3, "POSITION"),
            ("IFCTRIMMEDCURVE", 3, "BASISCURVE"),
            ("IFCINDEXEDPOLYCURVE", 3, "POINTS"),
            ("IFCPOLYLINE", 4, "POINTS"),
            ("IFCBSPLINECURVE", 4, "CONTROLPOINTSLIST"),
            ("IFCCOMPOSITECURVE", 4, "SEGMENTS"),
            ("IFCCOMPOSITECURVESEGMENT", 3, "PARENTCURVE"),
            ("IFCCURVESEGMENT", 3, "PARENTCURVE"),
            ("IFCPLACEMENT", 3, "LOCATION"),
            ("IFCVECTOR", 3, "ORIENTATION"),
            ("IFCGEOMETRICSET", 4, "ELEMENTS"),
            ("IFCBOOLEANRESULT", 3, "FIRSTOPERAND"),
            ("IFCCARTESIANTRANSFORMATIONOPERATOR", 3, "LOCALORIGIN"),
            ("IFCSURFACE", 1, 3),
            ("IFCSOLIDMODEL", 1, 3),
            ("IFCHALFSPACESOLID", 1, 3),
            ("IFCBOUNDINGBOX", 1, 3),
            ("IFCCSGPRIMITIVE3D", 1, 3),
            ("IFCFACEBASEDSURFACEMODEL", 1, 3),
            ("IFCSHELLBASEDSURFACEMODEL", 1, 3),
            ("IFCTESSELLATEDFACESET", 1, 3),
            ("IFCSECTIONEDSPINE", 1, 3),
        ]
        out = bytearray()
        for ename, kind, arg in entries:
            if ename not in self.class_id:
                continue
            cid = self.class_id[ename]
            if isinstance(arg, str):
                if (ename, arg) not in self.slot_map:
                    continue
                if kind == 5:
                    assert self.slot_map.get((ename, "POSITION")) == 0
                arg_byte = self.slot_map[ename, arg]
            else:
                arg_byte = arg
            assert 1 <= cid <= 65535 and 0 <= arg_byte <= 255
            out.extend([(cid >> 8) & 0xFF, cid & 0xFF, kind, arg_byte])
        return bytes(out)

    def _is_ref_like_attr(self, ent: str, attr_u: str) -> bool:
        if (ent, attr_u) not in self.attr_type:
            return False
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        return t in self.graph.entities or t.startswith("SELECT")

    def _is_binary_attr(self, ent: str, attr_u: str) -> bool:
        if (ent, attr_u) not in self.attr_type:
            return False
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        return t.startswith("BINARY")

    def _list_elem_entity(self, ent: str, attr_u: str) -> str | None:
        if (ent, attr_u) not in self.attr_type:
            return None
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        if " OF " not in t:
            return None
        elem = t.rsplit(" OF ", 1)[1].strip()
        if elem.startswith("UNIQUE "):
            elem = elem[len("UNIQUE "):].strip()
        elem = self._resolve_base_type(elem)
        return elem if elem in self.graph.entities else None

    def _extract_linear(self, ent: str, node) -> dict[int, Fraction] | None:
        """Extract exact linear combination {slot_idx: Fraction, -1: const}."""
        op = node[0]
        if op == "lit" and not isinstance(node[1], str) and node[1] is not None:
            return {-1: Fraction(node[1])}
        a = self._unwrap_self_attr(ent, node)
        if a and a[0] == "slot" and self._is_numeric_attr(ent, a[2]):
            return {a[1]: Fraction(1)}
        if op == "unary" and node[1] in ("+", "-"):
            sub = self._extract_linear(ent, node[2])
            if sub is None:
                return None
            return sub if node[1] == "+" else {k: -v for k, v in sub.items()}
        if op in ("+", "-"):
            l = self._extract_linear(ent, node[1])
            r = self._extract_linear(ent, node[2])
            if l is None or r is None:
                return None
            res = dict(l)
            for k, v in r.items():
                res[k] = res.get(k, Fraction(0)) + (v if op == "+" else -v)
            return res
        if op == "*":
            l = self._extract_linear(ent, node[1])
            r = self._extract_linear(ent, node[2])
            if l is None or r is None:
                return None
            l_vars = {k for k, v in l.items() if k != -1 and v != 0}
            r_vars = {k for k, v in r.items() if k != -1 and v != 0}
            if not l_vars:
                c = l.get(-1, Fraction(0))
                return {k: v * c for k, v in r.items()}
            if not r_vars:
                c = r.get(-1, Fraction(0))
                return {k: v * c for k, v in l.items()}
            return None
        if op == "/":
            l = self._extract_linear(ent, node[1])
            r = self._extract_linear(ent, node[2])
            if l is None or r is None:
                return None
            r_vars = {k for k, v in r.items() if k != -1 and v != 0}
            c = r.get(-1, Fraction(0))
            if r_vars or c == 0:
                return None
            return {k: v / c for k, v in l.items()}
        return None

    def _compile_linear_cmp(self, ent: str, lhs, rhs, op: str) -> list[tuple] | None:
        l = self._extract_linear(ent, lhs)
        r = self._extract_linear(ent, rhs)
        if l is None or r is None:
            return None
        diff: dict[int, Fraction] = dict(l)
        for k, v in r.items():
            diff[k] = diff.get(k, Fraction(0)) - v
        const = diff.pop(-1, Fraction(0))
        terms = [(s, c) for s, c in sorted(diff.items()) if c != 0]
        if len(terms) == 1:
            s, c = terms[0]
            eff_op = op if c > 0 else CMP_FLIP[op]
            bound = -const / c
            if bound == 0:
                return [ins(OP_SIGN_CHECK, s, SIGN_CODE[eff_op])]
            lit = fraction_to_decimal_bytes(bound)
            if lit is not None:
                return [ins(OP_DEC_CMP_CONST, s, CMP_CODE[eff_op], 0, 0, lit)]
            return None
        if const != 0:
            return None
        if len(terms) == 2:
            (s1, c1), (s2, c2) = terms
            if c1 * c2 >= 0:
                return None  # same sign, not a direct a vs b
            # c1 * s1 + c2 * s2 <op> 0  <=>  c1 * s1 <op> (-c2) * s2
            eff_op = op
            if c1 < 0:
                c1, c2 = -c1, -c2
                eff_op = CMP_FLIP[op]
            rhs_c = -c2  # positive
            lcm = math.lcm(c1.denominator, rhs_c.denominator)
            p1 = int(c1 * lcm)
            p2 = int(rhs_c * lcm)
            g = math.gcd(p1, p2)
            p1 //= g
            p2 //= g
            scale_modes = {(1, 1): 0, (2, 1): 1, (1, 2): 2}
            if (p1, p2) in scale_modes:
                return [ins(OP_DEC_CMP_SCALED, s1, s2, CMP_CODE[eff_op], scale_modes[(p1, p2)])]
            return None
        if len(terms) == 3:
            # Find unique term whose sign differs from the other two
            pos_t = [(s, c) for s, c in terms if c > 0]
            neg_t = [(s, -c) for s, c in terms if c < 0]
            eff_op = op
            if len(pos_t) == 2 and len(neg_t) == 1:
                lhs_t, rhs_t = pos_t, neg_t[0]
            elif len(neg_t) == 2 and len(pos_t) == 1:
                lhs_t, rhs_t = neg_t, pos_t[0]
                eff_op = CMP_FLIP[op]
            else:
                return None
            # lhs_t[0] + lhs_t[1] <eff_op> rhs_t
            lcm = math.lcm(lhs_t[0][1].denominator, lhs_t[1][1].denominator, rhs_t[1].denominator)
            p1 = int(lhs_t[0][1] * lcm)
            p2 = int(lhs_t[1][1] * lcm)
            p3 = int(rhs_t[1] * lcm)
            g = math.gcd(p1, p2, p3)
            p1 //= g
            p2 //= g
            p3 //= g
            if p3 != 1:
                return None
            sa, sb, sc = lhs_t[0][0], lhs_t[1][0], rhs_t[0]
            if (p1, p2) == (1, 1):
                mode = 0
            elif (p1, p2) == (2, 1):
                mode = 1
            elif (p1, p2) == (1, 2):
                sa, sb = sb, sa
                mode = 1
            elif (p1, p2) == (2, 2):
                mode = 2
            else:
                return None
            return [ins(OP_DEC_LINEAR3, sa, sb, sc, mode * 6 + CMP_CODE[eff_op])]
        return None

    def _extract_dim_slot(self, ent: str, node) -> int | None:
        """If node is `<slot>.DIM` or derived `SELF.DIM` reducing to `<slot>.DIM`, return slot idx."""
        if node[0] == "." and node[2] == "DIM":
            base = self._unwrap_self_attr(ent, node[1])
            if base and base[0] == "slot" and self._is_ref_like_attr(ent, base[2]):
                return base[1]
            # Handle SELF\IfcCartesianTransformationOperator.Dim -> LocalOrigin.Dim
            if node[1] == ("name", "SELF") or (
                node[1][0] == "\\" and node[1][1] == ("name", "SELF")
                and self.graph.subtype(ent, node[1][2])
            ):
                cur = ent
                while cur:
                    if (cur, "DIM") in self.derived:
                        dt = self.derived[cur, "DIM"]
                        if dt[0] == "." and dt[2] == "DIM":
                            sub = self._unwrap_self_attr(ent, dt[1])
                            if sub and sub[0] == "slot" and self._is_ref_like_attr(ent, sub[2]):
                                return sub[1]
                        break
                    cur = self.graph.entities[cur]["parent"]
        return None

    def _extract_list_len_slot(self, ent: str, node) -> tuple[int, int] | None:
        """Return (slot_idx, const_offset) if node is SIZEOF(slot) [+ k] or derived SIZEOF(slot)."""
        if node[0] == "call" and node[1] in ("SIZEOF", "HIINDEX") and len(node[2]) == 1:
            a = self._unwrap_self_attr(ent, node[2][0])
            if a and a[0] == "slot" and self._is_list_attr(ent, a[2]):
                return (a[1], 0)
        if node[0] == "+":
            k = self._extract_nonneg_int(node[2])
            if k is not None:
                sub = self._extract_list_len_slot(ent, node[1])
                if sub is not None:
                    return (sub[0], sub[1] + k)
            k = self._extract_nonneg_int(node[1])
            if k is not None:
                sub = self._extract_list_len_slot(ent, node[2])
                if sub is not None:
                    return (sub[0], sub[1] + k)
        if node[0] == "name":
            cur = ent
            while cur:
                if (cur, node[1]) in self.derived:
                    return self._extract_list_len_slot(ent, self.derived[cur, node[1]])
                cur = self.graph.entities[cur]["parent"]
        return None

    def _extract_var_typeof_set(self, var: str, pred) -> tuple[bool, list[str]] | None:
        """Parse predicate over `var`: returns (invert, [class_names]) for TYPEOF membership."""
        # 'T' IN TYPEOF(var)
        if pred[0] == "IN":
            cn = self._extract_type_lit(pred[1])
            if cn and pred[2] == ("call", "TYPEOF", (("name", var),)):
                return (False, [cn])
        # NOT (inner)
        if pred[0] == "unary" and pred[1] == "NOT":
            sub = self._extract_var_typeof_set(var, pred[2])
            if sub is not None:
                return (not sub[0], sub[1])
        # OR of positive TYPEOF(var)
        if pred[0] == "OR":
            l = self._extract_var_typeof_set(var, pred[1])
            r = self._extract_var_typeof_set(var, pred[2])
            if l is not None and r is not None and not l[0] and not r[0]:
                return (False, l[1] + r[1])
        # SIZEOF([types] * TYPEOF(var)) = 0 / = 1 / >= 1 / > 0
        if pred[0] in ("=", ">=", ">"):
            for side_a, side_b, eff_op in ((pred[1], pred[2], pred[0]), (pred[2], pred[1], CMP_FLIP[pred[0]])):
                nval = self._extract_nonneg_int(side_b)
                if nval is None:
                    continue
                if (side_a[0] == "call" and side_a[1] in ("SIZEOF", "HIINDEX")
                        and len(side_a[2]) == 1 and side_a[2][0][0] == "*"):
                    t1, t2 = side_a[2][0][1], side_a[2][0][2]
                    for arr, to in ((t1, t2), (t2, t1)):
                        if (arr[0] == "array" and arr[1]
                                and to == ("call", "TYPEOF", (("name", var),))):
                            cnames = [self._extract_type_lit(x) for x in arr[1]]
                            if not all(cnames):
                                continue
                            if eff_op == "=" and nval == 0:
                                return (True, cnames)
                            if (eff_op == ">" and nval == 0) or (eff_op == ">=" and nval == 1):
                                return (False, cnames)
                            if eff_op == "=" and nval == 1:
                                disjoint = all(
                                    not self.graph.subtype(c1, c2)
                                    for i, c1 in enumerate(cnames)
                                    for j, c2 in enumerate(cnames)
                                    if i != j
                                )
                                if disjoint:
                                    return (False, cnames)
        return None

    def _compile_list_query_typeof(self, slot: int, cnames: list[str], invert: bool, eff_op: str, nval: int) -> list[tuple]:
        primary = self.class_id[cnames[0]]
        extra = pack_u16_classes([self.class_id[c] for c in cnames[1:]])
        flags = (6 if invert else 0) + CMP_CODE[eff_op]
        return [ins(OP_LIST_QUERY_TYPE_OF, slot, primary, flags, nval, extra)]

    def _compile_query_cmp(self, ent: str, qnode, eff_op: str, nval: int) -> list[tuple] | None:
        """Compile SIZEOF(QUERY(var <* seq | pred)) <eff_op> nval."""
        var, seq, pred = qnode[1], qnode[2], qnode[3]
        seq_a = self._unwrap_self_attr(ent, seq)

        # 1. Direct list slot on SELF
        if seq_a and seq_a[0] == "slot" and self._is_list_attr(ent, seq_a[2]):
            slot = seq_a[1]
            # SELF :=: var
            if pred[0] == ":=:" and {pred[1], pred[2]} == {("name", "SELF"), ("name", var)}:
                if eff_op == "=" and nval == 0:
                    return [ins(OP_NOT), ins(OP_SLOT_CONTAINS_SELF, slot)]
                if (eff_op == ">" and nval == 0) or (eff_op == ">=" and nval == 1):
                    return [ins(OP_SLOT_CONTAINS_SELF, slot)]
            # ref_slot :=: var  (NoSelfReference in RelAggregates, RelAssignsTo*, RelDeclares, RelNests, RelPositions)
            if pred[0] == ":=:":
                for s1, s2 in ((pred[1], pred[2]), (pred[2], pred[1])):
                    if s2 == ("name", var):
                        ra = self._unwrap_self_attr(ent, s1)
                        if ra and ra[0] == "slot" and self._is_ref_like_attr(ent, ra[2]):
                            if eff_op == "=" and nval == 0:
                                return [ins(OP_NOT), ins(OP_SLOT_CONTAINS_REF, slot, ra[1])]
                            if (eff_op == ">" and nval == 0) or (eff_op == ">=" and nval == 1):
                                return [ins(OP_SLOT_CONTAINS_REF, slot, ra[1])]
            # TYPEOF(var) set membership (positive or inverted, single or multi-class)
            tos = self._extract_var_typeof_set(var, pred)
            if tos is not None:
                return self._compile_list_query_typeof(slot, tos[1], tos[0], eff_op, nval)
            # AND(incl_cls IN TYPEOF(var), NOT(excl_set IN TYPEOF(var))) with '= 0'
            if pred[0] == "AND" and eff_op == "=" and nval == 0:
                for p1, p2 in ((pred[1], pred[2]), (pred[2], pred[1])):
                    t1 = self._extract_var_typeof_set(var, p1)
                    t2 = self._extract_var_typeof_set(var, p2)
                    if t1 is not None and not t1[0] and len(t1[1]) == 1 and t2 is not None and t2[0] and t2[1]:
                        incl = self.class_id[t1[1][0]]
                        excl0 = self.class_id[t2[1][0]]
                        extra = pack_u16_classes([self.class_id[c] for c in t2[1][1:]])
                        return [ins(OP_LIST_QUERY_TYPE_OF_DIFF, slot, incl, excl0, CMP_CODE["="], extra)]
            # var.DIM <> const_dim  OR  var.DIM <> seq[1].DIM
            if pred[0] == "<>":
                for p1, p2 in ((pred[1], pred[2]), (pred[2], pred[1])):
                    if p1 == (".", ("name", var), "DIM"):
                        dconst = self._extract_nonneg_int(p2)
                        if dconst is not None and dconst > 0:
                            return [ins(OP_LIST_QUERY_DIM_NEQ, slot, dconst, CMP_CODE[eff_op], nval, self.dim_table)]
                        if (p2[0] == "." and p2[2] == "DIM"
                                and p2[1][0] == "index" and self._extract_nonneg_int(p2[1][2]) == 1):
                            idx_a = self._unwrap_self_attr(ent, p2[1][1])
                            if idx_a and idx_a[0] == "slot" and idx_a[1] == slot:
                                return [ins(OP_LIST_QUERY_DIM_NEQ, slot, 0, CMP_CODE[eff_op], nval, self.dim_table)]
            # var <cmp> 0 (e.g. IfcDirection.MagnitudeGreaterZero)
            if pred[0] in CMP_CODE:
                for p1, p2, pop in ((pred[1], pred[2], pred[0]), (pred[2], pred[1], CMP_FLIP[pred[0]])):
                    if p1 == ("name", var) and self._extract_nonneg_int(p2) == 0:
                        return [ins(OP_LIST_QUERY_SIGN, slot, SIGN_CODE[pop], CMP_CODE[eff_op], nval)]
            # var.enum_attr = LIT  OR  var.enum_attr <> seq[1].enum_attr
            elem_ent = self._list_elem_entity(ent, seq_a[2])
            if elem_ent and pred[0] in ("=", "<>"):
                for p1, p2 in ((pred[1], pred[2]), (pred[2], pred[1])):
                    if p1[0] == "." and p1[1] == ("name", var) and (elem_ent, p1[2]) in self.slot_map:
                        tslot = self.slot_map[elem_ent, p1[2]]
                        if self._is_enum_attr(elem_ent, p1[2]):
                            elit = self._extract_enum_lit(p2)
                            if elit is not None and pred[0] == "=":
                                return [ins(OP_LIST_QUERY_ENUM, slot, tslot, CMP_CODE[eff_op], nval, elit)]
                            if (pred[0] == "<>" and p2[0] == "." and p2[2] == p1[2]
                                    and p2[1][0] == "index" and self._extract_nonneg_int(p2[1][2]) == 1):
                                idx_a = self._unwrap_self_attr(ent, p2[1][1])
                                if idx_a and idx_a[0] == "slot" and idx_a[1] == slot:
                                    return [ins(OP_LIST_QUERY_ENUM, slot, tslot, CMP_CODE[eff_op], nval, b"")]

        # 2. Inverse attribute filtered by subtype: QUERY(x <* inv | 'SUB' IN TYPEOF(x))
        if seq_a and seq_a[0] == "inv":
            spec = seq_a[1]
            fslot = self._inv_forward_slot(spec)
            if fslot is not None:
                tos = self._extract_var_typeof_set(var, pred)
                if tos is not None and not tos[0] and len(tos[1]) == 1:
                    sub_cls = tos[1][0]
                    if self.graph.subtype(sub_cls, spec.ref_entity):
                        flags = (6 if spec.distinct else 0) + CMP_CODE[eff_op]
                        return [ins(OP_INV_COUNT_CMP, self.class_id[sub_cls], fslot, flags, nval)]

        # 3. Deref list slot: QUERY(x <* slot.list_attr | TYPEOF(x) ...)
        if seq[0] == ".":
            base = self._unwrap_self_attr(ent, seq[1])
            if base and base[0] == "slot":
                t = self._is_entity_attr(ent, base[2])
                if t and (t, seq[2]) in self.slot_map and self._is_list_attr(t, seq[2]):
                    tos = self._extract_var_typeof_set(var, pred)
                    if tos is not None and nval <= 100000:
                        primary = self.class_id[tos[1][0]]
                        extra = pack_u16_classes([self.class_id[c] for c in tos[1][1:]])
                        flags = (6 if tos[0] else 0) + CMP_CODE[eff_op]
                        return [ins(OP_DEREF_LIST_QUERY_TYPE_OF, base[1], self.slot_map[t, seq[2]], primary, flags + 12 * nval, extra)]
            # InvFirst deref list: QUERY(x <* inv[1].list_attr | NOT (TYPEOF(x) in set)) = 0
            if (eff_op == "=" and nval == 0
                    and seq[1][0] == "index" and self._extract_nonneg_int(seq[1][2]) == 1):
                inv = self._unwrap_self_attr(ent, seq[1][1])
                if inv and inv[0] == "inv":
                    fslot = self._inv_forward_slot(inv[1])
                    ref_ent = inv[1].ref_entity
                    if fslot is not None and (ref_ent, seq[2]) in self.slot_map and self._is_list_attr(ref_ent, seq[2]):
                        tos = self._extract_var_typeof_set(var, pred)
                        if tos is not None and tos[0]:
                            primary = self.class_id[tos[1][0]]
                            extra = pack_u16_classes([self.class_id[c] for c in tos[1][1:]])
                            return [ins(
                                OP_INV_FIRST_LIST_QUERY_TYPE_OF,
                                self.class_id[ref_ent],
                                fslot,
                                self.slot_map[ref_ent, seq[2]],
                                primary,
                                extra,
                            )]

        # 4. USEDIN(SELF, 'SCHEMA.OWNER.FIELD') filtered by (SUB IN TYPEOF(x)) AND (TARGET IN TYPEOF(x.tslot))
        if (seq[0] == "call" and seq[1] == "USEDIN" and len(seq[2]) == 2
                and seq[2][0] == ("name", "SELF")
                and seq[2][1][0] == "lit" and isinstance(seq[2][1][1], str)
                and pred[0] == "AND" and nval <= 255):
            role = seq[2][1][1].upper()
            if role.startswith(self.prefix):
                rest = role[len(self.prefix):]
                if "." in rest:
                    owner_ent, field_u = rest.split(".", 1)
                    if owner_ent in self.graph.entities and (owner_ent, field_u) in self.slot_map:
                        fslot = self.slot_map[owner_ent, field_u]
                        for p1, p2 in ((pred[1], pred[2]), (pred[2], pred[1])):
                            t1 = self._extract_var_typeof_set(var, p1)
                            if (t1 is not None and not t1[0] and len(t1[1]) == 1
                                    and self.graph.subtype(t1[1][0], owner_ent)
                                    and p2[0] == "IN"):
                                sub_cls = t1[1][0]
                                target_cls = self._extract_type_lit(p2[1])
                                if (target_cls and p2[2][0] == "call" and p2[2][1] == "TYPEOF"
                                        and len(p2[2][2]) == 1 and p2[2][2][0][0] == "."
                                        and p2[2][2][0][1] == ("name", var)):
                                    tattr = p2[2][2][0][2]
                                    if (sub_cls, tattr) in self.slot_map and self._is_ref_like_attr(sub_cls, tattr):
                                        return [ins(
                                            OP_INV_DEREF_TYPE_OF_COUNT,
                                            self.class_id[sub_cls],
                                            fslot,
                                            self.slot_map[sub_cls, tattr],
                                            self.class_id[target_cls],
                                            bytes([CMP_CODE[eff_op], nval]),
                                        )]
        return None

    def _resolve_base_type(self, declared: str) -> str:
        seen = set()
        t = declared
        while t in self.graph.types and t not in seen:
            seen.add(t)
            t = self.graph.types[t]
        return t

    def _is_entity_attr(self, ent: str, attr_u: str) -> str | None:
        if (ent, attr_u) not in self.attr_type:
            return None
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        return t if t in self.graph.entities else None

    def _is_list_attr(self, ent: str, attr_u: str) -> bool:
        if (ent, attr_u) not in self.attr_type:
            return False
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        return any(t.startswith(k) for k in ("LIST", "SET", "BAG", "ARRAY"))

    def _is_numeric_attr(self, ent: str, attr_u: str) -> bool:
        if (ent, attr_u) not in self.attr_type:
            return False
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        return t in ("REAL", "NUMBER", "INTEGER")

    def _is_string_attr(self, ent: str, attr_u: str) -> bool:
        if (ent, attr_u) not in self.attr_type:
            return False
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        return t.startswith("STRING")

    def _is_enum_attr(self, ent: str, attr_u: str) -> bool:
        if (ent, attr_u) not in self.attr_type:
            return False
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        return t.startswith("ENUMERATION")

    def _is_boolean_attr(self, ent: str, attr_u: str) -> bool:
        if (ent, attr_u) not in self.attr_type:
            return False
        t = self._resolve_base_type(self.attr_type[ent, attr_u])
        return t == "BOOLEAN"

    def _unwrap_self_attr(self, ent: str, node):
        """Return ('slot', idx, attr_u) or ('inv', spec) or None."""
        if node[0] == "name":
            nm = node[1]
            # Make sure a derived attribute on ent, an ancestor, or a subtype doesn't shadow it
            if (ent, nm) in self.subtype_derived:
                return None
            cur = ent
            while cur:
                if (cur, nm) in self.derived:
                    return None
                cur = self.graph.entities[cur]["parent"]
            if (ent, nm) in self.slot_map:
                return ("slot", self.slot_map[ent, nm], nm)
            if (ent, nm) in self.inv_map:
                return ("inv", self.inv_map[ent, nm])
            return None
        if node[0] == ".":
            lhs, rhs = node[1], node[2]
            if lhs == ("name", "SELF"):
                return self._unwrap_self_attr(ent, ("name", rhs))
            if lhs[0] == "\\" and lhs[1] == ("name", "SELF"):
                cast_ent = lhs[2]
                if self.graph.subtype(ent, cast_ent):
                    return self._unwrap_self_attr(ent, ("name", rhs))
        return None

    def _extract_enum_lit(self, node) -> bytes | None:
        if node[0] == "." and node[1][0] == "name" and node[1][1] in self.enums:
            if node[2] in self.enums[node[1][1]]:
                return ("." + node[2] + ".").encode("ascii")
        if node[0] == "name" and node[1] in self.all_enum_vals:
            return ("." + node[1] + ".").encode("ascii")
        return None

    def _extract_type_lit(self, node) -> str | None:
        if node[0] == "lit" and isinstance(node[1], str):
            u = node[1].upper()
            if u.startswith(self.prefix):
                cname = u[len(self.prefix):]
                if cname in self.graph.entities:
                    return cname
        return None

    def _extract_nonneg_int(self, node) -> int | None:
        if node[0] == "lit" and not isinstance(node[1], str) and node[1] is not None:
            val = node[1]
            if val == int(val) and 0 <= int(val) <= 0xFFFFFFFF:
                return int(val)
        return None

    def _inv_forward_slot(self, spec) -> int | None:
        if spec.kind not in ("SET", "BAG"):
            return None
        ref_ent = spec.ref_entity
        for_u = spec.for_attr_upper
        if (ref_ent, for_u) not in self.slot_map:
            return None
        return self.slot_map[ref_ent, for_u]

    def _compile_typeof_target(self, ent: str, arg, target_cls: str) -> list[tuple] | None:
        tcid = self.class_id[target_cls]
        if arg == ("name", "SELF"):
            return [ins(OP_SELF_TYPE_OF, tcid)]
        a = self._unwrap_self_attr(ent, arg)
        if a and a[0] == "slot":
            t = self._resolve_base_type(self.attr_type[ent, a[2]])
            if t in self.graph.entities or t.startswith("SELECT"):
                return [ins(OP_TYPE_OF, a[1], tcid)]
        if arg[0] == ".":
            base = self._unwrap_self_attr(ent, arg[1])
            if base and base[0] == "slot":
                t = self._is_entity_attr(ent, base[2])
                if t and (t, arg[2]) in self.slot_map:
                    ft = self._resolve_base_type(self.attr_type[t, arg[2]])
                    if ft in self.graph.entities or ft.startswith("SELECT"):
                        return [ins(OP_DEREF_TYPE_OF, base[1], self.slot_map[t, arg[2]], tcid)]
            if arg[1][0] == "index" and self._extract_nonneg_int(arg[1][2]) == 1:
                inv = self._unwrap_self_attr(ent, arg[1][1])
                if inv and inv[0] == "inv":
                    fslot = self._inv_forward_slot(inv[1])
                    ref_ent = inv[1].ref_entity
                    if fslot is not None and (ref_ent, arg[2]) in self.slot_map:
                        ft = self._resolve_base_type(self.attr_type[ref_ent, arg[2]])
                        if ft in self.graph.entities or ft.startswith("SELECT"):
                            return [ins(
                                OP_INV_FIRST_DEREF_TYPE_OF,
                                self.class_id[ref_ent],
                                fslot,
                                self.slot_map[ref_ent, arg[2]],
                                tcid,
                            )]
        if arg[0] == "index" and self._extract_nonneg_int(arg[2]) == 1:
            inv = self._unwrap_self_attr(ent, arg[1])
            if inv and inv[0] == "inv":
                fslot = self._inv_forward_slot(inv[1])
                if fslot is not None:
                    return [ins(OP_INV_FIRST_TYPE_OF, self.class_id[inv[1].ref_entity], fslot, tcid)]
        return None

    def _deref_owner(self, ent: str, base_slot: int, base_attr: str, target_attr: str, narrowed: dict[int, str] | None) -> str | None:
        t = self._is_entity_attr(ent, base_attr)
        if t and (t, target_attr) in self.slot_map:
            return t
        if narrowed and base_slot in narrowed:
            nt = narrowed[base_slot]
            if (nt, target_attr) in self.slot_map:
                return nt
        return None

    def _extract_slot_typeof_guard(self, ent: str, tree) -> tuple[bool, int, str] | None:
        """If tree is `('T' IN TYPEOF(slot))` or `NOT ('T' IN TYPEOF(slot))`, return (negated, slot, T)."""
        if tree[0] == "unary" and tree[1] == "NOT":
            sub = self._extract_slot_typeof_guard(ent, tree[2])
            return (not sub[0], sub[1], sub[2]) if sub is not None else None
        if tree[0] == "IN":
            cn = self._extract_type_lit(tree[1])
            if cn and tree[2][0] == "call" and tree[2][1] == "TYPEOF" and len(tree[2][2]) == 1:
                a = self._unwrap_self_attr(ent, tree[2][2][0])
                if a and a[0] == "slot" and self._is_ref_like_attr(ent, a[2]):
                    return (False, a[1], cn)
        return None

    def _compile_nvl_zero(self, ent: str, expr, eff_op: str) -> list[tuple] | None:
        """Compile derived NVL chains compared against 0 (e.g. Scl, Scl2, Scl3 > 0)."""
        if expr[0] == "lit" and not isinstance(expr[1], str) and expr[1] is not None:
            v = Fraction(expr[1])
            ok = {">": v > 0, ">=": v >= 0, "<": v < 0, "=": v == 0, "<=": v <= 0, "<>": v != 0}[eff_op]
            return [ins(OP_CONST, 1 if ok else 0)]
        a = self._unwrap_self_attr(ent, expr)
        if a and a[0] == "slot" and self._is_numeric_attr(ent, a[2]):
            return [ins(OP_SIGN_CHECK, a[1], SIGN_CODE[eff_op])]
        # Look up derived attribute (direct name or SELF\Super.Attr)
        dname = None
        if expr[0] == "name":
            dname = expr[1]
        elif (expr[0] == "." and (expr[1] == ("name", "SELF")
              or (expr[1][0] == "\\" and expr[1][1] == ("name", "SELF")
                  and self.graph.subtype(ent, expr[1][2])))):
            dname = expr[2]
        if dname is not None:
            cur = ent
            while cur:
                if (cur, dname) in self.derived:
                    dt = self.derived[cur, dname]
                    if dt[:2] == ("call", "NVL") and len(dt[2]) == 2:
                        first_a = self._unwrap_self_attr(ent, dt[2][0])
                        if first_a and first_a[0] == "slot" and self._is_numeric_attr(ent, first_a[2]):
                            fb = self._compile_nvl_zero(ent, dt[2][1], eff_op)
                            if fb is not None:
                                if fb == [ins(OP_CONST, 1)]:
                                    return [
                                        ins(OP_OR),
                                        ins(OP_NOT), ins(OP_EXISTS, first_a[1]),
                                        ins(OP_SIGN_CHECK, first_a[1], SIGN_CODE[eff_op]),
                                    ]
                                return [
                                    ins(OP_OR),
                                    ins(OP_AND), ins(OP_EXISTS, first_a[1]), ins(OP_SIGN_CHECK, first_a[1], SIGN_CODE[eff_op]),
                                    ins(OP_AND), ins(OP_NOT), ins(OP_EXISTS, first_a[1]),
                                ] + fb
                    break
                cur = self.graph.entities[cur]["parent"]
        return None

    def compile_expr(self, ent: str, tree, narrowed: dict[int, str] | None = None) -> list[tuple] | None:
        prog = self._compile_leaf(ent, tree, narrowed)
        return prog if prog is not None else self._compile_deep(ent, tree)

    def _compile_leaf(self, ent: str, tree, narrowed: dict[int, str] | None = None) -> list[tuple] | None:
        """Single-instruction forms (Ops 0..39) and the connectives over compile_expr."""
        op = tree[0]
        if op == "unsupported":
            return None
        if op == "name":
            if tree[1] == "TRUE":
                return [ins(OP_CONST, 1)]
            if tree[1] == "FALSE":
                return [ins(OP_CONST, 0)]
            if tree[1] == "UNKNOWN":
                return [ins(OP_CONST, 2)]
            a = self._unwrap_self_attr(ent, tree)
            if a and a[0] == "slot" and self._is_boolean_attr(ent, a[2]):
                return [ins(OP_ENUM_EQ, a[1], 0, 0, 0, b".T.")]
            return None
        if op == ".":
            base = self._unwrap_self_attr(ent, tree[1])
            if base and base[0] == "slot":
                t = self._deref_owner(ent, base[1], base[2], tree[2], narrowed)
                if t and self._is_boolean_attr(t, tree[2]):
                    return [ins(OP_DEREF_ENUM_EQ, base[1], self.slot_map[t, tree[2]], 0, 0, b".T.")]
            return None
        if op == "unary":
            if tree[1] == "NOT":
                sub = self.compile_expr(ent, tree[2], narrowed)
                return [ins(OP_NOT)] + sub if sub is not None else None
            return None
        if op in ("AND", "OR", "XOR"):
            narrow_r = dict(narrowed) if narrowed else {}
            narrow_l = dict(narrowed) if narrowed else {}
            if op == "OR":
                g = self._extract_slot_typeof_guard(ent, tree[1])
                if g and g[0]:
                    narrow_r[g[1]] = g[2]
                g2 = self._extract_slot_typeof_guard(ent, tree[2])
                if g2 and g2[0]:
                    narrow_l[g2[1]] = g2[2]
            elif op == "AND":
                g = self._extract_slot_typeof_guard(ent, tree[1])
                if g and not g[0]:
                    narrow_r[g[1]] = g[2]
                g2 = self._extract_slot_typeof_guard(ent, tree[2])
                if g2 and not g2[0]:
                    narrow_l[g2[1]] = g2[2]
            left = self.compile_expr(ent, tree[1], narrow_l or None)
            if left is None:
                return None
            right = self.compile_expr(ent, tree[2], narrow_r or None)
            if right is None:
                return None
            code = {"AND": OP_AND, "OR": OP_OR, "XOR": OP_XOR}[op]
            return [ins(code)] + left + right
        if op == "call":
            fn, args = tree[1], tree[2]
            if fn == "EXISTS" and len(args) == 1:
                arg = args[0]
                a = self._unwrap_self_attr(ent, arg)
                if a and a[0] == "slot":
                    return [ins(OP_EXISTS, a[1])]
                if arg[0] == ".":
                    base = self._unwrap_self_attr(ent, arg[1])
                    if base and base[0] == "slot":
                        t = self._deref_owner(ent, base[1], base[2], arg[2], narrowed)
                        if t:
                            return [ins(OP_DEREF_EXISTS, base[1], self.slot_map[t, arg[2]])]
                if arg[0] == "index" and self._extract_nonneg_int(arg[2]) == 1:
                    inv = self._unwrap_self_attr(ent, arg[1])
                    if inv and inv[0] == "inv":
                        fslot = self._inv_forward_slot(inv[1])
                        if fslot is not None:
                            flags = (6 if inv[1].distinct else 0) + CMP_CODE[">="]
                            return [ins(OP_INV_COUNT_CMP, self.class_id[inv[1].ref_entity], fslot, flags, 1)]
            return None
        if op == "IN":
            lhs, rhs = tree[1], tree[2]
            cname = self._extract_type_lit(lhs)
            if cname and rhs[0] == "call" and rhs[1] == "TYPEOF" and len(rhs[2]) == 1:
                return self._compile_typeof_target(ent, rhs[2][0], cname)
            # String attribute IN ['a', 'b', ...] -> OR(StrEq, ...)
            if rhs[0] == "array" and rhs[1]:
                a = self._unwrap_self_attr(ent, lhs)
                if a and a[0] == "slot" and self._is_string_attr(ent, a[2]):
                    parts = []
                    ok = True
                    for item in rhs[1]:
                        if item[0] == "lit" and isinstance(item[1], str):
                            try:
                                enc = ("'" + item[1].replace("'", "''") + "'").encode("ascii")
                            except UnicodeEncodeError:
                                ok = False
                                break
                            parts.append([ins(OP_STR_EQ, a[1], 0, 0, 0, enc)])
                        else:
                            ok = False
                            break
                    if ok and parts:
                        prog = parts[0]
                        for nxt in parts[1:]:
                            prog = [ins(OP_OR)] + prog + nxt
                        return prog
            return None
        if op in ("=", "<>", ">=", ">", "<=", "<", ":=:", ":<>:"):
            lhs, rhs = tree[1], tree[2]
            # Enum equality/inequality, Boolean equality/inequality, String equality, BLENGTH MOD
            if op in ("=", "<>"):
                for side_a, side_b in ((lhs, rhs), (rhs, lhs)):
                    lit = self._extract_enum_lit(side_b)
                    if lit is not None:
                        a = self._unwrap_self_attr(ent, side_a)
                        if a and a[0] == "slot" and self._is_enum_attr(ent, a[2]):
                            base_prog = [ins(OP_ENUM_EQ, a[1], 0, 0, 0, lit)]
                            return base_prog if op == "=" else [ins(OP_NOT)] + base_prog
                        if side_a[0] == ".":
                            base = self._unwrap_self_attr(ent, side_a[1])
                            if base and base[0] == "slot":
                                t = self._deref_owner(ent, base[1], base[2], side_a[2], narrowed)
                                if t and self._is_enum_attr(t, side_a[2]):
                                    base_prog = [ins(OP_DEREF_ENUM_EQ, base[1], self.slot_map[t, side_a[2]], 0, 0, lit)]
                                    return base_prog if op == "=" else [ins(OP_NOT)] + base_prog
                    # Enum slot compared with deref enum slot (IfcDerivedProfileDef.InvariantProfileType)
                    if side_b[0] == ".":
                        a = self._unwrap_self_attr(ent, side_a)
                        base = self._unwrap_self_attr(ent, side_b[1])
                        if a and a[0] == "slot" and self._is_enum_attr(ent, a[2]) and base and base[0] == "slot":
                            t = self._deref_owner(ent, base[1], base[2], side_b[2], narrowed)
                            if t and self._is_enum_attr(t, side_b[2]):
                                base_prog = [ins(OP_SLOT_ENUM_EQ_DEREF, a[1], base[1], self.slot_map[t, side_b[2]])]
                                return base_prog if op == "=" else [ins(OP_NOT)] + base_prog
                    # Boolean comparison with TRUE / FALSE
                    if side_b in (("name", "TRUE"), ("name", "FALSE")):
                        a = self._unwrap_self_attr(ent, side_a)
                        if a and a[0] == "slot" and self._is_boolean_attr(ent, a[2]):
                            lit_b = b".T." if side_b[1] == "TRUE" else b".F."
                            base_prog = [ins(OP_ENUM_EQ, a[1], 0, 0, 0, lit_b)]
                            return base_prog if op == "=" else [ins(OP_NOT)] + base_prog
                    # String literal comparison
                    if side_b[0] == "lit" and isinstance(side_b[1], str):
                        a = self._unwrap_self_attr(ent, side_a)
                        if a and a[0] == "slot" and self._is_string_attr(ent, a[2]):
                            if side_b[1] == "":
                                base_prog = [ins(OP_STR_NON_EMPTY, a[1])]
                                return [ins(OP_NOT)] + base_prog if op == "=" else base_prog
                            try:
                                encoded = ("'" + side_b[1].replace("'", "''") + "'").encode("ascii")
                            except UnicodeEncodeError:
                                encoded = None
                            if encoded is not None:
                                base_prog = [ins(OP_STR_EQ, a[1], 0, 0, 0, encoded)]
                                return base_prog if op == "=" else [ins(OP_NOT)] + base_prog
                    # MOD(BLENGTH(slot), div) = rem
                    if side_a[0] == "MOD" and side_a[1][0] == "call" and side_a[1][1] == "BLENGTH" and len(side_a[1][2]) == 1:
                        div = self._extract_nonneg_int(side_a[2])
                        rem = self._extract_nonneg_int(side_b)
                        ba = self._unwrap_self_attr(ent, side_a[1][2][0])
                        if ba and ba[0] == "slot" and self._is_binary_attr(ent, ba[2]) and div and div > 0 and rem is not None and rem < div:
                            base_prog = [ins(OP_BLENGTH_MOD, ba[1], div, rem)]
                            return base_prog if op == "=" else [ins(OP_NOT)] + base_prog
                    # SIZEOF(QUERY(x <* slot | TYPEOF(x) in set)) = SIZEOF(slot)
                    if (side_a[0] == "call" and side_a[1] in ("SIZEOF", "HIINDEX") and len(side_a[2]) == 1
                            and side_a[2][0][0] == "query"):
                        lb = self._extract_list_len_slot(ent, side_b)
                        qnode = side_a[2][0]
                        seq_a = self._unwrap_self_attr(ent, qnode[2])
                        if lb is not None and lb[1] == 0 and seq_a and seq_a[0] == "slot" and seq_a[1] == lb[0]:
                            tos = self._extract_var_typeof_set(qnode[1], qnode[3])
                            if tos is not None:
                                # count(pred) == len <=> count(not pred) == 0
                                eff = "=" if op == "=" else "<>"
                                return self._compile_list_query_typeof(seq_a[1], tos[1], not tos[0], eff, 0)
                    # Boolean slot = logical_expr (e.g. VSENSE = (V2 > V1))
                    a = self._unwrap_self_attr(ent, side_a)
                    if a and a[0] == "slot" and self._is_boolean_attr(ent, a[2]):
                        rb = self.compile_expr(ent, side_b, narrowed)
                        if rb is not None:
                            lb_p = [ins(OP_ENUM_EQ, a[1], 0, 0, 0, b".T.")]
                            return ([ins(OP_NOT), ins(OP_XOR)] + lb_p + rb) if op == "=" else ([ins(OP_XOR)] + lb_p + rb)
                # slot1.DIM = slot2.DIM
                d1 = self._extract_dim_slot(ent, lhs)
                d2 = self._extract_dim_slot(ent, rhs)
                if d1 is not None and d2 is not None:
                    base_prog = [ins(OP_DEREF_DIM_EQ_SLOT, d1, d2, 0, 0, self.dim_table)]
                    return base_prog if op == "=" else [ins(OP_NOT)] + base_prog

            # Instance reference identity :=: / :<>:
            if op in (":=:", ":<>:"):
                a1 = self._unwrap_self_attr(ent, lhs)
                a2 = self._unwrap_self_attr(ent, rhs)
                if (a1 and a1[0] == "slot" and a2 and a2[0] == "slot"
                        and self._is_ref_like_attr(ent, a1[2]) and self._is_ref_like_attr(ent, a2[2])):
                    base_prog = [ins(OP_REF_EQ, a1[1], a2[1])]
                    return base_prog if op == ":=:" else [ins(OP_NOT)] + base_prog

            # Ordered / equality comparisons
            if op in CMP_CODE:
                # 1. Exact linear decimal comparison (1, 2, or 3 slots)
                lin = self._compile_linear_cmp(ent, lhs, rhs, op)
                if lin is not None:
                    return lin

                # 2. List length comparison between two slots: SIZEOF(a) <op> SIZEOF(b) [+ offset]
                la = self._extract_list_len_slot(ent, lhs)
                lb = self._extract_list_len_slot(ent, rhs)
                if la is not None and lb is not None:
                    if la[1] == 0:
                        return [ins(OP_LIST_LEN_CMP_SLOT, la[0], lb[0], CMP_CODE[op], lb[1])]
                    if lb[1] == 0:
                        return [ins(OP_LIST_LEN_CMP_SLOT, lb[0], la[0], CMP_CODE[CMP_FLIP[op]], la[1])]

                for side_a, side_b, eff_op in ((lhs, rhs, op), (rhs, lhs, CMP_FLIP[op])):
                    nval = self._extract_nonneg_int(side_b)
                    if nval is None:
                        continue
                    # Direct sign check against 0 (including chained NVL derived attrs & list element index)
                    if nval == 0:
                        nv = self._compile_nvl_zero(ent, side_a, eff_op)
                        if nv is not None:
                            return nv
                        if side_a[0] == "index":
                            idx1 = self._extract_nonneg_int(side_a[2])
                            ia = self._unwrap_self_attr(ent, side_a[1])
                            if ia and ia[0] == "slot" and self._is_list_attr(ent, ia[2]) and idx1 is not None and idx1 >= 1:
                                return [ins(OP_LIST_ELEM_SIGN, ia[1], idx1 - 1, SIGN_CODE[eff_op])]
                    # slot.DIM <op> nval
                    ds = self._extract_dim_slot(ent, side_a)
                    if ds is not None:
                        return [ins(OP_DEREF_DIM_CMP, ds, CMP_CODE[eff_op], nval, 0, self.dim_table)]
                    # SIZEOF(...) or HIINDEX(...) compared with non-negative int
                    if side_a[0] == "call" and side_a[1] in ("SIZEOF", "HIINDEX") and len(side_a[2]) == 1:
                        arg = side_a[2][0]
                        a = self._unwrap_self_attr(ent, arg)
                        if a and a[0] == "slot" and self._is_list_attr(ent, a[2]):
                            return [ins(OP_LIST_LEN_CMP, a[1], CMP_CODE[eff_op], nval)]
                        if a and a[0] == "inv":
                            fslot = self._inv_forward_slot(a[1])
                            if fslot is not None:
                                flags = (6 if a[1].distinct else 0) + CMP_CODE[eff_op]
                                return [ins(OP_INV_COUNT_CMP, self.class_id[a[1].ref_entity], fslot, flags, nval)]
                        # HIINDEX(slot.list_attr) <op> nval
                        if arg[0] == ".":
                            base = self._unwrap_self_attr(ent, arg[1])
                            if base and base[0] == "slot":
                                t = self._deref_owner(ent, base[1], base[2], arg[2], narrowed)
                                if t and self._is_list_attr(t, arg[2]):
                                    return [ins(OP_DEREF_LIST_LEN_CMP, base[1], self.slot_map[t, arg[2]], CMP_CODE[eff_op], nval)]
                        # SIZEOF(QUERY(...)) <op> nval
                        if arg[0] == "query":
                            qprog = self._compile_query_cmp(ent, arg, eff_op, nval)
                            if qprog is not None:
                                return qprog
                        # SIZEOF([types] * TYPEOF(x)) = 1 / >= 1 / > 0 / = 0
                        if arg[0] == "*" and ((eff_op == "=" and nval in (0, 1))
                                              or (eff_op == ">" and nval == 0)
                                              or (eff_op == ">=" and nval == 1)):
                            t1, t2 = arg[1], arg[2]
                            for arr, to in ((t1, t2), (t2, t1)):
                                if arr[0] == "array" and arr[1] and to[0] == "call" and to[1] == "TYPEOF" and len(to[2]) == 1:
                                    cnames = [self._extract_type_lit(x) for x in arr[1]]
                                    if all(cnames):
                                        if eff_op == "=" and nval == 1:
                                            disjoint = all(
                                                not self.graph.subtype(c1, c2)
                                                for i, c1 in enumerate(cnames)
                                                for j, c2 in enumerate(cnames)
                                                if i != j
                                            )
                                            if not disjoint:
                                                continue
                                        parts = [self._compile_typeof_target(ent, to[2][0], cn) for cn in cnames]
                                        if all(p is not None for p in parts):
                                            prog = parts[0]
                                            for nxt in parts[1:]:
                                                prog = [ins(OP_OR)] + prog + nxt
                                            if eff_op == "=" and nval == 0:
                                                prog = [ins(OP_NOT)] + prog
                                            return prog
            return None
        return None

    # ------------------------------------------------------------------
    # Rules that need Ops 40..61: paths over several rows, nested queries,
    # and the schema functions that the WHERE clauses call.
    # ------------------------------------------------------------------

    # A type name that a pinned schema misspells inside a disjunction. No value has this type,
    # so the test is FALSE.
    UNDEFINED_TYPES = {"IFCSWEPTDISCSOLID"}
    # Rows that the compiler follows through a recursive attribute before it answers UNKNOWN.
    UNROLL = 4

    def _slot(self, ent: str, name: str) -> int:
        return self.slot_map[ent, name]

    def _isa(self, *names: str) -> list[tuple]:
        return any_of(*([ins(OP_SELF_TYPE_OF, self.class_id[n])] for n in names))

    def _norm(self, tree):
        """SELF.X -> X, and flatten QUERY(v <* QUERY(w <* s | p) | q) into one query."""
        if not isinstance(tree, tuple):
            return tree
        if tree and tree[0] == "lit":
            return tree
        tree = tuple(self._norm(t) for t in tree)
        if len(tree) == 3 and tree[0] == "." and tree[1] == SELF:
            return ("name", tree[2])
        if tree and tree[0] == "query" and tree[2][0] == "query":
            _, v, (_, w, seq, p), q = tree
            return ("query", v, seq, ("AND", self._subst(p, ("name", w), ("name", v)), q))
        return tree

    @classmethod
    def _subst(cls, tree, old, new):
        if tree == old:
            return new
        if not isinstance(tree, tuple) or (tree and tree[0] == "lit"):
            return tree
        return tuple(cls._subst(t, old, new) for t in tree)

    def _free_names(self, tree, bound=frozenset()) -> set[str]:
        """Attribute names that tree reads from the evaluated row, and SELF."""
        op = tree[0]
        if op == "name":
            nm = tree[1]
            constant = nm in ("TRUE", "FALSE", "UNKNOWN") or nm in self.all_enum_vals or nm in self.enums
            return set() if nm in bound or constant else {nm}
        if op == "lit":
            return set()
        if op == "query":
            return self._free_names(tree[2], bound) | self._free_names(tree[3], bound | {tree[1]})
        if op in ("call", "array"):
            return set().union(*(self._free_names(t, bound) for t in tree[-1]))
        if op in (".", "\\"):
            return self._free_names(tree[1], bound)
        return set().union(*(self._free_names(t, bound) for t in tree[1:] if isinstance(t, tuple)))

    def _derived_tree(self, ent: str, name: str):
        """The DERIVE expression of name on ent when no subtype replaces it."""
        if (ent, name) in self.subtype_derived:
            return None
        cur = ent
        while cur:
            if (cur, name) in self.derived:
                return self._norm(self.derived[cur, name])
            cur = self.graph.entities[cur]["parent"]
        return None

    def _own_casts(self, ent: str, tree):
        """SELF\\Super.X -> X on a row of ent."""
        if not isinstance(tree, tuple) or (tree and tree[0] == "lit"):
            return tree
        if (len(tree) == 3 and tree[0] == "." and isinstance(tree[1], tuple) and tree[1][:2] == ("\\", SELF)
                and self.graph.subtype(ent, tree[1][2])):
            return ("name", tree[2])
        return tuple(self._own_casts(ent, t) for t in tree)

    def _inline(self, ent: str, tree):
        """Replace derived attributes of the evaluated row by their expressions."""
        tree = self._own_casts(ent, tree)
        for _ in range(4):
            for nm in sorted(self._free_names(tree) - {"SELF"}):
                if (ent, nm) not in self.slot_map and (ent, nm) not in self.inv_map:
                    expr = self._derived_tree(ent, nm)
                    if expr is not None and expr[0] != "unsupported":
                        tree = self._norm(self._subst(tree, ("name", nm), expr))
        return tree

    def _absent(self, tree):
        """Value of an atomic predicate when the row SELF is indeterminate ('?')."""
        op = tree[0]
        if op == "lit":
            return tree[1]
        if op == "array":
            return "types"
        if op == "call" and tree[1] == "EXISTS":
            return False
        if op == "call" and tree[1] == "TYPEOF":
            return frozenset()
        if op == "call" and tree[1] == "SIZEOF" and tree[2][0][0] == "*":
            parts = [self._absent(t) for t in tree[2][0][1:]]
            return 0 if frozenset() in parts else None
        if op == "IN":
            return False if self._absent(tree[2]) == frozenset() else None
        if op == "unary" and tree[1] == "NOT":
            v = self._absent(tree[2])
            return None if v is None else not v
        if op in CMP_CODE:
            a, b = self._absent(tree[1]), self._absent(tree[2])
            if isinstance(a, (int, Fraction)) and isinstance(b, (int, Fraction)):
                return {"=": a == b, "<>": a != b, ">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]
        return None

    @staticmethod
    def _guarded(guard, prog, default):
        """prog when guard is TRUE, and the constant default otherwise."""
        if default is None:
            return if_(guard, prog, UNKNOWN)
        return all_of(guard, prog) if default is False else any_of(not_(guard), prog)

    def _scope(self, declared: str):
        """The entity that a declared type names, or the tuple of entities of a SELECT."""
        t = self._resolve_base_type(declared)
        if t in self.graph.entities:
            return t
        if not t.startswith("SELECT"):
            return None
        found, todo = [], list(self.graph.choices(t))
        while todo:
            sub_scope = self._scope(todo.pop())
            if sub_scope is None:
                return None
            found += [sub_scope] if isinstance(sub_scope, str) else sub_scope
        return tuple(sorted(set(found)))

    def _within(self, ent: str, scope) -> bool:
        return any(self.graph.subtype(ent, s) for s in ((scope,) if isinstance(scope, str) else scope))

    def _row_step(self, ent: str, node):
        """An expression that denotes one row next to ent: (sel, slot, entity, casts)."""
        if node[0] == "\\" and node[1] != SELF:
            inner = self._row_step(ent, node[1])
            return inner and inner[:3] + (inner[3] + (node[2],),)
        a = self._unwrap_self_attr(ent, node)
        if a and a[0] == "slot":
            target = self._scope(self.attr_type[ent, a[2]])
            return (ROW, a[1], target, ()) if target else None
        if node[0] == "index":
            a = self._unwrap_self_attr(ent, node[1])
            if a and a[0] == "slot" and self._is_list_attr(ent, a[2]):
                target = self._elem_entity(ent, node[1])
                if target and self._extract_nonneg_int(node[2]) == 1:
                    return (FIRST, a[1], target, ())
                if target and node[2] == ("call", "SIZEOF", (node[1],)):
                    return (LAST, a[1], target, ())
        return None

    def _first_row(self, ent: str, tree, bound=frozenset()):
        """Innermost subexpression of tree that denotes a neighbouring row."""
        if not isinstance(tree, tuple) or not tree or tree[0] in ("lit", "name"):
            return None
        if tree[0] in (".", "\\"):
            inner = self._first_row(ent, tree[1], bound)
            if inner is not None:
                return inner
            if tree[0] == "." and self._row_step(ent, tree[1]):
                return tree[1]
            return None
        for t in tree[1:]:
            for x in ((t,) if t and isinstance(t[0], str) else t) if isinstance(t, tuple) else ():
                hit = self._first_row(ent, x, bound)
                if hit is not None:
                    return hit
        return None

    def _compile_in_row(self, ent, tree) -> list[tuple] | None:
        """Compile tree for a row of ent, when it may read an attribute that only subtypes declare."""
        names = sorted(self._free_names(tree) - {"SELF"})
        if isinstance(ent, str) or not names:
            prog = self.compile_expr(ent if isinstance(ent, str) else ent[0], tree)
            if prog is not None:
                return prog
        for nm in names:
            if isinstance(ent, str) and ((ent, nm) in self.slot_map or (ent, nm) in self.inv_map
                                         or self._derived_tree(ent, nm)):
                continue
            owners = [e for e in self.entity_names if self._within(e, ent) and (e, nm) in self.slot_map]
            tops = [e for e in owners if not any(o != e and self.graph.subtype(e, o) for o in owners)]
            default = self._absent(self._subst(tree, ("name", nm), (".", SELF, nm)))
            prog = {None: UNKNOWN, False: FALSE, True: TRUE}[default]
            for top in reversed(tops):
                part = self.compile_expr(top, tree)
                if part is None:
                    return None
                prog = if_(self._isa(top), part, prog)
            return prog if tops else None
        return None

    def _compile_path(self, ent: str, tree) -> list[tuple] | None:
        """An atomic predicate about one neighbouring row: run it there."""
        base = self._first_row(ent, tree)
        if base is None:
            return None
        sel, slot, target, casts = self._row_step(ent, base)
        moved = self._norm(self._subst(tree, base, ("name", "%ROW")))
        if self._free_names(moved) != {"%ROW"}:
            return None
        moved = self._norm(self._subst(moved, ("name", "%ROW"), SELF))
        default = self._absent(moved)
        scope = target
        for cast in casts:
            if not (isinstance(scope, str) and self.graph.subtype(scope, cast)):
                if not self._within(cast, scope):
                    return None
                scope = cast
        prog = self._compile_in_row(scope, moved)
        if prog is None:
            return None
        if scope != target:
            prog = self._guarded(self._isa(scope), prog, default)
        prog = sub(slot, sel, prog)
        if default is None:
            return prog
        guard = [ins(OP_EXISTS, slot)]
        if sel != ROW:
            guard = all_of(guard, [ins(OP_LIST_LEN_CMP, slot, CMP_CODE[">"], 0)])
        return self._guarded(guard, prog, default)

    def _compile_deep(self, ent: str, tree) -> list[tuple] | None:
        tree = self._norm(tree)
        op = tree[0]
        if op == "AND":
            return self._compile_same_shape(ent, tree)
        if op in ("OR", "XOR", "lit", "array", "query", "unsupported") or (op == "unary" and tree[1] == "NOT"):
            return None
        inlined = self._inline(ent, tree)
        if inlined != tree:
            special = self._compile_atom(ent, tree)
            return special if special is not None else self.compile_expr(ent, inlined)
        prog = self._compile_atom(ent, tree)
        return prog if prog is not None else self._compile_path(ent, tree)

    def _compile_same_shape(self, ent: str, tree) -> list[tuple] | None:
        """SIZEOF(a) = SIZEOF(b) AND SIZEOF(a[1]) = SIZEOF(b[1])"""
        def sizes(node):
            if node[0] == "=" and node[1][:2] == node[2][:2] == ("call", "SIZEOF"):
                return node[1][2][0], node[2][2][0]

        outer, inner = sizes(tree[1]), sizes(tree[2])
        if outer and inner == tuple(("index", x, ("lit", 1)) for x in outer):
            slots = [self._list_slot(ent, x) for x in outer]
            if None not in slots:
                return [ins(OP_NESTED_LIST_CHECK, *slots, 0)]
        return None

    def _slot_of(self, ent: str, node, kind=None) -> int | None:
        a = self._unwrap_self_attr(ent, node)
        return a[1] if a and a[0] == "slot" and (kind is None or kind(ent, a[2])) else None

    def _list_slot(self, ent: str, node) -> int | None:
        return self._slot_of(ent, node, self._is_list_attr)

    def _compile_atom(self, ent: str, tree) -> list[tuple] | None:
        op = tree[0]
        if op == "call":
            method = getattr(self, "_fn_" + tree[1].lower(), None)
            return method(ent, tree[2]) if method else None
        if op == "IN":
            return self._compile_type_membership(ent, tree)
        if op in ("=", "<>", ">=", ">", "<=", "<", ":=:", ":<>:"):
            for lhs, rhs, eff in ((tree[1], tree[2], op), (tree[2], tree[1], CMP_FLIP.get(op, op))):
                prog = self._compile_relation(ent, lhs, rhs, eff)
                if prog is not None:
                    return prog
        return None

    # ---- TYPEOF ----

    def _compile_type_membership(self, ent: str, tree) -> list[tuple] | None:
        """'T' IN TYPEOF(slot) for a defined type, a SELECT type, or an undefined name."""
        lit, rhs = tree[1], tree[2]
        if not (lit[0] == "lit" and isinstance(lit[1], str) and lit[1].upper().startswith(self.prefix)):
            return None
        if rhs[:2] != ("call", "TYPEOF"):
            return None
        name, arg = lit[1].upper()[len(self.prefix):], rhs[2][0]
        if name in self.UNDEFINED_TYPES:
            assert name not in self.graph.types and name not in self.graph.entities
            return FALSE
        expr = self.graph.types.get(name)
        if expr is None:
            return None
        if expr.startswith("SELECT"):
            # ISO 10303-11, 15.25: TYPEOF also names the SELECT types that hold the instance.
            members = sorted(self.graph.choices(expr))
            if not all(m in self.graph.entities for m in members):
                return None
            parts = [self._compile_typeof_target(ent, arg, m) for m in members]
            return any_of(*parts) if all(parts) else None
        slot = self._slot_of(ent, arg)
        if slot is None:
            return None
        # A typed value belongs to its own type and to the types that it specializes.
        special = [t for t in sorted(self.graph.types) if t == name or self._specializes(t, name)]
        return any_of(*([ins(OP_WRAPPER_CHECK, slot, 0, lit=t.encode("ascii"))] for t in special))

    def _specializes(self, name: str, base: str) -> bool:
        while name in self.graph.types:
            name = self.graph.types[name]
            if name == base:
                return True
        return False

    # ---- relations ----

    def _compile_relation(self, ent: str, lhs, rhs, op: str) -> list[tuple] | None:
        same = op in ("=", ":=:")
        sizeof = lhs[0] == "call" and lhs[1] in ("SIZEOF", "HIINDEX") and lhs[2][0]
        if sizeof and sizeof[0] == "query":
            return self._compile_deep_query(ent, sizeof, rhs, op)
        if sizeof and op == "=" and rhs[0] == "*":
            slots = [self._list_slot(ent, sizeof), *(self._slot_of(ent, x, self._is_numeric_attr) for x in rhs[1:])]
            return None if None in slots else [ins(OP_PIXEL_CHECK, *slots, 1)]
        # TYPEOF(a) = TYPEOF(b)
        if op in ("=", "<>") and lhs[:2] == rhs[:2] == ("call", "TYPEOF"):
            a, b = lhs[2][0], rhs[2][0]
            s1, s2 = self._slot_of(ent, a), self._slot_of(ent, b)
            if s1 is not None and s2 is not None:
                prog = [ins(OP_SAME_TYPE_OF_SLOT, s1, s2)]
                return prog if same else not_(prog)
            if a[0] == b[0] == "index" and a[1] == b[1]:
                s1 = self._list_slot(ent, a[1])
                if s1 is not None and [self._extract_nonneg_int(x[2]) for x in (a, b)] == [1, 2]:
                    prog = [ins(OP_LIST_UNIFORM_TYPE_OF, s1, 1)]
                    return prog if same else not_(prog)
        # IfcAssociatedSurface(list[1]) = IfcAssociatedSurface(list[2]), by value and not by instance (:=:)
        if op in ("=", "<>") and lhs[:2] == rhs[:2] == ("call", "IFCASSOCIATEDSURFACE"):
            a, b = lhs[2][0], rhs[2][0]
            if a[0] == b[0] == "index" and a[1] == b[1] and (a[2], b[2]) == (("lit", 1), ("lit", 2)):
                s1 = self._list_slot(ent, a[1])
                prog = [ins(OP_PAIR_REF_EQ, s1, self._slot("IFCPCURVE", "BASISSURFACE"))]
                return prog if same else not_(prog)
        # list[1].EdgeStart :=: list[last].EdgeEnd
        if op == ":=:" and lhs[0] == rhs[0] == "." and (lhs[2], rhs[2]) == ("EDGESTART", "EDGEEND"):
            a, b = lhs[1], rhs[1]
            if a[0] == b[0] == "index" and a[1] == b[1] and self._extract_nonneg_int(a[2]) == 1:
                if self._inline(ent, b[2]) == ("call", "SIZEOF", (a[1],)):
                    return self._edge_chain(self._list_slot(ent, a[1]), 0)
            return None
        # SELECT value: a string choice, or the sign of a number under its type name
        slot = self._slot_of(ent, lhs)
        if slot is not None and self._resolve_base_type(self.attr_type[ent, lhs[1] if lhs[0] == "name" else lhs[2]]).startswith("SELECT"):
            if rhs[0] == "lit" and isinstance(rhs[1], str) and op in ("=", "<>"):
                prog = [ins(OP_WRAPPER_CHECK, slot, 1, lit=("'" + rhs[1].replace("'", "''") + "'").encode("ascii"))]
                return prog if same else not_(prog)
            if rhs == ("lit", 0) and op in SIGN_CODE:
                return [ins(OP_WRAPPED_SIGN, slot, SIGN_CODE[op])]
        # Magnitude of a cross product: some 2x2 minor is not zero
        if (op == ">" and rhs == ("lit", 0) and lhs[0] == "." and lhs[2] == "MAGNITUDE"
                and lhs[1][:2] == ("call", "IFCCROSSPRODUCT")):
            return self._cross_nonzero(*(self._slot_of(ent, x) for x in lhs[1][2]))
        # Third component of the direction against which IfcDotProduct is taken
        if op == "<>" and rhs == ("lit", 0) and lhs[:2] == ("call", "IFCDOTPRODUCT"):
            axis, other = lhs[2]
            ratios = ("array", (("lit", 0), ("lit", 0), ("lit", 1)))
            if axis[0] == "||" and axis[2] == ("call", "IFCDIRECTION", (ratios,)):
                return self._has_z(self._slot_of(ent, other))
        # IfcAxis1Placement.Z = NVL(IfcNormalise(Axis), [0,0,1]): third component against zero
        if (lhs[0] == "index" and lhs[2] == ("lit", 3) and rhs == ("lit", 0) and op == "="
                and lhs[1] == (".", (".", ("name", "AXIS"), "Z"), "DIRECTIONRATIOS")):
            step = self._row_step(ent, ("name", "AXIS"))
            if step and step[2] == "IFCAXIS1PLACEMENT":
                axis = self._slot("IFCAXIS1PLACEMENT", "AXIS")
                dr = self._slot("IFCDIRECTION", "DIRECTIONRATIOS")
                given = at(axis, if_([ins(OP_LIST_QUERY_SIGN, dr, SIGN_CODE["<>"], CMP_CODE[">"], 0)],
                                     [ins(OP_LIST_ELEM_SIGN, dr, 2, SIGN_CODE["="])], FALSE))
                return at(step[1], if_([ins(OP_EXISTS, axis)], given, FALSE))
        return None

    def _compile_deep_query(self, ent: str, query, rhs, op: str) -> list[tuple] | None:
        """SIZEOF(QUERY(v <* seq | pred)) <op> n, or = SIZEOF(seq)."""
        _, var, seq, pred = query
        slot, v = self._list_slot(ent, seq), ("name", var)
        n = self._extract_nonneg_int(rhs)
        if rhs == ("call", "SIZEOF", (seq,)) and op == "=" and slot is not None:
            # v IN ref.list
            if pred[0] == "IN" and pred[1] == v and pred[2][0] == ".":
                step = self._row_step(ent, pred[2][1])
                if step and step[0] == ROW and (step[2], pred[2][2]) in self.slot_map:
                    return [ins(OP_LIST_SUBSET_DEREF_LIST, slot, step[1], self._slot(step[2], pred[2][2]))]
            # lo <= v AND v <= hi
            if pred[0] == "AND" and pred[1][0] == pred[2][0] == "<=" and pred[1][2] == pred[2][1] == v:
                lo, hi = self._extract_nonneg_int(pred[1][1]), self._extract_nonneg_int(pred[2][2])
                if lo is not None and hi is not None:
                    return [ins(OP_LIST_ALL_IN_RANGE, slot, lo, hi)]
            bits = ("call", "BLENGTH", (v,))
            uniform = ("=", bits, ("call", "BLENGTH", (("index", seq, ("lit", 1)),)))
            if pred == ("AND", ("=", ("MOD", bits, ("lit", 8)), ("lit", 0)), uniform):
                return [ins(OP_PIXEL_CHECK, slot, 0, 0, 0)]
            return None
        if n is None or op not in CMP_CODE:
            return None
        if slot is None:
            return None
        if op == "=" and n == 0:
            first, each = ("call", "TYPEOF", (("index", seq, ("lit", 1)),)), ("call", "TYPEOF", (v,))
            differs = [(o, x, y) for o in ("<>", ":<>:") for x, y in ((first, each), (each, first))]
            differs += [("unary", "NOT", ("=", x, y)) for x, y in ((first, each), (each, first))]
            if pred in differs:
                return [ins(OP_LIST_UNIFORM_TYPE_OF, slot, 0)]
            if pred[0] == "<>" and pred[1][:2] == pred[2][:2] == ("call", "HIINDEX"):
                a, b = pred[1][2][0], pred[2][2][0]
                if a[0] == b[0] == "." and a[1] == v and b[1] == ("index", seq, ("lit", 1)) and a[2] == b[2]:
                    elem = self._elem_entity(ent, seq)
                    return [ins(OP_LIST_DEREF_LIST_LEN_UNIFORM, slot, self._slot(elem, a[2]))]
        elem = self._elem_entity(ent, seq)
        if elem is None or self._free_names(pred) - {var} or n >= 1 << 29:
            return None
        inner = self._compile_in_row(elem, self._norm(self._subst(pred, v, SELF)))
        return None if inner is None else count(slot, op, n, inner)

    def _elem_entity(self, ent: str, seq):
        a = self._unwrap_self_attr(ent, seq)
        t = self._resolve_base_type(self.attr_type[ent, a[2]])
        if " OF " not in t:
            return None
        return self._scope(t.split(" OF ", 1)[1].strip().removeprefix("UNIQUE ").strip())

    # ---- vectors ----

    def _nonzero_ratios(self) -> list[tuple]:
        dr = self._slot("IFCDIRECTION", "DIRECTIONRATIOS")
        return [ins(OP_LIST_QUERY_SIGN, dr, SIGN_CODE["<>"], CMP_CODE[">"], 0)]

    def _cross_nonzero(self, s1: int, s2: int) -> list[tuple]:
        """|a x b| > 0; UNKNOWN unless both have three components.

        IfcNormalise of a zero direction is indeterminate, so `Mag > 0.0` is not TRUE and IfcCrossProduct
        returns IfcVector(Arg1, 0.0): the rule is FALSE. All minors are then zero, which gives the same.
        """
        dr = self._slot("IFCDIRECTION", "DIRECTIONRATIOS")
        proper = [ins(OP_LIST_LEN_CMP, dr, CMP_CODE["="], 3)]
        minors = [[ins(OP_MINOR_NEQ, s1, s2, dr, 3 * i + j)] for i, j in ((0, 1), (0, 2), (1, 2))]
        return if_(all_of(at(s1, proper), at(s2, proper)), any_of(*minors), UNKNOWN)

    def _has_z(self, slot: int) -> list[tuple]:
        """IfcDotProduct([0,0,1], d) <> 0; UNKNOWN unless d is nonzero with three components."""
        dr = self._slot("IFCDIRECTION", "DIRECTIONRATIOS")
        flat = if_([ins(OP_LIST_ELEM_SIGN, dr, 2, SIGN_CODE["="])], if_(self._nonzero_ratios(), FALSE, UNKNOWN), UNKNOWN)
        return at(slot, if_([ins(OP_LIST_LEN_CMP, dr, CMP_CODE["="], 3)],
                            if_([ins(OP_LIST_ELEM_SIGN, dr, 2, SIGN_CODE["<>"])], TRUE, flat), UNKNOWN))

    # ---- schema functions ----

    def _edge_chain(self, slot: int, mode: int) -> list[tuple]:
        slots = bytes([self._slot("IFCEDGE", "EDGESTART"), self._slot("IFCEDGE", "EDGEEND"),
                       self._slot("IFCORIENTEDEDGE", "EDGEELEMENT"), self._slot("IFCORIENTEDEDGE", "ORIENTATION")])
        return [ins(OP_EDGE_LIST_CHAIN, slot, self.class_id["IFCORIENTEDEDGE"], mode, lit=slots)]

    def _fn_ifcloopheadtotail(self, ent, args):
        return self._edge_chain(self._slot(ent, "EDGELIST"), 1) if args == (SELF,) else None

    def _fn_ifcpathheadtotail(self, ent, args):
        return self._edge_chain(self._slot(ent, "EDGELIST"), 2) if args == (SELF,) else None

    def _fn_ifcconsecutivesegments(self, ent, args):
        return [ins(OP_CONSECUTIVE_SEGMENTS, self._list_slot(ent, args[0]))]

    def _fn_ifcconstraintsparambspline(self, ent, args):
        deg, up_knots, up_cp, mult, knots = (self._inline(ent, a) for a in args)
        cp = ("name", "CONTROLPOINTSLIST")
        rows = ("-", ("call", "SIZEOF", (cp,)), ("lit", 1))
        cols = ("-", ("call", "SIZEOF", (("index", cp, ("lit", 1)),)), ("lit", 1))
        if up_knots != ("call", "SIZEOF", (knots,)) or up_cp not in (rows, cols):
            return None
        slots = [self._slot_of(ent, deg), *(self._list_slot(ent, x) for x in (cp, mult, knots))]
        return None if None in slots else [ins(OP_BSPLINE_PARAM_CHECK, *slots, bytes([up_cp == cols]))]

    def _unique_names(self, ent, args, only=None):
        slot, elem = self._list_slot(ent, args[0]), self._elem_entity(ent, args[0])
        return [ins(OP_LIST_UNIQUE_STR, slot, self._slot(elem, "NAME"), self.class_id[only] if only else 0)]

    _fn_ifcuniquepropertyname = _unique_names
    _fn_ifcuniquequantitynames = _unique_names
    _fn_ifcuniquepropertytemplatenames = _unique_names

    def _fn_ifcuniquepropertysetnames(self, ent, args):
        return self._unique_names(ent, args, "IFCPROPERTYSET")

    def _fn_ifcuniquedefinitionnames(self, ent, args):
        inv = self._unwrap_self_attr(ent, args[0])
        rel, fslot = inv[1].ref_entity, self._inv_forward_slot(inv[1])
        base = self.class_id["IFCPROPERTYSETDEFINITION"]
        lit = bytes([self._slot("IFCPROPERTYSET", "NAME"), base >> 8, base & 255])
        return [ins(OP_INV_UNIQUE_DEF_NAMES, self.class_id[rel], fslot,
                    self._slot(rel, "RELATINGPROPERTYDEFINITION"), self.class_id["IFCPROPERTYSET"], lit)]

    def _fn_ifctaperedsweptareaprofiles(self, ent, args):
        start, end = (self._slot_of(ent, a) for a in args)
        derived = [ins(OP_TYPE_OF, end, self.class_id["IFCDERIVEDPROFILEDEF"])]
        parent = self._slot("IFCDERIVEDPROFILEDEF", "PARENTPROFILE")
        plain = all_of([ins(OP_TYPE_OF, start, self.class_id["IFCPARAMETERIZEDPROFILEDEF"])],
                       [ins(OP_SAME_TYPE_OF_SLOT, start, end)])
        return if_(derived, [ins(OP_SLOT_REF_EQ_DEREF, start, end, parent)], plain)

    def _fn_ifccorrectfillareastyle(self, ent, args):
        slot = self._list_slot(ent, args[0])

        def number(name, cmp_op, n):
            names = [name] if name in self.class_id else sorted(self.graph.choices(self.graph.types[name]))
            return self._compile_list_query_typeof(slot, names, False, cmp_op, n)

        ext, colour = "IFCEXTERNALLYDEFINEDHATCHSTYLE", "IFCCOLOUR"
        hatching, tiles = "IFCFILLAREASTYLEHATCHING", "IFCFILLAREASTYLETILES"
        others = any_of(*(number(x, ">", 0) for x in (hatching, tiles, colour)))
        return not_(any_of(
            number(ext, ">", 1), all_of(number(ext, "=", 1), others), number(colour, ">", 1),
            all_of(number(hatching, ">", 0), number(tiles, ">", 0))))

    def _fn_ifccorrectlocalplacement(self, ent, args):
        axis, parent = (self._slot_of(ent, a) for a in args)
        rel = self._slot("IFCLOCALPLACEMENT", "RELATIVEPLACEMENT")
        spatial = at(parent, [ins(OP_DEREF_DIM_CMP, rel, CMP_CODE["="], 3, 0, self.dim_table)])

        def is_a(slot, name):
            return [ins(OP_TYPE_OF, slot, self.class_id[name])]

        by_axis = if_(is_a(axis, "IFCAXIS2PLACEMENT2D"), TRUE,
                      if_(is_a(axis, "IFCAXIS2PLACEMENT3D"), spatial, UNKNOWN))
        return if_([ins(OP_EXISTS, parent)], if_(is_a(parent, "IFCLOCALPLACEMENT"), by_axis, UNKNOWN), TRUE)

    def _fn_ifccorrectdimensions(self, ent, args):
        unit_type, dims = (self._slot(ent, x) for x in ("UNITTYPE", "DIMENSIONS"))
        if args != (("name", "UNITTYPE"), ("name", "DIMENSIONS")):
            return None

        def packed(table):
            return b"".join(bytes([len(k)]) + k.encode("ascii") + bytes(x + 128 if x >= 0 else 128 + x for x in v)
                            for k, v in table.items())

        lit = packed(UNIT_TYPE_DIMENSIONS) + b"\0" + packed(SI_UNIT_DIMENSIONS)
        return [ins(OP_CORRECT_DIMENSIONS, dims, unit_type, self.class_id["IFCSIUNIT"],
                    self._slot("IFCSIUNIT", "NAME"), lit)]

    def _fn_ifccorrectunitassignment(self, ent, args):
        named, derived, money = (self.class_id[x] for x in ("IFCNAMEDUNIT", "IFCDERIVEDUNIT", "IFCMONETARYUNIT"))
        lit = bytes([self._slot("IFCNAMEDUNIT", "UNITTYPE"), self._slot("IFCDERIVEDUNIT", "UNITTYPE")])
        return [ins(OP_CORRECT_UNIT_ASSIGNMENT, self._list_slot(ent, args[0]), named, derived, money, lit)]

    def _fn_ifccurveweightspositive(self, ent, args):
        weights, points = self._slot(ent, "WEIGHTSDATA"), self._slot(ent, "CONTROLPOINTSLIST")
        # With unequal lengths IfcListToArray is indeterminate, and the function returns TRUE.
        return any_of([ins(OP_LIST_LEN_CMP_SLOT, weights, points, CMP_CODE["<>"], 0)],
                      [ins(OP_LIST_QUERY_SIGN, weights, SIGN_CODE["<="], CMP_CODE["="], 0)])

    def _fn_ifcsurfaceweightspositive(self, ent, args):
        weights, points = self._slot(ent, "WEIGHTSDATA"), self._slot(ent, "CONTROLPOINTSLIST")
        same = [ins(OP_NESTED_LIST_CHECK, weights, points, 0)]
        return any_of(not_(same), [ins(OP_NESTED_LIST_CHECK, weights, points, 1)])

    # ---- CASE over a representation type ----

    def _cases(self, slot: int, cases, other) -> list[tuple]:
        prog = other
        for name, body in reversed(cases):
            prog = if_([ins(OP_STR_EQ, slot, lit=("'" + name + "'").encode("ascii"))], body, prog)
        return prog

    def _all_items(self, slot: int, names) -> list[tuple]:
        return self._compile_list_query_typeof(slot, list(names), True, "=", 0)

    def _fn_ifcshaperepresentationtypes(self, ent, args):
        kind, items = self._slot_of(ent, args[0]), self._list_slot(ent, args[1])
        cases = [(k, self._all_items(items, v)) for k, v in SIMPLE_REP_TYPES[self.schema].items()]
        curve, curve_set = self._isa("IFCCURVE"), ("IFCGEOMETRICSET", "IFCPOINT", "IFCCURVE")

        def every(prog):
            return count(items, "=", 0, if_(prog, FALSE, TRUE))

        def curve_of(dim):
            return every(all_of(curve, [ins(OP_SELF_DIM_CMP, CMP_CODE["="], dim, lit=self.dim_table)]))

        surfaces = self._compile_list_query_typeof(
            self._slot("IFCGEOMETRICSET", "ELEMENTS"), ["IFCSURFACE"], False, ">", 0)
        flat = ("IFCPOINT", "IFCCURVE", "IFCGEOMETRICCURVESET", "IFCANNOTATIONFILLAREA", "IFCTEXTLITERAL")
        # "exactly one of these" is "any of these", because no entity specializes two of them
        assert all(sum(self.graph.subtype(e, t) for t in flat) <= 1 for e in self.entity_names)
        cases += [
            ("Curve2D", curve_of(2)),
            ("Curve3D", curve_of(3)),
            # IfcSurface.Dim is the constant 3
            ("Surface2D", [ins(OP_LIST_LEN_CMP, items, CMP_CODE["="], 0)]),
            ("Surface3D", self._all_items(items, ["IFCSURFACE"])),
            ("Annotation2D", self._all_items(items, flat)),
            ("GeometricCurveSet", every(all_of(self._isa(*curve_set),
                                               not_(all_of(self._isa("IFCGEOMETRICSET"), surfaces))))),
            ("SweptSolid", every(all_of(
                self._isa("IFCEXTRUDEDAREASOLID", "IFCREVOLVEDAREASOLID"),
                not_(self._isa("IFCEXTRUDEDAREASOLIDTAPERED", "IFCREVOLVEDAREASOLIDTAPERED"))))),
            ("BoundingBox", all_of([ins(OP_LIST_LEN_CMP, items, CMP_CODE["<="], 1)],
                                   self._all_items(items, ["IFCBOUNDINGBOX"]))),
        ]
        return self._cases(kind, cases, UNKNOWN)

    def _fn_ifctopologyrepresentationtypes(self, ent, args):
        kind, items = self._slot_of(ent, args[0]), self._list_slot(ent, args[1])
        cases = [(k, self._all_items(items, v)) for k, v in (
            ("Vertex", ["IFCVERTEX"]), ("Edge", ["IFCEDGE"]), ("Path", ["IFCPATH"]), ("Face", ["IFCFACE"]),
            ("Shell", ["IFCOPENSHELL", "IFCCLOSEDSHELL"]))]
        return self._cases(kind, cases + [("Undefined", TRUE)], UNKNOWN)

    def _fn_ifccorrectobjectassignment(self, ent, args):
        kind, items = self._slot_of(ent, args[0]), self._list_slot(ent, args[1])
        prog = UNKNOWN
        for name in ("PROJECT", "GROUP", "ACTOR", "RESOURCE", "CONTROL", "PROCESS", "PRODUCT"):
            prog = if_([ins(OP_ENUM_EQ, kind, lit=f".{name}.".encode("ascii"))], self._all_items(items, ["IFC" + name]), prog)
        prog = if_([ins(OP_ENUM_EQ, kind, lit=b".NOTDEFINED.")], TRUE, prog)
        return if_([ins(OP_EXISTS, kind)], prog, TRUE)

    # ---- recursive derivations ----

    def _true_north(self, depth: int) -> list[tuple]:
        """IfcGeometricRepresentationContext.North2D.

        A subcontext derives TrueNorth as NVL(ParentContext.TrueNorth, <a 2D direction>), so the
        rule holds for it exactly when it holds for the parent context.
        """
        ctx, sub_ctx = "IFCGEOMETRICREPRESENTATIONCONTEXT", "IFCGEOMETRICREPRESENTATIONSUBCONTEXT"
        north, parent = self._slot(ctx, "TRUENORTH"), self._slot(sub_ctx, "PARENTCONTEXT")
        own = any_of(not_([ins(OP_EXISTS, north)]), [ins(
            OP_DEREF_LIST_LEN_CMP, north, self._slot("IFCDIRECTION", "DIRECTIONRATIOS"), CMP_CODE["="], 2)])
        above = self._true_north(depth - 1) if depth else UNKNOWN
        return if_(self._isa(sub_ctx), any_of(not_([ins(OP_EXISTS, parent)]), at(parent, above)), own)

    def _first_basis_surface(self, depth: int) -> list[tuple]:
        """SIZEOF(IfcGetBasisSurface(SELF)) > 0 in IFC4.

        That revision reads Segments[1] in every round of the loop, so the intersection over the
        segments is the basis of the first one.
        """
        seg, curve = self._slot("IFCCOMPOSITECURVE", "SEGMENTS"), self._slot("IFCCOMPOSITECURVESEGMENT", "PARENTCURVE")
        surface = [ins(OP_EXISTS, self._slot("IFCPCURVE", "BASISSURFACE"))]
        above = sub(seg, FIRST, at(curve, self._first_basis_surface(depth - 1))) if depth else UNKNOWN
        return if_(self._isa("IFCPCURVE"), surface,
                   if_(self._isa("IFCSURFACECURVE"),
                       count(self._slot("IFCSURFACECURVE", "ASSOCIATEDGEOMETRY"), ">", 0, surface),
                       if_(self._isa("IFCCOMPOSITECURVEONSURFACE"), above, FALSE)))

    def _shared_basis_surface(self) -> list[tuple]:
        """SIZEOF(IfcGetBasisSurface(SELF)) > 0 in IFC4X3: a surface that all segments share.

        Op 62 reads five rows deep: SELF and UNROLL - 1 nested composites, then a pcurve, as in IFC4.
        """
        classes = [self.class_id[x] for x in ("IFCPCURVE", "IFCSURFACECURVE", "IFCCOMPOSITECURVEONSURFACE", "IFCCURVESEGMENT")]
        slots = [("IFCPCURVE", "BASISSURFACE"), ("IFCSURFACECURVE", "ASSOCIATEDGEOMETRY"), ("IFCCOMPOSITECURVE", "SEGMENTS"),
                 ("IFCCURVESEGMENT", "PARENTCURVE"), ("IFCCOMPOSITECURVESEGMENT", "PARENTCURVE")]
        return [ins(OP_BASIS_SURFACE, *classes, bytes(self._slot(*s) for s in slots))]

    def _compile_named(self, key: str) -> list[tuple] | None:
        """Rules that read an attribute which a subtype derives from other rows."""
        if key == "IFCGEOMETRICREPRESENTATIONCONTEXT.North2D":
            return self._true_north(self.UNROLL)
        if key == "IFCCOMPOSITECURVEONSURFACE.SameSurface":
            return self._shared_basis_surface() if self.is_x3 else self._first_basis_surface(self.UNROLL)
        return None

    def compile_all(self, only_rules: set[str] | None = None):
        """Compile all supported entity WHERE clauses. Returns (compiled_list, stats)."""
        compiled = []
        total = 0
        rule_id = 0
        for ent in sorted(self.clauses):
            for lbl in sorted(self.clauses[ent]):
                total += 1
                key = f"{ent}.{lbl}"
                if only_rules is not None and key not in only_rules:
                    continue
                prog = self._compile_named(key) or self.compile_expr(ent, self.clauses[ent][lbl])
                if prog is not None:
                    compiled.append((rule_id, key, self.class_id[ent], prog))
                    rule_id += 1
        return compiled, {"schema": self.schema, "total": total, "compiled": len(compiled)}

    def encode_bundle(self, compiled_rules, mode: str | None = None) -> bytes:
        """Encode schema table + parent chain + compiled bytecode rules for wherecli."""
        if mode is None:
            mode = "3" if self.is_x3 else "4"
        lines = [f"W {mode}\n".encode("ascii")]
        lines.append(f"E {len(self.entity_names)}\n".encode("ascii"))
        for name in self.entity_names:
            pol = self.policy_map[name]
            is_abs = 1 if self.graph.entities[name]["abstract"] else 0
            parent_name = self.graph.entities[name]["parent"]
            parent_id = self.class_id[parent_name] if parent_name else 0
            lines.append(f"{name} {pol} {is_abs} {parent_id}\n".encode("ascii"))
        lines.append(f"R {len(compiled_rules)}\n".encode("ascii"))
        for rule_id, _key, owner_cls, prog in compiled_rules:
            lines.append(f"{rule_id} {owner_cls} {len(prog)}\n".encode("ascii"))
            for op, a, b, c, d, lit in prog:
                lines.append(f"{op} {a} {b} {c} {d} {len(lit)}:".encode("ascii") + lit + b"\n")
        lines.append(b"---\n")
        return b"".join(lines)


def run_wherecli(binary: Path, bundle: bytes, ifc_bytes: bytes) -> tuple[int, list[tuple[int, int, int]]]:
    proc = subprocess.run(
        [str(binary)],
        input=bundle + ifc_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        return proc.returncode, []
    verdicts = []
    for raw_line in proc.stdout.splitlines():
        parts = raw_line.split(b" ")
        if len(parts) != 4 or parts[0] != b"V":
            raise ValueError(f"malformed verdict line: {raw_line!r}")
        verdicts.append((int(parts[1]), int(parts[2]), int(parts[3])))
    return 0, verdicts


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("schema", type=Path, help="Path to IFC4_ADD2_TC1.exp or IFC4X3.exp")
    ap.add_argument("--ifc", type=Path, help="Optional IFC model to evaluate")
    ap.add_argument("--wherecli", type=Path, help="Path to compiled wherecli binary")
    ap.add_argument("--out", type=Path, help="Optional path to write compiled bundle")
    args = ap.parse_args()

    comp = RuleCompiler(args.schema)
    compiled, stats = comp.compile_all()
    print(f"{stats['schema']}: {stats['compiled']}/{stats['total']} "
          f"({100.0 * stats['compiled'] / stats['total']:.1f}%) entity WHERE rules compiled to wherevm bytecode")
    bundle = comp.encode_bundle(compiled)
    if args.out:
        args.out.write_bytes(bundle)
    if args.ifc and args.wherecli:
        rc, verdicts = run_wherecli(args.wherecli, bundle, args.ifc.read_bytes())
        if rc != 0:
            raise SystemExit(f"wherecli exited with {rc}")
        id_to_key = {rid: key for rid, key, _, _ in compiled}
        counts = Counter()
        fails = Counter()
        for rid, _eid, v in verdicts:
            lbl = {0: "fail", 1: "pass", 2: "unknown"}[v]
            counts[lbl] += 1
            if v == 0:
                fails[id_to_key[rid]] += 1
        print(json.dumps({"counts": dict(counts), "failing_rules": dict(sorted(fails.items()))}, indent=2))


if __name__ == "__main__":
    main()
