"""Structure, trace and attribute checks (MODEL, SYS-6, CHECK-1)."""

import pytest

from syseng import changes, check, cli, edit, pagedata, testlinks, yamlio


def test_valid_spec_has_no_errors(spec):
    spec.write()
    assert spec.codes() == []


def test_nested_element_directory_is_reported(spec):
    spec.files["elements/CORE/SUB/element.yaml"] = {
        "id": "SUB",
        "title": "Sub",
        "parent": "CORE",
        "depends_on": [],
        "purpose": "x",
    }
    spec.write()
    assert "S004" in spec.codes()


def test_broken_tree_is_reported(spec):
    spec.files["elements/CORE/element.yaml"]["parent"] = "NOPE"
    spec.write()
    assert "S005" in spec.codes()


def test_parent_loop_is_reported(spec):
    spec.files["elements/SYS/element.yaml"]["parent"] = "CORE"
    spec.write()
    assert "S005" in spec.codes()


def test_unknown_dependency_is_reported(spec):
    spec.files["elements/CORE/element.yaml"]["depends_on"] = ["GHOST"]
    spec.write()
    assert "S006" in spec.codes()


def test_dependency_cycle_is_reported(spec):
    spec.files["elements/CORE/element.yaml"]["depends_on"] = ["UTIL"]
    spec.files["elements/UTIL/element.yaml"] = {
        "id": "UTIL",
        "title": "Util",
        "parent": "SYS",
        "depends_on": ["CORE"],
        "purpose": "Helps.",
    }
    spec.write()
    cycles = [f for f in spec.findings() if f.code == "S006"]
    assert cycles and "CORE" in cycles[0].message and "UTIL" in cycles[0].message


def test_unserved_need_is_reported(spec):
    spec.files["elements/SYS/needs.yaml"].append(
        {"id": "NEED-2", "text": "The engineer needs gadgets.", "origin": "engineer", "source": '"gadgets"'}
    )
    spec.write()
    assert "T002" in spec.codes(severity="todo") and "T002" not in spec.codes()
    assert "1 need nothing serves yet" in check.summarize(spec.findings())


def test_untraced_requirement_is_reported(spec):
    del spec.files["elements/CORE/requirements.yaml"][0]["traces_to"]
    spec.write()
    assert "T001" in spec.codes()


def test_derived_requirement_needs_a_reason(spec):
    req = spec.files["elements/CORE/requirements.yaml"][0]
    del req["traces_to"]
    req["derived"] = True
    req["why"] = "a design choice: stamping happens at the core."
    spec.write()
    assert "T001" not in spec.codes()
    del req["why"]
    req["source"] = '"x"'
    spec.write()
    assert "T001" in spec.codes()


def test_requirement_without_rationale_is_reported(spec):
    del spec.files["elements/CORE/requirements.yaml"][0]["why"]
    spec.write()
    assert "A001" in spec.codes()


def test_missing_origin_is_reported(spec):
    spec.files["elements/CORE/requirements.yaml"][0]["origin"] = "someone"
    spec.write()
    assert "A002" in spec.codes()


def test_an_item_with_no_intent_and_no_basis_is_reported(spec):
    del spec.files["elements/CORE/requirements.yaml"][0]["origin"]
    spec.write()
    assert "A002" in spec.codes()
    spec.files["elements/CORE/requirements.yaml"][0]["basis"] = "derived"
    spec.write()
    assert "A002" not in spec.codes()


def test_retired_id_reuse_is_reported(spec):
    spec.files["retired.yaml"] = [{"element": "CORE", "ids": ["CORE-1"], "note": "CORE-1, in round 1."}]
    spec.write()
    assert "S003" in spec.codes()


def test_duplicate_id_is_reported(spec):
    spec.files["elements/CORE/requirements.yaml"].append(dict(spec.files["elements/CORE/requirements.yaml"][0]))
    spec.write()
    assert "S002" in spec.codes()


def test_item_in_the_wrong_element_is_reported(spec):
    spec.files["elements/CORE/requirements.yaml"][0]["id"] = "OTHER-1"
    spec.files["elements/CORE/verification.yaml"][0]["verifies"] = ["OTHER-1"]
    spec.write()
    assert "S008" in spec.codes()


def test_invalid_verification_item_is_reported(spec):
    vi = spec.files["elements/CORE/verification.yaml"][0]
    vi["method"] = "vibes"
    vi["technique"] = "hope"
    spec.write()
    assert spec.codes().count("V001") == 2


def test_requirement_without_verification_is_a_todo_not_an_error(spec):
    spec.files["elements/CORE/verification.yaml"] = []
    spec.write()
    assert "T004" not in spec.codes()
    assert "T004" in spec.codes(severity="todo")


def test_requirement_above_the_leaves_that_nothing_refines_or_verifies_is_called_out(spec):
    spec.files["elements/SYS/requirements.yaml"].append(
        {
            "id": "SYS-2",
            "kind": "system",
            "text": "The system shall box widgets.",
            "origin": "engineer",
            "serves": ["NEED-1"],
            "source": '"boxes too"',
        }
    )
    spec.files["elements/CORE/verification.yaml"] = []
    spec.write()
    todo = {f.item: f.message for f in spec.findings() if f.code == "T004"}
    assert "neither decomposed nor verified" in todo["SYS-2"]  # on SYS, which has CORE below it
    assert "neither" not in todo["SYS-1"]  # CORE-1 refines it
    assert "neither" not in todo["CORE-1"]  # a leaf element's requirement


def test_one_run_reports_every_problem(spec):
    spec.files["elements/CORE/element.yaml"]["depends_on"] = ["GHOST"]
    spec.files["elements/CORE/requirements.yaml"][0]["origin"] = None
    spec.files["elements/CORE/requirements.yaml"][0]["text"] = "The core shall stamp widgets etc."
    spec.write()
    codes = set(spec.codes())
    assert {"S006", "A002", "W004"} <= codes


def test_stale_view_is_reported(spec):
    root = spec.write()
    (root / "requirements.md").write_text("hand-edited\n")
    assert "R001" in spec.codes()


def test_malformed_file_is_reported_without_crashing(spec):
    root = spec.write()
    (root / "elements" / "CORE" / "requirements.yaml").write_text("- id: [unclosed\n")
    assert "S001" in spec.codes()


def test_yaml_round_trip_keeps_prose_readable(tmp_path):
    path = tmp_path / "x.yaml"
    yamlio.write(path, [{"id": "A-1", "source": '"it\'s quoted: really"'}])
    text = path.read_text()
    assert "''" not in text and "\\" not in text
    assert yamlio.read(path)[0]["source"] == '"it\'s quoted: really"'


def test_a_gendered_pronoun_in_a_need_requirement_or_intent_record_is_an_error(spec):  # CHECK-30
    spec.files["elements/CORE/requirements.yaml"][0]["text"] = "The core shall stamp each widget his way."
    spec.write()
    found = [f for f in spec.findings() if f.code == "W011"]
    assert found and found[0].item == "CORE-1" and found[0].severity == "error"
    spec.files["elements/CORE/requirements.yaml"][0]["text"] = "The core shall stamp each widget."
    spec.files["elements/SYS/needs.yaml"][0]["text"] = "The engineer needs widgets the way they like them."
    spec.write()
    assert "W011" not in spec.codes()  # "they" and "the engineer" are fine


def test_tests_no_verification_item_links_are_listed_per_file(spec):  # CHECK-3
    spec.files["elements/CORE/verification.yaml"][0]["tests"] = {"python": ["tests/test_core.py::test_stamp"]}
    spec.write()
    todo = [f.message for f in spec.findings() if f.code == "V003"]
    assert todo == ["tests/test_core.py has 1 test no verification item links: test_other"]


def test_unittest_classes_count_as_tests_for_the_unlinked_list(spec):  # CHECK-3
    spec.write()
    tests = spec.root.parent / "tests" / "test_core.py"
    tests.write_text("import unittest\n\n\nclass AppsTest(unittest.TestCase):\n    def test_a(self):\n        pass\n")
    todo = [f.message for f in spec.findings() if f.code == "V003"]
    assert todo == ["tests/test_core.py has 1 test no verification item links: AppsTest::test_a"]


def test_a_need_drafted_from_agent_documents_may_say_it_is_derived(spec):
    need = spec.files["elements/SYS/needs.yaml"][0]
    for k in ("origin", "source", "context"):
        need.pop(k, None)
    need.update({"basis": "derived", "why": "read from a README an agent account wrote"})
    spec.write()
    assert "A002" not in spec.codes()


def test_an_item_can_allow_a_wording_rule_with_a_reason(spec):  # CHECK-31
    req = spec.files["elements/CORE/requirements.yaml"][0]
    req["text"] = "The core shall label each widget with his or her name as the buyer typed it."
    spec.write()
    assert "W011" in spec.codes()
    req["allow"] = [{"rule": "W011", "why": "the requirement is about how the product writes pronouns"}]
    spec.write()
    assert "W011" not in spec.codes()
    req["allow"] = [{"rule": "W011"}]  # no reason: refused
    spec.write()
    assert "W011" in spec.codes() and "S007" in spec.codes()


def test_a_roll_up_is_an_error_until_every_child_is_verified(spec):  # CHECK-34
    spec.files["elements/SYS/verification.yaml"] = [
        {
            "id": "SYS-V1",
            "verifies": ["SYS-1"],
            "method": "analysis",
            "technique": "roll-up",
            "origin": "agent",
            "description": "SYS-1 holds when every requirement refining it is verified.",
        }
    ]
    spec.write()
    assert "V004" not in spec.codes() and "V001" not in spec.codes()
    spec.files["elements/CORE/verification.yaml"] = []
    spec.write()
    assert "V004" in spec.codes()


def test_a_deferred_child_does_not_count_for_a_roll_up(spec):  # CHECK-34
    spec.files["elements/SYS/verification.yaml"] = [
        {
            "id": "SYS-V1",
            "verifies": ["SYS-1"],
            "method": "analysis",
            "technique": "roll-up",
            "origin": "agent",
            "description": "By its children.",
        }
    ]
    spec.files["elements/CORE/verification.yaml"] = []
    for r in spec.files["elements/CORE/requirements.yaml"]:
        r["verification_deferred"] = "needs hardware"
    spec.write()
    assert "V004" in spec.codes()


def test_roll_ups_can_chain_down_to_verified_leaves(spec):  # CHECK-34
    rollup = {"method": "analysis", "technique": "roll-up", "origin": "agent", "description": "By its children."}
    first = spec.files["elements/CORE/requirements.yaml"][0]
    leaf = {**first, "id": "CORE-90", "traces_to": first["id"], "text": "The core shall stamp each widget twice."}
    spec.files["elements/CORE/requirements.yaml"].append(leaf)
    spec.files["elements/SYS/verification.yaml"] = [{"id": "SYS-V1", "verifies": ["SYS-1"], **rollup}]
    leaf_check = dict(spec.files["elements/CORE/verification.yaml"][0], id="CORE-V90", verifies=["CORE-90"])
    spec.files["elements/CORE/verification.yaml"] = [
        {"id": "CORE-V89", "verifies": [first["id"]], **rollup},
        leaf_check,
    ]
    spec.write()
    assert "V004" not in spec.codes()
    spec.files["elements/CORE/verification.yaml"] = [{"id": "CORE-V89", "verifies": [first["id"]], **rollup}]
    spec.write()
    assert "V004" in spec.codes()


def test_a_parent_without_verification_is_told_how_to_resolve_it(spec):  # CHECK-32
    spec.write()
    msg = next(f.message for f in spec.findings() if f.code == "T004" and f.item == "SYS-1")
    assert "1 requirement refine it" in msg and "roll-up" in msg


def test_only_links_that_name_a_file_are_looked_up():
    assert testlinks.names_file("tests/test_x.py::test_y") and testlinks.names_file("tests/test_x.py")
    assert not testlinks.names_file("//backend/api:stop_test") and not testlinks.names_file("infra/apply")


def test_the_unlinked_test_reminder_warns_against_inventing_requirements():
    from syseng import rules

    assert "not for an implementation detail" in rules.LINK_TESTS and "many tests" in rules.LINK_TESTS
    assert "references/writing-requirements.md" in rules.LINK_TESTS and rules.RULES["V003"].fix == rules.LINK_TESTS


def _with_needs(spec):
    spec.files["toolkit.yaml"].update({"spec_version": 2, "flow_down": "enforced"})
    for f in ("SYS/needs.yaml", "SYS/requirements.yaml", "CORE/requirements.yaml", "CORE/verification.yaml"):
        entry = spec.files[f"elements/{f}"][0]
        entry.pop("origin"), entry.pop("source", None)
        if "text" in entry:
            entry.update({"basis": "derived", "why": "x"})
    spec.files["locks.yaml"] = spec.files.pop("approvals.yaml")
    root = spec.write()
    changes.start(spec.load(), "File rules where they belong", None, None, "rules")
    return root


RULE = {
    "add": "constraint",
    "text": "Each widget file shall name its author.",
    "basis": "derived",
    "why": "w",
    "serves": ["NEED-1"],
    "reason": "r",
}


def test_a_constraint_lives_on_any_element(spec):
    root = _with_needs(spec)
    made = edit.run(
        root,
        [
            {**RULE, "element": "CORE"},
            {**RULE, "element": "SYS"},
            {"add": "element", "id": "PART", "title": "Part", "parent": "CORE", "purpose": "p", "reason": "r"},
            {
                "add": "requirement",
                "element": "PART",
                "text": "The part shall name its author.",
                "traces_to": "CORE-2",
                "basis": "derived",
                "why": "w",
                "reason": "r",
            },
            {
                "add": "vi",
                "element": "CORE",
                "verifies": ["CORE-2"],
                "method": "analysis",
                "technique": "manual",
                "description": "d",
                "reason": "r",
            },
        ],
    )
    assert made.applied, made.errors
    s = spec.load()
    assert made.ids[:2] == ["CORE-2", "SYS-2"] and (s.items["CORE-2"].kind, s.items["CORE-2"].element) == (
        "constraint",
        "CORE",
    )
    assert spec.codes() == [] and pagedata.build(s, "Ada <ada@example.com>")["items"]["CORE-2"]["element"] == "CORE"


def test_where_a_constraint_goes_has_to_be_said(spec):
    root = _with_needs(spec)
    with pytest.raises(edit.EditError, match="covers with everything under it, SYS for the whole system"):
        edit.run(root, [RULE])
    with pytest.raises(edit.EditError, match="a need lives in the root element only, SYS, not in CORE"):
        edit.run(root, [{"add": "need", "element": "CORE", "text": "The engineer needs x.", "reason": "r"}])


def test_a_requirement_refines_a_constraint_only_on_its_elements_parent(spec):
    root = _with_needs(spec)
    edit.run(root, [{**RULE, "element": "CORE"}])
    refused = edit.run(
        root,
        [
            {"add": "element", "id": "PART", "title": "Part", "parent": "SYS", "purpose": "p", "reason": "r"},
            {
                "add": "requirement",
                "element": "PART",
                "text": "The part shall name its author.",
                "traces_to": "CORE-2",
                "basis": "derived",
                "why": "w",
                "reason": "r",
            },
        ],
    )
    assert not refused.applied and [f.code for f in refused.errors] == ["T005"]


def test_show_lists_the_constraints_that_cover_an_item(spec, capsys):
    root = _with_needs(spec)

    def rule(element, text):
        return {**RULE, "element": element, "text": text}

    part = {"add": "element", "title": "Part", "purpose": "p", "reason": "r"}
    assert edit.run(
        root,
        [
            rule("CORE", "Core shall be blue."),
            {**part, "id": "PART", "parent": "CORE"},
            {**part, "id": "SIDE", "parent": "SYS"},
            rule("PART", "The part shall be small."),
            rule("SIDE", "The side shall be flat."),
            {
                "add": "requirement",
                "element": "PART",
                "text": "The part shall turn.",
                "traces_to": "CORE-1",
                "basis": "derived",
                "why": "w",
                "reason": "r",
            },
            *(rule("SYS", f"Rule {n} shall hold.") for n in "ab"),
        ],
    ).applied

    def show(*args):
        capsys.readouterr()
        assert cli.main(["--spec", str(root), "show", *args]) == 0
        return [line.strip() for line in capsys.readouterr().out.splitlines()]

    def covered(*args):
        return [line for line in show(*args) if line.startswith("covered by")]

    collapsed = "covered by 2 constraints on SYS, as everything is: `spec show SYS --constraints`"
    near = ["covered by PART-1: The part shall be small.", "covered by CORE-2: Core shall be blue.", collapsed]
    assert covered("PART-2") == covered("PART") == near and covered("PART-1") == near[1:]
    assert covered("SIDE") == ["covered by SIDE-1: The side shall be flat.", collapsed]
    assert covered("SYS-1") == [collapsed] and not any(line.startswith("PART-1 [") for line in show("PART"))
    assert covered("SYS") == ["covered by SYS-2: Rule a shall hold.", "covered by SYS-3: Rule b shall hold."]
    edit.run(
        root,
        [
            {
                "add": "requirement",
                "element": "PART",
                "text": "The part shall glow blue.",
                "traces_to": "CORE-2",
                "basis": "derived",
                "why": "w",
                "reason": "r",
            }
        ],
    )
    assert covered("PART-3") == [near[0], collapsed] and "↑ CORE-2: Core shall be blue." in show("PART-3")  # said once
    everything = [
        "PART-1: The part shall be small.",
        "CORE-2: Core shall be blue.",
        "SYS-2: Rule a shall hold.",
        "SYS-3: Rule b shall hold.",
    ]
    assert show("PART", "--constraints") == ["PART is covered by 4 constraints:", *everything]
    assert show("SYS", "--constraints")[1:] == everything[2:] and show("PART-2", "--constraints")[1:] == everything
