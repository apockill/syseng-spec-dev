"""Moving items and elements to another element: the `move` operation of `spec edit` (MODEL-46, CLI-40 to CLI-42).

A moved item keeps everything but its ID, whose prefix names its element. The old ID is retired with a pointer to the new
one in retired.yaml, and that pointer is all a move records about the past: locks, change records and reviews keep the ID
they were recorded under, and `Spec.now` and `Spec.known_as` follow the pointers. So a move rewrites nothing a person gave.

Fields that hold only IDs follow the item. Prose doesn't: it may be locked, or speak of the past, so `leftovers` lists each
place that still names an old ID for the agent to reword.
"""

import re
from collections.abc import Callable

from syseng import vcs
from syseng.model import Spec

_ID = r"[A-Z][A-Z0-9]*-V?"
_ANY_ID = rf"(?:{_ID}\d+|[A-Z][A-Z0-9]*-[A-Za-z][\w-]*)"  # with a number, or with a name someone chose
RANGE = re.compile(rf"(?<![\w-])({_ID})(\d+)\s*(?:\.\.+|…|–|—|-(?=[A-Z])|\bto\b|\bthrough\b)\s*(?:\1)?(\d+)(?!\d)")
RECORDS = ("elements/", "changes/", "locks.yaml", "approvals.yaml", "retired.yaml", "reviews.yaml", "questions.yaml")


class MoveError(Exception):
    pass


def expand(ids: list[str]) -> list[str]:
    """Expands ranges such as NEED-1..NEED-12 (or NEED-1..12)."""
    out = []
    for token in ids:
        m = re.fullmatch(rf"({_ID})(\d+)\.\.(?:\1)?(\d+)", token)
        if m and int(m[2]) > int(m[3]):
            raise MoveError(f"{token} runs backwards")
        out += [f"{m[1]}{n}" for n in range(int(m[2]), int(m[3]) + 1)] if m else [token]
    return out


def _named(text: str, iid: str) -> re.Match | None:
    """Where a text names an ID, on its own or inside a range."""
    numbered = re.fullmatch(r"(.*?)(\d+)", iid)
    longer = r"\d" if numbered else r"-?\w"  # what would make it another ID
    own = re.search(rf"(?<![\w-]){re.escape(iid)}(?!{longer})", text)
    if own or not numbered:  # a range covers numbers, so an ID without one is only ever named on its own
        return own
    head, number = numbered.groups()
    return next((m for m in RANGE.finditer(text) if m[1] == head and int(m[2]) <= int(number) <= int(m[3])), None)


def renamed(data: dict, now: Callable[[str], str]) -> dict:
    """A node's fields with every ID in its links taken through `now`. Prose stays as written."""
    out = dict(data)
    if out.get("traces_to"):
        out["traces_to"] = now(str(out["traces_to"]))
    if out.get("verifies"):
        out["verifies"] = [now(str(i)) for i in out["verifies"]]
    decided = out.get("requirements")
    if isinstance(decided, list):
        out["requirements"] = [now(str(i)) for i in decided]
    elif decided:
        out["requirements"] = re.sub(rf"(?<![\w-]){_ANY_ID}", lambda m: now(m[0]), str(decided))
    return out


def repoint(data: dict, old: str, new: str) -> dict:
    """A node's fields after `old` moved to `new`."""
    decided = data.get("requirements")
    decided = ", ".join(map(str, decided)) if isinstance(decided, list) else decided
    if decided and any(m[1] == old.rstrip("0123456789") and _named(m[0], old) for m in RANGE.finditer(decided)):
        raise MoveError(
            f"{data['id']} names {old} inside a range, in its `requirements`: {decided!r}. Write that field "
            f"as a list of IDs first, then move {old}"
        )
    return renamed(data, lambda i: new if i == old else i)


def leftovers(spec: Spec, moved: dict[str, str]) -> list[str]:
    """What a move left for the agent to judge, after it: prose that still names an old ID, in the spec and in the
    repository's files, and what is still filed under or lists the old element though all it's about there left (CLI-42)."""
    out = []
    nodes = [(i.id, i.data) for i in spec.items.values()] + [(e.id, e.data) for e in spec.elements.values()]
    for iid, data in nodes:
        for key, value in data.items():
            if key in ("id", "intent", "traces_to", "verifies", "requirements"):  # records are history; links followed
                continue
            for old, new in moved.items():
                hit = _named(str(value), old)
                if hit:
                    out.append(f"{iid} `{key}` names {old}, now {new}: {_around(str(value), hit)}")
    left = {old.partition("-")[0] for old in moved}
    for item in spec.of_kind("vi", "decision"):
        about = item.data.get("verifies") if item.kind == "vi" else item.data.get("requirements")
        about = about if isinstance(about, list) else re.findall(_ANY_ID, str(about or ""))
        went = [i for i in about if i in moved.values()]
        homes = {spec.items[i].element for i in about if i in spec.items}
        named = item.data["elements"] if item.kind == "decision" else [item.element]
        for element in [e for e in named if went and e in left and e not in homes]:
            out.append(
                f"{item.id} is filed under {element}, and is only about {', '.join(about)}: move it too if it belongs "
                "there"
                if element == item.element
                else f"{item.id} `elements` lists {element}, and what it decided there is now {', '.join(went)}"
            )
    return out + _in_files(spec, moved)


def _around(text: str, hit: re.Match) -> str:
    start, end = max(hit.start() - 50, 0), hit.end() + 50
    return ("…" if start else "") + " ".join(text[start:end].split()) + ("…" if end < len(text) else "")


def _in_files(spec: Spec, moved: dict[str, str]) -> list[str]:
    repo = spec.repo_root()
    files = vcs.backend(repo).files(repo)
    if not files:
        return ["The repository's files weren't searched for the old IDs: version control lists none here"]
    out = []
    for name in files:
        path = repo / name
        if not path.is_file() or name.startswith(tuple(f"{spec.root.name}/{r}" for r in RECORDS)):
            continue
        raw = path.read_bytes()
        if b"\0" in raw or not any(old.partition("-")[0].encode() + b"-" in raw for old in moved):
            continue
        for n, line in enumerate(map(str.strip, raw.decode(errors="replace").splitlines()), 1):
            for old, new in moved.items():
                hit = _named(line, old)
                if hit:
                    out.append(f"{name}:{n} names {old}, now {new}: {_around(line, hit)}")
    return out
