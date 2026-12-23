"""What `spec show` prints around an item, by level (CLI-54 to CLI-56; DR-90).

The items a spec holds form a graph with one kind of link, `review.parents`: what an item refines, serves, verifies or
decides on. The trace follows it up from the item and, for requirements, down to it. Items up to `level` links away are
printed with their text, and beyond them only IDs. Level 0, where a verification item or decision record starts, has the
IDs of what it verifies or is about, and leaves the way up from there to those items.
"""

from syseng import review
from syseng.model import Item, Spec

_UP = {"vi": "verifies", "decision": "about"}  # any other kind: ↑


def default_level(item: Item) -> int:
    return 0 if item.kind in _UP else 1


def wording(item: Item | None) -> str:
    """The words an item is known by, whatever its type."""
    if item is None:
        return "(missing)"
    return " ".join(str(next(filter(None, map(item.data.get, ("text", "title", "description"))), "")).split())


def _ups(spec: Spec, iid: str) -> list[str]:
    """The items one link up, each once."""
    return list(dict.fromkeys(review.parents(spec, iid)))


def steps_up(spec: Spec, iid: str) -> dict[str, int]:
    """Each item above this one, with how many links away it is by the shortest path."""
    away, queue = {iid: 0}, [iid]
    for i in queue:  # grows while it's read: the nearest first
        for up in _ups(spec, i):
            if up not in away:
                away[up] = away[i] + 1
                queue.append(up)
    del away[iid]
    return away


def above(spec: Spec, iid: str, level: int) -> list[str]:
    """The way up to the needs. Where paths meet, an item has its text and its own way up where it's nearest. Elsewhere it's
    an ID, with … when there is a way up to look for."""
    away, told, out = steps_up(spec, iid), set(), []

    def climb(i: str, depth: int) -> None:
        ups = _ups(spec, i)
        mark = "  " * depth + _UP.get(spec.items[i].kind if i in spec.items else "", "↑")
        here = [up for up in ups if away.get(up) == depth and up not in told]
        names = {up: up if up in here or not _ups(spec, up) else f"{up} …" for up in ups}
        told.update(here)
        if ups and depth > level:
            out.append(f"{mark} {', '.join(names.values())}")
        for up in ups:
            if depth <= level:
                out.append(f"{mark} {names[up]}" + (f": {wording(spec.items.get(up))}" if up in here else ""))
            if up in here and level:
                climb(up, depth + 1)

    climb(iid, 1)
    top = max(away.values(), default=0)
    nearest = ": --level 1," if level == 0 and top > 1 else ""
    return out + [f"  (text{nearest} to the top: --level {top})"] * (top > level)


def below(spec: Spec, iid: str, level: int) -> list[str]:
    """What refines or serves the item. Past the level come the next items' IDs, and a count of all that's under those."""
    under: dict[str, list[str]] = {}
    for r in spec.requirements():
        for up in _ups(spec, r.id):
            under.setdefault(up, []).append(r.id)
    out = []

    def descend(i: str, depth: int) -> None:
        kids = under.get(i, [])
        mark = "  " * depth + ("served by" if i in spec.items and spec.items[i].kind == "need" else "↓")
        if kids and depth > level:
            rest = list(kids)
            for k in rest:  # grows while it's read
                rest += [n for n in under.get(k, []) if n not in rest]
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
    links = [i for i in spec.of_kind("vi", "decision") if iid in _ups(spec, i.id)]
    return [f"  verified by {v.id} ({v.data.get('method')}, {v.data.get('technique')}): {wording(v)}"
            for v in links if v.kind == "vi"] + [f"  decided in {d.id}: {wording(d)}" for d in links if d.kind == "decision"]
