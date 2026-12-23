"""What `spec show` prints around an item, by level (CLI-54, CLI-55; DR-90).

The items a spec holds form a graph with one kind of link, `review.parents`: what an item refines, serves, verifies or
decides on. The trace follows it up from the item and, for requirements, down to it. Items up to `level` links away are
printed with their text, and beyond them only IDs.
"""

from syseng import review
from syseng.model import Item, Spec

_UP = {"vi": "verifies", "decision": "about"}  # any other kind: ↑


def wording(item: Item | None) -> str:
    """The words an item is known by, whatever its type."""
    if item is None:
        return "(missing)"
    return " ".join(str(next(filter(None, map(item.data.get, ("text", "title", "description"))), "")).split())


def steps_up(spec: Spec, iid: str) -> dict[str, int]:
    """Each item above this one, with how many links away it is by the shortest path."""
    away, queue = {iid: 0}, [iid]
    for i in queue:  # grows while it's read: the nearest first
        for up in review.parents(spec, i):
            if up not in away:
                away[up] = away[i] + 1
                queue.append(up)
    del away[iid]
    return away


def above(spec: Spec, iid: str, level: int) -> list[str]:
    """The way up to the needs. Where paths meet, an item is printed in full where it's nearest, and elsewhere as its ID."""
    away, told, out = steps_up(spec, iid), set(), []

    def climb(i: str, depth: int) -> None:
        ups = list(dict.fromkeys(review.parents(spec, i)))
        mark = "  " * depth + _UP.get(spec.items[i].kind if i in spec.items else "", "↑")
        if ups and depth > level:
            out.append(f"{mark} {', '.join(ups)}")
        for up in ups:
            here = away.get(up) == depth and up not in told
            if depth <= level:
                out.append(f"{mark} {up}" + (f": {wording(spec.items.get(up))}" if here else ""))
            if here:
                told.add(up)
                climb(up, depth + 1)

    climb(iid, 1)
    return out


def below(spec: Spec, iid: str, level: int) -> list[str]:
    """What refines or serves the item. Past the level come the next items' IDs, and a count of all that's under those."""
    under: dict[str, list[str]] = {}
    for r in spec.requirements():
        for up in review.parents(spec, r.id):
            under.setdefault(up, []).append(r.id)
    out = []

    def descend(i: str, depth: int) -> None:
        kids = under.get(i, [])
        mark = "  " * depth + ("served by" if i in spec.items and spec.items[i].kind == "need" else "↓")
        if kids and depth > level:
            rest = list(kids)
            for k in rest:  # grows while it's read
                rest += under.get(k, [])
            further = len(rest) - len(kids)
            out.append(f"{mark} {', '.join(kids)}" + (f" (+{further} below)" if further else ""))
            return
        for k in kids:
            out.append(f"{mark} {k}: {wording(spec.items[k])}")
            descend(k, depth + 1)

    descend(iid, 1)
    return out


def checks_and_decisions(spec: Spec, iid: str) -> list[str]:
    """The verification items and decision records of the item itself."""
    links = [i for i in spec.of_kind("vi", "decision") if iid in review.parents(spec, i.id)]
    return [f"  verified by {v.id} ({v.data.get('method')}, {v.data.get('technique')}): {wording(v)}"
            for v in links if v.kind == "vi"] + [f"  decided in {d.id}: {wording(d)}" for d in links if d.kind == "decision"]
