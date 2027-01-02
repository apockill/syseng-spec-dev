"""Editing the spec through the CLI.

An edit is a batch of operations, sent as one YAML document:

    edits:
      - add: requirement            # need | requirement | system | constraint | vi | decision | element
        element: CLI                # where it goes; needs and system requirements go on the root, so they leave it out
        # the kind's other fields follow; `id` is allocated when omitted; every operation needs a reason
        text: The CLI shall …
        reason: why this is added
      - modify: CLI-3
        set: {text: …}              # fields to set; `unset: [field]` removes fields
        reason: …
      - remove: CLI-9
        reason: …
      - move: [CLI-3, CLI-V1, PARSER]    # items, ranges such as CLI-3..CLI-9, and elements
        to: STORAGE                      # the element they now belong to
        traces_to: PARSER-1              # what the moved requirements refine there; leave out when that stays the same
        reason: …
    acks:                           # one note per affected item, when the CLI asks for them
      CLI-V1: still verifies the new wording

What a person asked for goes on the item as intent, summarized, never quoted. On an add or a
modify, `intent:` appends records; `by`, `when` and the fingerprint are filled in:

      - modify: CLI-3
        set: {text: …}
        intent: {basis: stated, context: what was being discussed, said: what they asked for, in summary}
        reason: …

A move keeps everything but the ID: a moved item takes the next ID of its new element, its old one is retired and points
to it, and every link to it follows. Its intent records, locks and history stay as they were recorded. An element keeps
its ID and gets a new parent, and a decision record keeps its ID and is filed under the new element. The reply lists the
prose that still names an old ID, for you to reword.

An item no person asked for says where it came from instead: `basis: derived` (something above
needs it) or `basis: added` (an agent's own idea). Two more keys answer for a change to an item a
person locked or stated: `rewording: true` when the meaning stays, or `conflict: D2`, the
resolved conflict that allows it.

The batch runs against a scratch copy first. The CLI shows each operation's context,
asks for acknowledgments only where a locked or depended-on item is affected, and
rejects the batch if it would introduce checker errors. Only then does it write the spec and
log every operation, with its reason, in the open change record.

YAML ends an unquoted value at ` #` and reads `: ` inside one as a new key. The CLI refuses a batch
where either would cut text short, naming the line and the key: quote such a value, or write it as
a block (`text: |`), and keep comments after prose fields on lines of their own.
"""

import copy
import datetime
import difflib
import hashlib
import re
import tempfile
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from syseng import (
    changes,
    check,
    fingerprint,
    levels,
    model,
    moves,
    people,
    records,
    render,
    review,
    schema,
    store,
    yamlio,
)
from syseng.model import Spec

KIND_FILES = {
    "need": "needs.yaml",
    "requirement": "requirements.yaml",
    "system": "requirements.yaml",
    "constraint": "requirements.yaml",
    "vi": "verification.yaml",
    "decision": "decisions.yaml",
}
FIELDS = {kind: schema.fields(kind) for kind in schema.TYPES}  # MODEL-44: one definition, in schema.py


VERBS = ("add", "modify", "remove", "move")


class EditError(Exception):
    pass


@dataclass
class Op:
    op: str
    kind: str
    id: str  # "" when an add leaves it to the toolkit
    element: str  # where an add or a move puts it, "" when the batch doesn't say
    fields: dict
    unset: list
    reason: str
    intent: list = field(default_factory=list)  # records to append, before `by`, `when` and fingerprint are filled
    rewording: bool = False  # the text changes, the meaning doesn't (DR-57)
    conflict: str | None = None  # the conflict that allows changing a locked or stated item

    @property
    def requested(self) -> bool:
        """Carries a person's request for the change itself (CLI-22)."""
        return any(r.get("basis") == "stated" for r in self.intent)


@dataclass
class Result:
    applied: bool = False
    needs_acks: dict[str, str] = field(default_factory=dict)  # id -> why it's affected
    context: list[str] = field(default_factory=list)
    errors: list[check.Finding] = field(default_factory=list)
    ids: list[str] = field(default_factory=list)
    leftovers: list[str] = field(default_factory=list)  # what a move leaves for the agent to judge (CLI-42)


# ---------------------------------------------------------------- parsing
def parse(doc) -> tuple[list[Op], dict]:
    if isinstance(doc, list):
        raw_ops, acks = doc, {}
    elif isinstance(doc, dict):
        raw_ops, acks = doc.get("edits") or [], doc.get("acks") or {}
    else:
        raise EditError("send a YAML list of operations, or a mapping with `edits:` (and `acks:`)")
    if not raw_ops:
        raise EditError("no operations to apply")
    ops = []
    for n, raw in enumerate(raw_ops, 1):
        if not isinstance(raw, dict):
            raise EditError(f"operation {n} must be a mapping")
        verbs = [v for v in VERBS if v in raw]
        if len(verbs) != 1:
            raise EditError(f"operation {n} needs exactly one of {', '.join(f'`{v}`' for v in VERBS)}")
        verb = verbs[0]
        reason = raw.get("reason")
        intent = _intent_list(raw.get("intent"), n) if verb != "remove" else []
        extra = {
            "intent": intent,
            "rewording": bool(raw.get("rewording")),
            "conflict": str(raw["conflict"]) if raw.get("conflict") else None,
        }
        if not reason:  # CLI-8, CHANGE-5
            target = raw.get(verb)
            raise EditError(
                f"operation {n} ({verb} {target}) has no `reason`. Every change to the spec records "
                "why it was made, so the engineer can ask later."
            )
        if verb == "add":
            kind = raw["add"]
            if kind not in FIELDS:
                raise EditError(f"operation {n}: can't add {kind!r}; use one of {', '.join(FIELDS)}")
            fields = {
                k: v
                for k, v in raw.items()
                if k not in ("add", "element", "reason", "id", "intent", "rewording", "conflict")
            }
            ops.append(Op("add", kind, raw.get("id") or "", raw.get("element") or "", fields, [], reason, **extra))
        elif verb == "move":
            ops += _parse_move(raw, n, reason, extra)
        else:
            fields = raw.get("set") or {}
            unset = raw.get("unset") or []
            if verb == "modify" and not fields and not unset and not intent:
                raise EditError(
                    f"operation {n} (modify {raw['modify']}) sets nothing; use `set:`, `unset:` or `intent:`"
                )
            ops.append(Op(verb, "", str(raw[verb]), "", fields, unset, reason, **extra))
    return ops, {str(k): str(v) for k, v in acks.items()}


def _parse_move(raw: dict, n: int, reason: str, extra: dict) -> list[Op]:
    """One operation per item or element moved, in the order named: the order the new IDs are given in."""
    stray = set(raw) - {"move", "to", "traces_to", "reason", "conflict"}
    if stray:  # intent among them: it would say that a person spoke about each item's wording (MODEL-47)
        raise EditError(
            f"operation {n}: a move takes `to`, `traces_to`, `reason` and `conflict`, not "
            f"{', '.join(sorted(stray))}. Who asked for it goes in the reason"
        )
    ids = moves.expand([str(i) for i in (raw["move"] if isinstance(raw["move"], list) else [raw["move"]])])
    if not raw.get("to"):
        raise EditError(f"operation {n}: say which element they move `to:`")
    if not ids or len(set(ids)) != len(ids):
        raise EditError(f"operation {n} moves {'an item twice' if ids else 'nothing'}")
    refining = [i for i in ids if re.fullmatch(r"[A-Z][A-Z0-9]*-\d+", i) and not i.startswith("DR-")]
    if raw.get("traces_to") and not refining:
        raise EditError(f"operation {n}: `traces_to` says what moved requirements refine, and this moves none")
    return [
        Op(
            "move",
            "",
            i,
            str(raw["to"]),
            {"traces_to": str(raw["traces_to"])} if raw.get("traces_to") and i in refining else {},
            [],
            reason,
            **extra,
        )
        for i in ids
    ]


def _intent_list(value, n: int) -> list[dict]:
    if value is None:
        return []
    recs = value if isinstance(value, list) else [value]
    for r in recs:
        wrong = records.problems(records.IntentDraft, r) if isinstance(r, dict) else ["isn't a mapping"]
        if wrong:
            raise EditError(
                f"operation {n}: intent record: {'; '.join(wrong)}. A record has basis (stated: what the "
                "person said, taken alone, says what the item requires; guided: their choice or "
                "constraint fixed it), context, said, and optionally by and when."
            )
    return [dict(r) for r in recs]


# ---------------------------------------------------------------- applying to a directory
def _next_id(spec: Spec, prefix: str) -> str:
    taken = set(spec.items) | set(spec.elements) | spec.retired_ids()
    nums = [int(i[len(prefix) :]) for i in taken if i.startswith(prefix) and i[len(prefix) :].isdigit()]
    return f"{prefix}{max(nums + [0]) + 1}"


def _root_id(spec: Spec) -> str:
    roots = [e.id for e in spec.elements.values() if not e.parent]
    if len(roots) != 1:
        raise EditError("the spec needs exactly one root system element before items can be added")
    return roots[0]


def _check_fields(kind: str, keys, where: str) -> None:
    for k in keys:
        if k not in FIELDS[kind]:
            close = difflib.get_close_matches(k, FIELDS[kind], n=1)
            hint = f" Did you mean `{close[0]}`?" if close else f" Known fields: {', '.join(sorted(FIELDS[kind]))}."
            raise EditError(f"{where}: unknown field `{k}` for a {kind}.{hint}")


def apply_ops(root: Path, ops: list[Op], change_id: str, person: str = "", now: str = "") -> list[str]:
    """Applies operations to the spec files under `root`. Returns the IDs touched, in order."""
    ids = []
    for op in ops:
        spec = model.load(root)
        if op.op == "add":
            ids.append(_add(spec, root, op))
        elif op.op == "modify":
            ids.append(_modify(spec, op))
        elif op.op == "move":
            ids.append(_move(spec, root, op, change_id))
        else:
            ids.append(_remove(spec, root, op, change_id))
    pending = [(op, i) for op, i in zip(ops, ids) if op.intent]
    if pending:  # each record is stamped with the item as it stands after the whole batch
        for op, iid in pending:
            spec = model.load(root)
            iid, recs = spec.now(iid), op.intent
            full = []
            for r in recs:  # MODEL-41: a record read from a source is the source author's, unless it names someone
                read = r.get("source") not in (None, "human_conversation", "agent_conversation")
                rec = {
                    "by": r.get("by") or (read and r.get("source_author")) or person,
                    "when": r.get("when") or now,
                    "context": r.get("context"),
                    "said": r.get("said"),
                    "basis": r.get("basis"),
                }
                rec.update({k: r[k] for k in ("source", "source_path", "source_author") if r.get(k)})
                rec["fingerprint"] = review.current_fingerprint(spec, iid)
                full.append(rec)
            for rec in full:
                wrong = records.problems(records.IntentRecord, rec)
                if wrong:
                    raise EditError(
                        f"intent on {iid}: {'; '.join(wrong)}. The person comes from "
                        f'`git config {people.SETTING} "Name <email>"` unless the record names one.'
                    )
            _append_intent(spec, iid, full)
    return ids


def _append_intent(spec: Spec, iid: str, recs: list[dict]) -> None:
    if iid in spec.elements:
        element = spec.elements[iid]
        yamlio.write(element.file, {**element.data, "intent": [*(element.data.get("intent") or []), *recs]})
        return
    item = spec.items[iid]
    entries = yamlio.read(item.file)
    for e in entries:
        if str(e.get("id")) == iid:
            e["intent"] = [*(e.get("intent") or []), *recs]
    yamlio.write(item.file, entries)


def _add(spec: Spec, root: Path, op: Op) -> str:
    kind = op.kind
    _check_fields(kind, op.fields, f"add {kind}")
    if kind == "element":
        if not op.id:
            raise EditError("adding a system element needs an `id`, such as STORAGE")
        if op.id in spec.elements:
            raise EditError(f"system element {op.id} already exists")
        if op.id in schema.RESERVED_ELEMENT_IDS:  # MODEL-45
            raise EditError(
                f"{op.id} can't name an element: it's the prefix of another type of node "
                f"({', '.join(schema.RESERVED_ELEMENT_IDS)} are reserved)"
            )
        yamlio.write(root / "elements" / op.id / "element.yaml", {"id": op.id, **op.fields})
        settings = root / "toolkit.yaml"  # a new element joins the order elements are listed in
        config = yamlio.read(settings) if settings.exists() else None
        if (
            isinstance(config, dict)
            and isinstance(config.get("element_order"), list)
            and op.id not in config["element_order"]
        ):
            config["element_order"].append(op.id)
            yamlio.write(settings, config)
        return op.id
    if kind in ("need", "system"):
        element = _root_id(spec)
        if op.element not in ("", element):
            raise EditError(
                f"a {schema.label(kind)} lives in {schema.TYPES[kind].where}, {element}, not in {op.element}"
            )
        prefix = "NEED-" if kind == "need" else f"{element}-"
    elif kind == "decision":
        element = (op.fields.get("elements") or [None])[0]
        prefix = "DR-"
        if not element:
            raise EditError("a decision record needs `elements:`; the first one is where it's filed")
    else:
        element = op.element
        if not element:
            about = (
                f"the system element it covers with everything under it, {_root_id(spec)} for the whole system"
                if kind == "constraint"
                else "the system element it belongs to"
            )
            raise EditError(f"adding a {kind} needs `element:`, {about}")
        prefix = f"{element}-V" if kind == "vi" else f"{element}-"
    if element not in spec.elements:
        raise EditError(f"unknown system element {element}")
    new_id = op.id or _next_id(spec, prefix)
    if new_id in spec.items:
        raise EditError(f"{new_id} already exists; omit `id` to have one allocated")
    if new_id in spec.retired_ids():
        raise EditError(f"{new_id} was retired and can't be reused; omit `id` to get a fresh one")
    entry: dict[str, Any] = {"id": new_id}
    if kind in ("system", "constraint"):
        entry["kind"] = kind
    entry.update(op.fields)
    _put_in(root, element, kind, entry)
    return new_id


def _modify(spec: Spec, op: Op) -> str:
    if op.id in spec.elements:
        element = spec.elements[op.id]
        _check_fields("element", list(op.fields) + list(op.unset), f"modify {op.id}")
        if "parent" in (*op.fields, *op.unset):
            raise EditError(
                f"modify {op.id}: an element changes parent with `- move: {op.id}` and `to: <the new parent>`"
            )
        _kept_records(op, element.data)
        data = dict(element.data)
        data.update(op.fields)
        for k in op.unset:
            data.pop(k, None)
        yamlio.write(element.file, data)
        return op.id
    item = spec.items.get(op.id)
    if item is None:
        raise EditError(f"modify {op.id}: no such item" + _retired_hint(spec, op.id))
    _check_fields(item.kind, list(op.fields) + list(op.unset), f"modify {op.id}")
    _kept_records(op, item.data)
    entries = yamlio.read(item.file)
    for e in entries:
        if str(e.get("id")) == op.id:
            e.update(op.fields)
            for k in op.unset:
                e.pop(k, None)
    yamlio.write(item.file, entries)
    return op.id


def _kept_records(op: Op, data: dict) -> None:
    """CLI-45: `set: {intent: …}` drops or corrects the records an item has. Who said something, when, and about which
    wording only ever comes from a record already there; a new one goes in `intent:`, which stamps it."""

    def key(r) -> tuple[str, ...] | None:
        origin = ("by", "when", "fingerprint", "source", "source_path", "source_author")
        return tuple(str(r.get(k)) for k in origin) if isinstance(r, dict) else None

    there = [(key(r), r.get("basis")) for r in levels.intent_records(data)]
    for r in op.fields.get("intent") or []:
        same = [t for t in there if t[0] == key(r)]
        match = next(
            (t for t in same if t[1] == r.get("basis")), same[0] if same and r.get("basis") == "guided" else None
        )
        if match is None:
            raise EditError(
                f"modify {op.id}: `set: {{intent: …}}` keeps, corrects or drops records the item has, so each "
                "needs the `by`, `when`, `fingerprint` and source of one of them, once, and its `basis` or a "
                "lower one. Add a new record with `intent:`, which fills those in."
            )
        there.remove(match)


def _take_out(item: model.Item) -> None:
    entries = [e for e in yamlio.read(item.file) if str(e.get("id")) != item.id]
    if entries:
        yamlio.write(item.file, entries)
    else:
        item.file.unlink()


def _put_in(root: Path, element: str, kind: str, entry: dict) -> None:
    path = root / "elements" / element / KIND_FILES[kind]
    yamlio.write(path, [*((yamlio.read(path) or []) if path.exists() else []), entry])


def _retire(root: Path, item: model.Item, note: str, moved_to: str | None = None) -> None:
    path = root / "retired.yaml"
    retired = (yamlio.read(path) or []) if path.exists() else []
    retired.append(
        {"element": item.element, "ids": [item.id], **({"moved_to": moved_to} if moved_to else {}), "note": note}
    )
    yamlio.write(path, retired)


def _remove(spec: Spec, root: Path, op: Op, change_id: str) -> str:
    item = spec.items.get(op.id)
    if item is None:
        raise EditError(f"remove {op.id}: no such item" + _retired_hint(spec, op.id))
    _take_out(item)
    _retire(root, item, f"{op.id}, in {change_id}: {op.reason}")
    path = spec.locks_path()
    if path.exists():
        names = spec.known_as(op.id)
        yamlio.write(path, [a for a in yamlio.read(path) or [] if a.get("id") not in names])
    return op.id


def _move(spec: Spec, root: Path, op: Op, change_id: str) -> str:
    """Moves an item or element to another element (MODEL-46, CLI-40, CLI-41). Returns the ID it has there."""
    target = spec.elements.get(op.element)
    if target is None:
        raise EditError(f"move {op.id}: unknown system element {op.element}")
    if op.id in spec.elements:
        element = spec.elements[op.id]
        if element.parent is None:
            raise EditError(f"move {op.id}: it's the root, which every other element is part of")
        if element.parent == target.id:
            raise EditError(f"move {op.id}: it's already part of {target.id}")
        yamlio.write(element.file, {**element.data, "parent": target.id})
        return op.id
    item = spec.items.get(op.id)
    if item is None:
        raise EditError(f"move {op.id}: no such item" + _retired_hint(spec, op.id))
    if op.id in {dup.id for _, dup in spec.duplicates}:
        raise EditError(f"move {op.id}: two items have this ID (S002). Settle which one it is first")
    if item.element == target.id:
        raise EditError(f"move {op.id}: it's already in {target.id}")
    if item.kind == "decision":  # its ID names no element; the first element it lists is where it's filed
        elements = [target.id, *(e for e in item.data["elements"][1:] if e != target.id)]
        _take_out(item)
        _put_in(root, target.id, item.kind, {**item.data, "elements": elements})
        return op.id
    if item.kind == "constraint" and op.fields:
        raise EditError(f"move {op.id}: it's a constraint, which refines nothing; move it without `traces_to`")
    if item.kind in ("need", "system") or (item.kind == "requirement" and target.parent is None):
        t = schema.TYPES[item.kind]
        raise EditError(
            f"move {op.id}: a {t.label} lives in {t.where}. Moving it to {target.id} would make it another "
            "type of node, which needs its own wording and links: add that one and remove this one"
        )
    new_id = _next_id(spec, f"{target.id}-V" if item.kind == "vi" else f"{target.id}-")
    _take_out(item)
    _put_in(root, target.id, item.kind, {**item.data, "id": new_id, **op.fields})
    _retire(root, item, f"{op.id}, in {change_id}: moved to {new_id}. {op.reason}", moved_to=new_id)
    for path in sorted((root / "elements").glob("*/*.yaml")):
        if path.name in model.ITEM_FILES:
            entries = yamlio.read(path) or []
            linked = [moves.repoint(e, op.id, new_id) for e in entries]
            if linked != entries:
                yamlio.write(path, linked)
    return new_id


def _retired_hint(spec: Spec, item_id: str) -> str:
    if spec.now(item_id) != item_id:
        return f" (it moved to {spec.now(item_id)})"
    return " (it was retired; see retired.yaml)" if item_id in spec.retired_ids() else ""


# ---------------------------------------------------------------- impact (CLI-5, CLI-6)
def affected(
    spec: Spec, touched: list[str], adding: set[str], drafts: Collection[str] = (), approved: set[str] | None = None
) -> dict[str, str]:
    """Approved or depended-on items an edit affects, each with the reason it's affected.

    `drafts` are items an agent added earlier in the open change and no person has locked since: they're the
    agent's own work, so editing them alters nothing a person gave."""
    out: dict[str, str] = {}
    if approved is None:
        approved = approved_ids(spec)
    raised = {t: review.engineer_marks(spec, t) for t in touched if t not in adding and t not in drafts}
    for t in touched:
        if t in adding:
            continue
        if t in approved:
            out[t] = "a person locked it; this edit changes what they locked"
        elif raised.get(t):  # SYS-37: the engineer will be asked about this alteration
            out[t] = f"{' and '.join(raised[t])}; the change record will ask whether to keep this alteration"
        for r in spec.of_kind("requirement"):
            if r.data.get("traces_to") == t:
                out.setdefault(r.id, f"refines {t}")
        for r in spec.of_kind("system", "constraint"):
            if t in (r.data.get("serves") or []):
                out.setdefault(r.id, f"serves {t}")
        for v in spec.of_kind("vi"):
            if t in (v.data.get("verifies") or []):
                out.setdefault(v.id, f"verifies {t}")
        for d in spec.of_kind("decision"):
            if t in review.parents(spec, d.id):
                out.setdefault(d.id, f"records a decision about {t}")
        for e in spec.elements.values():
            if t in e.depends_on:
                out.setdefault(e.id, f"depends on {t}")
            if e.parent == t:
                out.setdefault(e.id, f"is part of {t}")
    for t in touched:  # items edited in the same batch are handled by their own reason
        if t not in approved and not raised.get(t):
            out.pop(t, None)
    return {k: v for k, v in out.items() if k not in touched or k in approved or raised.get(k)}


def approved_ids(spec: Spec) -> set[str]:
    return {s["id"] for s in check.approval_status(spec) if s["state"] == "approved"}


def _drafts(spec: Spec, change) -> set[str]:
    """Items the open change added that no person has locked since (see `affected`)."""
    added = {spec.now(str(e.get("id"))) for e in change.data.get("entries") or [] if e.get("op") == "add"}
    return {i for i in added if not review.history(spec, i)}


def _means_other(op: Op, before: Spec, was: str, after: Spec, iid: str) -> bool:
    """Whether an operation gives an item another meaning. A move does to an element, and to a constraint, which covers
    what's under its element (MODEL-52); any other item means the same wherever it is."""
    old, new = before.items.get(was), after.items.get(iid)
    if old and new and old.kind == "constraint":  # a batch can move it and edit it: each operation answers for its own
        return (
            old.element != new.element
            if op.op == "move"
            else fingerprint.of(before, "requirement", old.data) != fingerprint.of(after, "requirement", new.data)
        )
    return (op.op != "move" or iid in after.elements) and (
        review.current_fingerprint(before, was) != review.current_fingerprint(after, iid)
    )


def _only_gains_dependencies(before: Spec, after: Spec, iid: str) -> bool:
    """An element that only gains dependencies means nothing new to what's recorded about it, or to its dependents."""
    if iid not in before.elements or iid not in after.elements:
        return False
    b, a = before.elements[iid].data, after.elements[iid].data
    same = all(b.get(k) == a.get(k) for k in ("title", "purpose", "parent"))
    return same and set(b.get("depends_on") or []) <= set(a.get("depends_on") or [])


def _data(spec: Spec, item_id: str) -> dict:
    """Every field of an item: logged in full, so changes to test links stay visible to auditors."""
    if item_id in spec.elements:
        data = spec.elements[item_id].data
    elif item_id in spec.items:
        data = spec.items[item_id].data
    else:
        return {}
    return {k: copy.deepcopy(v) for k, v in data.items() if k != "id" and v not in (None, "", [], {})}


def _diff(spec: Spec, was: str, after_spec: Spec, iid: str) -> tuple[dict, dict]:
    """What differs in an item's own fields; a link that follows an item to its new ID is no difference."""
    before, after = moves.renamed(_data(spec, was), after_spec.now), _data(after_spec, iid)
    keys = [k for k in dict.fromkeys(list(before) + list(after)) if before.get(k) != after.get(k)]
    return {k: before[k] for k in keys if k in before}, {k: after[k] for k in keys if k in after}


# ---------------------------------------------------------------- retrying a batch (CLI-17)
def _last_path(root: Path) -> Path:
    key = hashlib.sha1(str(root.resolve()).encode()).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / "syseng" / key / "last-edit.yaml"


def save_last(root: Path, doc) -> None:
    """Keeps a batch that needs acknowledgments or fixes, so `spec edit --retry` can send it again."""
    yamlio.write(_last_path(root), doc)


def load_last(root: Path):
    path = _last_path(root)
    if not path.exists():
        raise EditError(
            "there's no batch to retry: `--retry` reuses the last batch that needed acknowledgments or had errors"
        )
    return yamlio.read(path)


def clear_last(root: Path) -> None:
    _last_path(root).unlink(missing_ok=True)


def with_acks(doc, acks: list[str]):
    """Adds `ID=note` acknowledgments from the command line to a batch."""
    batch: dict[str, Any] = {"edits": doc} if isinstance(doc, list) else dict(doc or {})
    merged = dict(batch.get("acks") or {})
    for ack in acks:
        iid, sep, note = ack.partition("=")
        if not sep or not iid.strip() or not note.strip():
            raise EditError(f"an acknowledgment looks like ID=note; got {ack!r}")
        merged[iid.strip()] = note.strip()
    batch["acks"] = merged
    return batch


def _brief(text: str, limit: int = 90) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _value_lines(prefix: str, value) -> list[str]:
    """A field's value, keeping the lines of multi-line text (CLI-19)."""
    if isinstance(value, str) and "\n" in value.strip():
        return [prefix] + [f"      {line}" if line.strip() else "" for line in value.strip().splitlines()]
    return [f"{prefix} {changes._one_line(value)}"]


def _was(before: Spec, after: Spec, iid: str) -> str:
    """The ID an item had before the batch, whatever the batch moved."""
    return next((n for n in reversed(after.known_as(iid)) if n in before.items or n in before.elements), iid)


def _context_lines(before: Spec, after: Spec, ops: list[Op], ids: list[str]) -> list[str]:
    lines = []
    for op, iid in zip(ops, ids):
        was, iid = _was(before, after, iid), after.now(iid)
        b, a = _diff(before, was, after, iid)
        item = after.items.get(iid) or before.items.get(was)
        where = f"{item.kind}, in {item.element}" if item else "system element"
        lines.append(
            f"{op.op} {was} → {iid} [{where}]" if op.op == "move" and was != iid else f"{op.op} {iid} [{where}]"
        )
        for key in dict.fromkeys(list(b) + list(a)):
            if key in b:
                lines += _value_lines(f"  - {key}:", b[key])
            if key in a:  # additions are echoed briefly; the change record keeps the full text
                lines += (
                    [f"  + {key}: {_brief(changes._one_line(a[key]))}"]
                    if op.op == "add"
                    else _value_lines(f"  + {key}:", a[key])
                )
        parent = (_data(after, iid) or _data(before, was)).get("traces_to")
        if parent:
            lines.append(f"  refines {changes._label(after, parent)}")
        if op.op == "move":  # CLI-53
            old, new = (
                {c.id: c for c in s.covering(s.items[i].element if i in s.items else i)}
                for s, i in ((before, was), (after, iid))
            )
            gone = [c for i, c in old.items() if after.now(i) not in {*new, iid}]
            come = [c for i, c in new.items() if i not in {iid, *map(after.now, old)}]
            lines += [
                f"  {words} {c.id}: {_brief(str(c.data.get('text')))}"
                for words, those in (("no longer covered by", gone), ("now covered by", come))
                for c in those
            ]
        if op.op != "add":  # what an agent weighs before changing an item (CLI-13)
            lines.append(f"  attention: {review.describe(before, was)}")
    return lines


# ---------------------------------------------------------------- conflicts (CLI-22, DR-57)
def _conflict_named(spec: Spec, change, ref: str) -> dict:
    """The decision an edit's `conflict:` names: `D2` in the open change, or `<change> D2` in another."""
    parts = ref.split()
    wanted = parts[-1]
    pool = [change] if len(parts) == 1 else [c for c in changes.all_changes(spec) if c.id == parts[0]]
    for c in pool:
        for d in c.data.get("decisions") or []:
            if d.get("id") == wanted:
                return d
    raise EditError(f"conflict {ref!r} names no decision; raise it first with `spec decide` (kind: conflict)")


def _guard_intent(spec: Spec, change, altering: list[tuple[Op, str]]) -> None:
    """In spec-first mode, a change of meaning to an item a person locked or stated waits for that person (CLI-22)."""
    refused, reworded = [], False
    for op, iid in altering:
        if levels.level_of(spec, iid).level not in (levels.EXPLICIT, levels.STATED):
            continue
        if op.rewording or op.requested:
            continue
        if op.conflict:
            d = _conflict_named(spec, change, op.conflict)
            if d.get("status") == "resolved" and iid in {spec.now(str(i)) for i in d.get("involves") or []}:
                continue
        refused.append(iid)
        reworded = reworded or op.op != "move"
    if refused:
        raise EditError(
            f"{', '.join(changes._label(spec, i) for i in refused)}: a person locked or stated "
            f"{'these' if len(refused) > 1 else 'this'}, and this is a spec-first change, so changing the meaning "
            "waits for them. Raise the conflict with `spec decide` (kind: conflict, involves: the items, options "
            "with the new text each would give), and once they've chosen, send the edit again with `conflict: D<n>`."
            + (
                " If the meaning doesn't change, mark the edit `rewording: true`; if the person asked for this very "
                "change, add their request as `intent:` with basis stated."
                if reworded
                else ""
            )
        )


# ---------------------------------------------------------------- entry point
def run(root: Path, doc, dry_run: bool = False) -> Result:
    ops, acks = parse(doc)
    files = store.read_all(root)  # before anything is loaded, so whatever is written from here on counts as meanwhile
    spec = model.load(root)
    change = changes.current(spec)
    if change is None:
        raise EditError(
            'no change is open. Start one with `spec change start "<what the engineer asked for>"`; '
            "every edit is logged in it with its reason."
        )
    result = Result()
    person = people.person(spec.repo_root())[0]
    now = datetime.datetime.now().astimezone().isoformat(timespec="minutes")
    stamp = now.replace("T", " ")[:16]
    for op in ops:
        if op.conflict:
            _conflict_named(spec, change, op.conflict)
    with tempfile.TemporaryDirectory() as tmp:  # the edit is made and checked on a copy, whose files then replace these
        scratch = Path(tmp) / root.name
        store.write_all(scratch, files)
        ids = apply_ops(scratch, ops, change.id, person, stamp)
        after = model.load(scratch)
        after.repo = spec.repo_root()  # test links resolve in the real repository (CHECK-4)
        result.ids = ids
        result.context = _context_lines(spec, after, ops, ids)
        was = {i: _was(spec, after, i) for i in ids}  # what each item was called before the batch, whatever it moved
        adding = {i for op, i in zip(ops, ids) if op.op == "add"}
        alters = [
            op.op == "remove"
            or (  # by operation: an item can be moved and reworded in one batch
                op.op != "add"
                and _means_other(op, spec, was[i], after, after.now(i))
                and not _only_gains_dependencies(spec, after, i)
            )
            for op, i in zip(ops, ids)
        ]
        meaningful = [was[i] for i, altered in zip(ids, alters) if altered]
        if change.data.get("mode") == "spec-first":
            _guard_intent(spec, change, [(op, was[i]) for op, i, altered in zip(ops, ids, alters) if altered])
        drafts = _drafts(spec, change)
        approved = approved_ids(spec)
        needed = affected(spec, meaningful, adding, drafts, approved)
        for i in {i for op, i in zip(ops, ids) if op.op == "modify"}:  # CLI-50
            kept = [str(r) for r in levels.intent_records(_data(after, after.now(i)))]
            dropped = [r for r in levels.intent_records(_data(spec, was[i])) if str(r) not in kept]
            if dropped:
                needed[was[i]] = (
                    f"this edit drops or rewrites what {', '.join(dict.fromkeys(str(r.get('by')) for r in dropped))} "
                    "said about it" + (f", and {needed[was[i]]}" if was[i] in needed else "")
                )
        for i in dict.fromkeys(meaningful):
            old, new = spec.items.get(i), after.items.get(after.now(i))
            if i in needed and old and new and old.kind == "constraint" and old.element != new.element:  # MODEL-52
                needed[i] += (
                    f". It covered {old.element} and everything under it, and would cover {new.element} and "
                    "everything under that"
                )
        missing = {k: v for k, v in needed.items() if k not in acks}
        if missing:
            result.needs_acks = missing
            return result
        render.write_views(after)
        old_errors = {(f.code, f.item, f.message) for f in check.check(spec) if f.severity == "error"}
        new = [
            f
            for f in check.check(after)  # a conflict is raised once the change is done, not per edit (C001)
            if f.severity == "error"
            and f.code not in ("R001", "C001", "F001")
            and (f.code, f.item, f.message) not in old_errors
        ]
        if new:
            for f in new:  # point at the real files, not the scratch copy
                if f.file is not None and f.file.is_relative_to(scratch):
                    f.file = root / f.file.relative_to(scratch)
            result.errors = new
            return result
        moved = {was[i]: after.now(i) for op, i in zip(ops, ids) if op.op == "move" and was[i] != after.now(i)}
        if moved:
            result.leftovers = moves.leftovers(after, moved)
        if dry_run:
            return result
        for op, iid, altered in zip(ops, ids, alters):
            before_id, after_id = was[iid], after.now(iid)
            entry: dict[str, Any] = {"op": op.op, "id": iid, "at": now, "reason": op.reason}  # CHANGE-16
            if op.op == "move" and op.id != iid:
                entry["from"] = op.id
            marks = review.engineer_marks(spec, before_id) if altered and before_id not in drafts else []
            if marks:  # CHANGE-14: listed in the change record until the engineer answers
                entry["raised"] = marks
                entry["level"] = levels.level_of(spec, before_id).level  # the level the item had when it was altered
                entry["fingerprint_before"] = review.current_fingerprint(spec, before_id)
                entry["fingerprint_after"] = review.current_fingerprint(after, after_id)
            for key, value in (("rewording", op.rewording), ("conflict", op.conflict), ("requested", op.requested)):
                if value:  # how an alteration answers for itself (CHECK-26), and what the diff calls it (DIFF-3)
                    entry[key] = value
            b, a = _diff(spec, before_id, after, after_id)
            if op.op == "move":  # what else changed is another operation's to say
                b, a = ({k: v for k, v in d.items() if k in ("traces_to", "parent", "elements")} for d in (b, a))
                if altered and before_id in spec.items:
                    b, a = {"element": op.id.rsplit("-", 1)[0]}, {"element": op.element}
            if b:
                entry["before"] = b
            if a:
                entry["after"] = a
            own = {
                k: v for k, v in acks.items() if altered and k in affected(spec, [before_id], adding, drafts, approved)
            }
            if own:
                entry["acks"] = own
            change.data.setdefault("entries", []).append(entry)
        changes.Change(scratch / change.path.relative_to(root), change.data).save()
        store.commit(root, files, store.read_all(scratch))
    result.applied = True
    return result
