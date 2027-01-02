"""The `spec` command (CLI-1).

  spec check [--merge] [--todo] [--json]   report everything unfinished (CHECK-1)
  spec render                               write the review page (and remove old Markdown views)
  spec show ID                              one item: trace, children, verification, history
  spec lock ID... [--words TEXT] [--via]    record a person's lock, with who and how (SYS-33); alias: approve
  spec propose ID... --why TEXT             propose items for the engineer's explicit approval (SYS-38);
                                            --withdraw takes a proposal back
  spec change start|close|show|discard      open and close the change record edits are logged in
  spec edit [--dry-run] < edits.yaml        change the spec (CLI-5 to CLI-8)
  spec decide < decision.yaml               add an open decision with options (CHANGE-10)
  spec resolve D1 ... --words TEXT          record the engineer's choice (CHANGE-12); <change>/D1 for another change
  spec schema [--json]                       each type of node and its fields (CLI-34)
  spec results add|status                    take in test results, report verification status (SYS-57)
  spec issue [FILE] --title … [--send CODE] report a problem as an issue, with consent (SYS-56)
  spec init [--harness NAME]                set up a repository in one step (SYS-5)
  spec migrate [--dry-run]                  move the spec to the current format, after agents convert words
  spec diff [OLDER] [NEWER] [--since-review] [--format text|yaml]   what changed in the spec (SYS-48)
  spec review [--against REV] [--section NAME --format text|yaml]  the review page, or one section of it
  spec feedback apply|respond|list          apply a review page's feedback block; answer its comments

Run from anywhere inside a repository that has spec/toolkit.yaml, or pass --spec DIR.
"""

import argparse
import datetime
import json
import re
import sys
from collections.abc import Collection
from pathlib import Path

from syseng import (
    changes,
    diff,
    edit,
    feedback,
    fingerprint,
    init,
    issue,
    levels,
    migrate,
    model,
    page,
    pagedata,
    moves,
    people,
    readers,
    render,
    results,
    review,
    rules,
    schema,
    store,
    vcs,
    version,
    yamlio,
)
from syseng import check as checker


def _load(args) -> model.Spec:
    root = Path(args.spec) if args.spec else model.find_spec_root(Path.cwd())
    if root is None or not (root / "toolkit.yaml").exists():
        sys.exit("spec: no spec/toolkit.yaml here or in any parent directory (use --spec DIR)")
    return model.load(root)


def cmd_check(args) -> int:
    spec = _load(args)
    findings = checker.check(spec)
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "code": f.code,
                        "severity": f.severity,
                        "item": f.item,
                        "message": f.message,
                        "file": str(f.file) if f.file else None,
                        "line": f.line,
                    }
                    for f in findings
                ],
                indent=2,
            )
        )
    else:
        text = checker.format_findings(findings, spec.root)
        if text:
            print(text)
        if args.todo:
            for f in (f for f in findings if f.severity == "todo"):
                print(f"todo[{f.code}] {f.message}")
            if any(f.code == "V003" for f in findings):  # CHECK-35: the reminder, where the choice is made
                print(f"\n{rules.LINK_TESTS}")
            print()
        if args.merge:  # CHECK-15: shows what the engineer may want to answer first; never fails because of it
            pending = review.unanswered(spec)
            print(
                "Before this branch lands, these alterations await the engineer's answer:"
                if pending
                else "No alteration awaits the engineer's answer."
            )
            for cid, alt in pending:
                print(
                    f"  {changes._label(spec, alt['id'])}: {' and '.join(alt['reasons'])}; altered in {cid}. "
                    f"Keep it: `lock {alt['id']}`"
                )
            print()
        print(checker.summarize(findings))
    return 1 if any(f.severity == "error" for f in findings) else 0


def cmd_render(args) -> int:
    """Removes Markdown views from before the review page, then writes the page (DR-60)."""
    spec = _load(args)
    for p in render.write_views(spec):
        print(f"removed {p.relative_to(spec.root.parent)}, a Markdown view the review page replaced")
    args.against, args.person, args.out, args.section, args.format = None, None, None, None, "text"
    return cmd_review(args)


def cmd_show(args) -> int:
    spec = _load(args)
    iid = spec.now(args.id)
    if iid != args.id:  # CLI-43
        print(f"{args.id} moved to {iid}:")
    if args.constraints and (iid in spec.elements or iid in spec.items):  # CLI-52
        rules = _covering(spec, iid)
        print(f"{iid} is covered by {len(rules)} constraint{'s' * (len(rules) != 1)}" + ":" * bool(rules))
        for c in rules:
            print(f"  {c.id}: {c.data.get('text', '')}")
        return 0
    if iid in spec.elements:
        e = spec.elements[iid]
        print(
            f"{iid}: {e.title}  (system element; parent {e.parent or '—'}; depends on {', '.join(e.depends_on) or '—'})"
        )
        print(f"  {e.data.get('purpose', '')}")
        _print_constraints(spec, iid)
        for item in sorted(
            (i for i in spec.items.values() if i.element == iid and i.kind != "constraint"), key=lambda i: i.id
        ):
            print(
                f"  {item.id} [{schema.label(item.kind)}] {item.data.get('text') or item.data.get('title') or item.data.get('description', '')}"
            )
        return 0
    item = spec.items.get(iid)
    if item is None:
        retired = [r for r in spec.retired if iid in (r.get("ids") or [])]
        print(f"{iid} was retired: {retired[0].get('note')}" if retired else f"{iid}: no such item")
        return 1
    d = item.data
    print(f"{iid} [{schema.label(item.kind)}, in {item.element}, level of intent: {levels.describe(spec, iid)}]")
    print(f"  {d.get('text') or d.get('title') or d.get('description', '')}")
    print(f"  attention: {review.describe(spec, iid)}")
    for a in review.history(spec, iid):
        said = " ".join(str(a.get("said") or a.get("words") or "").split())
        print(
            f"  locked {a.get('locked_at') or a.get('approved_at') or a.get('approved_on')} by "
            f"{a.get('by', 'the engineer')} via "
            f"{a.get('via')}" + (f", as {a['id']}" if a["id"] != iid else "") + (f": {said}" if said else "")
        )
    for r in levels.intent_records(d):  # SYS-39: what a person said about it, and when
        print(
            f"  {r.get('basis')} by {r.get('by')}, {r.get('when')}: {' '.join(str(r.get('said', '')).split())} "
            f"[{' '.join(str(r.get('context', '')).split())}]"
        )
    if d.get("basis"):
        print(f"  basis: {d['basis']}")
    for key in ("source", "why", "refines", "context", "decision"):
        if d.get(key):
            print(f"  {key}: {' '.join(str(d[key]).split())}")
    for q in d.get("quotes") or []:
        print(
            f"  your words, {q.get('said')}: {' '.join(str(q.get('words', '')).split())} "
            f"[{' '.join(str(q.get('context', '')).split())}]"
        )
    chain, cur = [], item
    while cur is not None and cur.kind == "requirement" and cur.data.get("traces_to"):
        cur = spec.items.get(cur.data["traces_to"])
        if cur:
            chain.append(cur)
    _print_constraints(spec, iid, shown=chain)
    for up in chain:
        print(f"  ↑ {up.id}: {up.data.get('text', '')}")
    top = chain[-1] if chain else item
    for n in top.data.get("serves") or []:
        need = spec.items.get(n)
        print(f"  ↑ {n}: {need.data.get('text', '') if need else '(missing)'}")
    kids = [i for i in spec.of_kind("requirement") if i.data.get("traces_to") == iid]
    for k in kids:
        print(f"  ↓ {k.id}: {k.data.get('text', '')}")
    if item.kind == "need":
        for r in spec.of_kind("system", "constraint"):
            if iid in (r.data.get("serves") or []):
                print(f"  served by {r.id}: {r.data.get('text', '')}")
    vis = [v for v in spec.of_kind("vi") if iid in (v.data.get("verifies") or [])]
    for v in vis:
        print(
            f"  verified by {v.id} ({v.data.get('method')}, {v.data.get('technique')}): {v.data.get('description', '')}"
        )
    drs = [
        x for x in spec.of_kind("decision") if re.search(rf"\b{re.escape(iid)}\b", str(x.data.get("requirements", "")))
    ]
    for x in drs:
        print(f"  decided in {x.id}: {x.data.get('title', '')}")
    _print_history(spec, iid)
    return 0


def _covering(spec: model.Spec, iid: str) -> list[model.Item]:
    return [c for c in spec.covering(spec.items[iid].element if iid in spec.items else iid) if c.id != iid]


def _print_constraints(spec: model.Spec, iid: str, shown: Collection[model.Item] = ()) -> None:
    """The constraints that cover an item or element (CLI-51). The root's are the same for all of them, and can be many,
    so elsewhere than on the root itself they're one line (DR-89)."""
    rules = _covering(spec, iid)
    above = [c for c in rules if iid != c.element and not spec.elements[c.element].parent]
    for c in rules:
        if c not in above and c not in shown:  # the trace has the text of one the item refines
            print(f"  covered by {c.id}: {c.data.get('text', '')}")
    if above:
        root = above[0].element
        print(
            f"  covered by {len(above)} constraint{'s' * (len(above) != 1)} on {root}, as everything is: "
            f"`spec show {root} --constraints`"
        )


def _print_history(spec: model.Spec, iid: str) -> None:
    """A requirement's history (CLI-3): each logged change with its reason, then older mentions."""
    for cid, e in review.edits(spec, iid):
        print(
            f"  history: {e.get('op')}{' from ' + e['from'] if e.get('from') else ''} in {cid}: {e.get('reason', '')}"
        )


def _settled(spec: model.Spec, iid: str) -> list[str]:
    """CLI-12: the resolved decisions that involved an item, so its approval shows what was discussed first."""
    return [
        f"{c.id} {d.get('id')}"
        for c in changes.all_changes(spec)
        for d in c.data.get("decisions") or []
        if d.get("status") == "resolved" and set(spec.known_as(iid)) & set(d.get("involves") or [])
    ]


def _unknown(spec: model.Spec, ids: list[str]) -> list[str]:
    return [
        i + (f" (moved to {spec.now(i)})" if spec.now(i) != i else "")
        for i in ids
        if i not in spec.items and i not in spec.elements
    ]


def cmd_approve(args) -> int:
    spec = _load(args)
    ids = list(dict.fromkeys(moves.expand(args.ids)))
    missing = _unknown(spec, ids)
    if missing:
        print(f"spec lock: unknown IDs: {', '.join(missing)}; nothing recorded")
        return 1
    now = datetime.datetime.now().astimezone().isoformat(timespec="minutes")
    by = args.by or people.person(spec.repo_root())[0]  # CLI-11
    records = list(spec.approvals)  # every approval is kept, oldest first (MODEL-35)
    for iid in ids:
        kind, data = review.node(spec, iid)
        record = {
            "id": iid,
            "fingerprint": fingerprint.of(spec, kind, data),
            "locked_at": now,
            "by": by,
            "via": args.via,
            "batch": len(ids),
        }
        if args.words:  # a summary of what the person said; records made mechanically hold none (MODEL-34)
            record["said"] = args.words  # stored as `said`, the lock schema's field for it
        if args.note:
            record["note"] = args.note
        if _settled(spec, iid):
            record["after"] = _settled(spec, iid)
        record["text"] = fingerprint.summary(kind, data)
        records.append(record)
    records.sort(key=lambda a: (render._id_key(a["id"]), levels.when(a)))
    yamlio.write(spec.locks_path(), records)
    print(f"locked {len(ids)} item{'s' if len(ids) != 1 else ''}:")
    for iid in ids:
        print(f"  {changes._label(spec, iid) if iid in spec.items else f'{iid} ({spec.elements[iid].title})'}")
    render.write_views(model.load(spec.root))
    return 0


def _read_doc(args):
    text = Path(args.file).read_text() if getattr(args, "file", None) else sys.stdin.read()
    try:
        return yamlio.loads_batch(text)  # refuses values YAML would cut short (CLI-36, CLI-37)
    except yamlio.BatchError as e:
        raise edit.EditError(str(e)) from e
    except Exception as e:  # report YAML problems the same way as any other edit problem
        raise edit.EditError(f"can't read the YAML you sent: {e}") from e


def cmd_change(args) -> int:
    spec = _load(args)
    try:
        if args.action == "start":
            if not args.request:
                print("spec change start: say what the engineer asked for, in a sentence")
                return 1
            c = changes.start(spec, args.request, args.mode, args.target, args.slug)
            print(f"opened {c.id} ({c.data['mode']}, target {c.data['target']}). Every `spec edit` is logged here.")
        elif args.action == "discard":  # CHANGE-31: a draft is thrown away to be redone
            c = changes.current(spec)
            if c is None:
                print("no change is open")
                return 1
            touched = changes.discard(spec, c)
            print(
                f"discarded {c.id}"
                + (
                    f"; its edits to {', '.join(touched)} stay in the working tree: undo them "
                    "with version control if they should go too"
                    if touched
                    else ""
                )
            )
        elif args.action == "close":
            if args.id:  # CHANGE-35: after merging branches, more than one change can be open; close a named one
                named = [
                    x for x in changes.all_changes(spec) if x.is_open and (x.id == args.id or x.id.startswith(args.id))
                ]
                if len(named) != 1:
                    print(
                        f"spec change close: {'no open change' if not named else 'more than one open change'} "
                        f"matches {args.id!r}"
                    )
                    return 1
                c = named[0]
            else:
                c = changes.current(spec)
            if c is None:
                print("no change is open")
                return 1
            open_ds = [d["id"] for d in c.data.get("decisions") or [] if d.get("status") == "open"]
            changes.close(c)
            unlinked = [f for f in checker.check(model.load(spec.root)) if f.code == "V003"]
            if unlinked:  # CHECK-36
                print(
                    f"{len(unlinked)} test file{'s have' if len(unlinked) != 1 else ' has'} tests nothing links "
                    f"(`spec check --todo` lists them). {rules.LINK_TESTS}"
                )
            print(
                f"closed {c.id}" + (f"; open decisions left for the engineer: {', '.join(open_ds)}" if open_ds else "")
            )
        else:
            c = changes.current(spec)
            if c is None:
                print("no change is open")
                return 0
            if args.full:  # the whole record as text: what an engineer would read, for an agent too (SYS-47)
                print(changes.view(spec, c), end="")
                return 0
            print(
                f"{c.id}: {c.data.get('request', '')} ({c.data.get('mode')}, target {c.data.get('target')}); "
                f"{len(c.data.get('entries') or [])} edits, "
                f"{sum(1 for d in c.data.get('decisions') or [] if d.get('status') == 'open')} open decisions"
            )
    except changes.ChangeError as e:
        print(f"spec change: {e}")
        return 1
    render.write_views(model.load(spec.root))
    return 0


def cmd_edit(args) -> int:
    spec = _load(args)
    try:
        doc = edit.load_last(spec.root) if args.retry else _read_doc(args)
        if args.ack:
            doc = edit.with_acks(doc, args.ack)
        result = edit.run(spec.root, doc, dry_run=args.dry_run)
    except (edit.EditError, changes.ChangeError) as e:
        print(f"spec edit: {e}")
        return 1
    print("\n".join(result.context))
    if result.needs_acks:
        edit.save_last(spec.root, doc)
        print("\nThis edit affects locked or depended-on items. Nothing was written. Acknowledge each one by name")
        print("(a line on why the edit is fine for it, or what else must change), then send the batch again with:\n")
        print("acks:")
        for iid, why in result.needs_acks.items():
            print(f'  {iid}: "<note>"   # {changes._label(model.load(spec.root), iid)}: {why}')
        retry = " ".join(f"--ack '{iid}=<note>'" for iid in result.needs_acks)
        print(f"\nOr reuse the batch without sending it again: `spec edit --retry {retry}`")
        return 2
    if result.errors:
        edit.save_last(spec.root, doc)
        print("\nThis edit would introduce errors, so nothing was written:\n")
        print(checker.format_findings(result.errors, spec.root))
        return 1
    if not args.dry_run:
        edit.clear_last(spec.root)
    if result.leftovers:  # CLI-42
        print(
            "\nLeft as written, for you to judge. Reword each mention that speaks of the item as it is now, and leave "
            "those that tell what happened:"
        )
        print("\n".join(f"  {line}" for line in result.leftovers))
    if args.dry_run:
        print("\ndry run: the edit is valid; nothing was written")
        return 0
    print(f"\napplied {len(result.ids)} operation{'s' if len(result.ids) != 1 else ''}: {', '.join(result.ids)}")
    print(checker.summarize(checker.check(model.load(spec.root))))
    return 0


def cmd_status(args) -> int:
    """Where things stand, for an agent starting work or an engineer catching up (CLI-18)."""
    spec = _load(args)
    who, source = people.person(spec.repo_root())
    print(f"Recording people as: {who} (from {source})")
    if not people.is_set(spec.repo_root()):  # DR-56: on a machine where an agent commits, this is the agent
        print(f'  If that isn\'t the person directing this work, set it: `git config {people.SETTING} "Name <email>"`')
    c = changes.current(spec)
    if c is None:
        print('No change is open. Start one before editing the spec: `spec change start "<what was asked>"`')
    else:
        d = c.data
        entries = d.get("entries") or []
        last = f", last {entries[-1].get('at')}" if entries and entries[-1].get("at") else ""
        print(f"Open change: {c.id} ({d.get('mode')}, target {d.get('target')}), {len(entries)} edits{last}")
        print(f"  asked: {' '.join(str(d.get('request', '')).split())}")
        for x in d.get("decisions") or []:
            if x.get("status") == "open":
                print(f"  open decision {x['id']}: {x.get('question', '')}")
    earlier = [
        (ch, x)
        for ch in changes.all_changes(spec)
        if c is None or ch.path != c.path
        for x in ch.data.get("decisions") or []
        if x.get("status") == "open"
    ]
    if earlier:  # CHANGE-26: named so they can be answered, replaced or withdrawn from here
        print("Open decisions of earlier changes:")
        for ch, x in earlier:
            print(f"  {changes.qualified(ch, x['id'])}: {x.get('question', '')}")
    pending = review.unanswered(spec)
    if pending:
        print("Awaiting the engineer's answer:")
        for cid, alt in pending:
            print(f"  {changes._label(spec, alt['id'])}, altered in {cid}. Keep it: `lock {alt['id']}`")
    waiting = [
        i
        for p in (c.data.get("proposals") or [] if c else [])
        for i in changes.proposed(spec, p)
        if review.kind_and_data(spec, i)
        and levels.level_of(spec, i).level != levels.EXPLICIT
        and not levels.proposal_seen(spec, i, str(p.get("proposed") or ""))
    ]
    if waiting:
        print(f"Proposed for locking: `lock {', '.join(dict.fromkeys(waiting))}`")
    print(checker.summarize(checker.check(spec)))
    return 0


def cmd_decide(args) -> int:
    spec = _load(args)
    c = changes.current(spec)
    if c is None:
        print("spec decide: no change is open")
        return 1
    if args.withdraw:  # CHANGE-21: from a draft it's removed (CHANGE-30); from the trunk it's logged (CHANGE-32)
        try:
            target, d = changes.find_decision(spec, args.withdraw, c)
            if changes.decision_seen(spec, target, d["id"]):
                changes.withdraw(target, d["id"], args.reason or "", into=c)
                done = "withdrew open decision {}" + ("" if target.path == c.path else f"; logged in {c.id}")
            else:
                changes.drop_decision(target, d["id"])
                done = "removed open decision {}: it isn't on the trunk, so nothing is kept"
        except changes.ChangeError as e:
            print(f"spec decide: {e}")
            return 1
        render.write_views(model.load(spec.root))
        print(done.format(changes.qualified(target, d["id"])))
        return 0
    try:
        target, old = changes.find_decision(spec, args.replace, c) if args.replace else (c, None)
    except changes.ChangeError as e:
        print(f"spec decide: {e}")
        return 1
    # CHANGE-25: one of an earlier change on the trunk is replaced from the open change (CHANGE-32); in a draft, or in
    # the open change, it's rewritten in place (CHANGE-20, CHANGE-30)
    earlier = old is not None and target.path != c.path and changes.decision_seen(spec, target, old["id"])
    if args.dry_run:  # validate against a copy of the change, write nothing
        import copy

        probe = copy.copy(c)
        probe.data = copy.deepcopy(c.data)
        probe.save = lambda: None
        try:
            if earlier and old.get("status") != "open":
                raise changes.ChangeError(f"{args.replace} is already {old.get('status')}; file a new decision instead")
            did = changes.add_decision(
                probe, _read_doc(args) or {}, replace=None if earlier else (old["id"] if old else None)
            )
        except (changes.ChangeError, edit.EditError) as e:
            print(f"spec decide: {e}")
            return 1
        print(f"dry run: decision {did} is valid; nothing was written")
        return 0
    try:
        doc = _read_doc(args) or {}
        if earlier:
            did = changes.replace_earlier(c, target, old["id"], doc)
        else:
            did = changes.add_decision(target, doc, replace=old["id"] if old else None)
    except (changes.ChangeError, edit.EditError) as e:
        print(f"spec decide: {e}")
        return 1
    render.write_views(model.load(spec.root))
    if earlier:
        print(f"added open decision {did} to {c.id}, replacing {changes.qualified(target, old['id'])}, now withdrawn")
    else:
        print(
            f"{'rewrote' if args.replace else 'added'} open decision {did} {'in' if args.replace else 'to'} {target.id}"
        )
    return 0


def cmd_resolve(args) -> int:
    """The engineer's choice (CHANGE-12). A bare D<n> is in the open change, else the newest; <change>/D<n> names
    another (CHANGE-26)."""
    spec = _load(args)
    c = changes.current(spec) or (changes.all_changes(spec) or [None])[-1]
    if c is None:
        print("spec resolve: no change record found")
        return 1
    try:
        found = [changes.find_decision(spec, ref, c) for ref in args.ids]
        by_change: dict = {}
        for target, d in found:
            by_change.setdefault(target.path, (target, []))[1].append(d["id"])
        done = []
        for target, ids in by_change.values():
            done += [
                i if target.path == c.path else changes.qualified(target, i)
                for i in changes.resolve(target, ids, args.words, args.option)
            ]
    except changes.ChangeError as e:
        print(f"spec resolve: {e}")
        return 1
    render.write_views(model.load(spec.root))
    print(f"resolved {', '.join(done)}")
    return 0


def cmd_propose(args) -> int:
    spec = _load(args)
    c = changes.current(spec)
    if c is None:
        print("spec propose: no change is open")
        return 1
    if args.none:
        if args.ids or args.withdraw:
            print("spec propose: --none takes no item IDs and cannot be combined with --withdraw")
            return 1
        try:
            changes.record_no_proposals(c, args.why or "")
        except changes.ChangeError as e:
            print(f"spec propose: {e}")
            return 1
        render.write_views(model.load(spec.root))
        print(f"recorded no proposals for locking in {c.id}: {args.why.strip()}; the review page shows this reason")
        return 0
    ids = list(dict.fromkeys(moves.expand(args.ids)))
    if not ids:
        print('spec propose: give item IDs to propose, or --none --why "<reason>" if there are none')
        return 1
    if args.withdraw:  # CHANGE-33: take back a proposal, from whichever change made it
        try:
            kept = changes.withdraw_proposals(spec, c, ids, args.reason or "")
        except changes.ChangeError as e:
            print(f"spec propose: {e}")
            return 1
        render.write_views(model.load(spec.root))
        gone = [i for i in map(spec.now, ids) if i not in kept]
        if gone:
            print(f"removed the proposal to lock {', '.join(gone)}: it isn't on the trunk, so nothing is kept")
        if kept:
            print(f"withdrew the proposal to lock {', '.join(kept)}; logged in {c.id}")
        return 0
    if not args.why:
        print("spec propose: say why these items deserve the engineer's attention, with --why")
        return 1
    missing = _unknown(spec, ids)
    if missing:
        print(f"spec propose: unknown IDs: {', '.join(missing)}; nothing recorded")
        return 1
    try:
        changes.add_proposal(c, ids, args.why)
    except changes.ChangeError as e:
        print(f"spec propose: {e}")
        return 1
    render.write_views(model.load(spec.root))
    print(f"proposed for locking in {c.id}: {', '.join(ids)}; the review page shows them with your reason")
    return 0


def cmd_issue(args) -> int:
    """CLI-29, CLI-33: a report goes out only with --send; without it, this shows what would go out."""
    if args.template:
        print(issue.TEMPLATE, end="")
        return 0
    if not args.file or not args.title:
        print("spec issue: give --template, or a report file and --title (start from `spec issue --template`)")
        return 1
    try:
        text = Path(args.file).read_text()
    except OSError as e:
        print(f"spec issue: can't read the report: {e}")
        return 1
    title, out = issue.full_title(args.title), issue.body(text, str(version.VERSION))
    wrong = issue.problems(text)
    if wrong:
        print("spec issue: nothing was sent. Fix the report:")
        print("\n".join(f"- {w}" for w in wrong))
        return 1
    shown = issue.code(title, out)
    if args.send != shown:
        if args.send:
            print("spec issue: nothing was sent: this isn't the text that code was shown for.\n")
        print(
            f"Would open an issue on the public repository {issue.REPOSITORY}. Show the engineer this exact text, "
            f"and add --send {shown} only once they agree:\n\nTitle: {title}\n\n{out}",
            end="",
        )
        return 1 if args.send else 0
    try:
        print(f"sent: {issue.send(title, out)}")
    except RuntimeError as e:
        print(
            f"spec issue: nothing was sent: {e}. Give the engineer this text to file by hand:\n\n"
            f"Title: {title}\n\n{out}",
            end="",
        )
        return 1
    return 0


def cmd_results(args) -> int:
    """SYS-57: take in one pipeline step's results, or report each verification item's status."""
    spec = _load(args)
    spec.results_dir = Path(args.results_dir) if args.results_dir else None
    return _results_add(spec, args) if args.action == "add" else _results_status(spec, args)


def _results_add(spec, args) -> int:
    named = {i["name"]: i for i in results.implementations(spec)}
    implementation = args.implementation or results.primary(spec)
    if implementation not in named:
        print(f"spec results: no implementation {implementation!r}; toolkit.yaml names: {', '.join(named)}")
        return 1
    if bool(args.files) == bool(args.id):
        print("spec results add: give report files, or --id with --outcome for a step with no report")
        return 1
    if args.id and not args.outcome:
        print("spec results add: --id needs --outcome")
        return 1
    repo = spec.repo_root()
    revision = args.revision or vcs.backend(repo).revision(repo)
    if not revision:
        print("spec results add: can't tell the current revision; name it with --revision")
        return 1
    tests = {args.id: args.outcome} if args.id else {}
    if args.ran_at:
        try:
            datetime.datetime.fromisoformat(args.ran_at)
        except ValueError:
            print(f"spec results add: --ran-at {args.ran_at!r} isn't an ISO date and time")
            return 1
    root = repo / str(named[implementation].get("root") or ".")
    try:
        for file in args.files:
            for name, outcome in readers.read(args.format, Path(file), root).items():
                readers.merge(tests, name, outcome)
    except readers.ReaderError as e:
        print(f"spec results: {e}")
        return 1
    if not tests:
        print(f"spec results: no test results in {', '.join(args.files)}, so nothing was recorded")
        return 1
    results.record(spec, implementation, args.step, revision, tests, args.ran_at, add=bool(args.id))
    print(
        f"recorded {len(tests)} result{'s' if len(tests) != 1 else ''} for {implementation}, step {args.step}, "
        f"revision {vcs.backend(repo).short(repo, revision)}"
    )
    return 0


def _traced(iid: str, context: dict, shown: set[str]) -> str:
    """An item for the failure report: its text the first time, then only its ID (VERIFY-31)."""
    item = context[iid]
    first = iid not in shown
    shown.add(iid)
    return f"{iid} ({item['level']}): {item['text']}" if first else f"{iid} ({item['level']}), shown above"


def _results_status(spec, args) -> int:
    data = results.report(spec, args.full_trace)
    if args.json:
        print(json.dumps(data, indent=1))
    else:
        repo = spec.repo_root()

        def short(rev: str | None) -> str:
            return vcs.backend(repo).short(repo, rev) if rev else "never"

        print(f"{'implementation':<20}" + "".join(f"{s:>17}" for s in results.STATUSES))
        for name, d in data.items():
            print(f"{name:<20}" + "".join(f"{d['counts'][s]:>17}" for s in results.STATUSES))
        for name, d in data.items():
            shown: set[str] = set()
            for r in d["failing"]:
                print(
                    f"\nFAILING {r['id']} ({name}), last tested in {short(r['last_tested'])}: {', '.join(r['failed'])}"
                )
                print(f"  checks: {r['checks']}")
                for t in r["trace"]:
                    print(f"  verifies {_traced(t['requirement'], d['context'], shown)}")
                    for i in t["above"]:
                        print(f"    above: {_traced(i, d['context'], shown)}")
                    if t["left_out"]:
                        print(f"    and {t['left_out']} more above, which no person stated (--full-trace shows them)")
            if any(c["level"] in ("explicit", "stated") for c in d["context"].values()):
                print(
                    "\nA person's direction is in these traces. Before changing a test or a requirement, work out "
                    "whether that direction still holds. If it doesn't, that's a conflict to raise, not a test to "
                    "fix."
                )
            for r in d["not_run_locked"]:
                print(f"not run {r['id']} ({name}), verifies locked {', '.join(r['verifies'])}")
            if d["unlinked"]:
                print(
                    f"{len(d['unlinked'])} test{'s' if len(d['unlinked']) != 1 else ''} in {name}'s results no "
                    f"verification item links: {', '.join(d['unlinked'])}\n{rules.LINK_TESTS}"
                )
            for u in d["unmatched"]:  # VERIFY-35
                print(
                    f"{u['id']} links {u['link']}, which the current results don't mention: renamed, deleted, or "
                    f"in a step that hasn't run ({name})"
                )
            if args.all:
                for r in d["items"]:
                    print(f"  {r['id']:<14} {r['status']:<16} last tested in {short(r['last_tested'])}")
    return 1 if any(d["failing"] for d in data.values()) else 0


def cmd_schema(args) -> int:
    """CLI-34: each type of node and its fields, from the one definition the checker and `spec edit` use."""
    if args.json:
        print(json.dumps(schema.json_schema(), indent=1))
    else:
        print(schema.reference(), end="")
    return 0


def cmd_diff(args) -> int:
    """CLI-26: the spec differences between two versions, for agents (the review page renders the same data)."""
    spec = _load(args)
    try:
        if args.since_review:
            result = diff.since_review(spec, people.person(spec.repo_root())[0])
        else:
            result = diff.between(spec, args.older or "HEAD", args.newer)
    except diff.DiffError as e:
        print(f"spec diff: {e}")
        return 1
    if args.format == "yaml":
        print(yamlio.dumps(result.to_data()), end="")
    else:
        print(diff.to_text(result, spec), end="")
    return 0


def cmd_review(args) -> int:
    """CLI-25, CLI-24: the review page in one command, or any of its sections for an agent."""
    spec = _load(args)
    if getattr(args, "results_dir", None):
        spec.results_dir = Path(args.results_dir)
    who = args.person or people.person(spec.repo_root())[0]
    data = pagedata.build(spec, who, args.against or [])
    if args.section:
        if args.format == "yaml":
            print(yamlio.dumps(data[args.section] if args.section != "items" else data["items"]), end="")
        else:
            print(pagedata.section_text(data, args.section), end="")
        return 0
    unproposed = _altered_without_proposals(spec)
    if unproposed:  # CLI-38: refuse to write the page until the agent proposes ranked picks or records an opt-out
        print(
            f"spec review: refused — this change added or altered {unproposed} durable "
            f"item{'s' if unproposed != 1 else ''} (needs, requirements or verification items) and has neither "
            "proposals nor a recorded opt-out. Nothing was written."
        )
        print(
            "  Propose your ranked picks (most important first) with: "
            'spec propose <IDs> --why "<why they deserve a look>"'
        )
        print(
            "  Or, if none need the engineer's look, record why so it shows on the review page: "
            'spec propose --none --why "<reason>"'
        )
        return 1
    out = Path(args.out) if args.out else page.default_path(spec.root)
    page.write(data, out, out.parent / "reviews")
    awaiting = len(data["awaiting"]["decisions"]) + len(data["awaiting"]["alterations"])
    print(f"wrote {out}")
    print(f"  open it: file://{out.resolve()}")
    compared = data["meta"]["compared"]
    if compared:  # the newer side with the commit it stands on, so the base can't be mistaken for it
        head = data["meta"]["revision"]
        newer = compared["newer"] + (
            f" (HEAD {vcs.backend(spec.repo_root()).short(spec.repo_root(), head)})"
            if head and compared["newer"] == "working tree"
            else ""
        )
        print(f"  compared {newer} against {compared['text']}")
        if compared.get("why"):
            print(f"  {compared['why']}")
    else:
        print("  compared against nothing: no base was found. Name one with --against")
    print(
        f"  {awaiting} awaiting a decision, {len(data['changes'][0]['items']) if data['changes'] else 0} items changed, "
        f"{len(data['captured'])} intent records captured, {len(data['proposals'])} proposed for locking"
    )
    return 0


def _altered_without_proposals(spec) -> int:
    """How many durable items (needs, requirements, verification items) the open change added or modified, when it
    has neither active proposals nor a recorded opt-out (CLI-38)."""
    c = changes.current(spec)
    if c is None or changes.active_proposals(c):
        return 0
    np = c.data.get("no_proposals")
    if isinstance(np, dict) and str(np.get("why") or "").strip():
        return 0
    kinds = ("need", "system", "constraint", "requirement", "vi")
    return len(
        {
            e["id"]
            for e in c.data.get("entries") or []
            if e.get("op") in ("add", "modify") and e.get("id") in spec.items and spec.items[e["id"]].kind in kinds
        }
    )


def cmd_feedback(args) -> int:
    """CLI-23, CLI-27: apply the block a review page copied, in its person's name; answer each comment."""
    spec = _load(args)
    try:
        if args.action == "apply":
            text = Path(args.file).read_text() if args.file else sys.stdin.read()
            report = feedback.apply(spec, feedback.parse(text))
            for label, ids in (
                ("locked", report.locked),
                ("unlocked", report.unlocked),
                ("passed", report.passed),
                ("kept", report.kept),
                ("resolved", report.resolved),
                ("removed intent on", report.removed_intent),
            ):
                if ids:
                    print(f"{label}: {', '.join(ids)}")
            if report.to_answer:
                print(f'to answer, with `spec feedback respond F<n> "..."`: {", ".join(report.to_answer)}')
            if report.already:
                print(f"already on record, skipped: {', '.join(report.already)}")
            for r in report.refused:
                print(f"not applied: {r}")
            if not any(vars(report).values()):
                print("reviewed, with nothing to add; recorded as their latest review")
        elif args.action == "respond":
            if len(args.rest) < 2:
                print('spec feedback respond: give the item and your response, as in `spec feedback respond F2 "..."`')
                return 1
            f = feedback.respond(spec, args.rest[0], " ".join(args.rest[1:]))
            print(f"responded to {f['n']}")
        else:
            waiting = feedback.unanswered(spec)
            for _, f in waiting:
                print(f"{f['n']} [{f.get('kind')}] {f.get('id') or f.get('decision') or 'general'}: {f.get('comment')}")
            print(f"{len(waiting)} waiting for a response" if waiting else "every feedback item has a response")
    except (feedback.FeedbackError, changes.ChangeError, edit.EditError) as e:
        print(f"spec feedback: {e}")
        return 1
    render.write_views(model.load(spec.root))
    return 0


def cmd_migrate(args) -> int:
    """CLI-28: the mechanical part of moving a spec to intent records and locks (DR-63)."""
    spec = _load(args)
    try:
        report = migrate.run(spec, changes.current(spec), dry_run=args.dry_run)
    except (migrate.MigrateError, changes.ChangeError) as e:
        print(f"spec migrate: {e}")
        return 1
    verb = "would" if args.dry_run else "did"
    print(f"spec migrate {'(dry run) ' if args.dry_run else ''}{verb}:")
    print(
        f"  carry {len(report['carried'])} locks over items this change only reworded"
        + (f": {', '.join(report['carried'])}" if report["carried"] else "")
    )
    print(f"  move {report['locks']} locks to locks.yaml, removing the words of {report['words_removed']}")
    print(f"  take verbatim words out of {report['scrubbed']} logged values and answers in the change records")
    print(f"  remove {len(report['legacy_records'])} hand-written change records from before records were YAML")
    print(f"  set spec_version 2; flow-down: {report['flow_down']}")
    if not args.dry_run:
        render.write_views(model.load(spec.root))
    return 0


def _repo_root(start: Path) -> Path:
    try:
        return vcs.backend(start).root(start)
    except vcs.VersionControlError:
        return start


def cmd_init(args) -> int:
    repo = (Path(args.repo) if args.repo else _repo_root(Path.cwd())).resolve()
    harnesses = args.harness or init.installed_harnesses(repo) or ["claude-code"]  # a re-run refreshes them all
    try:
        steps = init.run(repo, harnesses, check_only=args.check, instructions=not args.no_instructions)
    except init.InitError as e:
        print(f"spec init: {e}")
        return 1
    if args.check:
        stale = [s for s in steps if s.status == "differs"]
        for s in stale:
            print(f"  {s.path}: {s.note}")
        print(
            "spec init --check: "
            + (f"{len(stale)} files differ; run `spec init` to refresh them" if stale else "up to date")
        )
        return 1 if stale else 0
    print(f"spec init: {repo}")
    for s in steps:
        print(f"  {s.status:<9} {s.path}" + (f"  ({s.note})" if s.note else ""))
    print("\nCommit the files it wrote in the repository. The links in your home folder are this machine's.")
    if not people.is_set(repo):  # DR-56: intent and locks name a person, who may not be version control's user
        who, source = people.person(repo)
        print(
            f"Intent and locks will be recorded as {who} (from {source}). If that isn't you, set it once on this "
            f'machine: `git config --global {people.SETTING} "Name <email>"`.'
        )
    if steps[0].status == "created":
        print("Next, ask your agent to onboard the project. The syseng skill tells it how.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="spec", description="Systems-engineering spec toolkit", allow_abbrev=False)
    parser.add_argument("--version", action="version", version=f"syseng toolkit {version.about()}")
    parser.add_argument("--spec", help="spec directory (default: find spec/ from here upward)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="report everything unfinished in the spec")
    p.add_argument(
        "--merge",
        action="store_true",
        help="also list the alterations awaiting the engineer's answer (preparing a merge); never fails "
        "because of them",
    )
    p.add_argument("--todo", action="store_true", help="also list to-dos")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("render", help="write the review page, removing Markdown views from earlier versions")
    p.set_defaults(fn=cmd_render)
    p = sub.add_parser(
        "show",
        help="show one item with its trace, level of intent, locks and the constraints that cover it, "
        "or one system element with its items",
    )
    p.add_argument("id")
    p.add_argument(
        "--constraints",
        action="store_true",
        help="only the constraints that cover the item or element, each in full, the root's included",
    )
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("lock", aliases=["approve"], help="record a person's lock on items (alias: approve)")
    p.add_argument("ids", nargs="+", help="IDs, or ranges like NEED-1..NEED-12")
    p.add_argument("--words", help="a summary of what the person said, never their exact words")
    p.add_argument(
        "--via", default="terminal", choices=["terminal", "chat", "menu", "page"], help="how the person gave it"
    )
    p.add_argument(
        "--by",
        help=f"who locked it, as Name <email> (default: `git config {people.SETTING}`, then "
        f"${people.ENV}, then version control's user)",
    )
    p.add_argument("--note", help="anything else about how it was given, such as a pasted reply they confirmed")
    p.set_defaults(fn=cmd_approve)
    p = sub.add_parser(
        "propose", help="recommend items for the engineer to lock, saying why; or record --none; or withdraw"
    )
    p.add_argument("ids", nargs="*", help="IDs, or ranges like CHECK-3..CHECK-5 (omit with --none)")
    p.add_argument("--why", help="why these deserve the engineer's attention (or why none, with --none)")
    p.add_argument(
        "--none", action="store_true", help="record that this change has nothing to propose for locking, with --why"
    )
    p.add_argument(
        "--withdraw",
        action="store_true",
        help="withdraw the waiting proposals to lock these items, from whichever change made them; "
        "one on the trunk needs --reason",
    )
    p.add_argument("--reason", help="why the proposal is withdrawn, for one on the trunk")
    p.set_defaults(fn=cmd_propose)
    p = sub.add_parser("change", help="open, close or show the change record edits are logged in")
    p.add_argument(
        "action",
        choices=["start", "close", "show", "discard"],
        help="discard throws away the open change when it isn't on the trunk yet",
    )
    p.add_argument("request", nargs="?", help="start: what the engineer asked for, summarized")
    p.add_argument("--mode", choices=list(changes.MODES), help="default: code-first")
    p.add_argument("--target", help="implementation the change targets (default: the primary one)")
    p.add_argument("--slug", help="a few words for the file name")
    p.add_argument("--full", action="store_true", help="show: print the whole record as text")
    p.add_argument(
        "--id",
        help="close: the open change to close, by its ID or the start of it, when more than one is "
        "open (as after merging two branches that each opened one)",
    )
    p.set_defaults(fn=cmd_change)
    p = sub.add_parser(
        "edit",
        help="change the spec with a YAML batch on stdin (see `spec edit --help`)",
        description=edit.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--dry-run", action="store_true", help="show context and validate, but write nothing")
    p.add_argument("--file", help="read the batch from a file instead of stdin")
    p.add_argument(
        "--retry", action="store_true", help="send again the last batch that needed acknowledgments or had errors"
    )
    p.add_argument("--ack", action="append", metavar="ID=NOTE", help="acknowledge an affected item; repeat for each")
    p.set_defaults(fn=cmd_edit)
    p = sub.add_parser("status", help="what's open, what awaits the engineer, and the check summary")
    p.set_defaults(fn=cmd_status)
    p = sub.add_parser("decide", help="add an open decision (YAML on stdin: question, importance, involves, options)")
    p.add_argument("--file", help="read the decision from a file instead of stdin")
    p.add_argument(
        "--replace",
        metavar="D<n>",
        help="rewrite this open decision in place (<change>/D<n> names one of another change); one of an "
        "earlier change already on the trunk is withdrawn and replaced by a new decision in the open "
        "change",
    )
    p.add_argument(
        "--withdraw",
        metavar="D<n>",
        help="withdraw this open decision; one not on the trunk yet is removed, one on the trunk is kept "
        "as withdrawn and needs --reason",
    )
    p.add_argument("--reason", help="why the decision is withdrawn, for one on the trunk")
    p.add_argument("--dry-run", action="store_true", help="check the decision without recording it")
    p.set_defaults(fn=cmd_decide)
    p = sub.add_parser("resolve", help="record the engineer's choice on open decisions")
    p.add_argument("ids", nargs="+", help="D<n> in the open change, or <change>/D<n>, such as round-63/D1")
    p.add_argument("--words", required=True, help="the engineer's words, as evidence")
    p.add_argument("--option", type=int, help="the option number chosen (default: the recommended one)")
    p.set_defaults(fn=cmd_resolve)
    p = sub.add_parser("schema", help="each type of node, and the fields it can have")
    p.add_argument("--json", action="store_true", help="as JSON Schema")
    p.set_defaults(fn=cmd_schema)
    p = sub.add_parser(
        "results",
        help="take in test results from pipeline steps, and report verification status",
        description=results.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    steps = p.add_subparsers(dest="action", required=True)
    q = steps.add_parser("add", help="record one step's results; run again for each later step")
    q.add_argument("files", nargs="*", help="the step's report files")
    q.add_argument("--step", required=True, help="the pipeline step's name, such as unit or infra")
    q.add_argument("--format", default="junit", help=f"the reports' format: {', '.join(readers.names())}")
    q.add_argument("--implementation", help="default: the primary implementation")
    q.add_argument("--revision", help="the revision tested; default: version control's current one")
    q.add_argument(
        "--id", help="for a step with no report, or a verdict: the test's identifier, or a verification item's ID"
    )
    q.add_argument("--outcome", choices=("pass", "fail"), help="the outcome for --id")
    q.add_argument("--ran-at", help="when the tests ran, as an ISO date and time; default: now")
    q.add_argument("--results-dir", help="where results are kept; default .syseng/results")
    q.set_defaults(fn=cmd_results)
    q = steps.add_parser("status", help="each implementation's health; fails when a verification item is failing")
    q.add_argument("--all", action="store_true", help="list every verification item")
    q.add_argument("--full-trace", action="store_true", help="show everything above a failing item's requirements")
    q.add_argument("--json", action="store_true")
    q.add_argument("--results-dir", help="where results are kept; default .syseng/results")
    q.set_defaults(fn=cmd_results)
    p = sub.add_parser(
        "issue",
        help="report a problem with the toolkit as an issue, with the engineer's consent",
        description=issue.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("file", nargs="?", help="the report, written from `spec issue --template`")
    p.add_argument("--title", help="a short title, free of anything specific to the project")
    p.add_argument("--template", action="store_true", help="print the report's template")
    p.add_argument(
        "--send", metavar="CODE", help="send it, with the code the preview gave; only after the engineer agreed"
    )
    p.set_defaults(fn=cmd_issue)
    p = sub.add_parser(
        "diff",
        help="what changed in the spec between two versions (default: HEAD to the working tree)",
        description=diff.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("older", nargs="?", help="a branch (compared at its merge base), tag or commit; default HEAD")
    p.add_argument("newer", nargs="?", help="a branch, tag or commit; default the working tree")
    p.add_argument("--since-review", action="store_true", help="compare against your last review instead")
    p.add_argument("--format", choices=["text", "yaml"], default="text")
    p.set_defaults(fn=cmd_diff)
    p = sub.add_parser(
        "review",
        help="generate the review page (or print one of its sections)",
        description=pagedata.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--against",
        action="append",
        metavar="REV",
        help="compare against this branch, tag or commit, in place of the trunk; repeat to offer more",
    )
    p.add_argument("--person", help="who the page is for, as Name <email> (default: the person this machine records)")
    p.add_argument("--out", help="where to write the page (default: .syseng/review.html)")
    p.add_argument("--results-dir", help="where test results are kept; default .syseng/results")
    p.add_argument("--section", choices=list(pagedata.SECTIONS), help="print this section instead of writing the page")
    p.add_argument("--format", choices=["text", "yaml"], default="text")
    p.set_defaults(fn=cmd_review)
    p = sub.add_parser(
        "feedback",
        help="apply a review page's feedback block (stdin or --file), or answer it",
        description=feedback.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("action", choices=["apply", "respond", "list"])
    p.add_argument("rest", nargs="*", help="respond: the item (F<n>) and your response")
    p.add_argument("--file", help="apply: read the block from a file instead of stdin")
    p.set_defaults(fn=cmd_feedback)
    p = sub.add_parser(
        "migrate",
        help="move the spec to the current format (intent records and locks)",
        description=migrate.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--dry-run", action="store_true", help="report what it would do; write nothing")
    p.set_defaults(fn=cmd_migrate)
    p = sub.add_parser(
        "init",
        help="set up a repository: spec skeleton, skill and harness glue",
        description=init.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--harness",
        action="append",
        choices=[*init.HARNESSES, init.NO_HARNESS],
        help="agent harness to set up for; repeat for several (default: the ones already set up, else claude-code)",
    )
    p.add_argument("--repo", help="repository to set up (default: the one containing the current directory)")
    p.add_argument("--check", action="store_true", help="report files that differ from a fresh setup; write nothing")
    p.add_argument(
        "--no-instructions",
        action="store_true",
        help="leave AGENTS.md and CLAUDE.md alone instead of adding the section that points sessions at the skill",
    )
    p.set_defaults(fn=cmd_init)
    return parser


def commands() -> set[str]:
    sub = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    return set(sub.choices)


def _spec_named(argv) -> Path | None:
    """The spec a command line is about, whatever else it says: --spec, setup's --repo, or the one found from here."""
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--spec")
    parser.add_argument("--repo")
    args, rest = parser.parse_known_args(argv)
    repo = args.repo or (_repo_root(Path.cwd()) if "init" in rest[:1] else None)
    root = args.spec or (Path(repo) / "spec" if repo else model.find_spec_root(Path.cwd()))
    return Path(root) if root and (Path(root) / "toolkit.yaml").exists() else None


def main(argv=None) -> int:
    where = _spec_named(argv)
    finished = False
    if where:  # before anything else: an option this toolkit doesn't know may be one a newer one suggested (CLI-46)
        version.guard(where)
        try:
            finished = store.finish(where)  # CLI-44
            if finished:
                print("spec: finished writing an edit that was stopped halfway.", file=sys.stderr)
        except store.StoreError as e:
            sys.exit(f"spec: {e}")
    before = store.read_all(where) if where else {}
    args = build_parser().parse_args(argv)
    try:
        code = args.fn(args)
        where = _spec_named(argv)  # setup may just have made it
        if where and (finished or store.read_all(where) != before):
            version.record(where)
        return code
    except (vcs.VersionControlError, moves.MoveError, store.StoreError) as e:
        print(f"spec: {e}")
        return 1
    except BrokenPipeError:  # the reader went away, as with `spec show X | head`: not an error
        import os

        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
