"""Moving items and elements to another element, with everything a person gave kept as it was recorded."""

import hashlib
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from syseng import (
    changes,
    check,
    cli,
    diff,
    edit,
    feedback,
    levels,
    model,
    moves,
    page,
    pagedata,
    records,
    results,
    review,
    store,
    version,
    yamlio,
)

ADA = "Ada Lovelace <ada@example.com>"
OLDER = "111111111111"  # the fingerprint of an earlier wording


def _said(fingerprint, when="2026-10-01 10:00", **extra):
    return {
        "by": ADA,
        "when": when,
        "context": "Planning.",
        "said": "Wants stamps.",
        "basis": "stated",
        "fingerprint": fingerprint,
        **extra,
    }


@pytest.fixture
def tree(spec):
    """SYS with CORE and STAMP; CORE holds what's about to move. Locks and records are from before the move."""
    f = spec.files
    f["toolkit.yaml"].update(
        {"spec_version": 2, "flow_down": "enforced", "element_order": ["SYS", "CORE", "STAMP", "INK"]}
    )
    f["elements/SYS/needs.yaml"][0] = {
        "id": "NEED-1",
        "text": "The engineer needs widgets.",
        "basis": "derived",
        "why": "x",
    }
    f["elements/SYS/requirements.yaml"] = [
        {
            "id": "SYS-1",
            "kind": "system",
            "text": "The system shall make widgets.",
            "serves": ["NEED-1"],
            "basis": "derived",
            "why": "x",
        }
    ]
    f["elements/CORE/requirements.yaml"] = [
        {"id": "CORE-1", "text": "The core shall stamp each widget.", "traces_to": "SYS-1"},
        {
            "id": "CORE-2",
            "text": "The core shall box each widget.",
            "traces_to": "SYS-1",
            "basis": "derived",
            "why": "CORE-1 leaves ink wet.",
        },
    ]
    f["elements/CORE/verification.yaml"] = [
        {
            "id": "CORE-V1",
            "verifies": ["CORE-1"],
            "method": "test",
            "technique": "unit test",
            "description": "A made widget carries a stamp.",
            "tests": {"python": ["tests/test_core.py::test_stamp"]},
        }
    ]
    f["elements/CORE/decisions.yaml"] = [
        {
            "id": "DR-1",
            "title": "Stamps",
            "decided_by": "agent",
            "elements": ["CORE"],
            "requirements": ["CORE-1"],
            "context": "c",
            "decision": "d",
            "consequences": "Covers CORE-1..CORE-2.",
            "basis": "derived",
        },
        {
            "id": "DR-2",
            "title": "Boxes",
            "decided_by": "agent",
            "elements": ["SYS", "CORE"],
            "requirements": "CORE-1, CORE-2",
            "context": "c",
            "decision": "d",
            "basis": "derived",
        },
    ]
    f["elements/SYS/decisions.yaml"] = [f["elements/CORE/decisions.yaml"].pop()]
    f["elements/STAMP/element.yaml"] = {
        "id": "STAMP",
        "title": "Stamp",
        "parent": "SYS",
        "depends_on": [],
        "purpose": "Stamps.",
    }
    f["elements/INK/element.yaml"] = {
        "id": "INK",
        "title": "Ink",
        "parent": "CORE",
        "depends_on": [],
        "purpose": "Inks.",
    }
    f["elements/INK/requirements.yaml"] = [
        {
            "id": "INK-1",
            "text": "The ink shall dry.",
            "traces_to": "CORE-1",
            "basis": "derived",
            "why": "wet ink smears.",
        }
    ]
    f["locks.yaml"] = f.pop("approvals.yaml")
    spec.write()
    s = spec.load()
    now = review.current_fingerprint(s, "CORE-1")
    f["elements/CORE/requirements.yaml"][0]["intent"] = [_said(OLDER), _said(now, "2026-10-02 10:00")]
    f["locks.yaml"] = [
        {
            "id": "CORE-1",
            "fingerprint": now,
            "locked_at": "2026-10-03T10:00-07:00",
            "by": ADA,
            "via": "page",
            "batch": 1,
        },
        {
            "id": "CORE-V1",
            "fingerprint": review.current_fingerprint(s, "CORE-V1"),
            "locked_at": "2026-10-03T10:00-07:00",
            "by": ADA,
            "via": "page",
            "batch": 1,
        },
    ]
    spec.write()
    changes.start(spec.load(), "Tidy the tree", None, None, "tidy")
    return spec


def _move(what, to="STAMP", **extra):
    return {"move": what, "to": to, "reason": "stamping has an element of its own", **extra}


def _files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _log(tree):
    return changes.current(tree.load()).data["entries"]


# ---------------------------------------------------------------- IDs and links
def test_a_moved_item_takes_a_new_id_and_its_old_one_points_to_it(tree, capsys):
    yamlio.write(tree.root / "retired.yaml", [{"element": "STAMP", "ids": ["STAMP-1"], "note": "gone"}])
    result = edit.run(tree.root, [_move(["CORE-1", "CORE-V1", "INK"])])
    assert result.applied and result.ids == ["STAMP-2", "STAMP-V1", "INK"]
    s = tree.load()
    assert s.now("CORE-1") == "STAMP-2" and s.known_as("STAMP-2") == ["CORE-1", "STAMP-2"]
    assert "CORE-1" in s.retired_ids() and s.items["STAMP-2"].element == "STAMP"
    assert cli.main(["--spec", str(tree.root), "show", "CORE-1"]) == 0
    out = capsys.readouterr().out
    assert "CORE-1 moved to STAMP-2" in out and "The core shall stamp each widget." in out
    assert "via page, as CORE-1" in out


def test_every_link_follows_a_moved_item(tree):
    edit.run(tree.root, [_move(["CORE-1", "INK"])])  # INK-1 refines CORE-1, so INK goes along
    s = tree.load()
    assert s.items["CORE-V1"].data["verifies"] == ["STAMP-1"]
    assert s.items["INK-1"].data["traces_to"] == "STAMP-1" and s.elements["INK"].parent == "STAMP"
    assert s.items["DR-1"].data["requirements"] == ["STAMP-1"]
    assert s.items["DR-2"].data["requirements"] == "STAMP-1, CORE-2"
    assert tree.codes() == []
    assert [(e["op"], e.get("from"), e["id"]) for e in _log(tree)] == [
        ("move", "CORE-1", "STAMP-1"),
        ("move", None, "INK"),
    ]


def test_moved_requirements_refine_what_traces_to_names(tree):
    edit.run(
        tree.root,
        [
            {
                "add": "requirement",
                "element": "STAMP",
                "text": "The stamp shall mark things.",
                "traces_to": "SYS-1",
                "basis": "derived",
                "why": "w",
                "reason": "r",
            },
            {"add": "element", "id": "DIE", "title": "Die", "parent": "STAMP", "purpose": "Cuts.", "reason": "r"},
        ],
    )
    refused = edit.run(tree.root, [_move("CORE-2", "DIE")])  # SYS-1 isn't STAMP's
    assert not refused.applied and [f.code for f in refused.errors] == ["T005"]
    assert edit.run(tree.root, [_move("CORE-2", "DIE", traces_to="STAMP-1")]).applied
    assert tree.load().items["DIE-1"].data["traces_to"] == "STAMP-1"
    assert _log(tree)[-1]["before"] == {"traces_to": "SYS-1"} and _log(tree)[-1]["after"] == {"traces_to": "STAMP-1"}
    with pytest.raises(edit.EditError, match="this moves none"):
        edit.run(tree.root, [_move("CORE-V1", traces_to="SYS-1")])


def test_a_range_in_a_link_field_is_refused_rather_than_guessed(tree):
    tree.files["elements/SYS/decisions.yaml"][0]["requirements"] = "CORE-1 to CORE-2"
    tree.write()
    with pytest.raises(moves.MoveError, match="DR-2 names CORE-2 inside a range"):
        edit.run(tree.root, [_move("CORE-2")])
    tree.files["elements/SYS/decisions.yaml"][0]["requirements"] = ["CORE-1..CORE-2"]
    tree.write()
    with pytest.raises(moves.MoveError, match="DR-2 names CORE-2 inside a range"):
        edit.run(tree.root, [_move("CORE-2")])
    for nothing in ([], "CORE-2..CORE-1"):
        with pytest.raises((moves.MoveError, edit.EditError), match="moves nothing|runs backwards"):
            edit.run(tree.root, [_move(nothing)])
    assert {"CORE-1", "CORE-2"} <= set(tree.load().items)


def test_moving_a_constraint_changes_what_it_covers(tree, tmp_path):
    rule = {
        "add": "constraint",
        "element": "SYS",
        "text": "Each stamp shall be round.",
        "basis": "derived",
        "why": "w",
        "serves": ["NEED-1"],
        "reason": "r",
    }
    edit.run(tree.root, [rule])
    assert cli.main(["--spec", str(tree.root), "lock", "SYS-2", "--by", ADA]) == 0
    old, locks = (
        model.load(shutil.copytree(tree.root, tmp_path / "before" / "spec")),
        (tree.root / "locks.yaml").read_bytes(),
    )
    change = changes.current(tree.load())
    change.data["mode"] = "spec-first"
    change.save()
    with pytest.raises(edit.EditError, match="waits for them.*`conflict: D<n>`.$"):  # and nothing a move can't take
        edit.run(tree.root, [_move("SYS-2")])
    change.data["mode"] = "code-first"
    change.save()
    asked = edit.run(tree.root, [_move("SYS-2")])
    assert (
        not asked.applied
        and "It covered SYS and everything under it, and would cover STAMP and" in asked.needs_acks["SYS-2"]
    )
    assert edit.run(tree.root, {"edits": [_move("SYS-2")], "acks": {"SYS-2": "only stamps are round"}}).applied
    s = tree.load()
    assert (s.items["STAMP-1"].kind, s.items["STAMP-1"].data["serves"]) == ("constraint", ["NEED-1"])
    assert (tree.root / "locks.yaml").read_bytes() == locks and "changed since it was locked" in review.describe(
        s, "STAMP-1"
    )
    assert (_log(tree)[-1]["before"], _log(tree)[-1]["after"]) == ({"element": "SYS"}, {"element": "STAMP"})
    shown = diff.compare(old, s, diff.Version("a", None), diff.Version("b", None)).items
    assert [(d.id, d.classes) for d in shown] == [("STAMP-1", ["moved", "meaning"])]
    with pytest.raises(edit.EditError, match="refines nothing"):
        edit.run(tree.root, [_move("STAMP-1", "INK", traces_to="CORE-1")])
    back = edit.run(tree.root, {"edits": [_move("STAMP-1", "SYS")], "acks": {"STAMP-1": "every stamp after all"}})
    assert back.ids == ["SYS-3"] and tree.codes() == []
    assert levels.level_of(tree.load(), "SYS-3").level == levels.EXPLICIT  # it covers what the person locked again


def test_moving_a_constraint_and_editing_it_each_answer_for_themselves(tree, tmp_path):
    rule = {
        "add": "constraint",
        "element": "SYS",
        "text": "Each stamp shall be round.",
        "basis": "derived",
        "why": "w",
        "reason": "r",
    }
    edit.run(tree.root, [rule])
    assert cli.main(["--spec", str(tree.root), "lock", "SYS-2", "--by", ADA]) == 0
    old = model.load(shutil.copytree(tree.root, tmp_path / "before" / "spec"))
    batch = [_move("SYS-2"), _move("STAMP-1", "INK"), {"modify": "INK-2", "set": {"why": "it rolls."}, "reason": "r"}]
    asked = edit.run(tree.root, batch).needs_acks["SYS-2"]
    assert asked.count("would cover") == 1 and "would cover INK and" in asked
    assert edit.run(tree.root, {"edits": batch, "acks": {"SYS-2": "only ink is round"}}).applied
    log = _log(tree)[-3:]
    assert [e.get("before") for e in log[:2]] == [{"element": "SYS"}, {"element": "STAMP"}]
    assert ["raised" in e for e in log] == [True, True, False]
    reworded = {
        "modify": "SYS-2",
        "set": {"text": "Every stamp shall be round.", "serves": ["NEED-1"]},
        "rewording": True,
        "reason": "r",
    }
    after = shutil.copytree(old.root, tmp_path / "after" / "spec")
    assert edit.run(after, {"edits": [reworded], "acks": {"SYS-2": "same rule"}}).applied
    was = diff.compare(old, model.load(after), diff.Version("a", None), diff.Version("b", None)).items
    assert [(d.classes, d.flags) for d in was] == [(["moved", "reworded"], [])]


def test_a_constraint_covers_the_same_when_its_element_moves(tree):
    rule = {
        "add": "constraint",
        "element": "INK",
        "text": "Ink shall be blue.",
        "basis": "derived",
        "why": "w",
        "reason": "r",
    }
    on_ink, on_root = edit.run(tree.root, [rule, {**rule, "element": "SYS"}]).ids
    s = tree.load()
    assert review.current_fingerprint(s, on_ink) != review.current_fingerprint(s, on_root)
    assert (
        review.current_fingerprint(s, on_root) == hashlib.sha256(b"text: Ink shall be blue.").hexdigest()[:12]
    )  # as ever
    on_stamp, on_core = edit.run(tree.root, [{**rule, "element": "STAMP"}, {**rule, "element": "CORE"}]).ids
    assert len({review.current_fingerprint(tree.load(), i) for i in (on_ink, on_root, on_stamp, on_core)}) == 4
    moved = edit.run(tree.root, [_move(["CORE-1", "INK"])])
    assert moved.applied
    told = [line.strip() for line in moved.context if "covered by" in line]  # by the move of CORE-1, then of INK
    assert (
        told
        == [f"no longer covered by {on_core}: Ink shall be blue.", f"now covered by {on_stamp}: Ink shall be blue."] * 2
    )
    assert review.current_fingerprint(tree.load(), on_ink) == review.current_fingerprint(s, on_ink)


def test_a_decision_record_is_refiled_under_its_own_id(tree):
    assert edit.run(tree.root, [_move("DR-1")]).applied
    s = tree.load()
    assert s.items["DR-1"].element == "STAMP" and s.items["DR-1"].data["elements"] == ["STAMP"] and tree.codes() == []


def test_what_cannot_move_is_refused(tree):
    for what, to, why in (
        ("NEED-1", "STAMP", "a need lives in"),
        ("SYS-1", "STAMP", "a system requirement lives in"),
        ("CORE-1", "SYS", "a requirement lives in"),
        ("CORE-1", "CORE", "already in CORE"),
        ("INK", "CORE", "already part of CORE"),
        ("SYS", "CORE", "it's the root"),
        ("CORE-9", "STAMP", "no such item"),
        ("CORE-1", "GHOST", "unknown system element GHOST"),
        ("CORE-1..CORE-3", "STAMP", "CORE-3: no such item"),
    ):
        with pytest.raises(edit.EditError, match=why):
            edit.run(tree.root, [_move(what, to)])
    looped = edit.run(tree.root, {"edits": [_move("CORE", "INK")], "acks": {"INK": "n", "CORE": "n"}})
    assert not looped.applied and "S005" in [f.code for f in looped.errors]
    with pytest.raises(edit.EditError, match="with `- move: INK`"):  # one way to change a parent
        edit.run(tree.root, [{"modify": "INK", "set": {"parent": "STAMP"}, "reason": "r"}])
    edit.run(tree.root, [_move(["CORE-1", "INK"])])
    with pytest.raises(edit.EditError, match=r"CORE-1: no such item \(it moved to STAMP-1\)"):
        edit.run(tree.root, [_move("CORE-1")])


# ---------------------------------------------------------------- what a person gave
def test_intent_records_and_locks_stay_exactly_as_recorded(tree):
    recs, locks = tree.load().items["CORE-1"].data["intent"], (tree.root / "locks.yaml").read_bytes()
    edit.run(tree.root, [_move(["CORE-1", "INK", "CORE-V1"])])
    s = tree.load()
    assert s.items["STAMP-1"].data["intent"] == recs and recs[0]["fingerprint"] == OLDER
    assert (tree.root / "locks.yaml").read_bytes() == locks
    entries = _log(tree)
    edit.run(tree.root, [_move("CORE-2")])
    assert _log(tree)[: len(entries)] == entries  # earlier entries keep the IDs they were logged with
    for iid in ("STAMP-1", "STAMP-V1"):
        assert levels.level_of(s, iid).level == levels.EXPLICIT and not levels.level_of(s, iid).changed
    assert review.unanswered(s) == [] and tree.codes() == []


def test_every_kind_of_node_keeps_its_records_in_a_move(tree):
    said = [_said(OLDER, said="Wants it so.")]
    tree.files["elements/CORE/verification.yaml"][0]["intent"] = said
    tree.files["elements/CORE/decisions.yaml"][0]["intent"] = said
    tree.files["elements/INK/element.yaml"]["intent"] = said
    tree.write()
    batch = [_move(["CORE-1", "CORE-V1", "DR-1", "INK"])]
    assert edit.run(tree.root, {"edits": batch, "acks": {"INK": "only its parent changes"}}).applied
    s = tree.load()
    assert (
        s.items["STAMP-V1"].data["intent"] == s.items["DR-1"].data["intent"] == s.elements["INK"].data["intent"] == said
    )
    for iid in ("STAMP-V1", "DR-1", "INK"):  # and none of them can be given another author
        with pytest.raises(edit.EditError, match="of one of them, once"):
            edit.run(
                tree.root,
                [{"modify": iid, "set": {"intent": [{**said[0], "by": "Bo <bo@example.com>"}]}, "reason": "r"}],
            )


def test_a_lock_on_what_verifies_a_moved_requirement_still_holds(tree):
    tree.files["elements/CORE/verification.yaml"][0]["verifies"] = ["CORE-2", "CORE-1"]
    tree.write()
    both = review.current_fingerprint(tree.load(), "CORE-V1")
    edit.run(tree.root, [_move(["CORE-1", "INK"])])
    assert tree.load().items["CORE-V1"].data["verifies"] == ["CORE-2", "STAMP-1"]
    assert review.current_fingerprint(tree.load(), "CORE-V1") == both
    (tree.root / "elements/STAMP/requirements.yaml").unlink()
    tree.files["elements/CORE/verification.yaml"][0]["verifies"] = ["CORE-1"]
    tree.write()
    before = review.current_fingerprint(tree.load(), "CORE-V1")
    edit.run(tree.root, [_move(["CORE-1", "INK"])])
    edit.run(tree.root, [_move(["STAMP-1", "INK"], "CORE")])  # and back again, under a third ID
    s = tree.load()
    assert s.items["CORE-V1"].data["verifies"] == ["CORE-3"] and s.known_as("CORE-3") == ["CORE-1", "STAMP-1", "CORE-3"]
    assert review.current_fingerprint(s, "CORE-V1") == before
    assert (
        levels.level_of(s, "CORE-V1").level == levels.EXPLICIT and levels.level_of(s, "CORE-3").level == levels.EXPLICIT
    )


def test_moving_and_rewording_in_one_batch_still_answers_for_the_rewording(tree):
    for batch in (
        [_move(["CORE-1", "INK"]), {"modify": "STAMP-1", "set": {"text": "The stamp shall mark it."}, "reason": "r"}],
        [{"modify": "CORE-1", "set": {"text": "The stamp shall mark it."}, "reason": "r"}, _move(["CORE-1", "INK"])],
    ):
        assert "CORE-1" in edit.run(tree.root, batch, dry_run=True).needs_acks
    reworded = [{**batch[0], "rewording": True}, batch[1]]
    assert edit.run(
        shutil.copytree(tree.root, tree.root.parent / "again"),
        {"edits": reworded, "acks": {i: "n" for i in ("CORE-1", "CORE-V1", "INK-1", "DR-1", "DR-2")}},
    ).applied
    assert "C001" not in [f.code for f in check.check(model.load(tree.root.parent / "again"))]
    acks = {i: "n" for i in edit.run(tree.root, batch).needs_acks}
    assert edit.run(tree.root, {"edits": batch, "acks": acks}).applied
    assert [a["id"] for _, a in review.unanswered(tree.load())] == ["STAMP-1"]
    assert "C001" in tree.codes()


def test_a_question_still_open_about_an_item_follows_it(tree):
    ask = {
        "edits": [{"modify": "CORE-1", "set": {"text": "The core shall stamp each widget twice."}, "reason": "r"}],
        "acks": {"CORE-1": "n", "CORE-V1": "n", "INK-1": "n", "DR-1": "n", "DR-2": "n"},
    }
    assert edit.run(tree.root, ask).applied
    changes.add_decision(
        changes.current(tree.load()),
        {
            "kind": "conflict",
            "question": "Twice?",
            "importance": "i",
            "involves": ["CORE-1"],
            "options": [
                {"label": "Keep", "recommended": True, "keeps": ["CORE-1"]},
                {"label": "Back", "rolls_back": ["CORE-1"]},
            ],
        },
    )
    changes.add_proposal(changes.current(tree.load()), ["CORE-1"], "w")
    edit.run(tree.root, [_move(["CORE-1", "INK"])])
    s = tree.load()
    c = changes.current(s)
    assert [a["id"] for _, a in review.unanswered(s)] == ["STAMP-1"] and "C001" not in tree.codes()
    assert changes.proposed(s, c.data["proposals"][0]) == ["STAMP-1"]
    assert "CORE-1, now STAMP-1 (" in changes.view(s, c)
    changes.withdraw_proposals(s, c, ["STAMP-1"], "")
    assert not changes.current(tree.load()).data.get("proposals")


def test_a_moved_locked_element_is_raised_like_any_change_to_it(tree):
    s = tree.load()
    yamlio.write(
        tree.root / "locks.yaml",
        [
            *s.approvals,
            {
                "id": "INK",
                "fingerprint": review.current_fingerprint(s, "INK"),
                "locked_at": "2026-10-03T10:00-07:00",
                "by": ADA,
                "via": "page",
            },
        ],
    )
    batch = {"edits": [_move(["CORE-1", "INK"])], "acks": {"INK": "n"}}
    c = changes.current(tree.load())
    c.data["mode"] = "spec-first"
    c.save()
    with pytest.raises(edit.EditError, match="INK .*a person locked"):
        edit.run(tree.root, batch)
    c.data["mode"] = "code-first"
    c.save()
    assert edit.run(tree.root, batch).applied
    assert [a["id"] for _, a in review.unanswered(tree.load())] == ["INK"]


def test_no_edit_can_supply_who_said_something_when_or_about_which_wording(tree):
    recs = tree.load().items["CORE-1"].data["intent"]
    for forged in (
        {**recs[0], "fingerprint": recs[1]["fingerprint"]},
        {**recs[0], "when": "2026-12-01 10:00"},
        {**recs[0], "by": "Bo <bo@example.com>"},
        _said("222222222222"),
    ):
        with pytest.raises(edit.EditError, match="keeps, corrects or drops records the item has"):
            edit.run(tree.root, [{"modify": "CORE-1", "set": {"intent": [forged]}, "reason": "r"}])
    with pytest.raises(edit.EditError, match="`fingerprint` isn't a field"):
        edit.run(tree.root, [{"modify": "CORE-1", "intent": recs[0], "reason": "r"}])
    for more in ({"fingerprint": OLDER}, {"intent": {"basis": "stated", "context": "c", "said": "Move it."}}):
        with pytest.raises(edit.EditError, match=f"not {next(iter(more))}"):  # a move says nothing about the wording
            edit.run(tree.root, [_move("CORE-1", **more)])
    lower = {**recs[1], "basis": "guided"}
    tree.files["elements/CORE/requirements.yaml"][0]["intent"] = [recs[1], lower]
    tree.write()  # two records of one moment keep their own basis, in any order
    assert edit.run(tree.root, [{"modify": "CORE-1", "set": {"intent": [lower, recs[1]]}, "reason": "r"}]).applied
    for before, after in ((recs, [recs[1], {**recs[1], "said": "Wants no stamps."}]), ([lower], [recs[1]])):
        tree.files["elements/CORE/requirements.yaml"][0]["intent"] = before
        tree.write()
        with pytest.raises(edit.EditError, match="of one of them, once"):
            edit.run(tree.root, [{"modify": "CORE-1", "set": {"intent": after}, "reason": "r"}])
    tree.files["elements/CORE/requirements.yaml"][0]["intent"] = recs
    tree.files["locks.yaml"] = []
    tree.write()
    fixed = {**recs[0], "said": "Wants a stamp on each."}  # a person's correction keeps the record's own details
    for change in ({"set": {"intent": [fixed]}}, {"unset": ["intent"], "set": {"basis": "derived", "why": "w"}}):
        asked = edit.run(tree.root, [{"modify": "CORE-1", **change, "reason": "r"}])
        assert not asked.applied and f"drops or rewrites what {ADA} said about it" in asked.needs_acks["CORE-1"]
    assert edit.run(
        tree.root,
        {
            "edits": [{"modify": "CORE-1", "set": {"intent": [fixed]}, "reason": "r"}],
            "acks": {"CORE-1": "their correction"},
        },
    ).applied
    assert tree.load().items["CORE-1"].data["intent"] == [fixed]


# ---------------------------------------------------------------- what the agent is told
def test_a_move_lists_what_it_left_as_written(tree):
    repo = tree.root.parent
    (repo / "stamp.py").write_text('"""CORE-1: the stamp. CORE-10 is another."""\n')
    subprocess.run("git init -q && git add -A", shell=True, cwd=repo, check=True)
    left = edit.run(tree.root, [_move(["CORE-1", "INK"])], dry_run=True).leftovers
    assert [line.split(": ")[0] for line in left] == [
        "CORE-2 `why` names CORE-1, now STAMP-1",
        "DR-1 `consequences` names CORE-1, now STAMP-1",
        "CORE-V1 is filed under CORE, and is only about STAMP-1",
        "DR-1 is filed under CORE, and is only about STAMP-1",
        "stamp.py:1 names CORE-1, now STAMP-1",
    ]
    left = edit.run(tree.root, [_move(["CORE-1", "CORE-2", "INK"])], dry_run=True).leftovers
    assert "DR-2 `elements` lists CORE, and what it decided there is now STAMP-1, STAMP-2" in left


def test_an_item_whose_id_has_no_number_moves(tree):
    """Nothing makes an ID that someone chose end in a number."""
    tree.files["elements/CORE/requirements.yaml"].append(
        {
            "id": "CORE-DRY",
            "text": "The core shall dry each widget.",
            "traces_to": "SYS-1",
            "basis": "derived",
            "why": "wet widgets smear.",
        }
    )
    tree.files["elements/CORE/element.yaml"]["purpose"] = "Dries widgets, as CORE-DRY says."
    tree.files["elements/CORE/decisions.yaml"].append(
        {
            "id": "DR-9",
            "title": "Dry in air",
            "decided_by": "agent",
            "elements": ["CORE", "STAMP"],
            "context": "c",
            "decision": "d",
            "requirements": "CORE-DRY, CORE-2",
            "basis": "derived",
        }
    )
    tree.write()
    (tree.root.parent / "dry.py").write_text("# CORE-DRY\n# CORE-DRYER and CORE-DRY-2 are others\n")
    subprocess.run("git init -q && git add -A", shell=True, cwd=tree.root.parent, check=True)
    moved = edit.run(tree.root, [_move("CORE-DRY")])
    assert moved.applied and tree.load().items["STAMP-1"].data["text"] == "The core shall dry each widget."
    assert tree.load().items["DR-9"].data["requirements"] == "STAMP-1, CORE-2"  # a link in prose follows too
    assert [line.split(": ")[0] for line in moved.leftovers if "CORE-DRY" in line] == [
        "CORE `purpose` names CORE-DRY, now STAMP-1",
        "dry.py:1 names CORE-DRY, now STAMP-1",
    ]


def test_the_reply_to_a_move_prints_the_list(tree, capsys, monkeypatch):
    batch = tree.root.parent / "move.yaml"
    yamlio.write(batch, [_move(["CORE-1", "INK"])])
    assert cli.main(["--spec", str(tree.root), "edit", "--file", str(batch)]) == 0
    assert (
        "Left as written, for you to judge" in (out := capsys.readouterr().out) and "CORE-2 `why` names CORE-1" in out
    )
    assert tree.load().items["CORE-2"].data["why"] == "CORE-1 leaves ink wet."
    with pytest.raises(edit.EditError, match=r"modify CORE-1: no such item \(it moved to STAMP-1\)"):
        edit.run(tree.root, [{"modify": "CORE-1", "set": {"why": "w"}, "reason": "r"}])


def test_a_range_that_covers_a_moved_item_counts_as_naming_it():
    for text in (
        "LAB-20..LAB-23",
        "LAB-20..23",
        "LAB-20 to LAB-23",
        "LAB-20–LAB-23",
        "LAB-20 through LAB-22",
        "LAB-20-LAB-23",
    ):
        assert moves._named(text, "LAB-22"), text
    for text in ("LAB-220", "LAB-V22", "XLAB-22", "LAB-20..LAB-21", "LAB-V20..LAB-V23"):
        assert not moves._named(text, "LAB-22"), text


# ---------------------------------------------------------------- all or nothing
def _killed_after(tree, writes, call="replace"):
    """Runs a move in a process that a signal stops after its nth `call`: `replace` puts one file in place."""
    code = f"""
import os, signal
from pathlib import Path
from syseng import edit, store
module = store if {call!r} == "write_all" else store.shutil if {call!r} == "rmtree" else store.os
real, done = getattr(module, {call!r}), []
def stopping(a, *b, **k):
    if ".unfinished-edit" not in str(a) or {call!r} == "rmtree" and ".done." not in str(a):
        return real(a, *b, **k)
    if {call!r} == "rmtree":
        next(p for p in Path(a).rglob("*") if p.is_file()).unlink()
    else:
        real(a, *b, **k)
    done.append(a)
    if len(done) == {writes}:
        os.kill(os.getpid(), signal.SIGKILL)
setattr(module, {call!r}, stopping)
edit.run(Path({str(tree.root)!r}), [{{"move": ["CORE-1", "CORE-V1", "INK"], "to": "STAMP", "reason": "r"}}])"""
    done = subprocess.run(
        [sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": str(Path(edit.__file__).parents[1])}
    )
    assert done.returncode == -signal.SIGKILL


def test_an_edit_stopped_halfway_is_finished_by_the_next_command(tree, tmp_path, capsys):
    whole = (
        shutil.copytree(tree.root.parent, tmp_path / "whole", ignore=shutil.ignore_patterns("whole")) / tree.root.name
    )
    done = edit.run(whole, [_move(["CORE-1", "CORE-V1", "INK"], reason="r")])
    assert done.applied, (done.errors, done.needs_acks)
    _killed_after(tree, 5)
    assert not {"CORE-1", "STAMP-1"} & set(tree.load().items)  # in neither file
    cli.main(["--spec", str(tree.root), "status"])
    assert "finished writing an edit that was stopped halfway" in capsys.readouterr().err
    assert version.recorded(tree.root) == version.VERSION
    left = {f: c for f, c in _files(tree.root).items() if f.parts[0] not in ("changes", "toolkit.yaml")}
    assert left == {f: c for f, c in _files(whole).items() if f.parts[0] not in ("changes", "toolkit.yaml")}
    assert _log(tree)[-1]["op"] == "move" and tree.codes() == []


@pytest.mark.parametrize(
    "call, writes, moved", [("write_all", 1, False), ("rename", 1, True), ("rename", 2, True), ("rmtree", 1, True)]
)
def test_wherever_an_edit_is_stopped_the_next_command_works(tree, call, writes, moved):
    before = {f: c for f, c in _files(tree.root).items()}
    _killed_after(tree, writes, call)
    assert cli.main(["--spec", str(tree.root), "check"]) == 0
    assert ("STAMP-1" in tree.load().items) is moved
    if not moved:
        assert before.items() <= _files(tree.root).items()


def test_a_command_that_finishes_an_edit_still_being_written_leaves_it_whole(tree, monkeypatch):
    real, done = store.os.replace, []

    def replace(a, b):
        real(a, b)
        done.append(b)
        if len(done) == 3:  # another command starts here, sees the edit and finishes it
            assert store.finish(tree.root)

    monkeypatch.setattr(store.os, "replace", replace)
    assert edit.run(tree.root, [_move(["CORE-1", "CORE-V1", "INK"])]).applied
    assert tree.load().items["STAMP-1"] and tree.codes() == []
    assert not list(tree.root.glob(".unfinished*"))


def test_an_edit_stopped_halfway_never_overwrites_what_came_after(tree):
    _killed_after(tree, 2)
    changed = tree.root / "retired.yaml"
    changed.write_text("[]\n# someone else\n")
    with pytest.raises(SystemExit, match="retired.yaml has changed since"):
        cli.main(["--spec", str(tree.root), "status"])
    assert "someone else" in changed.read_text()


def test_an_edit_that_cannot_be_written_changes_nothing(tree, monkeypatch):
    before = _files(tree.root)
    monkeypatch.setattr(store.os, "rename", lambda a, b: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(store.StoreError, match="nothing was: disk full"):
        edit.run(tree.root, [_move(["CORE-1", "INK"])])
    assert _files(tree.root) == before


def test_a_lock_given_while_an_edit_is_checked_is_kept(tree, monkeypatch):
    def slow(*args):
        cli.main(["--spec", str(tree.root), "lock", "CORE-2", "--by", ADA])
        return []

    monkeypatch.setattr(edit, "_context_lines", slow)
    with pytest.raises(store.StoreError, match="locks.yaml"):  # a file this edit doesn't write
        edit.run(tree.root, [{"modify": "CORE-2", "set": {"why": "w"}, "reason": "r"}])
    assert "CORE-2" in [a["id"] for a in tree.load().approvals]


def test_a_choice_recorded_while_an_edit_starts_is_kept(tree, monkeypatch):
    changes.add_decision(
        changes.current(tree.load()),
        {"question": "Which ink?", "importance": "i", "options": [{"label": "A", "recommended": True}, {"label": "B"}]},
    )
    real, once = model.load, []

    def load(root):  # the choice comes in right after the edit has loaded the spec
        spec = real(root)
        if not once:
            once.append(root)
            changes.resolve(changes.current(real(root)), ["D1"], "Ada chose B", 2, by=ADA)
        return spec

    monkeypatch.setattr(edit.model, "load", load)
    with pytest.raises(store.StoreError, match="changed while this edit was being checked"):
        edit.run(tree.root, [_move("CORE-2")])
    assert changes.current(tree.load()).data["decisions"][0]["chosen"] == "B"


def test_a_file_written_meanwhile_is_not_overwritten(tree, monkeypatch):
    def slow(*args, **kwargs):
        (tree.root / "retired.yaml").write_text("[]\n# someone else\n")
        return []

    monkeypatch.setattr(edit.moves, "leftovers", slow)
    with pytest.raises(store.StoreError, match="retired.yaml changed while this edit"):
        edit.run(tree.root, [_move("CORE-2")])
    assert "CORE-2" in tree.load().items and "someone else" in (tree.root / "retired.yaml").read_text()


def test_a_pointer_to_nothing_is_reported(tree):
    yamlio.write(
        tree.root / "retired.yaml", [{"element": "CORE", "ids": ["CORE-8"], "moved_to": "CORE-9", "note": "n"}]
    )
    assert "S010" in tree.codes()


def test_a_move_recorded_two_ways_is_reported(tree):
    edit.run(tree.root, [_move(["CORE-1", "CORE-2", "INK"])])
    retired, log = yamlio.read(tree.root / "retired.yaml"), changes.current(tree.load())
    for broken, why in (
        ([{**retired[0], "moved_to": "STAMP-2"}, retired[1]], "CORE-1, CORE-2 are both recorded as moved to"),
        ([*retired, {**retired[0], "moved_to": "CORE-2"}], "CORE-1 is recorded as moved twice"),
        ([{**retired[0], "moved_to": "CORE-1"}, retired[1]], "CORE-1's moves lead back to it"),
        (retired[1:], f"CORE-1 moved to STAMP-1 in {log.id}, and retired.yaml says it's CORE-1 now"),
    ):
        yamlio.write(tree.root / "retired.yaml", broken)
        assert any(f.code == "S010" and why in f.message for f in tree.findings()), why


def test_a_merge_that_keeps_both_copies_of_a_moved_item_is_reported(tree):
    item = tree.files["elements/CORE/requirements.yaml"][0]
    tree.files["elements/STAMP/requirements.yaml"] = [{**item, "id": "STAMP-1"}]
    tree.write()
    assert any(f.code == "S010" and "CORE-1 and STAMP-1 are one item twice" in f.message for f in tree.findings())


def test_removing_a_moved_item_drops_the_locks_it_had_before(tree):
    edit.run(tree.root, [_move(["CORE-1", "CORE-V1", "INK"])])
    assert edit.run(
        tree.root, {"edits": [{"remove": "STAMP-V1", "reason": "r"}], "acks": {"CORE-V1": "n", "STAMP-V1": "n"}}
    ).applied
    assert [a["id"] for a in tree.load().approvals] == ["CORE-1"] and "A005" not in tree.codes()


# ---------------------------------------------------------------- the review page, feedback and results
def test_a_diff_shows_a_moved_item_once_and_nothing_that_only_links_to_it(tree, tmp_path):
    old = model.load(shutil.copytree(tree.root, tmp_path / "before" / "spec"))
    edit.run(tree.root, [_move(["CORE-1", "INK"])])
    there = diff.compare(old, tree.load(), diff.Version("a", None), diff.Version("b", None))
    assert [(d.id, d.classes) for d in there.items] == [("STAMP-1", ["moved"]), ("INK", ["moved", "meaning"])]
    moved = there.items[0]
    assert (moved.before, moved.after) == ({"id": "CORE-1"}, {"id": "STAMP-1"})
    edit.run(tree.root, [_move("DR-1")])
    assert ("DR-1", ["moved"]) in [
        (d.id, d.classes)
        for d in diff.compare(old, tree.load(), diff.Version("a", None), diff.Version("b", None)).items
    ]
    assert moved.level_before == moved.level_after == "explicit" and moved.reasons


def test_the_page_opens_a_moved_item_from_its_old_id(tree):
    edit.run(tree.root, [_move(["CORE-1", "INK"])])
    data = pagedata.build(tree.load(), ADA)
    assert data["meta"]["moved"] == {"CORE-1": "STAMP-1"}
    assert [k.get("as") for k in data["items"]["STAMP-1"]["locks"]] == ["CORE-1"]
    assert "(META.moved || {})[id]" in (page.WEB / "review.js").read_text()


def test_feedback_from_a_page_made_before_the_move_lands_on_the_item(tree):
    s = tree.load()
    block = {
        "review": "r1",
        "by": ADA,
        "generated": "2026-12-01T10:00:00-08:00",
        "items": [
            {"id": "CORE-2", "fingerprint": review.current_fingerprint(s, "CORE-2"), "lock": True, "comment": "Good."}
        ],
    }
    edit.run(tree.root, [_move("CORE-2")])
    report = feedback.apply(tree.load(), records.FeedbackBlock.model_validate(block))
    assert report.locked == ["STAMP-1"] and report.to_answer == ["F1 (STAMP-1)"]
    assert levels.level_of(tree.load(), "STAMP-1").level == levels.EXPLICIT


def test_a_verdict_recorded_before_the_move_counts_after_it(tree, tmp_path):
    s = tree.load()
    s.results_dir = tmp_path / "results"
    results.record(s, "python", "judged", "abc", {"CORE-V1": "pass", "tests/test_core.py::test_stamp": "pass"})
    edit.run(tree.root, [_move(["CORE-1", "CORE-V1", "INK"])])
    s = tree.load()
    s.results_dir = tmp_path / "results"
    assert [(r.id, r.status) for r in results.rows(s, "python")] == [("STAMP-V1", "passing")]
    assert results.unlinked(s, "python") == []


def test_the_newest_verdict_wins_whichever_id_it_was_given_under(tree, tmp_path):
    edit.run(tree.root, [_move(["CORE-1", "CORE-V1", "INK"])])
    s = tree.load()
    s.results_dir = tmp_path / "results"
    results.record(s, "python", "judged", "abc", {"tests/test_core.py::test_stamp": "pass", "STAMP-V1": "fail"})
    results.record(s, "python", "judged", "abc", {"CORE-V1": "pass"}, add=True)
    assert [r.status for r in results.rows(s, "python")] == ["passing"]


def test_a_move_shows_since_a_review_of_uncommitted_work(tree):
    subprocess.run(
        "git init -q && git add -A && git -c user.name=x -c user.email=x@example.com commit -qm m",
        shell=True,
        cwd=tree.root.parent,
        check=True,
    )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=tree.root.parent, capture_output=True, text=True
    ).stdout.strip()
    shown = {"fingerprint": review.current_fingerprint(tree.load(), "CORE-2")}
    feedback.apply(
        tree.load(),
        records.FeedbackBlock.model_validate(
            {"review": "r1", "by": ADA, "revision": head, "dirty": True, "items": [{"id": "CORE-2", **shown}]}
        ),
    )
    edit.run(tree.root, [_move("CORE-2")])
    assert ["moved"] in [d.classes for d in diff.since_review(tree.load(), ADA).items if d.id == "STAMP-1"]


def test_feedback_sent_again_after_a_move_asks_nothing_twice(tree):
    block = records.FeedbackBlock.model_validate(
        {
            "review": "r1",
            "by": ADA,
            "items": [
                {
                    "id": "CORE-2",
                    "fingerprint": review.current_fingerprint(tree.load(), "CORE-2"),
                    "comment": "Why boxes?",
                }
            ],
        }
    )
    feedback.apply(tree.load(), block)
    edit.run(tree.root, [_move("CORE-2")])
    assert feedback.apply(tree.load(), block).to_answer == []


def test_locking_an_id_that_moved_names_the_new_one(tree, capsys):
    edit.run(tree.root, [_move("CORE-2")])
    assert cli.main(["--spec", str(tree.root), "lock", "CORE-2"]) == 1
    assert "CORE-2 (moved to STAMP-1)" in capsys.readouterr().out
    assert model.load(tree.root).approvals == tree.files["locks.yaml"]
