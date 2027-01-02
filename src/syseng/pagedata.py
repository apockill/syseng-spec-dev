"""Everything the review page shows, built as data (SYS-45, SYS-47, DR-59).

The review page embeds what `build` returns and renders it; `spec review --section` prints the same
sections as text or YAML, so an agent can answer from exactly what the person is looking at.

Sections, in the page's order (REVIEW-20):
  awaiting    open decisions (conflicts first) and alterations waiting for the person
  responses   the agent's responses to the person's last feedback
  changes     differences since the person's last review, and against each other version named
  captured    intent recorded from what people said since then, to correct or remove (REVIEW-25)
  proposals   the items most worth locking, each with its reason
  graph       the system breakdown with every item in it, for the graph
  items       the full spec
"""

import datetime
import hashlib
import tempfile
from pathlib import Path

from syseng import changes, diff, health, levels, results, review, schema, vcs
from syseng.model import Spec

SECTIONS = ("overview", "awaiting", "responses", "changes", "captured", "proposals", "graph", "items", "history")


def decision_fingerprint(d: dict) -> str:
    """What a person saw of a decision: its question and options. A choice made on an older version is stale."""
    text = (
        d.get("question", "")
        + "\n"
        + "\n".join(f"{o.get('label', '')}: {o.get('detail', '')}" for o in d.get("options") or [])
    )
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- items
def _item(spec: Spec, iid: str) -> dict:
    kind, data = review.node(spec, iid)
    lv = levels.level_of(spec, iid)
    item = spec.items.get(iid)
    out = {
        "id": iid,
        "kind": kind,
        "element": item.element if item else iid,
        "text": str(data.get("text") or data.get("description") or data.get("purpose") or ""),
        "title": str(data.get("title") or ""),
        "level": lv.level,
        "changed": lv.changed,
        "under": lv.under,
        "given": lv.given,
        "label": levels.label(lv),
        "parents": review.parents(spec, iid),
        "fingerprint": review.current_fingerprint(spec, iid),
        "intent": levels.intent_records(data),
        "locks": [
            {
                **{
                    k: a.get(k)
                    for k in ("locked_at", "approved_at", "approved_on", "by", "via", "batch", "said")
                    if a.get(k) is not None
                },
                **({"as": a["id"]} if a["id"] != iid else {}),
            }  # locked before a move
            for a in review.history(spec, iid)
        ],
    }
    for key in (
        "why",
        "basis",
        "decided_by",
        "status",
        "context",
        "decision",
        "alternatives",
        "consequences",
        "method",
        "technique",
        "verifies",
        "depends_on",
        "parent",
        "requirements",
    ):
        if data.get(key) not in (None, "", []):
            out[key] = data[key]
    return out


def items(spec: Spec) -> dict:
    ids = list(spec.elements) + list(spec.items)
    return {i: _item(spec, i) for i in ids}


def graph(spec: Spec) -> dict:
    """The system breakdown: elements as a tree, each with its items, and the links between them (REVIEW-21)."""
    order = spec.element_order()
    elements = []
    for eid in order:
        e = spec.elements[eid]
        own = [i.id for i in spec.items.values() if i.element == eid]
        depth, cur = 0, e
        while cur.parent and cur.parent in spec.elements:
            depth, cur = depth + 1, spec.elements[cur.parent]
        elements.append(
            {
                "id": eid,
                "title": e.title,
                "parent": e.parent,
                "depends_on": e.depends_on,
                "depth": depth,
                "items": sorted(own, key=_sort_key(spec)),
            }
        )
    return {"elements": _tree_order(elements)}


def _sort_key(spec: Spec):
    rank = {"need": 0, "system": 1, "constraint": 2, "requirement": 3, "decision": 4, "vi": 5}

    def key(iid):
        head, _, num = iid.rpartition("-")
        return (rank.get(spec.items[iid].kind, 9), head, int(num.lstrip("V")) if num.lstrip("V").isdigit() else 0)

    return key


def _tree_order(elements: list[dict]) -> list[dict]:
    """Depth-first, so each element follows its parent, in the configured order among siblings."""
    by_parent: dict = {}
    for e in elements:
        by_parent.setdefault(e["parent"], []).append(e)
    out = []

    def walk(parent):
        for e in by_parent.get(parent, []):
            out.append(e)
            walk(e["id"])

    walk(None)
    return out + [e for e in elements if e not in out]


# ---------------------------------------------------------------- what awaits the person
def _current_change_ids(spec: Spec, changes_at_base: set[str]) -> set[str]:
    """Every change record added since the page's base, plus any open change."""
    return {c.id for c in changes.all_changes(spec) if c.id not in changes_at_base or c.is_open}


def awaiting(spec: Spec, current: set[str] | None = None) -> dict:
    all_c = changes.all_changes(spec)
    order = {c.id: n for n, c in enumerate(all_c)}
    decisions = []
    for c in all_c:
        if current is not None and c.id not in current:
            continue
        for d in c.data.get("decisions") or []:
            if d.get("status") == "open":
                decisions.append(
                    {
                        "change": c.id,
                        **{k: d.get(k) for k in ("id", "kind", "question", "importance", "options")},
                        "involves": [spec.now(str(i)) for i in d.get("involves") or []],
                        "fingerprint": decision_fingerprint(d),
                    }
                )
    decisions.sort(
        key=lambda d: (d.get("kind") != "conflict", -order[d["change"]])
    )  # conflicts first, newest change first
    alterations = []
    for cid, alt in review.unanswered(spec):
        alterations.append(
            {
                "change": cid,
                "id": alt["id"],
                "reasons": alt["reasons"],
                "fingerprint": review.current_fingerprint(spec, alt["id"]),
                "entries": [
                    {k: e.get(k) for k in ("reason", "before", "after", "at", "rewording") if e.get(k) is not None}
                    for e in alt["entries"]
                ],
            }
        )
    return {"decisions": decisions, "alterations": alterations}


def responses(spec: Spec, person: str, current: set[str] | None = None) -> list[dict]:
    """Each comment from the person's feedback in the current change, plus any feedback still unanswered anywhere
    (SYS-52, CHANGE-19)."""
    out = []
    for c in changes.all_changes(spec):
        for f in c.data.get("feedback") or []:
            if f.get("by") == person and f.get("comment"):
                if not f.get("response") or current is None or c.id in current:
                    out.append({"change": c.id, **f, **({"id": spec.now(f["id"])} if f.get("id") else {})})
    return out


# ---------------------------------------------------------------- what changed
def _since_review(spec: Spec, person: str) -> dict | None:
    try:
        d = diff.since_review(spec, person, inspect=health.metrics)
    except diff.DiffError:
        return None
    return {**d.to_data(), "measured": d.inspected}


def change_sets(spec: Spec, person: str, against: list[str]) -> list[dict]:
    """The comparisons the page offers. The first is the page's base, the one everything on it is measured against:
    the base the person named (REVIEW-42), otherwise the trunk (REVIEW-41); then the person's last review. Where the
    trunk's base is the current revision, as in a repository that commits straight to the trunk, comparing with it
    would show nothing, so the base is the person's last review, else the revision the newest change started from
    (REVIEW-52), with why it was chosen (REVIEW-53)."""
    repo = spec.repo_root()
    review = _since_review(spec, person)
    if against:
        out = [
            {**d.to_data(), "measured": d.inspected} for d in (_safe_between(spec, a) for a in against) if d is not None
        ]
        return out + [review] if review else out
    version_control = vcs.backend(repo)
    trunk = version_control.trunk(repo)
    first = _safe_between(spec, trunk) if trunk else None
    if first is not None and first.older.revision == version_control.revision(repo):
        why = f"The current revision is on {trunk}, the trunk, so comparing with the trunk would show nothing; "
        if review:
            return [{**review, "why": why + "this compares against your last review instead."}]
        started = _since_change_started(spec)
        if started:
            return [
                {
                    **started,
                    "why": why + "you haven't sent a review back yet, so this compares against the "
                    "commit before the newest change started.",
                }
            ]
    out = [{**first.to_data(), "measured": first.inspected}] if first is not None else []
    return out + [review] if review else out


def _since_change_started(spec: Spec) -> dict | None:
    """From the revision the open change, or else the newest, started from (CHANGE-23) to the working tree."""
    c = changes.current(spec) or next(reversed(changes.all_changes(spec)), None)
    if c is None or not c.data.get("started_from"):
        return None
    revision = str(c.data["started_from"])
    try:
        d = diff.between(spec, revision, inspect=health.metrics)
    except diff.DiffError:
        return None
    d.older = diff.Version(f"the commit before {c.id} started", d.older.revision, "")
    return {**d.to_data(), "measured": d.inspected}


def _root(spec: Spec) -> str:
    return next((e.id for e in spec.elements.values() if not e.parent), "ROOT")


def _compared(repo, sets: list[dict]) -> dict | None:
    """What the page says at its top it compares against, in plain words (REVIEW-40), and why when the page chose it
    itself (REVIEW-53); None when it found nothing (REVIEW-43)."""
    if not sets:
        return None
    older, newer = sets[0]["older"], sets[0]["newer"]
    short = vcs.backend(repo).short(repo, older["revision"])
    label = older["label"]
    if label == "your last review":
        text = f"your last review at {short}"
    elif label.startswith("the commit before "):
        text = f"{label}, {short}"
    elif older["note"] == short or str(older["revision"] or "").startswith(label):  # named by its commit
        text = f"commit {short}"
    else:
        text = f"{label} at {short}"
    return {
        "label": label,
        "revision": older["revision"],
        "note": older["note"],
        "newer": newer["label"],
        "short": short,
        "text": text,
        "why": sets[0].get("why", ""),
    }


def overview(
    spec: Spec, person: str, sets: list[dict], current: set[str] | None = None, base_awaiting: int | None = None
) -> dict:
    """The spec's numbers now and at the person's last review, with what changed between (REVIEW-32)."""
    now = health.metrics(spec, current=current)
    first = sets[0] if sets else None
    was, source = None, None
    last = diff.last_review(spec, person)
    if last and first and first["older"]["label"] == "your last review":  # what that page showed, if kept here
        import json

        snap = spec.repo_root() / ".syseng" / "reviews" / f"{last.get('review')}.json"
        if snap.exists():
            was = (json.loads(snap.read_text()).get("overview") or {}).get("now")
            source = "what your last review page showed"
    if was is None and first:
        was, source = first.get("measured"), f"the spec at {first['older']['label']}"
        if was is not None and base_awaiting is not None:
            was = {**was, "awaiting": base_awaiting}
    linking = (
        {"requirements": now["requirements"] - was["requirements"], "tests": now["tests"] - was["tests"]}
        if was
        else None
    )
    return {
        "now": now,
        "was": was,
        "against": source,
        "measures": health.compare(now, was),
        "linking": linking,
        "changes": first["counts"] if first else {},
        "by_kind": first.get("by_kind", {}) if first else {},
        "since": first["older"]["label"] if first else None,
        "verification": results.report(spec),
    }


def _known_at_base(spec: Spec, sets: list[dict]) -> tuple[set[str], set[str], tuple[int, dict[str, int]] | None]:
    """The reviews and change records already at the page's base: what's new is this line of work's."""
    revision = sets[0]["older"]["revision"] if sets else None
    if not revision:
        return set(), set(), None
    with tempfile.TemporaryDirectory() as tmp:
        try:
            old = diff.load_at(spec.root, revision, Path(tmp) / "old")
        except diff.DiffError:
            return set(), set(), None
        old_changes = changes.all_changes(old)
        old_decisions = {
            c.id: sum(1 for d in c.data.get("decisions") or [] if d.get("status") == "open") for c in old_changes
        }
        return (
            {str(r.get("review")) for r in levels.reviews(old)},
            {c.id for c in old_changes},
            (len(review.unanswered(old)), old_decisions),
        )


def _work(entries: list[tuple], after: str | None, before: str | None) -> list[dict]:
    """What the agent did between two moments, a line per change record, with rough sizes (REVIEW-45)."""
    out: dict[str, dict] = {}
    for moment, change, entry in entries:
        if (after and moment <= after) or (before and moment >= before):
            continue
        row = out.setdefault(
            change.id,
            {
                "change": change.id,
                "request": change.data.get("request", ""),
                "added": 0,
                "changed": 0,
                "removed": 0,
                "ids": [],
            },
        )
        row[{"add": "added", "remove": "removed"}.get(entry.get("op"), "changed")] += 1
        if entry.get("id") not in row["ids"]:
            row["ids"].append(entry.get("id"))
    return list(out.values())


def _moment(when) -> str:
    """A date and time as a sortable UTC string: records carry their own offsets."""
    try:
        return datetime.datetime.fromisoformat(str(when)).astimezone(datetime.UTC).isoformat()
    except ValueError:
        return ""


def history(spec: Spec, sets: list[dict], known: tuple[set[str], set[str]] | None = None) -> dict:
    """The rounds of review since the page's base, and what changed around them (SYS-60). Everything comes from the
    spec's own records, so it survives a squash, which removes the commits a review was made from."""
    reviews_there, changes_there = _known_at_base(spec, sets)[:2] if known is None else known
    all_changes = changes.all_changes(spec)
    entries = [
        (_moment(e.get("at")), c, e)
        for c in all_changes
        if c.id not in changes_there
        for e in c.data.get("entries") or []
    ]
    entries = sorted((x for x in entries if x[0]), key=lambda x: x[0])
    said = [f for c in all_changes for f in c.data.get("feedback") or []]
    rounds = sorted(
        (r for r in levels.reviews(spec) if str(r.get("review")) not in reviews_there),
        key=lambda r: _moment(r.get("at")),
    )
    out = []
    for n, r in enumerate(rounds):
        comments = [
            {
                "id": f.get("id") and spec.now(f["id"]),
                "comment": f.get("comment", ""),
                "response": f.get("response", ""),
            }
            for f in said
            if f.get("review") == r.get("review")
        ]
        following = _moment(rounds[n + 1].get("at")) if n + 1 < len(rounds) else None
        out.append(
            {
                "n": n + 1,
                "review": r.get("review"),
                "by": r.get("by"),
                "at": r.get("at"),
                "did": {k: [spec.now(str(i)) for i in ids] for k, ids in (r.get("did") or {}).items()} or None,
                "comments": comments,
                "then": _work(entries, _moment(r.get("at")), following),
            }
        )
    return {"before": _work(entries, None, _moment(rounds[0].get("at")) if rounds else None), "rounds": out}


def _safe_between(spec: Spec, label: str):
    try:
        return diff.between(spec, label, inspect=health.metrics)
    except diff.DiffError:
        return None


def captured(spec: Spec, sets: list[dict]) -> list[dict]:
    """Intent recorded since the person's last review: each record new on the newer side (REVIEW-25)."""
    out = []
    if not sets:
        return out
    for d in sets[0]["items"]:
        before = d.get("before", {}).get("intent") or []
        after = d.get("after", {}).get("intent") or []
        for n, rec in enumerate(after):
            if rec not in before:
                out.append({"id": d["id"], "index": n, "record": rec})
    return out


# ---------------------------------------------------------------- worth locking
def _newest_change(spec: Spec) -> str | None:
    c = changes.current(spec) or (changes.all_changes(spec) or [None])[-1]
    return c.id if c else None


def proposals(spec: Spec, current: set[str] | None = None) -> list[dict]:
    """The agent's ranked picks for the current change, each with its reason (SYS-38, REVIEW-37, AGENT-40)."""
    latest: dict[str, dict] = {}  # an item proposed again shows with its newest proposal (REVIEW-36)
    all_c = changes.all_changes(spec)
    order = {c.id: n for n, c in enumerate(all_c)}
    for c in all_c:
        if current is not None and c.id not in current:
            continue
        for idx, p in enumerate(c.data.get("proposals") or []):
            proposed = str(p.get("proposed") or "")
            group = f"{c.id}#{idx}"
            for iid in map(spec.now, changes.withdrawn_from(p)):  # taken back by an agent (CHANGE-29)
                latest.pop(iid, None)
            for iid in changes.proposed(spec, p):
                if review.kind_and_data(spec, iid) is None or levels.level_of(spec, iid).level == levels.EXPLICIT:
                    latest.pop(iid, None)
                    continue
                if levels.proposal_seen(spec, iid, proposed):
                    latest.pop(iid, None)
                    continue
                latest.pop(iid, None)
                latest[iid] = {
                    "id": iid,
                    "why": p.get("why", ""),
                    "from": "an agent's proposal",
                    "change": c.id,
                    "proposed": proposed,
                    "group": group,
                }
    # this change's picks, newest change record first, each in the order the agent ranked them (REVIEW-37, REVIEW-55)
    return sorted(latest.values(), key=lambda p: -order[p["change"]])


def _no_proposals(spec: Spec, current: set[str]) -> list[dict]:
    """Recorded opt-outs in the current change's records, so the review page shows why nothing was proposed."""
    out = []
    for c in changes.all_changes(spec):
        if c.id not in current:
            continue
        np = c.data.get("no_proposals")
        if isinstance(np, dict) and str(np.get("why") or "").strip():
            out.append({"change": c.id, "why": str(np["why"]).strip(), "recorded": str(np.get("recorded") or "")})
    return out


# ---------------------------------------------------------------- everything
def build(spec: Spec, person: str, against: list[str] | None = None) -> dict:
    repo = spec.repo_root()
    version_control = vcs.backend(repo)
    revision, dirty = version_control.revision(repo), version_control.differs(repo, spec.root)
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    sets = change_sets(spec, person, against or [])
    reviews_there, changes_there, base_awaiting_parts = _known_at_base(spec, sets)
    current = _current_change_ids(spec, changes_there)
    base_awaiting = (
        base_awaiting_parts[0] + sum(n for cid, n in base_awaiting_parts[1].items() if cid in current)
        if base_awaiting_parts is not None
        else None
    )
    branch_changes = [c.id for c in changes.all_changes(spec) if c.id in current]
    data = {
        "meta": {
            "review": hashlib.sha256(f"{revision}{now}{person}".encode()).hexdigest()[:10],
            "person": person,
            "generated": now,
            "revision": revision,
            "dirty": dirty,
            "repository": repo.name,
            "levels": list(levels.ORDER),
            "compared": _compared(repo, sets),
            # REVIEW-49: each type of node, so the page can name and draw it
            "types": {
                k: {
                    "label": t.label,
                    "about": schema.describe(k),
                    "where": t.where,
                    "id": t.id_pattern.replace("ROOT", _root(spec)),
                }
                for k, t in schema.TYPES.items()
            },
            "change": _newest_change(spec),
            "branch_changes": branch_changes,
            "no_proposals": _no_proposals(spec, current),
            "moved": {old: spec.now(old) for old in spec.moves()},  # what an old ID in prose opens
            "applied": [r.get("review") for r in levels.reviews(spec) if r.get("by") == person],
        },
        "overview": overview(spec, person, sets, current, base_awaiting),
        "awaiting": awaiting(spec, current),
        "responses": responses(spec, person, current),
        "changes": sets,
        "captured": captured(spec, sets),
        "proposals": proposals(spec, current),
        "graph": graph(spec),
        "items": items(spec),
    }
    data["history"] = history(spec, sets, (reviews_there, changes_there))
    return data


# ---------------------------------------------------------------- text, for agents (CLI-24)
def _label(data: dict, iid: str) -> str:
    it = data["items"].get(iid) or {}
    text = it.get("title") or it.get("text") or ""
    words = text.split()
    return f"{iid} ({' '.join(words[:9])}{'…' if len(words) > 9 else ''})" if words else iid


def _work_lines(rows: list[dict], indent: str) -> list[str]:
    return [f"{indent}{r['request']}: {r['added']} added, {r['changed']} changed, {r['removed']} removed" for r in rows]


def section_text(data: dict, name: str) -> str:
    lines: list[str] = []
    if name == "history":
        h = data["history"]
        lines += _work_lines(h["before"], "before any review: ")
        for r in h["rounds"]:
            lines.append(f"round {r['n']}: {r['by']}, {r['at']} (review {r['review']})")
            for what, ids in (r.get("did") or {}).items():
                lines.append(f"  {what}: {', '.join(ids)}")
            lines += [f"  comment on {c['id'] or 'the page'}: {c['comment']}" for c in r["comments"]]
            lines += _work_lines(r["then"], "  then: ")
        return "\n".join(lines or ["no rounds of review since the base"]) + "\n"
    if name == "overview":
        o = data["overview"]
        if o["since"]:
            lines.append(
                f"since {o['since']}: "
                + (", ".join(f"{n} {diff.CLASS_WORDS.get(c, c)}" for c, n in o["changes"].items()) or "no differences")
            )
        for m in o["measures"]:
            delta = (
                ""
                if m["delta"] in (None, 0)
                else f" ({'+' if m['delta'] > 0 else ''}{m['delta']}{'%' if m['percent'] else ''})"
            )
            mark = " WORSE" if m["worse"] else " better" if m["improved"] else ""
            lines.append(f"  {m['label']}: {m['now']}{'%' if m['percent'] else ''}{delta}{mark}")
        lines.append("  intent mix: " + ", ".join(f"{n} {k}" for k, n in o["now"]["mix"].items()))
    elif name == "awaiting":
        for d in data["awaiting"]["decisions"]:
            lines.append(
                f"{'CONFLICT ' if d.get('kind') == 'conflict' else ''}{d['change']}/{d['id']}: {d['question']}"
            )
            if d.get("involves"):
                lines.append("  involves: " + "; ".join(_label(data, i) for i in d["involves"]))
            for n, o in enumerate(d.get("options") or [], 1):
                lines.append(f"  {n}. {o.get('label')}{' (recommended)' if o.get('recommended') else ''}")
        for a in data["awaiting"]["alterations"]:
            lines.append(f"ALTERATION {_label(data, a['id'])} in {a['change']}: {', '.join(a['reasons'])}")
            for e in a["entries"]:
                lines.append(f"  why: {e.get('reason', '')}")
    elif name == "responses":
        for r in data["responses"]:
            lines.append(f"{r.get('id') or 'general'}: {r.get('comment')}")
            lines.append(f"  response: {r.get('response') or '(none yet)'}")
    elif name == "changes":
        for d in data["changes"]:
            lines.append(
                f"{d['older']['label']} → {d['newer']['label']}: "
                + (", ".join(f"{n} {diff.CLASS_WORDS.get(c, c)}" for c, n in d["counts"].items()) or "no differences")
            )
            if d.get("why"):
                lines.append(f"  ({d['why']})")
            for it in d["items"][:200]:
                lines.append(f"  {it['id']} [{', '.join(it['classes'])}] {it.get('title', '')[:120]}")
    elif name == "captured":
        for c in data["captured"]:
            r = c["record"]
            lines.append(
                f"{_label(data, c['id'])}: {r.get('basis')} by {r.get('by')}, {r.get('when')}: {r.get('said')}"
            )
    elif name == "proposals":
        for p in data["proposals"]:
            lines.append(f"{_label(data, p['id'])}: {p['why']} [{p['from']}]")
        if not data["proposals"]:
            for np in data["meta"].get("no_proposals") or []:
                lines.append(f"none proposed ({np['change']}): {np['why']}")
    elif name == "graph":
        for e in data["graph"]["elements"]:
            lv = {}
            for i in e["items"]:
                lv[data["items"][i]["level"]] = lv.get(data["items"][i]["level"], 0) + 1
            counts = ", ".join(f"{n} {k}" for k, n in sorted(lv.items(), key=lambda kv: levels.ORDER.index(kv[0])))
            lines.append(
                f"{'  ' * e['depth']}{e['id']}: {e['title']} ({counts or 'no items'})"
                + (f"; uses {', '.join(e['depends_on'])}" if e["depends_on"] else "")
            )
    elif name == "items":
        for iid, it in data["items"].items():
            lines.append(f"{iid} [{it['level']}{', changed' if it['changed'] else ''}] {it.get('title') or it['text']}")
    return "\n".join(lines) + ("\n" if lines else "nothing here\n")
