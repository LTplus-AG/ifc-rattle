"""Self-contained EXPRESS (ISO 10303-11) front end used by audit_schemas.py.

It parses the complete declaration, expression and statement subset that the
IFC long forms use, and keeps the source line of every token. A construct it
does not know raises ExpressError, so nothing is skipped silently. It shares no
code with ../tools, ../expschema or IfcOpenShell.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


class ExpressError(ValueError):
    pass


@dataclass(frozen=True)
class Tok:
    kind: str  # name | str | num | op
    text: str
    line: int

    @property
    def up(self):
        return self.text.upper() if self.kind == "name" else self.text


@dataclass
class Node:
    op: str
    args: tuple
    line: int


@dataclass
class Attr:
    name: str
    type: object
    line: int
    optional: bool = False
    owner: str = ""       # SELF\OWNER for a redeclaration, else ""
    expr: Node | None = None
    kind: str = "explicit"  # explicit | derive | inverse
    inv_for: str = ""


@dataclass
class Entity:
    name: str
    line: int
    abstract: bool = False
    parents: list = field(default_factory=list)
    oneof: list = field(default_factory=list)
    explicit: list = field(default_factory=list)
    derive: list = field(default_factory=list)
    inverse: list = field(default_factory=list)
    unique: list = field(default_factory=list)  # (label, [ (owner, attr) ], line)
    where: list = field(default_factory=list)   # (label, Node, line)


@dataclass
class TypeDecl:
    name: str
    line: int
    type: object
    where: list = field(default_factory=list)


@dataclass
class Func:
    name: str
    line: int
    params: list
    ret: object
    locals: list
    body: list


@dataclass
class Rule:
    name: str
    line: int
    entities: list
    locals: list
    body: list
    where: list


# Types are tuples: ("named", N) ("simple", N, width) ("agg", kind, lo, hi, unique, optional, elem)
# ("enum", items) ("select", names) ("generic",)
_LEX = re.compile(
    r"(?P<ws>\s+)|(?P<c1>--[^\n]*)|(?P<c2>\(\*)|(?P<str>'(?:''|[^'])*')|(?P<bin>%[01]+)"
    r"|(?P<num>\d+(?:\.\d*(?:[eE][+-]?\d+)?)?)|(?P<name>[A-Za-z]\w*)"
    r"|(?P<op>:<>:|:=:|<=|>=|<>|<\*|\|\||\*\*|:=|[-+*/=<>()\[\]{}.,;:|?\\])"
)
SIMPLE = {"REAL", "INTEGER", "NUMBER", "BOOLEAN", "LOGICAL", "STRING", "BINARY"}
AGG = {"SET", "LIST", "BAG", "ARRAY", "AGGREGATE"}
SECTIONS = {"DERIVE", "INVERSE", "UNIQUE", "WHERE"}
BP = {}
for _lvl, _grp in enumerate(("= <> :=: :<>: < <= > >= IN LIKE", "+ - OR XOR", "* / DIV MOD AND ||", "**"), 1):
    for _o in _grp.split():
        BP[_o] = _lvl


def lex(text):
    out, i, line = [], 0, 1
    while i < len(text):
        m = _LEX.match(text, i)
        if not m:
            raise ExpressError(f"line {line}: cannot tokenize {text[i:i + 20]!r}")
        j = m.end()
        if m.lastgroup == "c2":  # EXPRESS block comments nest
            depth = 1
            while depth:
                n = re.compile(r"\(\*|\*\)").search(text, j)
                if not n:
                    raise ExpressError(f"line {line}: unterminated comment")
                depth += 1 if n[0] == "(*" else -1
                j = n.end()
        elif m.lastgroup not in ("ws", "c1"):
            out.append(Tok(m.lastgroup, m[0], line))
        line += text.count("\n", i, j)
        i = j
    return out


class Parser:
    def __init__(self, text):
        self.t = lex(text)
        self.i = 0

    # -- token helpers
    def peek(self, k=0):
        j = self.i + k
        return self.t[j].up if j < len(self.t) else ""

    @property
    def line(self):
        return self.t[min(self.i, len(self.t) - 1)].line

    def next(self):
        if self.i >= len(self.t):
            raise ExpressError("unexpected end of schema")
        self.i += 1
        return self.t[self.i - 1]

    def eat(self, *want):
        t = self.next()
        if t.up not in want:
            raise ExpressError(f"line {t.line}: expected {' or '.join(want)}, found {t.text!r}")
        return t

    def opt(self, *want):
        if self.peek() in want:
            return self.next()
        return None

    def name(self):
        t = self.next()
        if t.kind != "name":
            raise ExpressError(f"line {t.line}: expected a name, found {t.text!r}")
        return t.up

    def names(self):
        out = [self.name()]
        while self.opt(","):
            out.append(self.name())
        return out

    # -- schema
    def schema(self):
        self.eat("SCHEMA")
        name = self.next().text
        self.eat(";")
        decls = []
        while not self.opt("END_SCHEMA"):
            k = self.peek()
            fn = {"TYPE": self.type_decl, "ENTITY": self.entity, "FUNCTION": self.function, "RULE": self.rule}.get(k)
            if not fn:
                raise ExpressError(f"line {self.line}: unsupported declaration {k!r}")
            decls.append(fn())
        self.eat(";")
        if self.i != len(self.t):
            raise ExpressError("text after END_SCHEMA")
        return name, decls

    def type_expr(self):
        k = self.peek()
        if k in AGG:
            self.next()
            lo = hi = None
            if self.opt("["):
                lo = self.expr()
                self.eat(":")
                hi = self.expr()
                self.eat("]")
            if k == "AGGREGATE" and self.opt(":"):
                self.name()
            self.eat("OF")
            optional = bool(self.opt("OPTIONAL"))
            unique = bool(self.opt("UNIQUE"))
            return ("agg", k, lo, hi, unique, optional, self.type_expr())
        if k in SIMPLE:
            self.next()
            width = None
            if self.opt("("):
                width = self.expr()
                self.eat(")")
                self.opt("FIXED")
            return ("simple", k, width)
        if k == "ENUMERATION":
            self.next()
            self.eat("OF")
            self.eat("(")
            items = self.names()
            self.eat(")")
            return ("enum", items)
        if k == "SELECT":
            self.next()
            self.eat("(")
            items = self.names()
            self.eat(")")
            return ("select", items)
        if k in ("GENERIC", "GENERIC_ENTITY"):
            self.next()
            if self.opt(":"):
                self.name()
            return ("generic",)
        return ("named", self.name())

    def where(self, stop):
        out = []
        while self.peek() not in stop:
            line, label = self.line, ""
            if self.peek(1) == ":":
                label = self.t[self.i].text
                self.i += 2
            e = self.expr()
            self.eat(";")
            out.append((label, e, line))
        return out

    def type_decl(self):
        self.eat("TYPE")
        line, name = self.line, self.name()
        self.eat("=")
        ty = self.type_expr()
        self.eat(";")
        where = self.where({"END_TYPE"}) if self.opt("WHERE") else []
        self.eat("END_TYPE")
        self.eat(";")
        return TypeDecl(name, line, ty, where)

    def attr_ref(self):
        """name | SELF\\ENTITY.name"""
        if self.opt("SELF"):
            self.eat("\\")
            owner = self.name()
            self.eat(".")
            return owner, self.name()
        return "", self.name()

    def entity(self):
        self.eat("ENTITY")
        line, name = self.line, self.name()
        e = Entity(name, line)
        if self.opt("ABSTRACT"):
            e.abstract = True
        if self.opt("SUPERTYPE"):
            self.eat("OF")
            self.eat("(")
            if self.opt("ONEOF"):
                self.eat("(")
                e.oneof = self.names()
                self.eat(")")
            else:
                e.oneof = self.names()
            self.eat(")")
        if self.opt("SUBTYPE"):
            self.eat("OF")
            self.eat("(")
            e.parents = self.names()
            self.eat(")")
        self.eat(";")
        sec = "EXPLICIT"
        while not self.opt("END_ENTITY"):
            if self.peek() in SECTIONS:
                sec = self.next().up
                if sec == "WHERE":
                    e.where = self.where({"END_ENTITY"})
                    continue
            line = self.line
            if sec == "UNIQUE":
                label = ""
                if self.peek(1) == ":":
                    label = self.t[self.i].text
                    self.i += 2
                refs = [self.attr_ref()]
                while self.opt(","):
                    refs.append(self.attr_ref())
                e.unique.append((label, refs, line))
            elif sec == "INVERSE":
                owner, n = self.attr_ref()
                self.eat(":")
                ty = self.type_expr()
                self.eat("FOR")
                e.inverse.append(Attr(n, ty, line, owner=owner, kind="inverse", inv_for=self.name()))
            elif sec == "DERIVE":
                owner, n = self.attr_ref()
                self.eat(":")
                ty = self.type_expr()
                self.eat(":=")
                e.derive.append(Attr(n, ty, line, owner=owner, expr=self.expr(), kind="derive"))
            else:
                refs = [self.attr_ref()]
                while self.opt(","):
                    refs.append(self.attr_ref())
                self.eat(":")
                optional = bool(self.opt("OPTIONAL"))
                ty = self.type_expr()
                e.explicit += [Attr(n, ty, line, optional, o) for o, n in refs]
            self.eat(";")
        self.eat(";")
        return e

    def locals_(self):
        out = []
        if self.opt("LOCAL"):
            while not self.opt("END_LOCAL"):
                line, ns = self.line, self.names()
                self.eat(":")
                ty = self.type_expr()
                init = self.expr() if self.opt(":=") else None
                self.eat(";")
                out += [(n, ty, init, line) for n in ns]
            self.eat(";")
        return out

    def function(self):
        self.eat("FUNCTION")
        line, name = self.line, self.name()
        params = []
        if self.opt("("):
            while True:
                ns = self.names()
                self.eat(":")
                ty = self.type_expr()
                params += [(n, ty) for n in ns]
                if not self.opt(";"):
                    break
            self.eat(")")
        self.eat(":")
        ret = self.type_expr()
        self.eat(";")
        loc = self.locals_()
        body = self.stmts({"END_FUNCTION"})
        self.eat("END_FUNCTION")
        self.eat(";")
        return Func(name, line, params, ret, loc, body)

    def rule(self):
        self.eat("RULE")
        line, name = self.line, self.name()
        self.eat("FOR")
        self.eat("(")
        ents = self.names()
        self.eat(")")
        self.eat(";")
        loc = self.locals_()
        body = self.stmts({"WHERE", "END_RULE"})
        where = self.where({"END_RULE"}) if self.opt("WHERE") else []
        self.eat("END_RULE")
        self.eat(";")
        return Rule(name, line, ents, loc, body, where)

    # -- statements: (kind, line, ...)
    def stmts(self, stop):
        out = []
        while self.peek() not in stop:
            if self.opt(";"):  # null statement
                continue
            out.append(self.stmt())
        return out

    def stmt(self):
        line, k = self.line, self.peek()
        if k == "IF":
            self.next()
            c = self.expr()
            self.eat("THEN")
            a = self.stmts({"ELSE", "END_IF"})
            b = self.stmts({"END_IF"}) if self.opt("ELSE") else []
            self.eat("END_IF")
            self.eat(";")
            return ("if", line, c, a, b)
        if k == "REPEAT":
            self.next()
            var = lo = hi = by = wh = un = None
            if self.peek(1) == ":=":
                var = self.name()
                self.eat(":=")
                lo = self.expr()
                self.eat("TO")
                hi = self.expr()
                by = self.expr() if self.opt("BY") else None
            wh = self.expr() if self.opt("WHILE") else None
            un = self.expr() if self.opt("UNTIL") else None
            self.eat(";")
            body = self.stmts({"END_REPEAT"})
            self.eat("END_REPEAT")
            self.eat(";")
            return ("repeat", line, var, [x for x in (lo, hi, by, wh, un) if x], body)
        if k == "CASE":
            self.next()
            sel = self.expr()
            self.eat("OF")
            arms = []
            while not self.opt("END_CASE"):
                if self.opt("OTHERWISE"):
                    labels = []
                else:
                    labels = [self.expr()]
                    while self.opt(","):
                        labels.append(self.expr())
                self.eat(":")
                arms.append((labels, [self.stmt()]))
            self.eat(";")
            return ("case", line, sel, arms)
        if k == "BEGIN":
            self.next()
            b = self.stmts({"END"})
            self.eat("END")
            self.eat(";")
            return ("block", line, b)
        if k in ("ESCAPE", "SKIP"):
            self.next()
            self.eat(";")
            return ("jump", line)
        if k == "RETURN":
            self.next()
            e = None
            if self.peek() != ";":
                e = self.expr()
            self.eat(";")
            return ("return", line, e)
        target = self.primary()
        if self.opt(":="):
            e = self.expr()
            self.eat(";")
            return ("assign", line, target, e)
        self.eat(";")
        return ("call", line, target)

    # -- expressions
    def expr(self, low=1):
        left = self.primary()
        while BP.get(self.peek(), 0) >= low:
            t = self.next()
            left = Node(t.up, (left, self.expr(BP[t.up] + 1)), t.line)
        return left

    def arglist(self, end):
        a = []
        if self.peek() != end:
            a.append(self.expr())
            while self.opt(","):
                a.append(self.expr())
        self.eat(end)
        return tuple(a)

    def primary(self):
        t = self.next()
        L = t.line
        if t.kind == "str":
            n = Node("str", (t.text[1:-1].replace("''", "'"),), L)
        elif t.kind in ("num", "bin"):
            n = Node("num", (t.text,), L)
        elif t.up == "(":
            n = self.expr()
            self.eat(")")
        elif t.up == "[":
            n = Node("array", self.repeat_list(), L)
        elif t.up == "{":
            lo = self.expr(2)
            o1 = self.eat("<", "<=").up
            mid = self.expr(2)
            o2 = self.eat("<", "<=").up
            hi = self.expr(2)
            self.eat("}")
            n = Node("AND", (Node(o1, (lo, mid), L), Node(o2, (mid, hi), L)), L)
        elif t.up in ("NOT", "-", "+"):
            n = Node("unary", (t.up, self.expr(5)), L)
            return n
        elif t.up == "?":
            n = Node("indet", (), L)
        elif t.up == "QUERY":
            self.eat("(")
            v = self.name()
            self.eat("<*")
            s = self.expr()
            self.eat("|")
            c = self.expr()
            self.eat(")")
            n = Node("query", (v, s, c), L)
        elif t.kind == "name":
            n = Node("call", (t.up, self.arglist(")")), L) if self.opt("(") else Node("name", (t.up,), L)
        else:
            raise ExpressError(f"line {L}: unexpected {t.text!r} in an expression")
        while self.peek() in (".", "\\", "["):
            o = self.next()
            if o.up == "[":
                i = self.expr()
                if self.opt(":"):
                    self.expr()
                self.eat("]")
                n = Node("index", (n, i), o.line)
            else:
                n = Node(o.up, (n, self.name()), o.line)
        return n

    def repeat_list(self):
        a = []
        if self.peek() != "]":
            while True:
                a.append(self.expr())
                if self.opt(":"):  # [value : repetitions]
                    self.expr()
                if not self.opt(","):
                    break
        self.eat("]")
        return tuple(a)


def parse(text):
    return Parser(text).schema()
