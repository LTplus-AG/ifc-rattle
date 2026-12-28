#!/usr/bin/env python3
"""Audit the EXPRESS text of the five IFC schemas for internal errors.

Every check is a static check on the schema text. A finding says what the text
does, with its line number. `class` separates what can be decided:

  error       the text refers to something that does not exist, or a rule can
              never do what it is written to do
  suspicious  legal EXPRESS, but very likely not what was meant
  info        dead text, redundancy, or a point that ISO 10303-11 leaves open

  python3 audit_schemas.py [--schemas DIR] [--upstream DIR] [--out schema-audit.json]
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re

import express_front as x

HERE = Path(__file__).resolve().parent
DEFAULT = HERE.parents[1] / "ifc-lite-rattle/packages/codegen/schemas"
FILES = ["IFC2X3_TC1", "IFC4_ADD2_TC1", "IFC4X1", "IFC4X2", "IFC4X3"]
# The published long forms these files were compared with.
UPSTREAM = {
    "IFC2X3_TC1": "https://standards.buildingsmart.org/IFC/RELEASE/IFC2x3/TC1/EXPRESS/IFC2X3_TC1.exp",
    "IFC4_ADD2_TC1": "https://standards.buildingsmart.org/IFC/RELEASE/IFC4/ADD2_TC1/EXPRESS/IFC4.exp",
    "IFC4X1": "https://standards.buildingsmart.org/IFC/RELEASE/IFC4_1/FINAL/EXPRESS/IFC4x1.exp",
    "IFC4X2": "https://standards.buildingsmart.org/IFC/RELEASE/IFC4_2/FINAL/EXPRESS/IFC4x2.exp",
    "IFC4X3": "https://standards.buildingsmart.org/IFC/RELEASE/IFC4_3/HTML/IFC4X3_ADD2.exp",
}
BUILTIN = {  # name: arity
    "ABS": 1, "ACOS": 1, "ASIN": 1, "ATAN": 2, "BLENGTH": 1, "COS": 1, "EXISTS": 1, "EXP": 1, "FORMAT": 2,
    "HIBOUND": 1, "HIINDEX": 1, "LENGTH": 1, "LOBOUND": 1, "LOINDEX": 1, "LOG": 1, "LOG2": 1, "LOG10": 1,
    "NVL": 2, "ODD": 1, "ROLESOF": 1, "SIN": 1, "SIZEOF": 1, "SQRT": 1, "TAN": 1, "TYPEOF": 1, "USEDIN": 2,
    "VALUE": 1, "VALUE_IN": 2, "VALUE_UNIQUE": 1, "INSERT": 3, "REMOVE": 2,
}
RETURNS = {"SIZEOF": "INTEGER", "HIINDEX": "INTEGER", "LOINDEX": "INTEGER", "BLENGTH": "INTEGER",
           "LENGTH": "INTEGER", "EXISTS": "BOOLEAN"}
CONST = {"PI", "CONST_E", "TRUE", "FALSE", "UNKNOWN", "SELF"}
CLASS = {
    "undeclared-name-in-typeof": "error", "undeclared-role-in-usedin": "error", "wrong-schema-prefix": "error",
    "typeof-literal-not-uppercase": "error", "typeof-test-never-true": "error", "undeclared-identifier": "error",
    "undeclared-function": "error", "undeclared-type": "error", "undeclared-attribute": "error",
    "undeclared-enumeration-item": "error", "wrong-argument-count": "error", "invalid-group-qualifier": "error",
    "enumeration-type-mismatch": "error", "duplicate-rule-label": "error", "broken-inverse": "error",
    "broken-unique": "error", "broken-redeclaration": "error", "subtype-list-mismatch": "error",
    "index-out-of-bounds": "error", "query-variable-unused": "suspicious", "loop-variable-unused": "suspicious",
    "not-applied-to-non-logical": "error", "incompatible-comparison": "error", "duplicate-case-label": "error",
    "type-name-differs-from-owner": "suspicious", "inverted-quantifier": "suspicious", "parameter-never-used": "info",
    "duplicate-operand": "suspicious", "missing-rule-label": "suspicious", "unlisted-subtype": "suspicious",
    "attribute-only-in-subtypes": "info", "group-qualified-inherited-attribute": "info",
    "rule-unreachable": "info", "abstract-without-instances": "info", "function-never-called": "info",
    "type-never-used": "info", "duplicate-list-entry": "info",
}


def children(n):
    for a in n.args:
        if isinstance(a, x.Node):
            yield a
        elif isinstance(a, tuple):
            yield from (b for b in a if isinstance(b, x.Node))


def uses(n, name):
    if n.op == "name" and n.args[0] == name:
        return True
    return any(uses(c, name) for c in children(n))


def show(n):
    """Compact EXPRESS spelling of a tree, for messages and duplicate detection."""
    if n.op == "str":
        return f"'{n.args[0]}'"
    if n.op in ("num", "name"):
        return n.args[0]
    if n.op == "indet":
        return "?"
    if n.op == "call":
        return f"{n.args[0]}({', '.join(map(show, n.args[1]))})"
    if n.op == "array":
        return f"[{', '.join(map(show, n.args))}]"
    if n.op == "query":
        return f"QUERY({n.args[0]} <* {show(n.args[1])} | {show(n.args[2])})"
    if n.op == "unary":
        return f"{n.args[0]} {show(n.args[1])}"
    if n.op == "index":
        return f"{show(n.args[0])}[{show(n.args[1])}]"
    if n.op in (".", "\\"):
        return f"{show(n.args[0])}{n.op}{n.args[1]}"
    return f"({show(n.args[0])} {n.op} {show(n.args[1])})"


class Audit:
    def __init__(self, key, text):
        self.key = key
        self.schema, decls = x.parse(text)
        self.lines = text.split("\n")
        self.ent = {d.name: d for d in decls if isinstance(d, x.Entity)}
        self.typ = {d.name: d for d in decls if isinstance(d, x.TypeDecl)}
        self.fun = {d.name: d for d in decls if isinstance(d, x.Func)}
        self.rul = {d.name: d for d in decls if isinstance(d, x.Rule)}
        self.out, self.seen, self.called, self.used = [], set(), set(), set()
        names = Counter(d.name for d in decls)
        for n, c in names.items():
            if c > 1:
                raise x.ExpressError(f"{n} is declared {c} times")
        self.kids = defaultdict(list)
        for e in self.ent.values():
            for p in e.parents:
                self.kids[p].append(e.name)
        self.enum_items = defaultdict(set)
        for t in self.typ.values():
            if t.type[0] == "enum":
                for i in t.type[1]:
                    self.enum_items[i].add(t.name)
        # The TYPEOF prefix that this text uses. The local IFC4 file renames the SCHEMA only.
        pre = Counter(re.findall(r"'([A-Za-z]\w*)\.IFC", text))
        self.prefix = pre.most_common(1)[0][0]

    # -- lookups
    def up(self, e):
        out = []
        while e in self.ent and e not in out:
            out.append(e)
            e = self.ent[e].parents[0] if self.ent[e].parents else None
        return out

    def down(self, e):
        out, todo = [], [e]
        while todo:
            n = todo.pop()
            if n not in out:
                out.append(n)
                todo += self.kids[n]
        return out

    def own(self, e):
        d = self.ent[e]
        r = {}
        for a in d.explicit + d.inverse + d.derive:
            r[a.name] = a
        return r

    def attr(self, e, name):
        """The most specific declaration of an attribute, or None."""
        for p in self.up(e):
            a = self.own(p).get(name)
            if a:
                return p, a
        return None

    def members(self, name, seen=()):
        """Entities and value types a declared type can hold (SELECTs flattened)."""
        if name in seen:
            return set()
        t = self.typ.get(name)
        if t and t.type[0] == "select":
            return set().union(*(self.members(m, (*seen, name)) for m in t.type[1]))
        return {name}

    def selects_of(self, name):
        """SELECT types that contain name, directly or through another SELECT."""
        out, grew = {name}, True
        while grew:
            grew = False
            for t in self.typ.values():
                if t.type[0] == "select" and t.name not in out and out & set(t.type[1]):
                    out.add(t.name)
                    grew = True
        return out - {name}

    def possible(self, ty):
        """Every name TYPEOF can return for a value of the named type, or None if unknown."""
        if not ty or ty[0] != "named":
            return None
        out = set()
        for m in self.members(ty[1]):
            if m in self.ent:
                for d in self.down(m):
                    out |= set(self.up(d))
            else:
                n = m
                while n in self.typ:
                    out.add(n)
                    n = self.typ[n].type[1] if self.typ[n].type[0] == "named" else None
        for n in list(out):
            out |= self.selects_of(n)
        return out

    def base(self, ty):
        """Follow aliases to a structural type; an entity or SELECT stays named."""
        while ty and ty[0] == "named" and ty[1] in self.typ and self.typ[ty[1]].type[0] in ("named", "agg", "simple"):
            ty = self.typ[ty[1]].type
        return ty

    # -- reporting
    def add(self, kind, line, where, token, message, **extra):
        k = (kind, line, where, token, message)
        if k in self.seen:
            return
        self.seen.add(k)
        self.out.append(dict(check=kind, **{"class": CLASS[kind]}, line=line, declaration=where[0], rule=where[1],
                             token=token, message=message, source=" ".join(self.lines[line - 1].split()), **extra))

    # -- types
    def check_type(self, ty, where, line):
        if not ty:
            return
        if ty[0] == "agg":
            self.check_type(ty[6], where, line)
            lo, hi = ty[2], ty[3]
            if lo is not None and lo.op == "num" and hi.op == "num" and int(lo.args[0]) > int(hi.args[0]):
                self.add("index-out-of-bounds", line, where, show(lo), "lower bound is above the upper bound")
        elif ty[0] == "named":
            self.used.add(ty[1])
            if ty[1] not in self.ent and ty[1] not in self.typ:
                self.add("undeclared-type", line, where, ty[1], f"type {ty[1]} is not declared")
        elif ty[0] == "select":
            for m, c in Counter(ty[1]).items():
                self.used.add(m)
                if m not in self.ent and m not in self.typ:
                    self.add("undeclared-type", line, where, m, f"SELECT member {m} is not declared")
                if c > 1:
                    self.add("duplicate-list-entry", line, where, m, f"SELECT lists {m} {c} times")
        elif ty[0] == "enum":
            for m, c in Counter(ty[1]).items():
                if c > 1:
                    self.add("duplicate-list-entry", line, where, m, f"ENUMERATION lists {m} {c} times")

    @staticmethod
    def fold(n):
        """'A.' + 'B' is one literal."""
        if n.op == "+" and all(isinstance(c, x.Node) for c in n.args):
            l, r = map(Audit.fold, n.args)
            if l.op == r.op == "str":
                return x.Node("str", (l.args[0] + r.args[0],), n.line)
        return n

    # -- expressions: returns a static type or None
    def expr(self, n, sc, w, partial=False):
        n = self.fold(n)
        op, a = n.op, n.args
        if op == "str":
            self.literal(n, w)
            return ("simple", "STRING", None)
        if op == "num":
            return ("simple", "REAL" if "." in a[0] else "INTEGER", None)
        if op == "indet":
            return None
        if op == "name":
            return self.name(n, sc, w)
        if op == "array":
            ts = [self.expr(c, sc, w) for c in a]
            strs = Counter(c.args[0] for c in a if c.op == "str")
            for s, c in strs.items():
                if c > 1:
                    self.add("duplicate-list-entry", n.line, w, s, f"the list names '{s}' {c} times")
            first = ts[0] if ts and all(t == ts[0] for t in ts) else None
            return ("agg", "LIST", None, None, False, False, first)
        if op == "unary":
            t = self.expr(a[1], sc, w)
            b = self.base(t)
            if a[0] == "NOT" and b and (b[0] == "agg" or b[0] == "simple" and b[1] not in ("LOGICAL", "BOOLEAN")):
                self.add("not-applied-to-non-logical", n.line, w, show(n)[:120],
                         f"NOT binds tighter than every binary operator, so it applies to {show(a[1])}, which is no LOGICAL")
            return t
        if op == "query":
            seq = self.base(self.expr(a[1], sc, w))
            elem = seq[6] if seq and seq[0] == "agg" else None
            if not uses(a[2], a[0]):
                self.add("query-variable-unused", n.line, w, a[0],
                         f"the condition of QUERY({a[0]} <* {show(a[1])} | ...) never uses {a[0]}, "
                         "so it has the same value for every element")
            self.expr(a[2], {**sc, "vars": {**sc["vars"], a[0]: elem}}, w)
            return seq
        if op == "index":
            t = self.base(self.expr(a[0], sc, w))
            self.expr(a[1], sc, w)
            if t and t[0] == "agg":
                i, hi, lo = a[1], t[3], t[2]
                if i.op == "num" and hi is not None and hi.op == "num" and "." not in i.args[0]:
                    low = 1 if t[1] != "ARRAY" else int(lo.args[0])
                    if not low <= int(i.args[0]) <= int(hi.args[0]):
                        self.add("index-out-of-bounds", n.line, w, show(n), f"{show(n)} is outside the declared bounds")
                return t[6]
            return None
        if op == "\\":
            t = self.expr(a[0], sc, w)
            if a[1] not in self.ent:
                self.add("invalid-group-qualifier", n.line, w, a[1], f"{show(n)}: entity {a[1]} is not declared")
                return None
            if t and t[0] == "named":
                p = {m for m in self.members(t[1]) if m in self.ent}
                if not any(a[1] in self.up(m) or m in self.up(a[1]) for m in p):
                    self.add("invalid-group-qualifier", n.line, w, a[1],
                             f"{show(n)}: {a[1]} is neither a supertype nor a subtype of {t[1]}")
            return ("group", a[1])
        if op == ".":
            return self.dot(n, sc, w)
        if op == "call":
            return self.call(n, sc, w, partial)
        # binary; the operands of || are partial entity constructors
        lt, rt = self.expr(a[0], sc, w, op == "||"), self.expr(a[1], sc, w, op == "||")
        if op == "||":
            return rt
        self.quantifier(n, w)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            kinds = [self.scalar(t) for t in (lt, rt)]
            if None not in kinds and kinds[0] != kinds[1]:
                self.add("incompatible-comparison", n.line, w, show(n)[:120], f"{show(n)} compares {kinds[0]} with {kinds[1]}")
        if op in ("=", "<>", ":=:", ":<>:"):
            self.enum_cmp(n, lt, rt, w)
        if op in ("AND", "OR", "XOR"):
            ops, todo = [], [n]
            while todo:
                m = todo.pop()
                if m.op == op:
                    todo += list(m.args)
                else:
                    ops.append(show(m))
            for s, c in Counter(ops).items():
                if c > 1:
                    self.add("duplicate-operand", n.line, w, s[:120], f"the same operand occurs {c} times in one {op}: {s}")
        if op in ("=", "<>", ":=:", ":<>:", "<", ">", "<=", ">=") and show(a[0]) == show(a[1]):
            self.add("duplicate-operand", n.line, w, show(n)[:120], f"both sides are the same: {show(n)}")
        self.typeof_test(n, sc, w)
        if op in ("+", "-", "*", "/", "DIV", "MOD", "**"):
            lb = self.base(lt)
            return lt if lb and lb[0] == "agg" else ("simple", "NUMBER", None) if self.scalar(lt) == "a number" else None
        return ("simple", "LOGICAL", None)

    def scalar(self, t):
        b = self.base(t)
        if not b or b[0] not in ("simple", "agg"):
            return None
        if b[0] == "agg":
            return "an aggregate"
        return {"STRING": "a STRING", "BINARY": "a BINARY", "BOOLEAN": "a LOGICAL", "LOGICAL": "a LOGICAL"}.get(b[1], "a number")

    def quantifier(self, n, w):
        """SIZEOF(QUERY(v <* L | SIZEOF(QUERY(u <* v.M | NOT P)) = 0)) = 0: 'no v has only P'."""
        def zero(m):
            if m.op == "=" and m.args[1].op == "num" and m.args[1].args[0] == "0":
                c = m.args[0]
                if c.op == "call" and c.args[0] == "SIZEOF" and c.args[1][0].op == "query":
                    return c.args[1][0]
            return None
        q = zero(n)
        inner = q and zero(q.args[2])
        if inner and inner.args[2].op == "unary" and inner.args[2].args[0] == "NOT":
            self.add("inverted-quantifier", n.line, w, show(inner.args[2])[:120],
                     f"the rule holds only if no {q.args[0]} in {show(q.args[1])} has the property for all of its elements; "
                     f"it is violated when every {inner.args[0]} satisfies {show(inner.args[2].args[1])}")

    def name(self, n, sc, w):
        v = n.args[0]
        if v == "SELF":
            if sc.get("self") is None:
                self.add("undeclared-identifier", n.line, w, v, "SELF outside an ENTITY or TYPE")
            return sc.get("self")
        if v in sc["vars"]:
            return sc["vars"][v]
        if v in CONST:
            return ("simple", "LOGICAL", None) if v in ("TRUE", "FALSE", "UNKNOWN") else ("simple", "REAL", None)
        e = sc.get("entity")
        if e:
            hit = self.attr(e, v)
            if hit:
                return hit[1].type
        if v in self.enum_items:
            owners = self.enum_items[v]
            return ("item", owners)
        if v in self.typ or v in self.ent:
            self.used.add(v)
            return ("typename", v)
        self.add("undeclared-identifier", n.line, w, v, f"{v} is no attribute, variable, constant, type or enumeration item here")
        return None

    def dot(self, n, sc, w):
        b, attr = n.args
        if b.op == "name" and b.args[0] not in sc["vars"] and b.args[0] in self.typ \
                and self.typ[b.args[0]].type[0] == "enum":
            self.used.add(b.args[0])
            if attr not in self.typ[b.args[0]].type[1]:
                self.add("undeclared-enumeration-item", n.line, w, show(n), f"{b.args[0]} has no item {attr}")
            return ("item", {b.args[0]})
        t = self.expr(b, sc, w)
        if t and t[0] == "group":
            hit = self.attr(t[1], attr)
            if not hit:
                self.add("undeclared-attribute", n.line, w, show(n), f"{t[1]} has no attribute {attr}")
                return None
            if hit[0] != t[1]:
                self.add("group-qualified-inherited-attribute", n.line, w, show(n),
                         f"{attr} is declared in {hit[0]}, not in {t[1]}; a group reference denotes the attributes of "
                         "the named entity only (ISO 10303-11, 12.7.4)")
            return hit[1].type
        t = self.base(t)
        if t and t[0] == "named":
            ms = [m for m in self.members(t[1]) if m in self.ent]
            hits = [self.attr(m, attr) for m in ms]
            found = [h for h in hits if h]
            if found:
                ts = [h[1].type for h in found]
                return ts[0] if all(y == ts[0] for y in ts) else None
            subs = sorted({h[0] for m in ms for d in self.down(m) if (h := self.attr(d, attr))})
            if subs:
                self.add("attribute-only-in-subtypes", n.line, w, show(n),
                         f"{attr} is not declared for {t[1]}, only for subtypes ({', '.join(subs[:4])})")
                ts = [self.attr(s, attr)[1].type for s in subs]
                return ts[0] if all(y == ts[0] for y in ts) else None
            self.add("undeclared-attribute", n.line, w, show(n), f"{t[1]} and its subtypes have no attribute {attr}")
            return None
        if t and t[0] in ("simple", "agg", "item"):
            self.add("undeclared-attribute", n.line, w, show(n), f"{show(b)} is not an entity, so it has no attribute {attr}")
            return None
        if not any(attr in self.own(e) for e in self.ent):
            self.add("undeclared-attribute", n.line, w, show(n), f"no entity has an attribute {attr}")
        return None

    def call(self, n, sc, w, partial=False):
        f, args = n.args
        ts = [self.expr(a, sc, w) for a in args]
        want, ret = None, None
        if f in BUILTIN:
            want = BUILTIN[f]
            if f == "NVL" and ts:
                ret = ts[0]
            elif f in RETURNS:
                ret = ("simple", RETURNS[f], None)
            elif f == "TYPEOF":
                ret = ("agg", "SET", None, None, False, False, ("simple", "STRING", None))
            elif f == "USEDIN" and len(args) == 2:
                ret = self.usedin(args, ts, w)
        elif f in self.fun:
            self.called.add(f)
            want, ret = len(self.fun[f].params), self.fun[f].ret
        elif f in self.ent:
            self.used.add(f)
            want = sum(len([z for z in self.ent[p].explicit if not z.owner]) for p in ([f] if partial else self.up(f)))
            ret = ("named", f)
        elif f in self.typ:
            self.used.add(f)
            want, ret = 1, ("named", f)
        else:
            self.add("undeclared-function", n.line, w, f, f"{f} is no declared function, entity or type")
        if want is not None and want != len(args):
            self.add("wrong-argument-count", n.line, w, f, f"{f} takes {want} arguments, {len(args)} given")
        return ret

    def usedin(self, args, ts, w):
        s = args[1]
        if s.op != "str":
            return None
        p = s.args[0].split(".")
        if len(p) == 3 and p[1].upper() in self.ent:
            return ("agg", "BAG", None, None, False, False, ("named", p[1].upper()))
        return None

    def literal(self, n, w):
        s = n.args[0]
        m = re.fullmatch(r"([A-Za-z]\w*)\.([A-Za-z]\w*)(?:\.([A-Za-z]\w*))?", s)
        if not m or not re.match(r"IFC", m[1], re.I):
            return
        pre, name, attr = m.groups()
        if s != s.upper() and pre != self.prefix:
            self.add("typeof-literal-not-uppercase", n.line, w, s, f"'{s}': TYPEOF returns names in upper case, so this never matches")
        elif s[len(pre):] != s[len(pre):].upper():
            self.add("typeof-literal-not-uppercase", n.line, w, s, f"'{s}': TYPEOF returns names in upper case, so this never matches")
        if pre.upper() != self.prefix.upper():
            self.add("wrong-schema-prefix", n.line, w, s, f"'{s}' names schema {pre}, but this text belongs to {self.prefix}")
        name = name.upper()
        if attr:
            if name not in self.ent:
                self.add("undeclared-role-in-usedin", n.line, w, s, f"'{s}': entity {name} is not declared")
            else:
                hit = self.attr(name, attr.upper())
                if not hit:
                    self.add("undeclared-role-in-usedin", n.line, w, s, f"'{s}': {name} has no attribute {attr}")
                elif hit[1].kind != "explicit":
                    self.add("undeclared-role-in-usedin", n.line, w, s, f"'{s}': {attr} is {hit[1].kind}, not an explicit attribute")
        elif name not in self.ent and name not in self.typ:
            self.add("undeclared-name-in-typeof", n.line, w, s,
                     f"'{s}': {name} is not declared in this schema, so the test can never be TRUE",
                     suggestion=self.nearest(name))
        else:
            self.used.add(name)

    def nearest(self, name):
        import difflib
        r = difflib.get_close_matches(name, [*self.ent, *self.typ], 1, 0.8)
        return r[0] if r else None

    def typeof_test(self, n, sc, w):
        """A test for a declared name that a value of the operand's type can never have."""
        a, b = n.args
        if n.op not in ("IN", "*"):
            return
        for lits, t in ((a, b), (b, a)):
            if not (t.op == "call" and t.args[0] == "TYPEOF" and len(t.args[1]) == 1):
                continue
            quiet = len(self.out), set(self.seen)
            ty = self.expr(t.args[1][0], sc, w)
            del self.out[quiet[0]:]
            self.seen = quiet[1]
            if ty and ty[0] == "item":
                return
            poss = self.possible(ty)
            if poss is None:
                return
            for lit in ([lits] if lits.op == "str" else lits.args if lits.op == "array" else []):
                if lit.op != "str" or "." not in lit.args[0]:
                    continue
                nm = lit.args[0].split(".")[1].upper()
                if (nm in self.ent or nm in self.typ) and nm not in poss:
                    self.add("typeof-test-never-true", lit.line, w, lit.args[0],
                             f"a value of type {ty[1]} can never be an {nm}, so this test is always FALSE")

    def enum_cmp(self, n, lt, rt, w):
        for side, other, node in ((lt, rt, n.args[0]), (rt, lt, n.args[1])):
            if not (side and side[0] == "item"):
                continue
            o = other
            if o and o[0] == "item":
                continue
            while o and o[0] == "named" and o[1] in self.typ and self.typ[o[1]].type[0] == "named":
                o = self.typ[o[1]].type
            if not o or o[0] in ("generic", "group", "typename"):
                continue
            cands = self.members(o[1]) if o[0] == "named" else {str(o[:2])}
            if not cands & side[1]:
                self.add("enumeration-type-mismatch", n.line, w, show(node),
                         f"{show(n)}: the item belongs to {', '.join(sorted(side[1]))}, the other side has type "
                         f"{o[1] if o[0] == 'named' else o[1]}")

    # -- statements
    def stmts(self, body, sc, w):
        for s in body:
            k = s[0]
            if k == "if":
                self.expr(s[2], sc, w)
                self.stmts(s[3], sc, w)
                self.stmts(s[4], sc, w)
            elif k == "repeat":
                for e in s[3]:
                    self.expr(e, sc, w)
                inner = sc
                if s[2]:
                    inner = {**sc, "vars": {**sc["vars"], s[2]: ("simple", "INTEGER", None)}}
                    if s[4] and not self.in_stmts(s[4], s[2]):
                        self.add("loop-variable-unused", s[1], w, s[2],
                                 f"the body of REPEAT {s[2]} := {show(s[3][0])} TO {show(s[3][1])} never uses {s[2]}, "
                                 "so every round computes the same values")
                self.stmts(s[4], inner, w)
            elif k == "case":
                t = self.expr(s[2], sc, w)
                for lab, c in Counter(show(lab) for labels, _ in s[3] for lab in labels).items():
                    if c > 1:
                        self.add("duplicate-case-label", s[1], w, lab, f"CASE {show(s[2])} has {c} arms for {lab}; only the first can run")
                for labels, arm in s[3]:
                    for lab in labels:
                        lt = self.expr(lab, sc, w)
                        if lt and lt[0] == "item":
                            self.enum_cmp(x.Node("=", (s[2], lab), lab.line), t, lt, w)
                    self.stmts(arm, sc, w)
            elif k == "block":
                self.stmts(s[2], sc, w)
            elif k == "return" and s[2]:
                self.expr(s[2], sc, w)
            elif k == "assign":
                self.expr(s[2], sc, w)
                self.expr(s[3], sc, w)
            elif k == "call":
                self.expr(s[2], sc, w)

    def in_stmts(self, body, v):
        def inside(o):
            if isinstance(o, x.Node):
                return uses(o, v)
            return isinstance(o, (list, tuple)) and any(inside(p) for p in o)
        return inside(body)

    def labels(self, rows, name):
        c = Counter(r[0].upper() for r in rows if r[0])
        for r in rows:
            if not r[0]:
                self.add("missing-rule-label", r[2], (name, None), "", "a domain rule without a label cannot be reported by name")
            elif c[r[0].upper()] > 1:
                self.add("duplicate-rule-label", r[2], (name, r[0]), r[0], f"{name} declares the label {r[0]} {c[r[0].upper()]} times")

    # -- driver
    def run(self):
        for t in self.typ.values():
            self.check_type(t.type, (t.name, None), t.line)
            self.labels(t.where, t.name)
            for lab, e, _ in t.where:
                # SELF in a TYPE has the underlying type.
                self.expr(e, {"self": ("named", t.name), "vars": {}}, (t.name, lab))
        for e in self.ent.values():
            self.entity(e)
        for f in self.fun.values():
            v = {n: ty for n, ty in f.params}
            v.update({n: ty for n, ty, _, _ in f.locals})
            v[f.name] = f.ret
            w = (f.name, None)
            for _, ty in f.params:
                self.check_type(ty, w, f.line)
            self.check_type(f.ret, w, f.line)
            for _, ty, init, line in f.locals:
                self.check_type(ty, w, line)
                if init:
                    self.expr(init, {"vars": v}, w)
            self.stmts(f.body, {"vars": v}, w)
            for n, _ in f.params:
                if not self.in_stmts([f.body, [z[2] for z in f.locals if z[2]]], n):
                    self.add("parameter-never-used", f.line, w, n, f"{f.name} never reads its parameter {n}")
        for r in self.rul.values():
            v = {n: ty for n, ty, _, _ in r.locals}
            for e in r.entities:
                if e not in self.ent:
                    self.add("undeclared-type", r.line, (r.name, None), e, f"RULE is for undeclared {e}")
                v[e] = ("agg", "SET", None, None, False, False, ("named", e))
            for _, ty, init, line in r.locals:
                self.check_type(ty, (r.name, None), line)
                if init:
                    self.expr(init, {"vars": v}, (r.name, None))
            self.stmts(r.body, {"vars": v}, (r.name, None))
            self.labels(r.where, r.name)
            for lab, e, _ in r.where:
                self.expr(e, {"vars": v}, (r.name, lab))
        for f in self.fun.values():
            if f.name not in self.called:
                self.add("function-never-called", f.line, (f.name, None), f.name, "no rule, derivation or function calls it")
        for t in self.typ.values():
            if t.name not in self.used:
                self.add("type-never-used", t.line, (t.name, None), t.name, "no attribute, type or expression refers to it")
        self.out.sort(key=lambda r: ({"error": 0, "suspicious": 1, "info": 2}[r["class"]], r["check"], r["line"]))
        return self.out

    def entity(self, e):
        w0 = (e.name, None)
        for p in e.parents:
            if p not in self.ent:
                self.add("subtype-list-mismatch", e.line, w0, p, f"supertype {p} is not declared")
        for c in e.oneof:
            if c not in self.ent or e.name not in self.ent[c].parents:
                self.add("subtype-list-mismatch", e.line, w0, c, f"{e.name} lists {c} as a subtype, but {c} does not name it as supertype")
        for c in self.kids[e.name]:
            if c not in e.oneof:
                self.add("unlisted-subtype", self.ent[c].line, (c, None), c, f"{c} is not in the SUPERTYPE clause of {e.name}")
        for c, k in Counter(e.oneof).items():
            if k > 1:
                self.add("duplicate-list-entry", e.line, w0, c, f"ONEOF lists {c} {k} times")
        concrete = [d for d in self.down(e.name) if not self.ent[d].abstract]
        if not concrete:
            self.add("abstract-without-instances", e.line, w0, e.name, "the entity is abstract and has no subtype that can be instantiated")
            for lab, _, line in e.where:
                self.add("rule-unreachable", line, (e.name, lab), lab, "no instance can exist, so the rule is never evaluated")
        self.labels(e.where, e.name)
        c = Counter(u[0].upper() for u in e.unique)
        for lab, refs, line in e.unique:
            w = (e.name, lab)
            if c[lab.upper()] > 1:
                self.add("duplicate-rule-label", line, w, lab, "UNIQUE label is declared twice")
            for o, a in refs:
                if not (self.attr(o or e.name, a) if (o or e.name) in self.ent else None):
                    self.add("broken-unique", line, w, a, f"{o or e.name} has no attribute {a}")
        inherited = {a.name for p in self.up(e.name)[1:] for a in self.ent[p].explicit + self.ent[p].derive + self.ent[p].inverse}
        own = Counter(a.name for a in e.explicit + e.derive + e.inverse)
        for a in e.explicit + e.derive + e.inverse:
            w = (e.name, a.name)
            self.check_type(a.type, w, a.line)
            if own[a.name] > 1 or (a.name in inherited and not a.owner and a.kind != "inverse"):
                self.add("broken-redeclaration", a.line, w, a.name, "the attribute name is already declared, and this is not a SELF\\ redeclaration")
            if a.owner:
                self.redeclared(e, a, w)
            if a.expr:
                self.expr(a.expr, {"self": ("named", e.name), "entity": e.name, "vars": {}}, w)
            if a.kind == "inverse":
                self.inverse(e, a, w)
        for lab, tree, line in e.where:
            if lab.upper() in ("CORRECTTYPEASSIGNED", "CORRECTSTYLEASSIGNED"):
                names = [s.split(".")[1] for s in self.strings(tree) if "." in s]
                ok = {f"{p}{suffix}" for p in self.up(e.name) for suffix in ("TYPE", "STYLE")}
                for nm in names:
                    if nm not in ok and (nm in self.ent or nm in self.typ):  # else undeclared-name-in-typeof
                        self.add("type-name-differs-from-owner", line, (e.name, lab), nm, f"{e.name} is checked against {nm}, not {e.name}TYPE")
            self.expr(tree, {"self": ("named", e.name), "entity": e.name, "vars": {}}, (e.name, lab))

    def strings(self, n):
        return [n.args[0]] if n.op == "str" else [s for c in children(n) for s in self.strings(c)]

    def redeclared(self, e, a, w):
        if a.owner not in self.up(e.name)[1:]:
            self.add("broken-redeclaration", a.line, w, a.owner, f"{a.owner} is not a supertype of {e.name}")
            return
        hit = self.attr(a.owner, a.name)
        if not hit:
            self.add("broken-redeclaration", a.line, w, a.name, f"{a.owner} has no attribute {a.name}")
        elif not self.specializes(a.type, hit[1].type):
            self.add("broken-redeclaration", a.line, w, a.name,
                     f"{self.spell(a.type)} is not a specialization of {self.spell(hit[1].type)} (ISO 10303-11, 9.2.3.4)")
        elif hit[0] != a.owner:
            self.add("group-qualified-inherited-attribute", a.line, w, f"{a.owner}.{a.name}", f"{a.name} is declared in {hit[0]}, not in {a.owner}")

    def spell(self, t):
        if t[0] == "agg":
            b = f" [{show(t[2])}:{show(t[3])}]" if t[2] is not None else ""
            return f"{t[1]}{b} OF {self.spell(t[6])}"
        return t[1] if t[0] in ("named", "simple") else t[0]

    def specializes(self, new, old):
        if self.spell(new) == self.spell(old):
            return True
        if old[0] == "named":
            if old[1] in self.typ and self.typ[old[1]].type[0] == "select":
                if new[0] == "named":
                    ms = self.members(old[1])
                    return all(any(p in ms for p in (self.up(m) if m in self.ent else self.chain(m))) for m in self.members(new[1]))
                return False
            if old[1] in self.ent:
                return new[0] == "named" and new[1] in self.ent and old[1] in self.up(new[1])
            return new[0] == "named" and old[1] in self.chain(new[1])
        if new[0] == "named" and new[1] in self.typ:
            return self.specializes(self.typ[new[1]].type, old)
        if old[0] == "simple" and new[0] == "simple":
            up = {"INTEGER": {"REAL", "NUMBER"}, "REAL": {"NUMBER"}, "BOOLEAN": {"LOGICAL"}}
            return new[1] == old[1] or old[1] in up.get(new[1], ())
        if old[0] == "agg" and new[0] == "agg":
            return new[1] == old[1] and self.specializes(new[6], old[6])
        return False

    def chain(self, n):
        out = []
        while n in self.typ:
            out.append(n)
            n = self.typ[n].type[1] if self.typ[n].type[0] == "named" else None
        return out

    def inverse(self, e, a, w):
        t = a.type[6] if a.type[0] == "agg" else a.type
        if t[0] != "named" or t[1] not in self.ent:
            self.add("broken-inverse", a.line, w, self.spell(t), "the inverse does not name an entity")
            return
        hit = self.attr(t[1], a.inv_for)
        if not hit or hit[1].kind != "explicit":
            self.add("broken-inverse", a.line, w, a.inv_for, f"{t[1]} has no explicit attribute {a.inv_for}")
            return
        f = hit[1].type
        while f[0] == "agg":
            f = f[6]
        ms = {m for m in self.members(f[1]) if m in self.ent} if f[0] == "named" else set()
        if not any(m in self.up(e.name) or e.name in self.up(m) for m in ms):
            self.add("broken-inverse", a.line, w, f"{t[1]}.{a.inv_for}", f"{t[1]}.{a.inv_for} holds {self.spell(f)}, which can never be an {e.name}")


CONTROL = r"""SCHEMA IFCX;
TYPE IfcLen = REAL; END_TYPE;
TYPE IfcE = ENUMERATION OF (A, B); END_TYPE;
TYPE IfcG = ENUMERATION OF (C, D); END_TYPE;
TYPE IfcS = SELECT (IfcP, IfcLen); END_TYPE;
ENTITY IfcP SUPERTYPE OF (ONEOF (IfcQ)); Kind : IfcE; Num : IfcLen; Txt : STRING; L : LIST [1:3] OF IfcP;
 INVERSE Inv : SET OF IfcR FOR Ref; UNIQUE U1 : Kind, Num; WHERE W1 : Kind = IfcE.A; W2 : 'IFCX.IFCQ' IN TYPEOF(SELF); END_ENTITY;
ENTITY IfcQ SUBTYPE OF (IfcP); DERIVE SELF\IfcP.Num : IfcLen := 1.0; WHERE W1 : SELF\IfcP.Num > 0.0; END_ENTITY;
ENTITY IfcR; Ref : IfcP; Sel : IfcS; INVERSE Self1 : SET OF IfcT FOR Back; END_ENTITY;
ENTITY IfcT; Back : IfcR; WHERE W1 : IfcF(1.0) > 0.0; W2 : SIZEOF(USEDIN(SELF, 'IFCX.IFCT.BACK')) = 0; END_ENTITY;
FUNCTION IfcF (V : REAL) : REAL; CASE V OF 1.0 : RETURN(V); 2.0 : RETURN(V); END_CASE; REPEAT i := 1 TO 2; V := V + i; END_REPEAT; RETURN(V); END_FUNCTION;
END_SCHEMA;
"""
# (check that has to fire, text, replacement)
CONTROLS = [
    ("undeclared-name-in-typeof", "'IFCX.IFCQ' IN", "'IFCX.IFCQQ' IN"),
    ("typeof-literal-not-uppercase", "'IFCX.IFCQ' IN", "'IFCX.IfcQ' IN"),
    ("wrong-schema-prefix", "'IFCX.IFCQ' IN", "'IFCY.IFCQ' IN"),
    ("typeof-test-never-true", "'IFCX.IFCQ' IN", "'IFCX.IFCR' IN"),
    ("undeclared-role-in-usedin", "IFCT.BACK", "IFCT.BAKC"),
    ("undeclared-identifier", "W1 : Kind =", "W1 : Kin ="),
    ("undeclared-function", "IfcF(1.0)", "IfcFF(1.0)"),
    ("undeclared-type", "Sel : IfcS", "Sel : IfcSS"),
    ("undeclared-attribute", "SELF\\IfcP.Num > 0.0", "SELF\\IfcP.Nmu > 0.0"),
    ("undeclared-enumeration-item", "IfcE.A;", "IfcE.Z;"),
    ("enumeration-type-mismatch", "Kind = IfcE.A", "Kind = IfcG.C"),
    ("wrong-argument-count", "IfcF(1.0)", "IfcF(1.0, 2.0)"),
    ("invalid-group-qualifier", "SELF\\IfcP.Num > 0.0", "SELF\\IfcR.Ref.Num > 0.0"),
    ("duplicate-rule-label", "W2 : 'IFCX.IFCQ'", "W1 : 'IFCX.IFCQ'"),
    ("broken-inverse", "FOR Ref;", "FOR Rfe;"),
    ("broken-inverse", "FOR Back;", "FOR Back; Z : IfcP FOR Txt;"),
    ("broken-unique", "U1 : Kind, Num", "U1 : Kind, Nmu"),
    ("broken-redeclaration", "SELF\\IfcP.Num : IfcLen", "SELF\\IfcP.Num : STRING"),
    ("broken-redeclaration", "SELF\\IfcP.Num : IfcLen", "SELF\\IfcR.Ref : IfcP"),
    ("subtype-list-mismatch", "ONEOF (IfcQ)", "ONEOF (IfcQ, IfcR)"),
    ("unlisted-subtype", " SUPERTYPE OF (ONEOF (IfcQ))", ""),
    ("index-out-of-bounds", "W1 : Kind = IfcE.A", "W1 : EXISTS(L[4])"),
    ("not-applied-to-non-logical", "'IFCX.IFCQ' IN", "NOT 'IFCX.IFCQ' IN"),
    ("incompatible-comparison", "Kind = IfcE.A", "Txt = 1"),
    ("duplicate-case-label", "2.0 : RETURN", "1.0 : RETURN"),
    ("query-variable-unused", "W1 : Kind = IfcE.A", "W1 : SIZEOF(QUERY(q <* L | Kind = IfcE.A)) = 0"),
    ("loop-variable-unused", "V := V + i", "V := V + 1"),
    ("duplicate-operand", "Kind = IfcE.A", "EXISTS(Num) OR EXISTS(Num)"),
    ("missing-rule-label", "W1 : Kind", "Kind"),
    ("inverted-quantifier", "Kind = IfcE.A", "SIZEOF(QUERY(q <* L | SIZEOF(QUERY(p <* q.L | NOT (p.Kind = IfcE.A))) = 0)) = 0"),
    ("type-name-differs-from-owner", "W2 : 'IFCX.IFCQ' IN", "CorrectTypeAssigned : 'IFCX.IFCQ' IN"),
    ("rule-unreachable", "ENTITY IfcT;", "ENTITY IfcT ABSTRACT;"),
]


def self_test():
    """The control schema is clean, and every check fires on its own broken copy."""
    base = [f for f in Audit("CONTROL", CONTROL).run() if f["class"] != "info"]
    assert not base, base
    for check, old, new in CONTROLS:
        assert CONTROL.count(old) >= 1, old
        got = {f["check"] for f in Audit("CONTROL", CONTROL.replace(old, new, 1)).run()}
        assert check in got, f"{check} did not fire on {new!r}: {got}"
    return len(CONTROLS)


def norm(text, prefix):
    text = "\n".join(l.rstrip() for l in text.replace("\r", "").split("\n"))
    body = text[text.index("SCHEMA "):].rstrip("\n")
    return re.sub(r"\b(IFC4_ADD2_TC1|IFC4X3_DEV_923b0514|IFC4X3_ADD2|IFC4)\b(?=[;.])", "@", body)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--schemas", type=Path, default=DEFAULT)
    ap.add_argument("--upstream", type=Path, help="directory with the published files, named as in their URLs")
    ap.add_argument("--out", type=Path, default=HERE / "schema-audit.json")
    ap.add_argument("--self-test", action="store_true", help="only run the mutation controls")
    args = ap.parse_args()
    controls = self_test()
    if args.self_test:
        print(f"{controls} mutation controls fired")
        return
    schemas, by_key = {}, defaultdict(dict)
    for key in FILES:
        raw = (args.schemas / f"{key}.exp").read_bytes()
        text = raw.decode("utf-8-sig")
        a = Audit(key, text)
        found = a.run()
        info = {
            "file": f"{key}.exp", "sha256": hashlib.sha256(raw).hexdigest(), "schemaName": a.schema, "typeofPrefix": a.prefix,
            "counts": {"entities": len(a.ent), "types": len(a.typ), "functions": len(a.fun), "globalRules": len(a.rul),
                       "entityWhereRules": sum(len(e.where) for e in a.ent.values()),
                       "typeWhereRules": sum(len(t.where) for t in a.typ.values()),
                       "inverseAttributes": sum(len(e.inverse) for e in a.ent.values()),
                       "uniqueRules": sum(len(e.unique) for e in a.ent.values()),
                       "derivedAttributes": sum(len(e.derive) for e in a.ent.values())},
            "upstream": {"url": UPSTREAM[key]},
            "findingCounts": {"byClass": dict(Counter(f["class"] for f in found)), "byCheck": dict(sorted(Counter(f["check"] for f in found).items()))},
            "findings": found,
        }
        if args.upstream:
            p = args.upstream / UPSTREAM[key].rsplit("/", 1)[1]
            u = p.read_bytes()
            ut = u.decode("utf-8-sig")
            info["upstream"].update(sha256=hashlib.sha256(u).hexdigest(), schemaName=x.parse(ut)[0], byteIdentical=u == raw,
                                    identicalExceptSchemaNameAndComments=norm(ut, a.prefix) == norm(text, a.prefix))
        schemas[key] = info
        for f in found:
            tok = f["token"].replace(a.prefix + ".", "")
            by_key[f["check"], f["declaration"], f["rule"], tok][key] = f["line"]
    cross = [dict(check=k[0], **{"class": CLASS[k[0]]}, declaration=k[1], rule=k[2], token=k[3], lines=v,
                  present=list(v)) for k, v in sorted(by_key.items(), key=lambda i: str(i[0])) if CLASS[k[0]] != "info"]
    args.out.write_text(json.dumps({
        "format": 1, "tool": "scoreboard/audit_schemas.py",
        "classes": {"error": "refers to something that does not exist, or can never do what it says",
                    "suspicious": "legal but very likely unintended", "info": "dead text, redundancy or an open point of ISO 10303-11"},
        "mutationControls": controls, "checks": CLASS, "schemas": schemas, "acrossSchemas": cross}, indent=1) + "\n")
    for k, s in schemas.items():
        print(k, s["counts"]["entityWhereRules"], s["findingCounts"]["byClass"], s["upstream"].get("identicalExceptSchemaNameAndComments"))


if __name__ == "__main__":
    main()
