"""EXPRESS names for the positions in validator reports."""
from functools import lru_cache
import json
from pathlib import Path

INDEX = json.loads((Path(__file__).parent / "schema-index.json").read_text())


class Names:
    def __init__(self, family):
        self.ent = INDEX[family]
        self.by_upper = {k.upper(): k for k in self.ent}
        self.order = sorted(self.ent, key=str.upper)
        self.inverses = [f"{e}.{a}" for e in self.order for a in self.ent[e][2]]
        self.uniques = [f"{e}.{u}" for e in self.order for u in self.ent[e][3]]

    @lru_cache(None)
    def chain(self, entity):
        out = []
        while entity:
            out.append(entity)
            entity = self.ent[entity][0]
        return out

    @lru_cache(None)
    def slots(self, entity):
        """[(attribute, sign rule or "")] in file order."""
        return [tuple((a + ":").split(":")[:2]) for e in reversed(self.chain(entity)) for a in self.ent[e][1]]

    def slot(self, entity, i):
        s = self.slots(entity)
        return s[i] if i < len(s) else ("", "")


@lru_cache(None)
def names(family):
    return Names(family)
