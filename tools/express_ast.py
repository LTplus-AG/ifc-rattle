"""Parse expression trees directly from the two pinned EXPRESS schemas."""
from collections import defaultdict
from fractions import Fraction
import hashlib
import re

from express import _BLOCK, _SKIP
from typed_graph import SCHEMAS


class Unsupported(ValueError):
    """No semantics for this construct. Distinct from an indeterminate value."""


TOKEN = re.compile(r"\s*('[^']*(?:''[^']*)*'|\d+(?:\.\d*)?(?:[Ee][+-]?\d+)?|[A-Za-z_]\w*|:<>:|:=:|<=|>=|<>|<\*|\|\||\*\*|.)")
# EXPRESS simple_expression, term, factor, primary.
BP = {op: level for level, group in enumerate((
    "= <> :=: :<>: < <= > >= IN LIKE", "+ - OR XOR", "* / DIV MOD AND ||", "**"), 1)
    for op in group.split()}


class Parser:
    def __init__(self, text):
        self.tokens = [t if t.startswith("'") else t.upper() for t in TOKEN.findall(text.strip())]
        self.i = 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else ""

    def take(self, expected=None):
        tok = self.peek()
        if not tok or (expected is not None and tok != expected):
            raise Unsupported(f"expected {expected}, found {tok!r} near {self.tokens[self.i-2:self.i+3]}")
        self.i += 1
        return tok

    def args(self, end):
        args = []
        if self.peek() != end:
            while True:
                args.append(self.expr())
                if self.peek() != ",":
                    break
                self.take()
        self.take(end)
        return tuple(args)

    def expr(self, lowest=1):
        tok = self.take()
        if tok == "(":
            result = self.expr()
            self.take(")")
        elif tok == "[":
            result = ("array", self.args("]"))
        elif tok == "{":
            lo = self.expr(2)
            lower = self.take()
            middle = self.expr(2)
            upper = self.take()
            hi = self.expr(2)
            self.take("}")
            if lower not in ("<", "<=") or upper not in ("<", "<="):
                raise Unsupported("interval")
            result = ("AND", (lower, lo, middle), (upper, middle, hi))
        elif tok in ("NOT", "-", "+"):
            result = ("unary", tok, self.expr(5))
        elif tok[0] == "'":
            result = ("lit", tok[1:-1].replace("''", "'"))
        elif tok[0].isdigit():
            result = ("lit", Fraction(tok))
        elif tok == "?":
            result = ("lit", None)
        elif tok == "QUERY":
            self.take("(")
            var = self.take()
            self.take("<*")
            seq = self.expr()
            self.take("|")
            result = ("query", var, seq, self.expr())
            self.take(")")
        elif tok.isidentifier():
            if self.peek() == "(":
                self.take()
                result = ("call", tok, self.args(")"))
            else:
                result = ("name", tok)
        else:
            raise Unsupported(f"unexpected primary {tok}")
        while self.peek() in (".", "\\", "["):
            op = self.take()
            if op == "[":
                result = ("index", result, self.expr())
                self.take("]")
            else:
                result = (op, result, self.take())
        while BP.get(self.peek(), 0) >= lowest:
            op = self.take()
            result = (op, result, self.expr(BP[op] + 1))
        return result

    def parse(self):
        result = self.expr()
        if self.peek():
            raise Unsupported("trailing token " + self.peek())
        return result


def rules(path, graph):
    raw = path.read_bytes()
    if SCHEMAS.get(hashlib.sha256(raw).hexdigest()) != graph.schema:
        raise ValueError("schema does not match graph")
    text = raw.decode("utf-8-sig")
    masked = _SKIP.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)
    clean = _SKIP.sub(lambda m: m[0] if m[0].startswith("'") else " " * len(m[0]), text)
    clauses, derived = defaultdict(dict), {}
    for block in _BLOCK.finditer(masked):
        kind, owner, body = block.groups()
        if kind != "ENTITY":
            continue
        owner = owner.upper()
        section = ""
        for part in re.finditer(r"[^;]+;", body):
            lead = re.match(r"\s*(WHERE|DERIVE|INVERSE|UNIQUE)\b", part[0])
            if lead:
                section = lead[1]
            if section not in ("WHERE", "DERIVE"):
                continue
            start = block.start(3) + part.start() + (lead.end() if lead else 0)
            statement = clean[start:block.start(3)+part.end()-1].strip()
            label, _, rhs = statement.partition(":")
            try:
                tree = Parser(rhs if section == "WHERE" else rhs.partition(":=")[2]).parse()
            except Unsupported as exc:
                tree = ("unsupported", str(exc))
            if section == "WHERE":
                clauses[owner][label.strip()] = tree
            else:
                derived[owner, label.strip().split(".")[-1].strip().upper()] = tree
    return clauses, derived


def zero_constraint(owner, tree, derived):
    """Return the physical attribute and strictness for a direct sign predicate."""
    guard = None
    if tree[0] == "OR":
        guard, tree = tree[1:]
    if tree[0] not in (">", ">=") or tree[2] != ("lit", 0) or tree[1][0] != "name":
        return None
    field = tree[1]
    expression = derived.get((owner, field[1]))
    if expression:
        if expression[:2] != ("call", "NVL") or expression[2][0][0] != "name":
            return None
        field = expression[2][0]
    if guard and guard != ("unary", "NOT", ("call", "EXISTS", (field,))):
        return None
    return field[1], tree[0] == ">"
