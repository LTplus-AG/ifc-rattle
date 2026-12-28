"""Read the TYPE-level WHERE subset of the two pinned EXPRESS revisions.

Python dispatches constraints and checks signs. Comparison of decimal
magnitudes runs in the variable-length Rattle arithmetic kernel.
"""
from collections import Counter
from decimal import Decimal
import hashlib
import re
import subprocess

from decimal_segments import aligned
from typed_graph import SCHEMAS


class Domains:
    def __init__(self, path):
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() not in SCHEMAS:
            raise ValueError("unrecognized schema digest")
        self.rules = {}
        self.counts = Counter()
        self.pending = []
        self.failures = []
        text = blob.decode("utf-8-sig")
        for name, body in re.findall(r"^TYPE (\w+)\s*=\s*[^;]+;\s*WHERE\s+(.*?)END_TYPE;", text, re.M | re.S):
            name = name.upper()
            rules = []
            for line in body.strip().split(";"):
                if not line.strip():
                    continue
                label, predicate = line.split(":", 1)
                label, pred = label.strip(), "".join(predicate.split())
                if name == "IFCCOMPOUNDPLANEANGLEMEASURE":
                    if label not in ("ConsistentSign", "MinutesInRange", "SecondsInRange", "MicrosecondsInRange"):
                        raise ValueError(label)
                    rules.append((label, "angle"))
                elif pred.startswith("SELFIN["):
                    allowed = re.findall(r"'[^']*'", predicate)
                    if not allowed:
                        raise ValueError(predicate)
                    rules.append((label, "enum", allowed))
                elif m := re.fullmatch(r"SELF(>=|>)0\.?", pred):
                    rules.append((label, "range", "0", m[1] == ">", None))
                elif m := re.fullmatch(r"\{([01])(?:\.0)?(<|<=)SELF<=(\d+)(?:\.0)?\}", pred):
                    rules.append((label, "range", m[1], m[2] == "<", m[3]))
                else:
                    raise ValueError(f"unsupported type predicate {name}.{label}")
            self.rules[name] = rules
        if len(self.rules) != 22 or sum(map(len, self.rules.values())) != 25:
            raise ValueError("incomplete pinned TYPE rule set")

    def compare(self, lhs, rhs, strict, where):
        # Strip signs only after negative inputs have been handled by the caller.
        a, b = Decimal(lhs), Decimal(rhs)
        if a < 0 or b < 0:
            raise ValueError("negative magnitude")
        if a and b and a.adjusted() != b.adjusted():
            # Different most significant positions decide order. Compare
            # those signed exponents after a common shift into the naturals.
            shift = max(0, -a.adjusted(), -b.adjusted())
            pair = f"{a.adjusted()+shift} {b.adjusted()+shift}"
        else:
            pair, _ = aligned([lhs, rhs], max(len(lhs), len(rhs)) + 1)
        expected = a < b if strict else a <= b
        self.pending.append((("T " if strict else "L ") + pair + "\n", where, expected))

    def check(self, name, value, here):
        for label, kind, *args in self.rules.get(name, ()):
            where = ["where", *here, name, label]
            self.counts[name] += 1
            if kind == "enum":
                if value.kind != "string" or value.data not in args[0]:
                    self.failures.append(where)
            elif kind == "range":
                if value.kind != "number" or Decimal(value.data) < 0:
                    self.failures.append(where)
                    continue
                low, strict, high = args
                self.compare(low, value.data, strict, where)
                if high is not None:
                    self.compare(value.data, high, False, where)
            else:
                if value.kind != "list" or len(value.data) not in (3, 4) or any(
                        item.kind != "number" or not re.fullmatch(r"[+-]?[0-9]+", item.data) for item in value.data):
                    self.failures.append(where)
                    continue
                nums = [item.data for item in value.data]
                if label == "ConsistentSign":
                    if any(Decimal(x) < 0 for x in nums) and any(Decimal(x) > 0 for x in nums):
                        self.failures.append(where)
                else:
                    i = {"MinutesInRange": 1, "SecondsInRange": 2, "MicrosecondsInRange": 3}[label]
                    if i < len(nums):
                        self.compare(nums[i].lstrip("+-"), "60" if i < 3 else "1000000", True, where)

    def evaluate(self, binary):
        data = "".join(q for q, _, _ in self.pending).encode()
        result = subprocess.run([binary], input=data, stdout=subprocess.PIPE, check=True)
        expected = b"".join(b"1\n" if ok else b"0\n" for _, _, ok in self.pending)
        if result.stdout != expected:
            raise ValueError("domain comparison arithmetic disagrees with Decimal")
        return self.failures + [where for (_, where, _), decision in zip(self.pending, result.stdout.splitlines())
                                if decision == b"0"]
