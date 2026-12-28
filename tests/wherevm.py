"""Comprehensive parity, adversarial, and negative-proof-control tests for wherevm/wherecli."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "wherecli"))

from compile_rules import (  # noqa: E402
    CMP_CODE,
    OP_AND,
    OP_BASIS_SURFACE,
    OP_BLENGTH_MOD,
    OP_BSPLINE_PARAM_CHECK,
    OP_CONSECUTIVE_SEGMENTS,
    OP_CONST,
    OP_CORRECT_DIMENSIONS,
    OP_CORRECT_UNIT_ASSIGNMENT,
    OP_DEC_CMP_CONST,
    OP_DEC_CMP_SCALED,
    OP_DEC_LINEAR3,
    OP_DEREF_DIM_CMP,
    OP_DEREF_DIM_EQ_SLOT,
    OP_DEREF_ENUM_EQ,
    OP_DEREF_EXISTS,
    OP_DEREF_LIST_LEN_CMP,
    OP_DEREF_LIST_QUERY_TYPE_OF,
    OP_DEREF_TYPE_OF,
    OP_EDGE_LIST_CHAIN,
    OP_ENUM_EQ,
    OP_EXISTS,
    OP_IF,
    OP_INV_COUNT_CMP,
    OP_INV_DEREF_TYPE_OF_COUNT,
    OP_INV_FIRST_DEREF_TYPE_OF,
    OP_INV_FIRST_LIST_QUERY_TYPE_OF,
    OP_INV_FIRST_TYPE_OF,
    OP_INV_UNIQUE_DEF_NAMES,
    OP_LIST_ALL_IN_RANGE,
    OP_LIST_DEREF_LIST_LEN_UNIFORM,
    OP_LIST_ELEM_SIGN,
    OP_LIST_LEN_CMP,
    OP_LIST_LEN_CMP_SLOT,
    OP_LIST_QUERY_DIM_NEQ,
    OP_LIST_QUERY_ENUM,
    OP_LIST_QUERY_SIGN,
    OP_LIST_QUERY_TYPE_OF,
    OP_LIST_QUERY_TYPE_OF_DIFF,
    OP_LIST_SUBSET_DEREF_LIST,
    OP_LIST_UNIFORM_TYPE_OF,
    OP_LIST_UNIQUE_STR,
    OP_MINOR_NEQ,
    OP_NESTED_LIST_CHECK,
    OP_NOT,
    OP_OR,
    OP_PAIR_REF_EQ,
    OP_PIXEL_CHECK,
    OP_REF_EQ,
    OP_SAME_TYPE_OF_SLOT,
    OP_SELF_DIM_CMP,
    OP_SELF_TYPE_OF,
    OP_SIGN_CHECK,
    OP_SLOT_CONTAINS_REF,
    OP_SLOT_CONTAINS_SELF,
    OP_SLOT_ENUM_EQ_DEREF,
    OP_SLOT_REF_EQ_DEREF,
    OP_STR_EQ,
    OP_STR_NON_EMPTY,
    OP_SUB,
    OP_TYPE_OF,
    OP_WRAPPED_SIGN,
    OP_WRAPPER_CHECK,
    OP_XOR,
    RuleCompiler,
    SIGN_CODE,
    ins,
    run_wherecli,
)
from entity_rules import Evaluator, Ref  # noqa: E402
from relations import Relations  # noqa: E402
from typed_graph import DIST, Graph  # noqa: E402

TRI_TO_LABEL = {0: "fail", 1: "pass", 2: "unknown"}


def make_synthetic_bundle(entities, rules, mode="0") -> bytes:
    """entities: list of (name, policy, is_abs, parent_1based)."""
    lines = [f"W {mode}\n".encode("ascii")]
    lines.append(f"E {len(entities)}\n".encode("ascii"))
    for name, pol, is_abs, parent in entities:
        lines.append(f"{name} {pol} {int(is_abs)} {parent}\n".encode("ascii"))
    lines.append(f"R {len(rules)}\n".encode("ascii"))
    for rid, owner_cls, prog in rules:
        lines.append(f"{rid} {owner_cls} {len(prog)}\n".encode("ascii"))
        for op, a, b, c, d, lit in prog:
            lines.append(f"{op} {a} {b} {c} {d} {len(lit)}:".encode("ascii") + lit + b"\n")
    lines.append(b"---\n")
    return b"".join(lines)


def make_ifc(data_lines: list[str], schema: str = "IFC4") -> bytes:
    body = "\n".join(data_lines)
    return (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_DESCRIPTION(('test'),'2;1');\n"
        "FILE_NAME('test.ifc','2026-01-01T00:00:00',('a'),('b'),'c','d','e');\n"
        f"FILE_SCHEMA(('{schema}'));\n"
        "ENDSEC;\n"
        "DATA;\n"
        f"{body}\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    ).encode("ascii")


def run_python_entity_rules(source: bytes, schema_path: Path, dist_dir: Path) -> dict[tuple[str, int], str]:
    """Run tools/entity_rules.py and return {(RULE_KEY, row_id): 'pass'|'fail'|'unknown'|'unsupported'}."""
    graph = Graph._project(source, schema_path, dist_dir / "ifc-columns", dist_dir / "ifc-objects")
    rels = Relations(graph, schema_path)
    ev = Evaluator(graph, schema_path, rels.inverse, rels.entity_inverses)
    verdicts: dict[tuple[str, int], str] = {}
    for eid, node in graph.nodes.items():
        for ent in ev.bases[node.name]:
            for lbl, tree in ev.rules.get(ent, {}).items():
                key = f"{ent}.{lbl}"
                ev.reads.clear()
                try:
                    val = ev.record(ev.eval(tree, Ref(eid), {}))
                    state = "unknown" if val is None else ("pass" if val else "fail")
                except Exception:
                    state = "unsupported"
                verdicts[(key, eid)] = state
    return verdicts


def test_adversarial_and_semantics(wherecli: Path):
    """Test 3-valued logic, absent-$ TYPEOF, all opcodes, malformed bytecode, and STEP/header refusals."""
    # Schema:
    # 1: BASE (parent 0)
    # 2: SUBA (parent 1)
    # 3: SUBB (parent 1)
    # 4: HOLDER (parent 0)
    entities = [
        ("BASE", "1111111", False, 0),
        ("SUBA", "1111111", False, 1),
        ("SUBB", "1111111", False, 1),
        ("HOLDER", "1111", False, 0),
    ]

    # 1. Exhaustive Kleene 3-valued truth tables (NOT: 3, AND: 9, OR: 9, XOR: 9 = 30 rules)
    ifc_one = make_ifc(["#1=BASE($,$,$,$,$,$,$);"])
    logic_rules = []
    expected = {}
    rid = 0
    for x in (0, 1, 2):
        logic_rules.append((rid, 1, [ins(OP_NOT), ins(OP_CONST, x)]))
        expected[rid] = {0: 1, 1: 0, 2: 2}[x]
        rid += 1
    for x in (0, 1, 2):
        for y in (0, 1, 2):
            # AND
            logic_rules.append((rid, 1, [ins(OP_AND), ins(OP_CONST, x), ins(OP_CONST, y)]))
            expected[rid] = 0 if 0 in (x, y) else (2 if 2 in (x, y) else 1)
            rid += 1
            # OR
            logic_rules.append((rid, 1, [ins(OP_OR), ins(OP_CONST, x), ins(OP_CONST, y)]))
            expected[rid] = 1 if 1 in (x, y) else (2 if 2 in (x, y) else 0)
            rid += 1
            # XOR
            logic_rules.append((rid, 1, [ins(OP_XOR), ins(OP_CONST, x), ins(OP_CONST, y)]))
            expected[rid] = 2 if 2 in (x, y) else (0 if x == y else 1)
            rid += 1
    rc, verdicts = run_wherecli(wherecli, make_synthetic_bundle(entities, logic_rules), ifc_one)
    assert rc == 0 and len(verdicts) == len(expected), (rc, len(verdicts))
    for r, eid, v in verdicts:
        assert eid == 1 and v == expected[r], f"logic rule {r}: got {v}, expected {expected[r]}"

    # 2. CRITICAL: Absent '$' inside TYPEOF returns False (0), NEVER Unknown (2)!
    #    And NOT(TYPEOF($)) returns True (1), matching CorrectPhysOrVirt!
    ifc_typeof = make_ifc([
        "#1=SUBA($,$,$,$,$,$,$);",
        "#2=SUBB(#1,$,$,$,$,$,$);",
        "#3=HOLDER($,#1,#2,());",
    ])
    typeof_rules = [
        (0, 4, [ins(OP_TYPE_OF, 0, 2)]),                          # slot 0 is '$' -> MUST BE 0 (False)
        (1, 4, [ins(OP_NOT), ins(OP_TYPE_OF, 0, 2)]),             # NOT(TYPEOF($)) -> MUST BE 1 (True)
        (2, 4, [ins(OP_TYPE_OF, 1, 2)]),                          # slot 1 is #1 (SUBA) ISA SUBA -> 1
        (3, 4, [ins(OP_TYPE_OF, 1, 1)]),                          # slot 1 is #1 (SUBA) ISA BASE -> 1
        (4, 4, [ins(OP_TYPE_OF, 1, 3)]),                          # slot 1 is #1 (SUBA) ISA SUBB -> 0
        (5, 4, [ins(OP_DEREF_TYPE_OF, 0, 0, 2)]),                 # slot 0 is '$' -> 0 (False)
        (6, 4, [ins(OP_DEREF_TYPE_OF, 1, 0, 2)]),                 # #1.slot0 is '$' -> 0 (False)
        (7, 4, [ins(OP_DEREF_TYPE_OF, 2, 0, 2)]),                 # #2.slot0 is #1 (SUBA) -> 1 (True)
        (8, 4, [ins(OP_INV_FIRST_TYPE_OF, 4, 0, 4)]),             # no inverse referrer -> 0 (False)
        (9, 4, [ins(OP_INV_FIRST_DEREF_TYPE_OF, 4, 0, 1, 2)]),    # no inverse referrer -> 0 (False)
    ]
    rc, verdicts = run_wherecli(wherecli, make_synthetic_bundle(entities, typeof_rules), ifc_typeof)
    assert rc == 0, rc
    got = {r: v for r, _, v in verdicts}
    assert got == {0: 0, 1: 1, 2: 1, 3: 1, 4: 0, 5: 0, 6: 0, 7: 1, 8: 0, 9: 0}, got

    # 3. Every remaining leaf predicate (Exists, EnumEq, StrNonEmpty, StrEq, SignCheck,
    #    DerefExists, DerefEnumEq, ListLenCmp, InvCountCmp SET vs BAG, SelfTypeOf,
    #    InvFirstTypeOf, InvFirstDerefTypeOf, SlotContainsSelf, RefEq)
    ifc_ops = make_ifc([
        "#1=SUBA(.physical.,'',-2.5,0.0,3.5,IFCPOSITIVERATIOMEASURE(0.0),#2);",
        "#2=SUBB(.USERDEFINED.,'Hello',$,(#1,#2),#1,#2,#1);",
        "#3=HOLDER((#1,#1),#2,$,#1);",
    ])
    ops_rules = [
        # On #1 (SUBA, class 2)
        (10, 2, [ins(OP_EXISTS, 0)]),                             # .physical. -> 1
        (11, 2, [ins(OP_EXISTS, 99)]),                            # out-of-range slot -> 0
        (12, 2, [ins(OP_ENUM_EQ, 0, lit=b".PHYSICAL.")]),         # case-insensitive match -> 1
        (13, 2, [ins(OP_ENUM_EQ, 0, lit=b".VIRTUAL.")]),          # mismatch -> 0
        (14, 2, [ins(OP_STR_NON_EMPTY, 1)]),                      # '' -> 0
        (15, 2, [ins(OP_STR_EQ, 1, lit=b"''")]),                  # '' == '' -> 1
        (16, 2, [ins(OP_SIGN_CHECK, 2, SIGN_CODE["<"])]),         # -2.5 < 0 -> 1
        (17, 2, [ins(OP_SIGN_CHECK, 2, SIGN_CODE[">="])]),        # -2.5 >= 0 -> 0
        (18, 2, [ins(OP_SIGN_CHECK, 3, SIGN_CODE["="])]),         # 0.0 == 0 -> 1
        (19, 2, [ins(OP_SIGN_CHECK, 4, SIGN_CODE[">"])]),         # 3.5 > 0 -> 1
        (20, 2, [ins(OP_SIGN_CHECK, 5, SIGN_CODE["="])]),         # IFCPOSITIVERATIOMEASURE(0.0) == 0 -> 1
        (21, 2, [ins(OP_DEREF_EXISTS, 6, 0)]),                    # #2.slot0 exists -> 1
        (22, 2, [ins(OP_DEREF_EXISTS, 6, 2)]),                    # #2.slot2 is '$' -> 0
        (23, 2, [ins(OP_DEREF_ENUM_EQ, 6, 0, lit=b".USERDEFINED.")]),  # #2.slot0 == .USERDEFINED. -> 1
        (24, 2, [ins(OP_SELF_TYPE_OF, 1)]),                       # SUBA ISA BASE -> 1
        (25, 2, [ins(OP_SELF_TYPE_OF, 3)]),                       # SUBA ISA SUBB -> 0
        # InvCountCmp: #3=HOLDER((#1,#1), ...) references #1 TWICE in slot 0!
        # distinct=true (SET, flags=6+0='='): 1 distinct owner -> 1
        (26, 2, [ins(OP_INV_COUNT_CMP, 4, 0, 6 + CMP_CODE["="], 1)]),
        # distinct=false (BAG, flags=0+0='='): 2 occurrences -> 1
        (27, 2, [ins(OP_INV_COUNT_CMP, 4, 0, 0 + CMP_CODE["="], 2)]),
        # InvFirstTypeOf & InvFirstDerefTypeOf on #1 via HOLDER.slot0 -> #3 (HOLDER, slot1=#2 SUBB)
        (28, 2, [ins(OP_INV_FIRST_TYPE_OF, 4, 0, 4)]),            # first referrer #3 ISA HOLDER -> 1
        (29, 2, [ins(OP_INV_FIRST_DEREF_TYPE_OF, 4, 0, 1, 3)]),   # #3.slot1 (#2) ISA SUBB -> 1
        # On #2 (SUBB, class 3)
        (30, 3, [ins(OP_STR_NON_EMPTY, 1)]),                      # 'Hello' -> 1
        (31, 3, [ins(OP_STR_EQ, 1, lit=b"'Hello'")]),             # exact match -> 1
        (32, 3, [ins(OP_STR_EQ, 1, lit=b"'hello'")]),             # case-sensitive mismatch -> 0
        (33, 3, [ins(OP_SIGN_CHECK, 2, SIGN_CODE[">"])]),         # '$' -> 2 (Unknown)
        (34, 3, [ins(OP_LIST_LEN_CMP, 3, CMP_CODE["="], 2)]),     # len((#1,#2)) == 2 -> 1
        (35, 3, [ins(OP_SLOT_CONTAINS_SELF, 3)]),                 # #2 in (#1,#2) -> 1
        (36, 3, [ins(OP_REF_EQ, 4, 6)]),                          # #1 == #1 -> 1
        (37, 3, [ins(OP_REF_EQ, 4, 5)]),                          # #1 == #2 -> 0
    ]
    rc, verdicts = run_wherecli(wherecli, make_synthetic_bundle(entities, ops_rules), ifc_ops)
    assert rc == 0, rc
    got = {r: v for r, _, v in verdicts}
    want = {
        10: 1, 11: 0, 12: 1, 13: 0, 14: 0, 15: 1, 16: 1, 17: 0, 18: 1, 19: 1, 20: 1,
        21: 1, 22: 0, 23: 1, 24: 1, 25: 0, 26: 1, 27: 1, 28: 1, 29: 1,
        30: 1, 31: 1, 32: 0, 33: 2, 34: 1, 35: 1, 36: 1, 37: 0,
    }
    assert got == want, f"opcode mismatch:\ngot ={got}\nwant={want}"

    # 3b. New opcodes (21..39) & stepstr escape equality (Ops 7, 8)
    # Dim table: class 2 (SUBA) -> kind=1 const 2; class 3 (SUBB) -> kind=2 list_len(slot=3);
    #            class 4 (HOLDER) -> kind=3 ref(slot=1)
    dim_tbl = bytes([
        0, 2, 1, 2,  # SUBA => dim 2
        0, 3, 2, 3,  # SUBB => len(slot 3)
        0, 4, 3, 1,  # HOLDER => dim(slot 1)
    ])
    ifc_ext = make_ifc([
        r"#1=SUBA('\X\41','M\X\FCller',1.5,2.5,5.0,(#1,#2),'0');",
        "#2=SUBB(.USERDEFINED.,'A',(0.0,1.0,-2.0),(1.0,2.0,3.0),#1,\"0AB\",#2);",
        r"#3=HOLDER((#1,#2),#2,#1,(#2));",
    ])
    ext_rules = [
        # stepstr escape equality & non-empty
        (100, 2, [ins(OP_STR_NON_EMPTY, 0)]),                                      # '\X\41' -> 1
        (101, 2, [ins(OP_STR_EQ, 0, lit=b"'A'")]),                                 # '\X\41' == 'A' -> 1
        (102, 2, [ins(OP_STR_EQ, 1, lit=rb"'M\S\|ller'")]),                        # 'M\X\FCller' == 'M\S\|ller' -> 1
        (103, 2, [ins(OP_STR_EQ, 1, lit=b"'Muller'")]),                            # mismatch -> 0
        # Exact decimal ops (21..23): #1 has 1.5 (slot 2), 2.5 (slot 3), 5.0 (slot 4)
        (104, 2, [ins(OP_DEC_CMP_CONST, 2, CMP_CODE[">"], lit=b"1.49999999999999999999")]),  # 1.5 > 1.499.. -> 1
        (105, 2, [ins(OP_DEC_CMP_CONST, 2, CMP_CODE["="], lit=b"1.5000")]),                  # 1.5 == 1.5000 -> 1
        (106, 2, [ins(OP_DEC_CMP_SCALED, 2, 3, CMP_CODE["<"], 0)]),                          # 1.5 < 2.5 -> 1
        (107, 2, [ins(OP_DEC_CMP_SCALED, 3, 4, CMP_CODE["="], 1)]),                          # 2*2.5 == 5.0 -> 1
        (108, 2, [ins(OP_DEC_LINEAR3, 2, 3, 4, 0 * 6 + CMP_CODE["<"])]),                     # 1.5 + 2.5 < 5.0 -> 1
        (109, 2, [ins(OP_DEC_LINEAR3, 2, 3, 4, 1 * 6 + CMP_CODE[">"])]),                     # 2*1.5 + 2.5 > 5.0 -> 1
        # List/deref QUERY + TYPEOF (24..27, 39) on #3 (HOLDER) & #1 (SUBA)
        (110, 4, [ins(OP_LIST_QUERY_TYPE_OF, 0, 2, CMP_CODE["="], 1)]),                      # 1 SUBA in (#1,#2) -> 1
        (111, 4, [ins(OP_LIST_QUERY_TYPE_OF, 0, 2, 6 + CMP_CODE["="], 1)]),                  # 1 non-SUBA -> 1
        (112, 4, [ins(OP_LIST_QUERY_TYPE_OF, 0, 2, CMP_CODE["="], 2, lit=bytes([0, 3]))]),   # SUBA|SUBB -> 2 -> 1
        (113, 4, [ins(OP_DEREF_LIST_QUERY_TYPE_OF, 2, 5, 3, CMP_CODE["="] + 12 * 1)]),        # #1.slot5 has 1 SUBB -> 1
        (114, 2, [ins(OP_INV_DEREF_TYPE_OF_COUNT, 4, 0, 1, 3, lit=bytes([CMP_CODE["="], 1]))]), # #3 refs #1 & #3.slot1 is SUBB -> 1
        (115, 2, [ins(OP_INV_FIRST_LIST_QUERY_TYPE_OF, 4, 2, 0, 1)]),                        # #3.slot0 all ISA BASE -> 1
        (116, 4, [ins(OP_LIST_QUERY_TYPE_OF_DIFF, 0, 1, 2, CMP_CODE["="])]),                 # BASE \ SUBA = {#2} != 0 -> 0
        # Geometric dimension checks (28..30) on #3 (HOLDER: slot1=#2 dim 3, slot2=#1 dim 2, slot0=(#1,#2))
        (117, 4, [ins(OP_DEREF_DIM_CMP, 1, CMP_CODE["="], 3, lit=dim_tbl)]),                 # #2.Dim == 3 -> 1
        (118, 4, [ins(OP_DEREF_DIM_CMP, 2, CMP_CODE["="], 2, lit=dim_tbl)]),                 # #1.Dim == 2 -> 1
        (119, 4, [ins(OP_DEREF_DIM_EQ_SLOT, 1, 2, lit=dim_tbl)]),                            # 3 == 2 -> 0
        (120, 4, [ins(OP_LIST_QUERY_DIM_NEQ, 0, 0, CMP_CODE["="], 1, lit=dim_tbl)]),         # (#1 dim2, #2 dim3): 1 != first -> 1
        # SlotContainsRef (31), ListLenCmpSlot (32), DerefListLenCmp (33)
        (121, 4, [ins(OP_SLOT_CONTAINS_REF, 0, 2)]),                                         # #1 in (#1,#2) -> 1
        (122, 4, [ins(OP_LIST_LEN_CMP_SLOT, 0, 3, CMP_CODE["="], 1)]),                       # len((#1,#2)) == len((#2)) + 1 -> 1
        (123, 4, [ins(OP_DEREF_LIST_LEN_CMP, 2, 5, CMP_CODE["="], 2)]),                      # len(#1.slot5) == 2 -> 1
        # ListQuerySign (34), ListElemSign (35), BlengthMod (36) on #2 (SUBB)
        (124, 3, [ins(OP_LIST_QUERY_SIGN, 2, SIGN_CODE["<>"], CMP_CODE[">"], 0)]),           # (0.0,1.0,-2.0) has 2 != 0 -> 1
        (125, 3, [ins(OP_LIST_ELEM_SIGN, 2, 2, SIGN_CODE["<"])]),                            # elem[2] = -2.0 < 0 -> 1
        (126, 3, [ins(OP_BLENGTH_MOD, 5, 8, 0)]),                                            # "0AB" => 8 bits % 8 == 0 -> 1
        # ListQueryEnum (37), SlotEnumEqDeref (38)
        (127, 4, [ins(OP_LIST_QUERY_ENUM, 3, 0, CMP_CODE["="], 1, lit=b".USERDEFINED.")]),   # (#2) has 1 .USERDEFINED. -> 1
        (128, 3, [ins(OP_SLOT_ENUM_EQ_DEREF, 0, 6, 0)]),                                     # #2.slot0 == #2.slot0 -> 1
    ]
    rc, verdicts = run_wherecli(wherecli, make_synthetic_bundle(entities, ext_rules), ifc_ext)
    assert rc == 0, rc
    got_ext = {r: v for r, _, v in verdicts}
    want_ext = {
        100: 1, 101: 1, 102: 1, 103: 0,
        104: 1, 105: 1, 106: 1, 107: 1, 108: 1, 109: 1,
        110: 1, 111: 1, 112: 1, 113: 1, 114: 1, 115: 1, 116: 0,
        117: 1, 118: 1, 119: 0, 120: 1,
        121: 1, 122: 1, 123: 1,
        124: 1, 125: 1, 126: 1,
        127: 1, 128: 1,
    }
    assert got_ext == want_ext, f"ext opcode mismatch:\ngot ={got_ext}\nwant={want_ext}"

    # 4. Malformed bytecode refusal (even when owner_class matches 0 rows!)
    bad_programs = [
        ("unknown opcode", [ins(99)]),
        ("bad const > 2", [ins(OP_CONST, 3)]),
        ("bad sign mode > 5", [ins(OP_SIGN_CHECK, 0, 6)]),
        ("bad list cmp > 5", [ins(OP_LIST_LEN_CMP, 0, 6, 0)]),
        ("bad inv flags > 11", [ins(OP_INV_COUNT_CMP, 1, 0, 12, 0)]),
        ("bad dec_scaled mode > 2", [ins(OP_DEC_CMP_SCALED, 0, 1, 0, 3)]),
        ("bad dec_linear3 mode_cmp > 17", [ins(OP_DEC_LINEAR3, 0, 1, 2, 18)]),
        ("bad blength divisor == 0", [ins(OP_BLENGTH_MOD, 0, 0, 0)]),
        ("bad extra class list odd len", [ins(OP_LIST_QUERY_TYPE_OF, 0, 1, 0, 0, lit=b"\x00")]),
        ("bad dim table kind > 5", [ins(OP_DEREF_DIM_CMP, 0, 0, 2, lit=bytes([0, 1, 6, 0]))]),
        ("truncated unary", [ins(OP_NOT)]),
        ("truncated binary", [ins(OP_AND), ins(OP_CONST, 1)]),
        ("trailing instr", [ins(OP_CONST, 1), ins(OP_CONST, 1)]),
        ("empty prog", []),
        ("depth > 128", [ins(OP_NOT)] * 129 + [ins(OP_CONST, 1)]),
    ]
    for label, prog in bad_programs:
        # Owner class 4 (HOLDER) does NOT appear in ifc_one -> must STILL refuse!
        rc, _ = run_wherecli(wherecli, make_synthetic_bundle(entities, [(0, 4, prog)]), ifc_one)
        assert rc == 1, f"malformed bytecode {label!r} was not refused (rc={rc})"

    # 5. M1: Derived marker '*' is treated as absent (NOT supplied)
    ifc_star = make_ifc(["#1=BASE(*,*,*,*,*,*,*);"])
    star_rules = [
        (0, 1, [ins(OP_EXISTS, 0)]),                       # '*' -> 0 (False)
        (1, 1, [ins(OP_ENUM_EQ, 1, lit=b".PHYSICAL.")]),   # '*' -> 2 (Unknown)
        (2, 1, [ins(OP_SIGN_CHECK, 2, SIGN_CODE[">="])]),  # '*' -> 2 (Unknown)
        (3, 1, [ins(OP_STR_NON_EMPTY, 3)]),                # '*' -> 2 (Unknown)
        (4, 1, [ins(OP_TYPE_OF, 4, 2)]),                   # '*' -> 0 (False)
        (5, 1, [ins(OP_LIST_LEN_CMP, 5, CMP_CODE["="], 0)]),  # '*' -> 2 (Unknown)
    ]
    rc, verdicts = run_wherecli(wherecli, make_synthetic_bundle(entities, star_rules), ifc_star)
    assert rc == 0, rc
    got_star = {r: v for r, _, v in verdicts}
    assert got_star == {0: 0, 1: 2, 2: 2, 3: 2, 4: 0, 5: 2}, got_star

    # 6. H1: Wrong-arity rows (e.g. #1=IFCWALL(); or #1=IFCWALL('g');) MUST be refused!
    wall_entities = [("IFCWALL", "711111111", False, 0)]
    wall_rule = [(0, 1, [ins(OP_CONST, 1)])]
    for label, line in [
        ("empty wall ()", "#1=IFCWALL();"),
        ("truncated wall ('g')", "#1=IFCWALL('g');"),
        ("extra-arg wall (10 args)", "#1=IFCWALL('g',$,$,$,$,$,$,$,$,$);"),
    ]:
        rc, _ = run_wherecli(wherecli, make_synthetic_bundle(wall_entities, wall_rule), make_ifc([line]))
        assert rc == 1, f"H1 wrong-arity {label!r} was not refused (rc={rc})"
    # Valid 9-arg wall passes
    rc, v_wall = run_wherecli(
        wherecli,
        make_synthetic_bundle(wall_entities, wall_rule),
        make_ifc(["#1=IFCWALL('0000000000000000000001',$,$,$,$,$,$,$,$);"]),
    )
    assert rc == 0 and v_wall == [(0, 1, 1)], (rc, v_wall)

    # 7. H2: Broken/cyclic/out-of-range parent tables and rule/leaf class IDs MUST be refused!
    bad_class_cases = [
        ("owner_class 0", entities, [(0, 0, [ins(OP_CONST, 1)])]),
        ("owner_class 9999", entities, [(0, 9999, [ins(OP_CONST, 1)])]),
        ("cyclic parents", [("A", "1", False, 2), ("B", "1", False, 1)], [(0, 1, [ins(OP_CONST, 1)])]),
        ("self-loop parent", [("A", "1", False, 1)], [(0, 1, [ins(OP_CONST, 1)])]),
        ("out-of-range parent", [("A", "1", False, 99)], [(0, 1, [ins(OP_CONST, 1)])]),
        ("NOT SelfTypeOf(9999)", entities, [(0, 1, [ins(OP_NOT), ins(OP_SELF_TYPE_OF, 9999)])]),
        ("TypeOf(0, 9999)", entities, [(0, 1, [ins(OP_TYPE_OF, 0, 9999)])]),
        ("TypeOf(0, 0)", entities, [(0, 1, [ins(OP_TYPE_OF, 0, 0)])]),
        ("DerefTypeOf(0, 0, 9999)", entities, [(0, 1, [ins(OP_DEREF_TYPE_OF, 0, 0, 9999)])]),
        ("InvCountCmp ref_class 9999", entities, [(0, 1, [ins(OP_INV_COUNT_CMP, 9999, 0, 6, 1)])]),
        ("InvFirstTypeOf target 9999", entities, [(0, 1, [ins(OP_INV_FIRST_TYPE_OF, 1, 0, 9999)])]),
        ("InvFirstDerefTypeOf target 9999", entities, [(0, 1, [ins(OP_INV_FIRST_DEREF_TYPE_OF, 1, 0, 0, 9999)])]),
    ]
    for label, ents, rls in bad_class_cases:
        rc, _ = run_wherecli(wherecli, make_synthetic_bundle(ents, rls), ifc_one)
        assert rc == 1, f"H2 broken class/parent case {label!r} was not refused (rc={rc})"

    # 8. Invalid #ref / duplicate ID / syntax / header refusal
    ok_rule = [(0, 1, [ins(OP_CONST, 1)])]
    bad_ifcs = [
        ("dangling ref", make_ifc(["#1=BASE(#999,$,$,$,$,$,$);"]), "4"),
        ("duplicate id", make_ifc(["#1=BASE($,$,$,$,$,$,$);", "#1=BASE($,$,$,$,$,$,$);"]), "4"),
        ("broken syntax", b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n#1=BASE($;\nENDSEC;\nEND-ISO-10303-21;\n", "4"),
        ("wrong header 4 vs 3", make_ifc(["#1=BASE($,$,$,$,$,$,$);"], schema="IFC4X3_ADD2"), "4"),
        ("wrong header 3 vs 4", make_ifc(["#1=BASE($,$,$,$,$,$,$);"], schema="IFC4"), "3"),
        ("unknown entity", make_ifc(["#1=NONEXISTENT($);"]), "4"),
    ]
    for label, bad_bytes, mode in bad_ifcs:
        rc, _ = run_wherecli(wherecli, make_synthetic_bundle(entities, ok_rule, mode=mode), bad_bytes)
        assert rc == 1, f"bad IFC {label!r} was not refused (rc={rc})"

    print(
        "Adversarial & regression tests: ALL PASSED "
        "(30 Kleene + 10 TYPEOF/$ + 28 opcodes + 10 bad bytecode + 6 M1 '*' + 4 H1 arity + 12 H2 class/parent + 6 bad IFC)"
    )


def test_m6_ref_eq_rules(wherecli: Path, schemas_dir: Path):
    """M6 regression: verify :=: / :<>: rules compile and execute on real IFC4/IFC4X3 schemas."""
    expected_ifc4 = {
        "IFCPROPERTYDEPENDENCYRELATIONSHIP.NoSelfReference",
        "IFCRELCONNECTSELEMENTS.NoSelfReference",
        "IFCRELCONNECTSPORTS.NoSelfReference",
        "IFCRELINTERFERESELEMENTS.NotSelfReference",
        "IFCRELSEQUENCE.AvoidInconsistentSequence",
    }
    comp4 = RuleCompiler(schemas_dir / "IFC4_ADD2_TC1.exp")
    compiled4, st4 = comp4.compile_all()
    keys4 = {k for _, k, _, _ in compiled4}
    assert expected_ifc4 <= keys4, f"missing M6 IFC4 rules: {expected_ifc4 - keys4}"

    comp3 = RuleCompiler(schemas_dir / "IFC4X3.exp")
    compiled3, st3 = comp3.compile_all()
    assert st4["compiled"] == 651 and st3["compiled"] == 752, (st4, st3)

    # Execute IFCRELSEQUENCE.AvoidInconsistentSequence on both passing (distinct) and failing (same ref) rows
    seq_rules = [r for r in compiled4 if r[1] == "IFCRELSEQUENCE.AvoidInconsistentSequence"]
    assert len(seq_rules) == 1
    bundle = comp4.encode_bundle(seq_rules, mode="4")
    ifc_seq = make_ifc([
        "#1=IFCTASK('0000000000000000000001',$,'T1',$,$,$,$,$,$,$,.F.,$,$);",
        "#2=IFCTASK('0000000000000000000002',$,'T2',$,$,$,$,$,$,$,.F.,$,$);",
        "#3=IFCRELSEQUENCE('0000000000000000000003',$,$,$,#1,#2,$,$,$);",
        "#4=IFCRELSEQUENCE('0000000000000000000004',$,$,$,#1,#1,$,$,$);",
    ])
    rc, verdicts = run_wherecli(wherecli, bundle, ifc_seq)
    assert rc == 0, rc
    got = {eid: v for _, eid, v in verdicts}
    assert got == {3: 1, 4: 0}, f"M6 IFCRELSEQUENCE.NoSelfReference mismatch: {got}"
    print(f"M6 :=:/:<>: regression: PASSED ({st4['compiled']}/652 IFC4 + {st3['compiled']}/752 IFC4X3 = {st4['compiled'] + st3['compiled']}/1404)")


def test_new_opcodes(wherecli: Path):
    """Ops 40..62 one by one: modes and edge cases that no schema rule reaches, and malformed operands."""
    entities = [("BASE", "1111111", False, 0), ("SUBA", "1111111", False, 1), ("SUBB", "1111111", False, 1),
                ("HOLDER", "1111", False, 0)]
    none = ["$"] * 7
    base = lambda i, name, *v: f"#{i}={name}({','.join(list(v) + none[len(v):])});"
    holder = lambda *v: f"#50=HOLDER({','.join(list(v) + none[len(v):4])});"
    shared = [base(1, "SUBA", "'a'", "(1.,0.,0.)", "#2", "#3", "(1,2)", "(IFCREAL(1.0),IFCINTEGER(2))"), base(2, "SUBB", "'b'", "(2.,0.,0.)", "#1", "#3", "(3)"),
              base(3, "SUBA", r"'\X\61'", "(1.,1.E3000000000,0.)", "#1", "#2", "(1,2)"), base(4, "SUBB"),
              base(5, "SUBB", "$", "$", "$", "#1"), base(6, "SUBB", "$", "$", "$", "$", "$", "(IFCINTEGER(7),IFCINTEGER(8))")]
    unknown, true, false = ins(OP_CONST, 2), ins(OP_CONST, 1), ins(OP_CONST, 0)
    named = [ins(OP_STR_EQ, 0, lit=b"'a'")]                      # row name = 'a': #1 T, #2 F, #3 T (decoded), #4 U
    sub_ = lambda sel, agg, body=named, slot=0: [ins(OP_SUB, slot, sel, len(body), agg), *body]
    count_ = lambda op, n: CMP_CODE[op] + 8 * n
    AND_ALL = 6
    cases = [
        # (program, HOLDER slots, verdict)
        ([ins(OP_LIST_UNIQUE_STR, 0, 0, 0)], ["(#1,#2)"], 1), ([ins(OP_LIST_UNIQUE_STR, 0, 0, 0)], ["(#1,#3)"], 0),
        ([ins(OP_LIST_UNIQUE_STR, 0, 0, 0)], ["(#1,#4)"], 0), ([ins(OP_LIST_UNIQUE_STR, 0, 0, 0)], [], 2),
        # only rows of the filter class take part, so the missing name of the SUBB row #4 does not count
        ([ins(OP_LIST_UNIQUE_STR, 0, 0, 2)], ["(#1,#2,#4)"], 1),
        ([ins(OP_WRAPPER_CHECK, 0, 0, lit=b"IFCLABEL")], ["IFCLABEL('x')"], 1),
        ([ins(OP_WRAPPER_CHECK, 0, 0, lit=b"IFCLABEL")], ["IFCTEXT('x')"], 0),
        ([ins(OP_WRAPPER_CHECK, 0, 1, lit=b"'x'")], [r"IFCLABEL('\X\78')"], 1),
        ([ins(OP_WRAPPER_CHECK, 0, 1, lit=b"'x'")], ["IFCLABEL('y')"], 0),
        ([ins(OP_SAME_TYPE_OF_SLOT, 0, 1)], ["#1", "#3"], 1), ([ins(OP_SAME_TYPE_OF_SLOT, 0, 1)], ["#1", "#2"], 0),
        ([ins(OP_LIST_UNIFORM_TYPE_OF, 0, 0)], ["(#1,#3,#1)"], 1), ([ins(OP_LIST_UNIFORM_TYPE_OF, 0, 0)], ["(#1,#3,#2)"], 0),
        ([ins(OP_LIST_UNIFORM_TYPE_OF, 0, 1)], ["(#1,#3,#2)"], 1), ([ins(OP_LIST_UNIFORM_TYPE_OF, 0, 1)], ["(#1)"], 2),
        ([ins(OP_LIST_UNIFORM_TYPE_OF, 0, 0)], ["()"], 1),
        # typed SELECT values: numbers compare by value; another type name, or none, gives UNKNOWN
        ([ins(OP_LIST_SUBSET_DEREF_LIST, 0, 1, 5)], ["(IFCREAL(10.E-1))", "#1"], 1),
        ([ins(OP_LIST_SUBSET_DEREF_LIST, 0, 1, 5)], ["(IFCINTEGER(2),IFCINTEGER(1))", "#1"], 2),
        ([ins(OP_LIST_SUBSET_DEREF_LIST, 0, 1, 5)], ["(IFCINTEGER(2),IFCREAL(1.))", "#1"], 1),
        ([ins(OP_LIST_SUBSET_DEREF_LIST, 0, 1, 5)], ["(1.)", "#1"], 2),
        # only integers in #6: a different integer is absent, also next to a value that cannot be compared
        ([ins(OP_LIST_SUBSET_DEREF_LIST, 0, 1, 5)], ["(IFCINTEGER(7))", "#6"], 1),
        ([ins(OP_LIST_SUBSET_DEREF_LIST, 0, 1, 5)], ["(IFCINTEGER(9))", "#6"], 0),
        ([ins(OP_LIST_SUBSET_DEREF_LIST, 0, 1, 5)], ["(IFCREAL(7.),IFCINTEGER(9))", "#6"], 0),
        ([ins(OP_LIST_SUBSET_DEREF_LIST, 0, 1, 5)], ["(IFCREAL(9.))", "#6"], 2),
        ([ins(OP_LIST_ALL_IN_RANGE, 0, 1, 3)], ["(1,2,3)"], 1), ([ins(OP_LIST_ALL_IN_RANGE, 0, 1, 3)], ["(1,4)"], 0),
        ([ins(OP_LIST_ALL_IN_RANGE, 0, 0, 3)], ["(-1)"], 0), ([ins(OP_LIST_ALL_IN_RANGE, 0, 0, 3)], ["()"], 1),
        ([ins(OP_LIST_ALL_IN_RANGE, 0, 0, 3)], ["(1,.X.)"], 2),
        ([ins(OP_LIST_DEREF_LIST_LEN_UNIFORM, 0, 4)], ["(#1,#3)"], 1), ([ins(OP_LIST_DEREF_LIST_LEN_UNIFORM, 0, 4)], ["(#1,#2)"], 0),
        ([ins(OP_NESTED_LIST_CHECK, 0, 1, 0)], ["((1.,2.))", "((3.,4.))"], 1),
        ([ins(OP_NESTED_LIST_CHECK, 0, 1, 0)], ["((1.,2.))", "((3.))"], 0),
        ([ins(OP_NESTED_LIST_CHECK, 0, 1, 1)], ["((1.,2.),(3.,4.))", "((1,1),(1,1))"], 1),
        ([ins(OP_NESTED_LIST_CHECK, 0, 1, 1)], ["((1.,2.),(3.,-4.))", "((1,1),(1,1))"], 0),
        ([ins(OP_NESTED_LIST_CHECK, 0, 1, 1)], ["((1.,2.),(3.))", "((1,1),(1,1))"], 1),
        # all row lengths come before any sign, so a ragged grid is never FALSE
        ([ins(OP_NESTED_LIST_CHECK, 0, 1, 1)], ["((1.,-2.),(3.))", "((1,1),(1,1))"], 1),
        ([ins(OP_NESTED_LIST_CHECK, 0, 1, 1)], ["((1.,-2.),3.)", "((1,1),(1,1))"], 2),
        ([ins(OP_NESTED_LIST_CHECK, 0, 1, 1)], ["(1.,2.)", "(1,1)"], 2),
        ([ins(OP_SLOT_REF_EQ_DEREF, 0, 1, 2)], ["#2", "#1"], 1), ([ins(OP_SLOT_REF_EQ_DEREF, 0, 1, 2)], ["#3", "#1"], 0),
        # Sub: a referenced row, the first, the last, all rows
        (sub_(0, AND_ALL), ["#1"], 1), (sub_(0, AND_ALL), ["#2"], 0), (sub_(0, AND_ALL), ["#4"], 2), (sub_(0, AND_ALL), [], 2),
        (sub_(1, AND_ALL), ["(#1,#2)"], 1), (sub_(2, AND_ALL), ["(#1,#2)"], 0), (sub_(1, AND_ALL), ["()"], 2),
        (sub_(3, AND_ALL), ["(#1,#3)"], 1), (sub_(3, AND_ALL), ["(#1,#4)"], 2), (sub_(3, AND_ALL), ["(#4,#2)"], 0),
        (sub_(3, AND_ALL), ["()"], 1), (sub_(3, AND_ALL), ["(#1,$)"], 2),
        # counts: a row with UNKNOWN is not counted
        (sub_(3, count_("=", 2)), ["(#1,#2,#3,#4)"], 1), (sub_(3, count_("=", 0)), ["(#2,#4)"], 1),
        (sub_(3, count_(">", 2)), ["(#1,#2,#3,#4)"], 0), (sub_(3, count_("=", 0)), ["()"], 1),
        # a block inside a block, then one more operand after it
        ([ins(OP_AND), *sub_(0, AND_ALL, sub_(0, AND_ALL, named, 2)), true], ["#2"], 1),
        ([ins(OP_AND), *sub_(0, AND_ALL, sub_(0, AND_ALL, named, 2)), true], ["#1"], 0),
        # If: UNKNOWN selects the second branch, and a branch may hold a block
        ([ins(OP_IF, 1, 1), true, false, unknown], [], 0), ([ins(OP_IF, 1, 1), false, false, true], [], 1),
        ([ins(OP_IF, 1, 1), unknown, false, true], [], 1),
        ([ins(OP_IF, 2, 1), ins(OP_EXISTS, 0), *sub_(0, AND_ALL), unknown], ["#1"], 1),
        ([ins(OP_IF, 2, 1), ins(OP_EXISTS, 0), *sub_(0, AND_ALL), unknown], [], 2),
        # `=` on two rows: the same row, another class, another row of the same class
        ([ins(OP_PAIR_REF_EQ, 0, 3)], ["(#1,#2)"], 1), ([ins(OP_PAIR_REF_EQ, 0, 3)], ["(#1,#3)"], 0),
        ([ins(OP_PAIR_REF_EQ, 0, 3)], ["(#1,#5)"], 2),
        ([ins(OP_PAIR_REF_EQ, 0, 3)], ["(#1)"], 2), ([ins(OP_PAIR_REF_EQ, 0, 3)], ["(#1,#4)"], 2),
        ([ins(OP_SELF_DIM_CMP, CMP_CODE["="], 2, lit=bytes([0, 4, 1, 2]))], [], 1),
        ([ins(OP_SELF_DIM_CMP, CMP_CODE["="], 3, lit=bytes([0, 4, 1, 2]))], [], 0),
        ([ins(OP_SELF_DIM_CMP, CMP_CODE["="], 2, lit=bytes([0, 1, 1, 2]))], [], 2),
        ([ins(OP_WRAPPED_SIGN, 0, SIGN_CODE[">"])], ["IFCREAL(0.5)"], 1), ([ins(OP_WRAPPED_SIGN, 0, SIGN_CODE[">"])], ["-0.5"], 0),
        ([ins(OP_WRAPPED_SIGN, 0, SIGN_CODE[">"])], ["IFCLABEL('x')"], 2), ([ins(OP_WRAPPED_SIGN, 0, SIGN_CODE[">"])], [], 2),
        # (1,0,0) and (2,0,0) are parallel. An exponent outside 32 bits is not decided.
        ([ins(OP_MINOR_NEQ, 0, 1, 1, 1)], ["#1", "#2"], 0), ([ins(OP_MINOR_NEQ, 0, 1, 1, 1)], ["#1", "#3"], 2),
        ([ins(OP_MINOR_NEQ, 0, 1, 1, 2)], ["#1", "#4"], 2),
        # classes and slots of the test table: #1 is a "pcurve" on surface #2
        ([ins(OP_BASIS_SURFACE, 4, 1, 2, 3, bytes([0, 0, 0, 0, 0]))], ["#1"], 1),
        ([ins(OP_BASIS_SURFACE, 4, 1, 2, 3, bytes([0, 0, 0, 0, 0]))], [], 2),
        ([ins(OP_BASIS_SURFACE, 2, 4, 1, 3, bytes([2, 0, 0, 0, 0]))], ["(#1,#3)"], 1),
        ([ins(OP_BASIS_SURFACE, 2, 4, 1, 3, bytes([2, 0, 0, 0, 0]))], ["(#1,#50)"], 2),   # nests without end
        ([ins(OP_BASIS_SURFACE, 1, 2, 3, 4, bytes([2, 0, 0, 0, 0]))], ["#1"], 0),
    ]
    wrong = []
    for i, (prog, slots, want) in enumerate(cases):
        rc, verdicts = run_wherecli(wherecli, make_synthetic_bundle(entities, [(0, 4, prog)]), make_ifc(shared + [holder(*slots)]))
        if rc != 0 or verdicts != [(0, 50, want)]:
            wrong.append(f"case {i} {prog} on {slots}: rc={rc}, got {verdicts}, want {want}")
    assert not wrong, "\n".join(wrong)

    X = 9999
    bad = {
        "40 filter class": ins(OP_LIST_UNIQUE_STR, 0, 0, X),
        "41 relationship class": ins(OP_INV_UNIQUE_DEF_NAMES, X, 0, 0, 1, bytes([0, 0, 1])),
        "41 definition class 0": ins(OP_INV_UNIQUE_DEF_NAMES, 1, 0, 0, 1, bytes([0, 0, 0])),
        "41 short literal": ins(OP_INV_UNIQUE_DEF_NAMES, 1, 0, 0, 1, bytes([0, 0])),
        "42 mode": ins(OP_WRAPPER_CHECK, 0, 2), "44 mode": ins(OP_LIST_UNIFORM_TYPE_OF, 0, 2),
        "46 no direction": ins(OP_BSPLINE_PARAM_CHECK, 0, 1, 2, 3), "46 direction 2": ins(OP_BSPLINE_PARAM_CHECK, 0, 1, 2, 3, b"\x02"),
        "47 mode": ins(OP_NESTED_LIST_CHECK, 0, 1, 2), "49 class": ins(OP_EDGE_LIST_CHAIN, 0, X, 0, 0, bytes(4)),
        "49 mode": ins(OP_EDGE_LIST_CHAIN, 0, 1, 3, 0, bytes(4)), "49 short literal": ins(OP_EDGE_LIST_CHAIN, 0, 1, 0, 0, bytes(3)),
        "50 mode": ins(OP_PIXEL_CHECK, 0, 1, 2, 2), "52 empty range": ins(OP_LIST_ALL_IN_RANGE, 0, 3, 2),
        "53 class": ins(OP_CORRECT_DIMENSIONS, 0, 1, X, 2, b"\0"), "54 class": ins(OP_CORRECT_UNIT_ASSIGNMENT, 0, 1, X, 1, bytes(2)),
        "54 long literal": ins(OP_CORRECT_UNIT_ASSIGNMENT, 0, 1, 1, 1, bytes(3)),
        "59 operator": ins(OP_SELF_DIM_CMP, 6, 2, lit=bytes([0, 1, 1, 0])), "59 kind": ins(OP_SELF_DIM_CMP, 0, 2, lit=bytes([0, 1, 6, 0])),
        "60 mode": ins(OP_WRAPPED_SIGN, 0, 6), "61 index": ins(OP_MINOR_NEQ, 0, 1, 0, 9),
        "62 class": ins(OP_BASIS_SURFACE, 1, 2, 3, X, bytes(5)), "62 class 0": ins(OP_BASIS_SURFACE, 0, 2, 3, 1, bytes(5)),
        "62 short literal": ins(OP_BASIS_SURFACE, 1, 2, 3, 4, bytes(4)), "63 does not exist": ins(63),
    }
    bad = {label: [instr] for label, instr in bad.items()}
    bad.update({
        "56 selector": [ins(OP_SUB, 0, 4, 1, 6), true], "56 aggregate": [ins(OP_SUB, 0, 0, 1, 7), true],
        "56 block past the end": [ins(OP_SUB, 0, 0, 2, 6), true], "56 empty block": [ins(OP_SUB, 0, 0, 0, 6), true],
        "56 length cuts an operand": [ins(OP_SUB, 0, 0, 1, 6), ins(OP_NOT), true],
        "56 length spans two programs": [ins(OP_SUB, 0, 0, 2, 6), true, true],
        "56 bad class inside": [ins(OP_SUB, 0, 0, 1, 6), ins(OP_SELF_TYPE_OF, X)],
        "56 deeper than 128": [ins(OP_SUB, 0, 0, 128 - i, 6) for i in range(128)] + [true, true],
        "57 no branches": [ins(OP_IF, 1, 1), true], "57 first length": [ins(OP_IF, 2, 1), true, true, true],
        "57 second length": [ins(OP_IF, 1, 2), true, true, true], "57 empty branch": [ins(OP_IF, 0, 1), true, true],
        "57 bad class in the branch not taken": [ins(OP_IF, 1, 1), true, true, ins(OP_SELF_TYPE_OF, X)],
    })
    accepted = []
    for label, prog in bad.items():
        # no row has the owner class, so only the bytecode check can refuse
        rc, _ = run_wherecli(wherecli, make_synthetic_bundle(entities, [(0, 4, prog)]), make_ifc(shared))
        if rc != 1:
            accepted.append(f"{label} (rc={rc})")
    assert not accepted, f"malformed bytecode was not refused: {accepted}"
    print(f"Ops 40..62: {len(cases)} hand-computed verdicts match, {len(bad)} malformed programs refused")


# ---------------------------------------------------------------------------
# Rules that need Ops 40..62: hand-computed verdicts for small models
# ---------------------------------------------------------------------------

F, T, U = 0, 1, 2


# tools/entity_rules.py compares encoded STEP strings, so it misses the first three. It also gives
# TYPEOF of an entity without the SELECT types that contain it (ISO 10303-11, 15.25), here IfcColour.
# It also takes IFCTEXT('a') and IFCLABEL('a') for different values, where the VM answers UNKNOWN.
ORACLE_DIFFERENCES = {
    ("IFCCOMPLEXPROPERTY.WR22", 103),
    ("IFCPROPERTYSET.UniquePropertyNames", 103),
    ("IFCSHAPEREPRESENTATION.CorrectItemsForType", 226),
    ("IFCFILLAREASTYLE.MaxOneColour", 101),
    ("IFCPROPERTYENUMERATEDVALUE.WR21", 104),
}


def rule_cases(x3: bool):
    """(rule, rows, {row id: verdict}). A row is (id, entity, {attribute: STEP text}).

    The verdicts come from the EXPRESS text, not from the compiler or from tools/entity_rules.py.
    """
    def rows(entity, attr, *values, start=100, **common):
        return [(start + i, entity, dict(common, **({attr: v} if v is not None else {}))) for i, v in enumerate(values)]

    point = lambda i, *xs: (i, "IfcCartesianPoint", {"Coordinates": "(" + ",".join(f"{x:.1f}" for x in xs) + ")"})
    direction = lambda i, *xs: (i, "IfcDirection", {"DirectionRatios": "(" + ",".join(f"{x:.1f}" for x in xs) + ")"})
    geo = [
        point(1, 0, 0, 0), point(2, 1, 0, 0), point(3, 1, 1, 0), point(4, 0, 0), point(5, 1, 0), point(6, 0, 0, 2),
        direction(11, 0, 0, 1), direction(12, 1, 0, 0), direction(13, 0, 1, 0), direction(14, 1, 0),
        direction(15, 0, 0, 0), direction(16, 2, 0, 0), direction(17, 0, 1, 1), direction(18, -2, 0, 0),
        (21, "IfcPolyline", {"Points": "(#1,#2)"}), (22, "IfcPolyline", {"Points": "(#4,#5)"}),
        (23, "IfcVector", {"Orientation": "#12", "Magnitude": "1."}), (24, "IfcLine", {"Pnt": "#1", "Dir": "#23"}),
        (25, "IfcAxis2Placement3D", {"Location": "#1"}), (26, "IfcAxis2Placement2D", {"Location": "#4"}),
        (27, "IfcPlane", {"Position": "#25"}), (28, "IfcPlane", {"Position": "#25"}),
        (29, "IfcCircle", {"Position": "#25", "Radius": "1."}),
    ]
    cases = []

    def case(rule, more, want):
        # keep only the shared rows that this model refers to
        used, todo = set(), [" ".join(values.values()) for _, _, values in more]
        while todo:
            for ref in set(map(int, re.findall(r"#(\d+)", todo.pop()))) - used:
                used.add(ref)
                todo += [" ".join(values.values()) for i, _, values in geo if i == ref]
        cases.append((rule, [row for row in geo if row[0] in used or row[0] in want] + list(more), want))

    # -- edges, loops, faces ------------------------------------------------
    vertex = [(30 + i, "IfcVertexPoint", {"VertexGeometry": f"#{1 + i}"}) for i in range(3)]
    edge = lambda i, a, b, curve=21: (i, "IfcEdgeCurve", {"EdgeStart": f"#{a}", "EdgeEnd": f"#{b}",
                                                          "EdgeGeometry": f"#{curve}", "SameSense": ".T."})
    oriented = lambda i, e, o: (i, "IfcOrientedEdge", {"EdgeElement": f"#{e}", "Orientation": f".{o}."})
    ring = vertex + [
        edge(40, 30, 31), edge(41, 31, 32), edge(42, 30, 32), (43, "IfcEdge", {"EdgeStart": "#32", "EdgeEnd": "#30"}),
        edge(44, 30, 31, 24), edge(45, 30, 31, 29), edge(46, 30, 31, 47),
        (47, "IfcTrimmedCurve", {"BasisCurve": "#24", "Trim1": "(IFCPARAMETERVALUE(0.))", "Trim2": "(IFCPARAMETERVALUE(1.))",
                                 "SenseAgreement": ".T.", "MasterRepresentation": ".PARAMETER."}),
        oriented(50, 40, "T"), oriented(51, 41, "T"), oriented(52, 42, "F"), oriented(53, 42, "T"), oriented(54, 43, "T"),
        oriented(55, 44, "T"), oriented(56, 45, "T"), oriented(57, 46, "T"), oriented(58, 40, "F"),
    ]
    loops = rows("IfcEdgeLoop", "EdgeList", "(#50,#51,#52)", "(#50,#51,#53)", "(#50,#51,#54)", "(#50)", "(#50,#58)",
                 "(#50,#54)", None)
    case("IFCEDGELOOP.IsClosed", ring + loops, {100: T, 101: F, 102: T, 103: F, 104: T, 105: T, 106: U})
    case("IFCEDGELOOP.IsContinuous", ring + loops, {100: T, 101: F, 102: T, 103: T, 104: T, 105: F, 106: U})
    # IfcPathHeadToTail starts from UNKNOWN
    case("IFCPATH.IsContinuous", ring + rows("IfcPath", "EdgeList", "(#50,#51,#52)", "(#50,#54)", "(#50)"),
         {100: U, 101: F, 102: U})
    bounds = ring + [(60 + i, "IfcEdgeLoop", {"EdgeList": f"(#{e})"}) for i, e in enumerate((50, 55, 56, 57, 54))]
    bounds += [(65, "IfcVertexLoop", {"LoopVertex": "#30"})]
    bounds += [(70 + i, "IfcFaceBound", {"Bound": f"#{60 + i}", "Orientation": ".T."}) for i in range(6)]
    faces = bounds + rows("IfcAdvancedFace", "Bounds", "(#70,#71,#72)", "(#73)", "(#70,#73)", "(#74)", "(#75)", "(#70,#75)",
                          FaceSurface="#27", SameSense=".T.")
    # polyline, line and conic are allowed; a trimmed curve is not; a plain IfcEdge has no EdgeGeometry
    case("IFCADVANCEDFACE.ApplicableEdgeCurves", faces, {100: T, 101: F, 102: F, 103: F, 104: T, 105: T})
    case("IFCADVANCEDFACE.RequiresEdgeCurve", faces, {100: T, 101: T, 102: T, 103: F, 104: T, 105: T})
    shells = faces + [(110, "IfcFace", {"Bounds": "(#70)"}), (111, "IfcClosedShell", {"CfsFaces": "(#100)"}),
                      (112, "IfcClosedShell", {"CfsFaces": "(#100,#110)"})]
    # the EXPRESS text counts the voids whose faces are all advanced, and asks for none
    case("IFCADVANCEDBREPWITHVOIDS.VoidsHaveAdvancedFaces",
         shells + rows("IfcAdvancedBrepWithVoids", "Voids", "(#111)", "(#111,#112)", "(#112)", start=120, Outer="#111"),
         {120: F, 121: F, 122: T})

    # -- axes ---------------------------------------------------------------
    pairs = [("#11", "#12", T), ("#12", "#16", F), ("#12", "#18", F), ("#12", "#15", F), ("#12", "#14", U), ("#14", "#12", U),
             ("#13", "#17", T), (None, "#12", T), ("#11", None, T), (None, None, T), ("#11", "#11", F),
             # #15 is (0,0,0): its product is IfcVector(Arg1, 0.0). With only two components the product is indeterminate.
             ("#15", "#12", F), ("#15", "#15", F), ("#15", "#14", U)]
    axes = lambda ent: [(100 + i, ent, {k: v for k, v in (("Location", "#1"), ("Axis", a), ("RefDirection", r)) if v})
                        for i, (a, r, _) in enumerate(pairs)]
    # The zero direction gets its own model. For it IfcCrossProduct in tools/entity_rules.py has no value, which
    # would make the rule UNKNOWN, but the geometry check refuses such a file first. So only the EXPRESS text
    # decides here: `Mag > 0.0` is UNKNOWN, IF takes the ELSE branch, and 0.0 > 0.0 is FALSE.
    zero = {100 + i for i, pair in enumerate(pairs) if "#15" in pair}
    want = {100 + i: w for i, (_, _, w) in enumerate(pairs)}
    for ent, rule in (("IfcAxis2Placement3D", "AxisToRefDirPosition"), ("IfcAxis2PlacementLinear", "WR2"))[:1 + x3]:
        for part in (want.keys() - zero, zero):
            case(f"{ent.upper()}.{rule}", [row for row in axes(ent) if row[0] in part],
                 {**{i: want[i] for i in part}, **({25: T} if ent == "IfcAxis2Placement3D" else {})})
    profile = [(31, "IfcRectangleProfileDef", {"ProfileType": ".AREA.", "XDim": "1.", "YDim": "2."}),
               (32, "IfcRectangleProfileDef", {"ProfileType": ".AREA.", "XDim": "2.", "YDim": "2."}),
               (33, "IfcCircleProfileDef", {"ProfileType": ".AREA.", "Radius": "2."}),
               (34, "IfcArbitraryClosedProfileDef", {"ProfileType": ".AREA.", "OuterCurve": "#22"}),
               (35, "IfcArbitraryClosedProfileDef", {"ProfileType": ".AREA.", "OuterCurve": "#22"}),
               (36, "IfcCartesianTransformationOperator2D", {"LocalOrigin": "#4"}),
               (37, "IfcDerivedProfileDef", {"ProfileType": ".AREA.", "ParentProfile": "#31", "Operator": "#36"}),
               (38, "IfcDerivedProfileDef", {"ProfileType": ".AREA.", "ParentProfile": "#34", "Operator": "#36"})]
    solid = dict(SweptArea="#31", Position="#25", Depth="1.")
    case("IFCEXTRUDEDAREASOLID.ValidExtrusionDirection",
         profile + rows("IfcExtrudedAreaSolid", "ExtrudedDirection", "#11", "#12", "#17", "#14", "#15", None, **solid),
         {100: T, 101: F, 102: T, 103: U, 104: U, 105: U})
    tapers = [("#31", "#32", T), ("#31", "#33", F), ("#34", "#35", F), ("#31", "#37", T), ("#32", "#37", F), ("#34", "#38", T),
              ("#31", "#38", F)]
    for ent, extra in (("IfcExtrudedAreaSolidTapered", {"ExtrudedDirection": "#11", "Depth": "1."}),
                       ("IfcRevolvedAreaSolidTapered", {"Axis": "#39", "Angle": "1."})):
        case(ent.upper() + ".CorrectProfileAssignment",
             profile + [(39, "IfcAxis1Placement", {"Location": "#1", "Axis": "#12"})]
             + [(100 + i, ent, dict(extra, SweptArea=a, EndSweptArea=b)) for i, (a, b, _) in enumerate(tapers)],
             {100 + i: w for i, (_, _, w) in enumerate(tapers)})
    turn = [(40 + i, "IfcAxis1Placement", dict(Location=loc, **({"Axis": ax} if ax else {})))
            for i, (loc, ax) in enumerate((("#1", "#12"), ("#1", "#11"), ("#1", None), ("#1", "#15"), ("#6", "#12"), ("#1", "#14")))]
    solids = profile + turn + rows("IfcRevolvedAreaSolid", "Axis", "#40", "#41", "#42", "#43", "#44", "#45", None,
                                   SweptArea="#31", Angle="1.")
    # Z is NVL(IfcNormalise(Axis), [0,0,1]); a two-component axis has no third ratio
    case("IFCREVOLVEDAREASOLID.AxisDirectionInXY", solids, {100: T, 101: F, 102: F, 103: F, 104: T, 105: U, 106: U})
    # IFC4X3 first asks whether Location is an IfcCartesianPoint, which is FALSE for a missing Axis
    case("IFCREVOLVEDAREASOLID.AxisStartInXY", solids, {100: T, 101: T, 104: F, 106: F if x3 else U})

    # -- operands and curves -------------------------------------------------
    faceset = [(50, "IfcCartesianPointList3D", {"CoordList": "((0.,0.,0.),(1.,0.,0.),(0.,1.,0.))"}),
               (51, "IfcTriangulatedFaceSet", {"Coordinates": "#50", "Closed": ".T.", "CoordIndex": "((1,2,3))"}),
               (52, "IfcTriangulatedFaceSet", {"Coordinates": "#50", "Closed": ".F.", "CoordIndex": "((1,2,3))"}),
               (53, "IfcTriangulatedFaceSet", {"Coordinates": "#50", "CoordIndex": "((1,2,3))"}),
               (54, "IfcIndexedPolygonalFace", {"CoordIndex": "(1,2,3)"}),
               (55, "IfcPolygonalFaceSet", {"Coordinates": "#50", "Closed": ".T.", "Faces": "(#54)"}),
               (56, "IfcPolygonalFaceSet", {"Coordinates": "#50", "Closed": ".F.", "Faces": "(#54)"}),
               (57, "IfcHalfSpaceSolid", {"BaseSurface": "#27", "AgreementFlag": ".T."})]
    for one, two, label in (("FirstOperand", "SecondOperand", "FirstOperandClosed"),
                            ("SecondOperand", "FirstOperand", "SecondOperandClosed")):
        case("IFCBOOLEANRESULT." + label,
             faceset + rows("IfcBooleanResult", one, "#51", "#52", "#53", "#55", "#56", "#57", None,
                            **{two: "#51", "Operator": ".UNION."}),
             {100: T, 101: F, 102: F, 103: T, 104: F, 105: T, 106: T})
    clip = profile + faceset + [
        (60, "IfcExtrudedAreaSolid", dict(solid, ExtrudedDirection="#11")),
        (61, "IfcSweptDiskSolid", {"Directrix": "#21", "Radius": "1."}),
        (62, "IfcBooleanClippingResult", {"Operator": ".DIFFERENCE.", "FirstOperand": "#60", "SecondOperand": "#57"}),
    ] + rows("IfcBooleanClippingResult", "FirstOperand", "#61", "#62", "#57", None, Operator=".DIFFERENCE.", SecondOperand="#57")
    # the schemas test for the undefined name IFCSWEPTDISCSOLID, so a swept disk does not satisfy the rule
    case("IFCBOOLEANCLIPPINGRESULT.FirstOperandType", clip, {62: T, 100: F, 101: T, 102: F, 103: F})
    segment = lambda i, code, curve=21: (i, "IfcCompositeCurveSegment",
                                         {"Transition": f".{code}.", "SameSense": ".T.", "ParentCurve": f"#{curve}"})
    pieces = [segment(60, "CONTINUOUS"), segment(61, "DISCONTINUOUS"), segment(62, "CONTSAMEGRADIENT")]
    lists = ("(#60,#62)", "(#60,#61)", "(#61,#60)", "(#61,#61)", "(#61)", None)
    case("IFCCOMPOSITECURVE.CurveContinuous", pieces + rows("IfcCompositeCurve", "Segments", *lists, SelfIntersect=".F."),
         {100: T, 101: T, 102: F, 103: F, 104: T, 105: U})
    case("IFCBOUNDARYCURVE.IsClosed", pieces + rows("IfcBoundaryCurve", "Segments", *lists, SelfIntersect=".F."),
         {100: T, 101: F, 102: T, 103: F, 104: F, 105: U})
    pcurves = [(40, "IfcPcurve", {"BasisSurface": "#27", "ReferenceCurve": "#22"}),
               (41, "IfcPcurve", {"BasisSurface": "#28", "ReferenceCurve": "#22"}),
               (42, "IfcPcurve", {"BasisSurface": "#27", "ReferenceCurve": "#22"})]
    other_class = [(45, "IfcCylindricalSurface", {"Position": "#25", "Radius": "1."}),
                   (46, "IfcPcurve", {"BasisSurface": "#45", "ReferenceCurve": "#22"})]
    # `=` compares by value: #27 and #28 are two planes that may be equal, a plane is never a cylinder
    geometry = ("(#40,#41)", "(#40,#42)", "(#40)", None, "(#40,#46)")
    on_both = dict(Curve3D="#21", MasterRepresentation=".CURVE3D.")
    case("IFCINTERSECTIONCURVE.DistinctSurfaces",
         pcurves + other_class + rows("IfcIntersectionCurve", "AssociatedGeometry", *geometry, **on_both),
         {100: U, 101: F, 102: U, 103: U, 104: T})
    case("IFCSEAMCURVE.SameSurface",
         pcurves + other_class + rows("IfcSeamCurve", "AssociatedGeometry", *geometry, **on_both),
         {100: U, 101: T, 102: U, 103: U, 104: F})
    basis = pcurves + [(43, "IfcSurfaceCurve", dict(on_both, AssociatedGeometry="(#40,#41)")),
                       (44, "IfcSurfaceCurve", dict(on_both, AssociatedGeometry="(#41)")),
                       *(segment(50 + i, "CONTINUOUS", c) for i, c in enumerate((40, 41, 43, 44, 21, 48))),
                       (48, "IfcCompositeCurveOnSurface", {"Segments": "(#50,#52)", "SelfIntersect": ".F."})]
    want = {48: T, 100: T, 101: F, 102: T, 103: F, 104: F, 105: F, 106: T, 107: F, 108: T, 109: F}
    if not x3:
        # IfcGetBasisSurface of IFC4 reads Segments[1] in every round, so later segments do not matter
        want.update({101: T, 103: T, 104: T, 107: T, 109: T})
    case("IFCCOMPOSITECURVEONSURFACE.SameSurface",
         basis + rows("IfcCompositeCurveOnSurface", "Segments", "(#50)", "(#50,#51)", "(#52,#51,#53)", "(#50,#53)",
                      "(#50,#54)", "(#54)", "(#55,#52)", "(#55,#51)", "(#52,#50)", "(#52,#50,#51)", SelfIntersect=".F."), want)
    # #100 is a composite over a pcurve, and each next row nests one deeper: four composites are read, five are not
    nested = [segment(50, "CONTINUOUS", 40)] + [segment(50 + i, "CONTINUOUS", 99 + i) for i in range(1, 5)]
    case("IFCCOMPOSITECURVEONSURFACE.SameSurface",
         pcurves[:1] + nested + rows("IfcCompositeCurveOnSurface", "Segments", *(f"(#{50 + i})" for i in range(5)),
                                     SelfIntersect=".F."), {100: T, 101: T, 102: T, 103: T, 104: U})
    trims = ("(IFCPARAMETERVALUE(0.))", "(IFCPARAMETERVALUE(0.),#1)", "(#1,#2)", "(IFCPARAMETERVALUE(0.),IFCPARAMETERVALUE(1.))",
             None)
    for this, that in (("Trim1", "Trim2"), ("Trim2", "Trim1")):
        case(f"IFCTRIMMEDCURVE.{this}ValuesConsistent",
             rows("IfcTrimmedCurve", this, *trims, BasisCurve="#24", SenseAgreement=".T.", MasterRepresentation=".PARAMETER.",
                  **{that: "(#1)"}), {100: T, 101: T, 102: F, 103: F, 104: U})
    plist = [(60, "IfcCartesianPointList3D", {"CoordList": "((0.,0.,0.),(1.,0.,0.),(1.,1.,0.),(0.,1.,0.))"})]
    line, arc = "IFCLINEINDEX", "IFCARCINDEX"
    case("IFCINDEXEDPOLYCURVE.Consecutive",
         plist + rows("IfcIndexedPolyCurve", "Segments", f"({line}((1,2)),{arc}((2,3,4)))", f"({line}((1,2)),{line}((3,4)))",
                      f"({line}((1,2,3)),{line}((3,4)),{line}((4,1)))", f"({line}((1,2)))", None, Points="#60"),
         {100: T, 101: F, 102: T, 103: T, 104: T if x3 else U})

    # -- splines -------------------------------------------------------------
    spline = dict(ControlPointsList="(#1,#2,#3,#6)", CurveForm=".UNSPECIFIED.", ClosedCurve=".F.", SelfIntersect=".F.",
                  KnotSpec=".UNSPECIFIED.")
    knots = [("3", "(4,4)", "(0.,1.)", T), ("3", "(4,3)", "(0.,1.)", F), ("3", "(4,4)", "(1.,0.)", F), ("3", "(5,3)", "(0.,1.)", F),
             ("2", "(3,1,3)", "(0.,0.5,1.)", T), ("2", "(3,1,3)", "(0.,0.,1.)", F), ("0", "(1,4)", "(0.,1.)", F),
             ("1", "(2,2,2)", "(0.,0.5,1.)", F),
             # fewer multiplicities than knots: Sum is indeterminate, but Degree < 1 or UpCp < Degree alone gives FALSE
             ("0", "(4)", "(0.,1.)", F), ("4", "(4)", "(0.,1.)", F), ("3", "(4)", "(0.,1.)", U), ("3", "(4,4)", "(0.)", F)]
    case("IFCBSPLINECURVEWITHKNOTS.ConsistentBSpline",
         [(100 + i, "IfcBSplineCurveWithKnots", dict(spline, Degree=d, KnotMultiplicities=m, Knots=k))
          for i, (d, m, k, _) in enumerate(knots)], {100 + i: w for i, (*_, w) in enumerate(knots)})
    weights = ("(1.,1.,2.,1.)", "(1.,0.,1.,1.)", "(1.,1.,1.,-1.)", "(1.,0.)")
    case("IFCRATIONALBSPLINECURVEWITHKNOTS.WeightsGreaterZero",
         rows("IfcRationalBSplineCurveWithKnots", "WeightsData", *weights,
              **dict(spline, Degree="3", KnotMultiplicities="(4,4)", Knots="(0.,1.)")), {100: T, 101: F, 102: F, 103: T})
    patch = dict(UDegree="1", VDegree="2", ControlPointsList="((#1,#2,#3),(#1,#2,#6))", SurfaceForm=".UNSPECIFIED.", UClosed=".F.",
                 VClosed=".F.", SelfIntersect=".F.", UMultiplicities="(2,2)", VMultiplicities="(3,3)", UKnots="(0.,1.)",
                 VKnots="(0.,1.)", KnotSpec=".UNSPECIFIED.")
    surface = [(100, "IfcBSplineSurfaceWithKnots", patch),
               (101, "IfcBSplineSurfaceWithKnots", dict(patch, UMultiplicities="(3,3)")),
               (102, "IfcBSplineSurfaceWithKnots", dict(patch, VMultiplicities="(2,2)")),
               (103, "IfcBSplineSurfaceWithKnots", dict(patch, UKnots="(1.,1.)")),
               (104, "IfcBSplineSurfaceWithKnots", dict(patch, VKnots="(1.,-1.)"))]
    case("IFCBSPLINESURFACEWITHKNOTS.UDirectionConstraints", surface, {100: T, 101: F, 102: T, 103: F, 104: T})
    case("IFCBSPLINESURFACEWITHKNOTS.VDirectionConstraints", surface, {100: T, 101: T, 102: F, 103: T, 104: F})
    grids = rows("IfcRationalBSplineSurfaceWithKnots", "WeightsData", "((1.,1.,1.),(1.,1.,1.))", "((1.,1.,1.),(1.,0.,1.))",
                 "((1.,1.,1.))", "((1.,1.),(1.,1.))", "((1.,-1.,1.),(1.,1.))", "((1.,-1.,1.),(1.,1.,1.))", **patch)
    case("IFCRATIONALBSPLINESURFACEWITHKNOTS.CorrespondingWeightsDataLists", grids,
         {100: T, 101: T, 102: F, 103: F, 104: T, 105: T})
    # a weight grid of another size, or with rows of different length, makes Weights indeterminate, and
    # then no `Weights[i][j] <= 0.0` is TRUE and the function returns TRUE
    case("IFCRATIONALBSPLINESURFACEWITHKNOTS.WeightValuesGreaterZero", grids, {100: T, 101: F, 102: T, 103: T, 104: T, 105: F})

    # -- properties ----------------------------------------------------------
    single = lambda i, name: (i, "IfcPropertySingleValue", {"Name": name} if name else {})
    props = [single(30, "'A'"), single(31, "'B'"), single(32, "'A'"), single(33, None), single(34, r"'\X\41'")]
    prop_lists = ("(#30,#31)", "(#30,#32)", "(#30,#33)", "(#30,#34)")
    want = {100: T, 101: F, 102: F, 103: F}
    case("IFCCOMPLEXPROPERTY.WR22", props + rows("IfcComplexProperty", "HasProperties", *prop_lists, Name="'C'", UsageName="'u'"), want)
    guid = "'0000000000000000000001'"
    case("IFCPROPERTYSET.UniquePropertyNames",
         props + rows("IfcPropertySet", "HasProperties", *prop_lists, GlobalId=guid, Name="'P'"), want)
    length = lambda i, name: (i, "IfcQuantityLength", {"Name": name, "LengthValue": "1."})
    quantities = [length(30, "'A'"), length(31, "'B'"), length(32, "'A'")]
    case("IFCELEMENTQUANTITY.UniqueQuantityNames",
         quantities + rows("IfcElementQuantity", "Quantities", "(#30,#31)", "(#30,#32)", GlobalId=guid), {100: T, 101: F})
    case("IFCPHYSICALCOMPLEXQUANTITY.UniqueQuantityNames",
         quantities + rows("IfcPhysicalComplexQuantity", "HasQuantities", "(#30,#31)", "(#30,#32)", Name="'C'", Discrimination="'d'"),
         {100: T, 101: F})
    template = lambda i, name: (i, "IfcSimplePropertyTemplate", dict(GlobalId=guid, **({"Name": name} if name else {})))
    templates = [template(30, "'A'"), template(31, "'B'"), template(32, "'A'"), template(33, None)]
    for ent in ("IfcComplexPropertyTemplate", "IfcPropertySetTemplate"):
        case(ent.upper() + ".UniquePropertyNames",
             templates + rows(ent, "HasPropertyTemplates", "(#30,#31)", "(#30,#32)", "(#30,#33)", GlobalId=guid),
             {100: T, 101: F, 102: F})
    pset = lambda i, name: (i, "IfcPropertySet", dict(GlobalId=guid, HasProperties="(#30)", **({"Name": name} if name else {})))
    psets = props + [pset(40, "'P'"), pset(41, "'Q'"), pset(42, "'P'"), pset(43, None),
                     (44, "IfcElementQuantity", {"GlobalId": guid, "Name": "'P'", "Quantities": "(#45)"}), length(45, "'L'")]
    # only the names of IfcPropertySet count, and a missing name fails
    case("IFCTYPEOBJECT.UniquePropertySetNames",
         psets + rows("IfcTypeObject", "HasPropertySets", "(#40,#41)", "(#40,#42)", "(#40,#44)", "(#40,#43)", None,
                      GlobalId=guid, Name="'T'"), {100: T, 101: F, 102: T, 103: F, 104: T})
    wall = [(100 + i, "IfcWall", {"GlobalId": guid}) for i in range(6)]
    defines = lambda i, wall_id, what: (i, "IfcRelDefinesByProperties", {"GlobalId": guid, "RelatedObjects": f"(#{wall_id})",
                                                                         "RelatingPropertyDefinition": what})
    links = [defines(60, 101, "#40"), defines(61, 101, "#41"), defines(62, 102, "#40"), defines(63, 102, "#42"),
             defines(64, 103, "#40"), defines(65, 103, "#40"), defines(66, 104, "IFCPROPERTYSETDEFINITIONSET((#40,#42))"),
             defines(67, 105, "IFCPROPERTYSETDEFINITIONSET((#40,#41))"), defines(68, 105, "#44")]
    # the same definition twice is one member of the set of definitions
    case("IFCOBJECT.UniquePropertySetNames", psets + wall + links, {100: T, 101: T, 102: F, 103: T, 104: F, 105: T})
    lm, pr = "IFCLENGTHMEASURE(1.)", "IFCPRESSUREMEASURE(1.)"
    for rule, a, b in (("SameUnitUpperLower", "UpperBoundValue", "LowerBoundValue"),
                       ("SameUnitUpperSet", "UpperBoundValue", "SetPointValue"),
                       ("SameUnitLowerSet", "LowerBoundValue", "SetPointValue")):
        values = [(lm, lm, T), (lm, pr, F), (lm, None, T), (None, lm, T), (lm, "IFCPOSITIVELENGTHMEASURE(1.)", F)]
        case("IFCPROPERTYBOUNDEDVALUE." + rule,
             [(100 + i, "IfcPropertyBoundedValue", {k: v for k, v in (("Name", "'N'"), (a, x), (b, y)) if v})
              for i, (x, y, _) in enumerate(values)], {100 + i: w for i, (*_, w) in enumerate(values)})
    label = lambda *names: "(" + ",".join(f"IFCLABEL('{n}')" for n in names) + ")"
    mixed = "(IFCLABEL('a'),IFCINTEGER(1))"
    enumeration = [(30, "IfcPropertyEnumeration", {"Name": "'E'", "EnumerationValues": label("a", "b")})]
    case("IFCPROPERTYENUMERATEDVALUE.WR21",
         enumeration + rows("IfcPropertyEnumeratedValue", "EnumerationValues", label("a"), label("a", "b"), label("c"),
                            label("a", "c"), "(IFCTEXT('a'))", None, "(IFCTEXT('a'),IFCLABEL('c'))", Name="'N'", EnumerationReference="#30"),
         # IFCTEXT and IFCLABEL are both strings, so IFCTEXT('a') may be IN the list; IFCLABEL('c') is not
         {100: T, 101: T, 102: F, 103: F, 104: U, 105: T, 106: F})
    same = {100: T, 101: F, 102: T}
    case("IFCPROPERTYENUMERATION.WR01",
         rows("IfcPropertyEnumeration", "EnumerationValues", label("a", "b"), mixed, label("a"), Name="'E'"), same)
    case("IFCPROPERTYLISTVALUE.WR31", rows("IfcPropertyListValue", "ListValues", label("a", "b"), mixed, label("a"), Name="'E'"), same)
    for rule, attr in (("WR22", "DefiningValues"), ("WR23", "DefinedValues")):
        case("IFCPROPERTYTABLEVALUE." + rule,
             rows("IfcPropertyTableValue", attr, label("a", "b"), mixed, label("a"), None, Name="'E'"), {**same, 103: T})

    # -- styles, textures, tables --------------------------------------------
    widths = ("IFCPOSITIVELENGTHMEASURE(1.)", "IFCDESCRIPTIVEMEASURE('by layer')", "IFCDESCRIPTIVEMEASURE('thick')",
              "IFCRATIOMEASURE(1.)", "IFCLENGTHMEASURE(1.)", None)
    case("IFCCURVESTYLE.MeasureOfWidth", rows("IfcCurveStyle", "CurveWidth", *widths, CurveColour="#30") + [
        (30, "IfcColourRgb", {"Red": "0.", "Green": "0.", "Blue": "0."})], {100: T, 101: T, 102: F, 103: F, 104: F, 105: T})
    case("IFCTEXTSTYLEFONTMODEL.MeasureOfFontSize",
         rows("IfcTextStyleFontModel", "FontSize", "IFCLENGTHMEASURE(2.)", "IFCPOSITIVELENGTHMEASURE(2.)", "IFCLENGTHMEASURE(0.)",
              "IFCLENGTHMEASURE(-1.)", "IFCRATIOMEASURE(2.)", "IFCDESCRIPTIVEMEASURE('x')", Name="'F'", FontFamily="('A')"),
         {100: T, 101: T, 102: F, 103: F, 104: F, 105: F})
    fills = [(30, "IfcColourRgb", {"Red": "0.", "Green": "0.", "Blue": "0."}), (31, "IfcDraughtingPreDefinedColour", {"Name": "'red'"}),
             (32, "IfcExternallyDefinedHatchStyle", {"Location": "'a'"}), (33, "IfcExternallyDefinedHatchStyle", {"Location": "'b'"}),
             (34, "IfcFillAreaStyleHatching", {"HatchLineAppearance": "#36", "StartOfNextHatchLine": "IFCPOSITIVELENGTHMEASURE(1.)",
                                               "HatchLineAngle": "0."}),
             (35, "IfcFillAreaStyleTiles", {"TilingPattern": "(#23,#23)", "Tiles": "(#37)", "TilingScale": "1."}),
             (36, "IfcCurveStyle", {"CurveColour": "#30"}), (37, "IfcStyledItem", {"Styles": "(#36)"})]
    fill = [("(#30)", T, T), ("(#30,#31)", F, F), ("(#32)", T, T), ("(#32,#33)", T, F), ("(#32,#30)", T, F), ("(#32,#34)", T, F),
            ("(#30,#34)", T, T), ("(#34,#35)", T, F), ("(#30,#35)", T, T)]
    for col, rule in ((1, "MaxOneColour"), (2, "ConsistentHatchStyleDef")):
        case("IFCFILLAREASTYLE." + rule, fills + rows("IfcFillAreaStyle", "FillStyles", *(f[0] for f in fill)),
             {100 + i: f[col] for i, f in enumerate(fill)})
    pixels = [("2", "1", '("0FF","0AA")', T, T), ("2", "1", '("0FF","0AAAA")', T, F), ("1", "1", '("0FF","0AA")', F, T),
              ("2", "2", '("0FF","0AA","0AA")', F, T), ("2", "1", '("14","14")', T, F)]
    for col, rule in ((3, "SizeOfPixelList"), (4, "PixelAsByteAndSameLength")):
        case("IFCPIXELTEXTURE." + rule,
             [(100 + i, "IfcPixelTexture", {"RepeatS": ".T.", "RepeatT": ".T.", "Width": p[0], "Height": p[1],
                                            "ColourComponents": "1", "Pixel": p[2]}) for i, p in enumerate(pixels)],
             {100 + i: p[col] for i, p in enumerate(pixels)})
    cells = lambda i, n, head: (i, "IfcTableRow", dict(**({"RowCells": label(*"abc"[:n])} if n else {}),
                                                       **({"IsHeading": f".{head}."} if head else {})))
    table = [cells(30, 2, "T"), cells(31, 2, "F"), cells(32, 1, "F"), cells(33, 2, "T"), cells(34, 2, None), cells(35, 0, "F")]
    tables = table + rows("IfcTable", "Rows", "(#30,#31)", "(#30,#32)", "(#30,#33)", "(#31,#34)", "(#31,#35)", None)
    # QUERY drops a row whose comparison is UNKNOWN; without Rows the size itself is indeterminate
    case("IFCTABLE.WR1", tables, {100: T, 101: F, 102: T, 103: T, 104: T, 105: U})
    case("IFCTABLE.WR2", tables, {100: T, 101: T, 102: F, 103: T, 104: T, 105: U})

    # -- units ---------------------------------------------------------------
    exponents = lambda i, *xs: (i, "IfcDimensionalExponents", dict(zip(
        ("LengthExponent", "MassExponent", "TimeExponent", "ElectricCurrentExponent", "ThermodynamicTemperatureExponent",
         "AmountOfSubstanceExponent", "LuminousIntensityExponent"), map(str, xs))))
    si = lambda i, kind, name: (i, "IfcSIUnit", {"UnitType": f".{kind}.", "Name": f".{name}."})
    named = [exponents(30, 1, 0, 0, 0, 0, 0, 0), exponents(31, 2, 1, -2, 0, 0, 0, 0), si(100, "LENGTHUNIT", "METRE"),
             si(101, "LENGTHUNIT", "SQUARE_METRE"), si(102, "ENERGYUNIT", "JOULE"), si(103, "FORCEUNIT", "JOULE"),
             (104, "IfcContextDependentUnit", {"Dimensions": "#30", "UnitType": ".LENGTHUNIT.", "Name": "'x'"}),
             (105, "IfcContextDependentUnit", {"Dimensions": "#30", "UnitType": ".MASSUNIT.", "Name": "'x'"}),
             (106, "IfcContextDependentUnit", {"Dimensions": "#31", "UnitType": ".ENERGYUNIT.", "Name": "'x'"}),
             (107, "IfcContextDependentUnit", {"Dimensions": "#30", "UnitType": ".USERDEFINED.", "Name": "'x'"}),
             si(108, "RADIOACTIVITYUNIT", "BECQUEREL")]
    case("IFCNAMEDUNIT.WR1", named, {100: T, 101: F, 102: T, 103: F, 104: T, 105: F, 106: T, 107: U, 108: T})
    element = lambda i, e: (i, "IfcDerivedUnitElement", {"Unit": "#100", "Exponent": str(e)})
    parts = [si(100, "LENGTHUNIT", "METRE"), element(40, 1), element(41, 2)]
    case("IFCDERIVEDUNIT.WR1", parts + rows("IfcDerivedUnit", "Elements", "(#40,#41)", "(#40)", "(#41)", start=110,
                                            UnitType=".AREADENSITYUNIT."), {110: T, 111: F, 112: T})
    units = [si(40, "LENGTHUNIT", "METRE"), si(41, "AREAUNIT", "SQUARE_METRE"), si(42, "LENGTHUNIT", "METRE"),
             (43, "IfcMonetaryUnit", {"Currency": "'CHF'"}), (44, "IfcMonetaryUnit", {"Currency": "'EUR'"}),
             (47, "IfcDerivedUnitElement", {"Unit": "#40", "Exponent": "2"}),
             (45, "IfcDerivedUnit", {"Elements": "(#47)", "UnitType": ".MASSDENSITYUNIT."}),
             (46, "IfcDerivedUnit", {"Elements": "(#47)", "UnitType": ".MASSDENSITYUNIT."}),
             (48, "IfcDerivedUnit", {"Elements": "(#47)", "UnitType": ".USERDEFINED."}),
             (49, "IfcDerivedUnit", {"Elements": "(#47)", "UnitType": ".USERDEFINED."})]
    case("IFCUNITASSIGNMENT.WR01",
         units + rows("IfcUnitAssignment", "Units", "(#40,#41,#43,#45)", "(#40,#42)", "(#43,#44)", "(#45,#46)", "(#48,#49)"),
         {100: T, 101: F, 102: F, 103: F, 104: T})

    # -- placements and contexts ---------------------------------------------
    chain = [(40, "IfcLocalPlacement", {"RelativePlacement": "#25"}), (41, "IfcLocalPlacement", {"RelativePlacement": "#26"}),
             (42, "IfcGridAxis", {"AxisCurve": "#22", "SameSense": ".T."}),
             (43, "IfcVirtualGridIntersection", {"IntersectingAxes": "(#42,#42)", "OffsetDistances": "(0.,0.)"}),
             (44, "IfcGridPlacement", {"PlacementLocation": "#43"})]
    placed = [("#40", "#25", T), ("#40", "#26", T), ("#41", "#25", F), ("#41", "#26", T), ("#44", "#25", U)]
    case("IFCLOCALPLACEMENT.WR21",
         chain + [(100 + i, "IfcLocalPlacement", {"PlacementRelTo": p, "RelativePlacement": a})
                  for i, (p, a, _) in enumerate(placed)], {40: T, 41: T, **{100 + i: w for i, (*_, w) in enumerate(placed)}})
    context = lambda i, north: (i, "IfcGeometricRepresentationContext", dict(
        CoordinateSpaceDimension="3", WorldCoordinateSystem="#25", **({"TrueNorth": north} if north else {})))
    inner = lambda i, parent: (i, "IfcGeometricRepresentationSubContext", {"ParentContext": parent, "TargetView": ".PLAN_VIEW."})
    case("IFCGEOMETRICREPRESENTATIONCONTEXT.North2D",
         [context(100, "#14"), context(101, "#12"), context(102, None), inner(103, "#100"), inner(104, "#101"), inner(105, "#102"),
          inner(106, "#104")], {100: T, 101: F, 102: T, 103: T, 104: F, 105: T, 106: F})

    # -- representations -----------------------------------------------------
    items = profile + faceset + [
        (60, "IfcExtrudedAreaSolid", dict(solid, ExtrudedDirection="#11")),
        (61, "IfcExtrudedAreaSolidTapered", dict(solid, ExtrudedDirection="#11", EndSweptArea="#32")),
        (62, "IfcGeometricSet", {"Elements": "(#21,#27)"}), (63, "IfcGeometricCurveSet", {"Elements": "(#21,#1)"}),
        (64, "IfcGeometricSet", {"Elements": "(#21)"}), (65, "IfcAnnotationFillArea", {"OuterBoundary": "#22"}),
        (66, "IfcBoundingBox", {"Corner": "#1", "XDim": "1.", "YDim": "1.", "ZDim": "1."}),
        (67, "IfcGeometricRepresentationContext", {"CoordinateSpaceDimension": "3", "WorldCoordinateSystem": "#25"}),
        (68, "IfcSweptDiskSolid", {"Directrix": "#21", "Radius": "1."}),
        (69, "IfcSurfaceCurve", dict(on_both, AssociatedGeometry="(#40)")), pcurves[0],
    ]
    shapes = [
        ("'Curve2D'", "(#22)", T), ("'Curve2D'", "(#22,#21)", F), ("'Curve3D'", "(#21,#24,#29)", T), ("'Curve3D'", "(#22)", F),
        ("'Curve3D'", "(#69)", F), ("'Curve'", "(#21,#22)", T), ("'Curve'", "(#1)", F), ("'Surface2D'", "(#27)", F),
        ("'Surface3D'", "(#27)", T), ("'Annotation2D'", "(#22,#65,#4)", T), ("'Annotation2D'", "(#22,#27)", F),
        ("'GeometricCurveSet'", "(#63,#64)", T), ("'GeometricCurveSet'", "(#62)", F), ("'GeometricCurveSet'", "(#21,#1)", T),
        ("'SweptSolid'", "(#60)", T), ("'SweptSolid'", "(#60,#61)", F), ("'AdvancedSweptSolid'", "(#60,#61,#68)", T),
        ("'BoundingBox'", "(#66)", T), ("'BoundingBox'", "(#66,#66)", F), ("'Tessellation'", "(#51)", T),
        ("'SolidModel'", "(#60,#51)", F), ("'SurfaceOrSolidModel'", "(#60,#51)", T), ("'NoSuchType'", "(#60)", U), (None, "(#60)", U),
        ("'Point'", "(#1)", T), ("'Point'", "(#50)", T if x3 else F), (r"'Swept\X\53olid'", "(#60)", T),
        ("'sweptsolid'", "(#60)", U),
    ]
    case("IFCSHAPEREPRESENTATION.CorrectItemsForType",
         items + [(200 + i, "IfcShapeRepresentation", dict(ContextOfItems="#67", RepresentationIdentifier="'Body'", Items=lst,
                                                           **({"RepresentationType": kind} if kind else {})))
                  for i, (kind, lst, _) in enumerate(shapes)], {200 + i: w for i, (*_, w) in enumerate(shapes)})
    topology = [("'Vertex'", "(#30,#31)", T), ("'Edge'", "(#40,#43)", T), ("'Edge'", "(#40,#30)", F), ("'Face'", "(#110)", T),
                ("'Shell'", "(#111)", T), ("'Shell'", "(#110)", F), ("'Undefined'", "(#30)", T), ("'Solid'", "(#30)", U),
                (None, "(#30)", U), ("'Path'", "(#30)", F)]
    case("IFCTOPOLOGYREPRESENTATION.WR23",
         shells + [(67, "IfcGeometricRepresentationContext", {"CoordinateSpaceDimension": "3", "WorldCoordinateSystem": "#25"})]
         + [(200 + i, "IfcTopologyRepresentation", dict(ContextOfItems="#67", Items=lst, **({"RepresentationType": kind} if kind else {})))
            for i, (kind, lst, _) in enumerate(topology)], {200 + i: w for i, (*_, w) in enumerate(topology)})

    # -- relationships -------------------------------------------------------
    walls = [(30, "IfcWall", {"GlobalId": guid}), (31, "IfcWall", {"GlobalId": guid})]
    for rule, this, that in (("NormalizedRelatingPriorities", "RelatingPriorities", "RelatedPriorities"),
                             ("NormalizedRelatedPriorities", "RelatedPriorities", "RelatingPriorities")):
        case("IFCRELCONNECTSPATHELEMENTS." + rule,
             walls + rows("IfcRelConnectsPathElements", this, "()", "(0,100,50)", "(0,101)", "(-1)", "(100)", GlobalId=guid,
                          RelatingElement="#30", RelatedElement="#31", RelatedConnectionType=".ATEND.",
                          RelatingConnectionType=".ATSTART.", **{that: "(7000)"}), {100: T, 101: T, 102: F, 103: F, 104: T})
    if not x3:
        things = walls + [(32, "IfcTask", {"GlobalId": guid, "IsMilestone": ".F."}), (33, "IfcGroup", {"GlobalId": guid}),
                          (34, "IfcProject", {"GlobalId": guid})]
        assigned = [(".PRODUCT.", "(#30,#31)", T), (".PRODUCT.", "(#30,#32)", F), (".PROCESS.", "(#32)", T), (".GROUP.", "(#33)", T),
                    (".NOTDEFINED.", "(#30,#32)", T), (None, "(#30,#32)", T), (".PROJECT.", "(#34)", T), (".ACTOR.", "(#30)", F),
                    (".CONTROL.", "(#30)", F), (".RESOURCE.", "(#30)", F)]
        case("IFCRELASSIGNS.WR1",
             things + [(100 + i, "IfcRelAssignsToGroup", dict(GlobalId=guid, RelatedObjects=o, RelatingGroup="#33",
                                                             **({"RelatedObjectsType": k} if k else {})))
                       for i, (k, o, _) in enumerate(assigned)], {100 + i: w for i, (*_, w) in enumerate(assigned)})
        return cases

    # -- rules that only IFC4X3 has, or states over more rows ----------------
    crs = [(30, "IfcProjectedCRS", {"Name": "'EPSG:2056'"}),
           (31, "IfcGeometricRepresentationContext", {"CoordinateSpaceDimension": "3", "WorldCoordinateSystem": "#25"})]
    angle = "IFCPLANEANGLEMEASURE(1.)"
    coords = [(lm, lm, T), (angle, angle, T), (lm, angle, F), ("IFCPOSITIVELENGTHMEASURE(1.)", lm, T), ("IFCRATIOMEASURE(1.)", lm, F),
              (None, lm, F)]
    case("IFCRIGIDOPERATION.SameCoordinateType",
         crs + [(100 + i, "IfcRigidOperation", {k: v for k, v in (("SourceCRS", "#31"), ("TargetCRS", "#30"), ("FirstCoordinate", a),
                                                                  ("SecondCoordinate", b)) if v})
                for i, (a, b, _) in enumerate(coords)], {100 + i: w for i, (*_, w) in enumerate(coords)})
    along = lambda i, **offsets: (i, "IfcPointByDistanceExpression", dict(DistanceAlong="IFCLENGTHMEASURE(1.)", BasisCurve="#21", **offsets))
    stations = profile + [along(40), along(41, OffsetLongitudinal="1."), along(42, OffsetLateral="1."), along(43, OffsetVertical="1.")]
    stations += [(50 + i, "IfcAxis2PlacementLinear", {"Location": f"#{p}"}) for i, p in enumerate((40, 41, 42, 43, 1))]
    positions = ("(#50,#50)", "(#50,#51)", "(#50,#52)", "(#53,#50)", "(#54,#54)")
    case("IFCSECTIONEDSOLIDHORIZONTAL.NoLongitudinalOffsets",
         stations + rows("IfcSectionedSolidHorizontal", "CrossSectionPositions", *positions, Directrix="#21", CrossSections="(#31,#32)"),
         {100: T, 101: F, 102: T, 103: T, 104: T})
    case("IFCSECTIONEDSURFACE.NoOffsets",
         stations + rows("IfcSectionedSurface", "CrossSectionPositions", *positions, Directrix="#21", CrossSections="(#31,#32)"),
         {100: T, 101: F, 102: F, 103: F, 104: T})
    sections = ("(#31,#32)", "(#31,#33)", "(#34,#35)")
    case("IFCSECTIONEDSOLID.SectionsSameType",
         stations + rows("IfcSectionedSolidHorizontal", "CrossSections", *sections, Directrix="#21", CrossSectionPositions="(#50,#50)"),
         {100: T, 101: F, 102: T})
    case("IFCSECTIONEDSURFACE.SectionsSameType",
         stations + rows("IfcSectionedSurface", "CrossSections", *sections, Directrix="#21", CrossSectionPositions="(#50,#50)"),
         {100: T, 101: F, 102: T})
    paths = plist + [(61, "IfcIndexedPolyCurve", {"Points": "#60"}), (62, "IfcIndexedPolyCurve", {"Points": "#60", "Segments": f"({line}((1,2)))"})]
    case("IFCSWEPTDISKSOLIDPOLYGONAL.DirectrixIsPolyline",
         paths + rows("IfcSweptDiskSolidPolygonal", "Directrix", "#21", "#61", "#62", "#24", None, Radius="1."),
         {100: T, 101: T, 102: F, 103: F, 104: F})
    return cases


def render_rows(comp: RuleCompiler, rows) -> list[str]:
    """STEP lines for rows. An attribute without a value is $, and a derived one is *."""
    lines = []
    for ident, entity, values in rows:
        fields = comp.graph.entities[entity.upper()]["fields"]
        unknown = set(values) - {f[0] for f in fields if not f[3]}
        assert not unknown, f"{comp.schema} {entity}: no attribute {unknown}"
        args = ["*" if derived else values.get(name, "$") for name, _type, _optional, derived in fields]
        lines.append(f"#{ident}={entity.upper()}({','.join(args)});")
    return lines


def test_rule_semantics(wherecli: Path, schemas_dir: Path, dist_dir: Path):
    """Run each rule that Ops 40..62 made compilable on a small model with hand-computed verdicts."""
    base = {"IFC4_ADD2_TC1.exp": ("IFC4", "4"), "IFC4X3.exp": ("IFC4X3_ADD2", "3")}
    total, agreed, silent, tested = 0, 0, Counter(), Counter()
    for fname, (header, mode) in base.items():
        comp = RuleCompiler(schemas_dir / fname)
        compiled, _ = comp.compile_all()
        by_key = {key: (rid, key, owner, prog) for rid, key, owner, prog in compiled}
        cases = rule_cases(comp.is_x3)
        covered = {rule for rule, _, _ in cases}
        needed = {key for key, (_, _, _, prog) in by_key.items() if any(i[0] >= 40 for i in prog)}
        assert not needed - covered, f"{comp.schema}: rules without a hand-computed case: {sorted(needed - covered)}"
        for rule, rows, want in cases:
            ifc = make_ifc(render_rows(comp, rows), schema=header)
            rc, verdicts = run_wherecli(wherecli, comp.encode_bundle([by_key[rule]], mode=mode), ifc)
            assert rc == 0, f"{comp.schema} {rule}: wherecli refused the model"
            got = {eid: v for _, eid, v in verdicts}
            assert {k: got.get(k) for k in want} == want, f"{comp.schema} {rule}:\n got {got}\nwant {want}"
            total += len(want)
            tested[comp.schema] += 1
            # tools/entity_rules.py is a second reference where it implements the rule
            try:
                oracle = run_python_entity_rules(ifc, schemas_dir / fname, dist_dir)
            except (ValueError, KeyError) as exc:
                silent[f"model refused by the graph check ({type(exc).__name__})"] += len(want)
                continue
            for eid, v in want.items():
                state = oracle[(rule, eid)]
                if state == "unsupported":
                    silent[f"no Python implementation: {rule}"] += 1
                else:
                    assert (state == TRI_TO_LABEL[v]) != ((rule, eid) in ORACLE_DIFFERENCES), (
                        f"{comp.schema} {rule} #{eid}: tools/entity_rules.py says {state}, EXPRESS says {TRI_TO_LABEL[v]}")
                    agreed += state == TRI_TO_LABEL[v]
    print(f"Rule semantics: {dict(tested)} rules, {total} hand-computed verdicts match; "
          f"tools/entity_rules.py confirms {agreed}, and gives no answer for {sum(silent.values())}, "
          f"and differs as documented on {total - agreed - sum(silent.values())}")
    for reason, n in sorted(silent.items()):
        print(f"  {n:4d}  {reason}")


# Applications in the parity files for which tools/entity_rules.py has no answer. test_rule_semantics covers these rules.
ORACLE_SILENT = {"IFCGEOMETRICREPRESENTATIONCONTEXT.North2D"}


def split_oracle(vm_map, py_compiled):
    """(mismatches, applications without an oracle answer). Only the rules in ORACLE_SILENT may have none."""
    silent = [k for k in vm_map if py_compiled[k] == "unsupported"]
    assert {k[0] for k in silent} <= ORACLE_SILENT, f"no oracle answer: {sorted({k[0] for k in silent} - ORACLE_SILENT)}"
    skip = set(silent)
    return [(k, vm_map[k], py_compiled[k]) for k in vm_map if k not in skip and vm_map[k] != py_compiled[k]], silent


def test_ac20_parity(wherecli: Path, ifc4_schema: Path, ac20_path: Path, dist_dir: Path):
    """Verify 100% parity on AC20-FZK-Haus.ifc against tools/entity_rules.py (passes + failures)."""
    comp = RuleCompiler(ifc4_schema)
    compiled, stats = comp.compile_all()
    bundle = comp.encode_bundle(compiled, mode="4")
    src = ac20_path.read_bytes()

    rc, verdicts = run_wherecli(wherecli, bundle, src)
    assert rc == 0, f"wherecli refused AC20 with rc={rc}"

    id_to_key = {rid: key for rid, key, _, _ in compiled}
    vm_map = {(id_to_key[rid], eid): TRI_TO_LABEL[v] for rid, eid, v in verdicts}
    assert len(vm_map) == len(verdicts), "duplicate (rule, row) emitted"

    py_map = run_python_entity_rules(src, ifc4_schema, dist_dir)

    compiled_keys = set(id_to_key.values())
    py_compiled = {k: v for k, v in py_map.items() if k[0] in compiled_keys}
    assert set(vm_map) == set(py_compiled), (
        f"application domain mismatch: only_vm={len(set(vm_map) - set(py_compiled))}, "
        f"only_py={len(set(py_compiled) - set(vm_map))}"
    )

    mismatches, silent = split_oracle(vm_map, py_compiled)
    assert not silent, f"AC20 applications without an oracle answer: {silent[:10]}"
    assert not mismatches, f"AC20 mismatches ({len(mismatches)}): {mismatches[:10]}"

    vm_fails = Counter(k[0] for k, v in vm_map.items() if v == "fail")
    expected_fails = Counter({
        "IFCSHAPEMODEL.WR11": 140,
        "IFCQUANTITYLENGTH.WR22": 9,
        "IFCRELSPACEBOUNDARY.CorrectPhysOrVirt": 5,
        "IFCTYPEOBJECT.NameRequired": 2,
        "IFCOWNERHISTORY.CorrectChangeAction": 1,
    })
    assert vm_fails == expected_fails, f"AC20 failing rules mismatch: got {vm_fails}, expected {expected_fails}"
    vm_counts = Counter(vm_map.values())
    print(
        f"AC20 parity ({ac20_path.name}, sha256={hashlib.sha256(src).hexdigest()[:12]}): "
        f"100% match across {len(vm_map)} applications "
        f"({vm_counts['pass']} pass, {vm_counts['fail']} fail, {vm_counts['unknown']} unknown) — "
        f"all 5 failing rules = {sum(vm_fails.values())}/157!"
    )
    return {"applications": len(vm_map), "counts": dict(vm_counts), "failing_rules": dict(sorted(vm_fails.items()))}


def test_corpus_115_parity(wherecli: Path, ifc_lite: Path, dist_dir: Path):
    """Verify 100% parity across IFC-Lite's 2 base models and all 115 validation mutations."""
    schemas_dir = ifc_lite / "packages/codegen/schemas"
    corpus = ifc_lite / "packages/validate/parity/corpus"
    entries = json.loads((corpus / "manifest.json").read_bytes())
    assert len(entries) == 115, len(entries)

    compilers = {
        "IFC4": RuleCompiler(schemas_dir / "IFC4_ADD2_TC1.exp"),
        "IFC4X3_ADD2": RuleCompiler(schemas_dir / "IFC4X3.exp"),
    }
    compiled_data = {}
    for rev, comp in compilers.items():
        compiled, stats = comp.compile_all()
        compiled_data[rev] = (
            comp.schema_path,
            comp.encode_bundle(compiled),
            {rid: key for rid, key, _, _ in compiled},
            stats,
        )

    files = [("base-ifc4.ifc", "IFC4"), ("ifc4x3/base.ifc", "IFC4X3_ADD2")] + [
        (e["file"], e["schema"]) for e in entries
    ]

    EXPECTED_WHERECLI_REFUSED = {
        "broken/wall-attribute-count.ifc",
        "ifc4x3/broken/wall-attribute-count.ifc",
    }
    EXPECTED_GEOM_REFUSED = {
        "broken/direction-zero.ifc",
        "broken/point-one-coordinate.ifc",
        "broken/polyline-mixed-dimensions.ifc",
        "ifc4x3/broken/direction-zero.ifc",
        "ifc4x3/broken/point-one-coordinate.ifc",
        "ifc4x3/broken/polyline-mixed-dimensions.ifc",
    }

    total_apps = 0
    silent_apps = 0
    total_counts = Counter()
    accepted_files = 0
    refused_set = set()
    geom_refused_set = set()

    for rel, rev in files:
        path = corpus / rel
        src = path.read_bytes()
        schema_path, bundle, id_to_key, _ = compiled_data[rev]
        compiled_keys = set(id_to_key.values())
        rc, verdicts = run_wherecli(wherecli, bundle, src)
        if rc != 0:
            refused_set.add(rel)
            continue
        accepted_files += 1
        vm_map = {(id_to_key[rid], eid): TRI_TO_LABEL[v] for rid, eid, v in verdicts}
        assert len(vm_map) == len(verdicts), f"{rel}: duplicate (rule, row)"

        try:
            py_map = run_python_entity_rules(src, schema_path, dist_dir)
        except ValueError as exc:
            if str(exc) == "graph or geometry check failed (status 1)" and rel in EXPECTED_GEOM_REFUSED:
                geom_refused_set.add(rel)
                total_apps += len(vm_map)
                total_counts.update(vm_map.values())
                continue
            raise
        py_compiled = {k: v for k, v in py_map.items() if k[0] in compiled_keys}
        assert set(vm_map) == set(py_compiled), f"{rel}: domain mismatch"
        mismatches, silent = split_oracle(vm_map, py_compiled)
        silent_apps += len(silent)
        assert not mismatches, f"{rel}: {len(mismatches)} mismatches: {mismatches[:5]}"
        total_apps += len(vm_map)
        total_counts.update(vm_map.values())

    assert refused_set == EXPECTED_WHERECLI_REFUSED, (
        f"L5 wherecli refused set mismatch: got {sorted(refused_set)}, expected {sorted(EXPECTED_WHERECLI_REFUSED)}"
    )
    assert geom_refused_set == EXPECTED_GEOM_REFUSED, (
        f"L5 geometry-refused set mismatch: got {sorted(geom_refused_set)}, expected {sorted(EXPECTED_GEOM_REFUSED)}"
    )
    print(
        f"IFC-Lite corpus parity (2 bases + 115 mutations): "
        f"{accepted_files} accepted ({accepted_files - len(geom_refused_set)} cross-checked vs entity_rules.py, "
        f"{len(geom_refused_set)} exact geometry-only), {len(refused_set)} exact arity-refused; "
        f"0 mismatches across {total_apps} applications, {silent_apps} of them without an oracle answer "
        f"({total_counts['pass']} pass, {total_counts['fail']} fail, {total_counts['unknown']} unknown)!"
    )
    return {
        "accepted_files": accepted_files,
        "refused_files": sorted(refused_set),
        "geom_refused": sorted(geom_refused_set),
        "applications": total_apps,
        "without_oracle": silent_apps,
        "counts": dict(total_counts),
    }


WHEREVM_MUTATIONS = [
    ("invert tri_not(0)", "tri_not", "if x == 0 { return 1; }", "if x == 0 { return 0; }"),
    ("absent TYPEOF returns Unknown", "eval_type_of",
     "    let Some(k) = deref_node(bytes, nodes, node, slot) else { return 0; };\n    if matches_class(parents, &nodes.list[k], target_class) { 1 } else { 0 }",
     "    let Some(k) = deref_node(bytes, nodes, node, slot) else { return 2; };\n    if matches_class(parents, &nodes.list[k], target_class) { 1 } else { 0 }"),
    ("corrupt verdict wire prefix", "verdict_line", "out.push(b'V');", "out.push(b'X');"),
    ("forge passing verdict on wire", "verdict_line",
     "wire::field(&mut out, v as usize);",
     "wire::field(&mut out, 1);"),
    ("invert exists result", "eval_exists",
     "if supplied_span(bytes, node, slot).is_some() { 1 } else { 0 }",
     "if supplied_span(bytes, node, slot).is_some() { 0 } else { 1 }"),
    ("invert header check", "evaluate_checked",
     "if !profile::matches(bytes, x3) { return None; }",
     "if profile::matches(bytes, x3) { return None; }"),
    ("accept wrong-arity row", "arity_ok",
     "status == 0 || status == 2",
     "status == 0 || status == 1"),
    ("allow zero class ID", "valid_class",
     "cls > 0 && (cls as usize) < parents.len()",
     "(cls as usize) < parents.len()"),
    ("treat derived '*' as supplied", "is_absent",
     "b - a == 1 && (bytes[a] == b'$' || bytes[a] == b'*')",
     "b - a == 1 && bytes[a] == b'$'"),
    ("off-by-one stepstr char_len non-empty", "eval_str_non_empty",
     "if n > 0 { 1 } else { 0 }",
     "if n > 1 { 1 } else { 0 }"),
    ("invert stepstr equality result", "eval_str_eq",
     "if eq { 1 } else { 0 }",
     "if eq { 0 } else { 1 }"),
    ("corrupt DecCmpScaled 2x multiplier", "eval_dec_cmp_scaled",
     "let ka: u8 = if scale_mode == 1 { 2 } else { 1 };",
     "let ka: u8 = if scale_mode == 1 { 1 } else { 1 };"),
    ("corrupt DecLinear3 2x multiplier", "eval_dec_linear3",
     "let kb: u8 = if mode == 2 { 2 } else { 1 };",
     "let kb: u8 = if mode == 2 { 1 } else { 1 };"),
    ("ignore ListQueryTypeOf invert flag", "elem_matches_typeof",
     "if invert { !hit } else { hit }",
     "if invert { hit } else { hit }"),
    ("corrupt entity_dim polynomial 2D fallback", "entity_dim",
     "if d == 2 { return Some(2); }",
     "if d == 2 { return Some(3); }"),
    ("ignore STEP binary unused-bit header", "step_blength",
     "Some(hex_len * 4 - unused)",
     "Some(hex_len * 4)"),
    ("invert BlengthMod remainder check", "eval_blength_mod",
     "if bits % (divisor as usize) == (rem as usize) { 1 } else { 0 }",
     "if bits % (divisor as usize) != (rem as usize) { 1 } else { 0 }"),
    ("allow invalid kind=6 in dim table", "valid_dim_table",
     "if !valid_class(parents, cls) || kind < 1 || kind > 5 { return false; }",
     "if !valid_class(parents, cls) || kind < 1 || kind > 6 { return false; }"),
]


# One or more per opcode 40..62: (name, function, code, wrong code). Each wrong version still compiles and changes a verdict.
FLIP = ("{ 1 } else { 0 }", "{ 0 } else { 1 }")
NEW_OP_MUTATIONS = [
    ("op 40: a duplicate name passes", "check_dup_before", "if eq { return 0; }", "if eq { return 1; }"),
    ("op 41: definitions filtered by the relationship class", "collect_def_step",
     "matches_class(parents, &nodes.list[k], def_cls)", "matches_class(parents, &nodes.list[k], rel_cls)"),
    ("op 42: wrapper test inverted", "eval_wrapper_check", "if kinds::same(w, lit) { 1 } else { 0 }", "if kinds::same(w, lit) { 0 } else { 1 }"),
    ("op 43: same type inverted", "eval_same_typeof_slot", *FLIP),
    ("op 44: a list of one value is unknown", "eval_list_uniform_typeof", "if spans.len() <= 1 { return 1; }", "if spans.len() <= 1 { return 2; }"),
    ("op 45: absent and not comparable exchanged", "eval_list_subset_deref_list", "{ 0 } else { 2 }", "{ 2 } else { 0 }"),
    ("op 45: another type name means another value", "span_value_eq", "if !bytes_eq_ci(w1, w2) { return None; }",
     "if !bytes_eq_ci(w1, w2) { return Some(false); }"),
    ("op 46: inner knots may have multiplicity degree + 1", "mult_limit", "{ deg + 1 } else { deg }", "{ deg + 1 } else { deg + 1 }"),
    ("op 46: a non-positive multiplicity passes", "knots_verdict", "if any_bad { return 0; }", "if any_bad { return 1; }"),
    ("op 46: degree 0 is within the limits", "bspline_limits_bad", "if deg < 1 { return true; }", "if deg < 1 { return false; }"),
    ("op 47: row lengths inverted", "eval_nested_list_check", *FLIP),
    ("op 47: a ragged grid fails", "eval_nested_list_check", "if lens == 0 { return 1; }", "if lens == 0 { return 0; }"),
    ("op 47: spans of an inner list shifted by one", "sublist_spans", "Some((a, spans))", "Some((b, spans))"),
    ("op 48: a gap between segments passes", "seg_pair_ok", *FLIP),
    ("op 49: orientation of an oriented edge ignored", "edge_endpoints", "if is_t { (s, e) } else { (e, s) }", "if is_t { (s, e) } else { (s, e) }"),
    ("op 50: pixel count inverted", "eval_pixel_check", *FLIP),
    ("op 51: row length inverted", "len_elem", *FLIP),
    ("op 52: a negative number is in range", "elem_in_range", *FLIP),
    ("op 53: sign of a negative exponent ignored", "exp_byte_matches", "{ neg && mag == (128 - b) as u32 }", "{ mag == (128 - b) as u32 }"),
    ("op 54: only two currencies pass", "eval_correct_unit_assignment", "if money_cnt <= 1 { 1 } else { 0 }", "if money_cnt <= 1 { 0 } else { 1 }"),
    ("op 55: same reference inverted", "eval_slot_ref_eq_deref", *FLIP),
    ("op 56: first and last element exchanged", "select_targets", "{ 0 } else { ks.len() - 1 }", "{ ks.len() - 1 } else { 0 }"),
    ("op 56: the verdict of a row is forged", "eval_prefix", "vs.push(w);", "vs.push(1);"),
    ("op 56: a TRUE row counts twice", "count_true", "cnt += 1;", "cnt += 2;"),
    ("op 57: branches exchanged", "eval_prefix", "{ k } else { mid_a }", "{ mid_a } else { k }"),
    ("op 58: the same row is not equal", "eval_pair_ref_eq", "if x == y { return 1; }", "if x == y { return 0; }"),
    ("op 58: another row of the same class is not equal", "eval_pair_ref_eq", "{ 2 } else { 0 }", "{ 0 } else { 0 }"),
    ("op 59: operands exchanged", "eval_self_dim_cmp", "cmp_nat(d, cmp_op, expected as usize)", "cmp_nat(expected as usize, cmp_op, d)"),
    ("op 60: sign mode ignored", "eval_wrapped_sign", "signs::classify(bytes, x, y), mode)", "signs::classify(bytes, x, y), 0)"),
    ("op 61: a zero minor counts as nonzero", "product_neq", "cmp_ord(ord, 5)", "cmp_ord(ord, 0)"),
    ("op 62: surfaces of any segment count", "merge_ids", "if common { return common_ids(&xs, ys); }", "if common { return append_ids(xs, ys); }"),
    ("op 62: one level less", "eval_basis_surface", "cfg, k, 5)", "cfg, k, 4)"),
    ("op 62: a curve without a surface passes", "eval_basis_surface", *FLIP),
    ("bytecode check: op 52 range ignored", "valid_leaf_w2", "{ return instr.2 <= instr.3; }", "{ return true; }"),
    ("bytecode check: op 62 slot table of any length", "valid_leaf_w3", " && instr.5.len() == 5;", ";"),
    ("bytecode check: Sub with selector 4", "check_prefix", "if prog[i].2 > 3 { return None; }", "if prog[i].2 > 3 { return Some(i + 1); }"),
]

# The link table, the walks along its chains, and the skip lists: a wrong one loses or repeats a row or a rule.
INDEX_MUTATIONS = [
    ("table: another hash than the proved one", "bucket", "(id as usize) * 64", "(id as usize) * 32"),
    ("table: the first row of a chain is passed over", "next_link", "k >= from", "k > from"),
    ("table: a link of another slot is taken", "next_link", "s == key", "s <= key"),
    ("table: a link of another ID is taken", "next_link", "t == id", "t <= id"),
    ("table: a bucket forgets its older links", "add_link", "(id, key, row, head)", "(id, key, row, 0)"),
    ("table: a new link enters another bucket", "add_link", "table.0[b] = table.1.len();", "table.0[0] = table.1.len();"),
    ("table: the first reference of a slot is lost", "add_ids", "let mut j = 0;", "let mut j = 1;"),
    ("table: references are filed under the previous slot", "add_row", "&ids, slot + 1, row", "&ids, slot, row"),
    ("table: the declaration of a row is filed as a reference", "add_row", "add_link(table, node.0, 0, row)", "add_link(table, node.0, 1, row)"),
    ("table: every row is filed as row 0", "build_table", "&nodes[i], i, table", "&nodes[i], 0, table"),
    ("lookup: a reference is taken for a declaration", "find_node", "id, 0, 0, first_link(nodes.table, id, 0)",
     "id, 1, 0, first_link(nodes.table, id, 1)"),
    ("inverse count: a row counts again", "inv_count", "i = k + 1;", "i = k + 0;"),
    ("inverse count: the class test is inverted", "inv_count", *FLIP),
    ("first inverse: another class is tested", "inv_first", "&nodes.list[k], ref_class)", "&nodes.list[k], fslot)"),
    ("first inverse: the next row is passed over", "inv_first", "i = k + 1;", "i = k + 2;"),
    ("inverse deref: the class of the row is ignored", "inv_deref_typeof_hit", "{ return false; }", "{ return true; }"),
    ("inverse deref count: a row counts twice", "count_inv_deref_typeof", "n += 1;", "n += 2;"),
    ("inverse definitions: the next row is passed over", "collect_inv_defs", "i = k + 1;", "i = k + 2;"),
    ("skip list: a rule that applies is skipped", "skips", "{ last = j; }", "{ last = j + 1; }"),
    ("skip list: the first rule runs in place of the next one", "eval_row", "&rules[j]", "&rules[0]"),
    ("skip list: made for the class of the first row", "eval_all", "{ plan[row.1] = skips(parents, row, rules); }",
     "{ plan[row.1] = skips(parents, &nodes[0], rules); }"),
]

REJECTIONS = ("has goals", "found no proof", "expected type", "does not follow", "the goal fails")


def test_negative_proof_controls(dev_bin: Path, workers: int = 6, shard: tuple[int, int] = (0, 1)):
    """Run disposable-runfiles mutation controls against wherevm.dev to confirm AnTT rejects bad code.

    One baseline trial proves the unchanged crate. Each worker then starts from a copy of that state.
    Shard (i, n) runs every n-th mutation from the i-th, so that n processes run them all.
    """
    dev_bin = dev_bin.absolute()
    if not dev_bin.is_file():
        raise SystemExit(f"Missing {dev_bin}; build //wherevm:wherevm.dev first")
    runfiles = dev_bin.with_name("wherevm.dev.runfiles")
    if not runfiles.is_dir() and (dev_bin.parent / "_main").is_dir():
        runfiles = dev_bin.parent
    mutations = (WHEREVM_MUTATIONS + NEW_OP_MUTATIONS + INDEX_MUTATIONS)[shard[0]::shard[1]]
    original = (ROOT / "wherevm/src/lib.rt").read_text(encoding="utf-8")

    def mutate(name, fn, before, after):
        """Replace the one occurrence of `before` in the body of `fn`."""
        head = re.search(rf"(?m)^(?:pub )?fn {fn}\b", original)
        assert head, f"{name}: no function {fn}"
        tail = original.find("\n}\n", head.start())
        body = original[head.start():tail]
        assert body.count(before) == 1 and before != after, f"{name}: expected 1 site, found {body.count(before)}"
        return original[:head.start()] + body.replace(before, after) + original[tail:]

    sources = [mutate(*m) for m in mutations]
    with tempfile.TemporaryDirectory(prefix="wherevm-controls-") as temp:

        def tree(name):
            root = Path(temp) / name
            work = root / "_main"
            work.mkdir(parents=True)
            for item in runfiles.iterdir():
                if item.is_dir() and item.name != "_main":
                    (root / item.name).symlink_to(item.resolve(), target_is_directory=True)
            shutil.copytree(ROOT / "wherevm", work / "wherevm")
            for dep in (runfiles / "_main").iterdir():
                if dep.name != "wherevm":
                    (work / dep.name).symlink_to(dep.resolve(), target_is_directory=dep.is_dir())
            return root

        def trial(root):
            return subprocess.run(
                [str(dev_bin)],
                cwd=root / "_main",
                text=True,
                timeout=600,
                env=dict(os.environ, RATTLE_DEV_STATE=str(root / "dev")),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )

        first = tree("baseline")
        baseline = trial(first)
        assert baseline.returncode == 0 and "wherevm passes its trial" in baseline.stdout, baseline.stdout
        roots = queue.Queue()
        for i in range(workers):
            root = tree(f"worker{i}")
            if (first / "dev").is_dir():
                shutil.copytree(first / "dev", root / "dev", symlinks=True)
            roots.put(root)

        def control(job):
            (name, fn, _, _), text = job
            root = roots.get()
            try:
                (root / "_main/wherevm/src/lib.rt").write_text(text, encoding="utf-8")
                res = trial(root)
            finally:
                roots.put(root)
            out = res.stdout
            # a renamed fact or a type error in the code would be a rejection for the wrong reason
            named = "has no field" in out or "not in scope:" in out
            reason = next((r for r in REJECTIONS if r in out), None)
            return name, fn, reason if res.returncode == 1 and not named else None, out[:800]

        wrong = []
        with ThreadPoolExecutor(workers) as pool:
            for name, fn, reason, out in pool.map(control, zip(mutations, sources)):
                if reason:
                    print(f"  control rejected ({fn}): {name} [{reason}]", flush=True)
                else:
                    wrong.append(f"{name}: not rejected by a failed proof:\n{out}")
        assert not wrong, "\n\n".join(wrong)
        print(f"Negative proof controls: {len(mutations)}/{len(mutations)} mutations rejected by AnTT!")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--wherecli", type=Path, required=True, help="Path to compiled wherecli binary")
    ap.add_argument("--wherevm-dev", type=Path, help="Path to wherevm.dev for negative proof controls")
    ap.add_argument("--ifc-lite", type=Path, required=True, help="Path to ifc-lite checkout with schemas + parity corpus")
    ap.add_argument("--ac20", type=Path, required=True, help="Path to AC20-FZK-Haus.ifc")
    ap.add_argument("--dist", type=Path, default=DIST, help="Path to rattle-ifc/dist binaries")
    args = ap.parse_args()

    schemas = args.ifc_lite / "packages/codegen/schemas"
    for fname in ("IFC4_ADD2_TC1.exp", "IFC4X3.exp"):
        c = RuleCompiler(schemas / fname)
        _, st = c.compile_all()
        print(f"Coverage {st['schema']}: {st['compiled']}/{st['total']} ({100.0 * st['compiled'] / st['total']:.1f}%)")

    test_adversarial_and_semantics(args.wherecli)
    test_new_opcodes(args.wherecli)
    test_m6_ref_eq_rules(args.wherecli, schemas)
    test_rule_semantics(args.wherecli, schemas, args.dist)
    test_ac20_parity(args.wherecli, schemas / "IFC4_ADD2_TC1.exp", args.ac20, args.dist)
    test_corpus_115_parity(args.wherecli, args.ifc_lite, args.dist)
    if args.wherevm_dev:
        test_negative_proof_controls(args.wherevm_dev)


if __name__ == "__main__":
    main()
