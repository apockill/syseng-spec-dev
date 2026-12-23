"""What `spec show` prints around an item, by level (CLI-54 to CLI-56; DR-90)."""

import pytest

from syseng import cli

NEEDS = ["The engineer needs widgets.", "The engineer needs ink."]


@pytest.fixture
def show(spec, capsys):
    """A spec four layers deep, and a function giving what `spec show` prints after an item's own fields, less the pointer
    to the root's constraints and one step of indentation."""
    f = spec.files
    req = lambda i, text, up: {"id": i, "text": f"{text}.", "traces_to": up, "basis": "derived"}
    element = lambda i, parent: {"id": i, "title": i, "parent": parent, "depends_on": [], "purpose": "p"}
    vi = lambda i, *what: {"id": i, "verifies": list(what), "method": "test", "technique": "unit test", "description": f"Checks {i}."}
    f["elements/SYS/needs.yaml"].append({"id": "NEED-2", "text": NEEDS[1], "origin": "engineer"})
    f["elements/SYS/requirements.yaml"][0]["serves"] = ["NEED-1", "NEED-2"]
    f["elements/PART/element.yaml"], f["elements/B2/element.yaml"] = element("PART", "CORE"), element("B2", "PART")
    f["elements/PART/requirements.yaml"] = [req("PART-1", "The part shall turn", "CORE-1"), req("PART-2", "The part shall stop", "CORE-1")]
    f["elements/B2/requirements.yaml"] = [req("B2-1", "The bit shall cut", "PART-1"), req("B2-2", "The bit shall cool", "PART-1"),
                                          req("B2-10", "The bit shall spin", "PART-2")]
    f["elements/PART/verification.yaml"] = [vi("PART-V1", "PART-1", "PART-2", "CORE-1"), vi("PART-V2", "B2-1", "PART-1")]
    f["elements/B2/decisions.yaml"] = [{"id": "DR-1", "title": "Cut cold", "decided_by": "agent", "elements": ["B2"], "context": "c",
                                        "decision": "d", "requirements": "B2-10 and B2-2, not B2-10 alone"}]
    root = spec.write()

    def run(*args):
        capsys.readouterr()
        assert cli.main(["--spec", str(root), "show", *args]) == 0
        own = ("attention:", "basis:", "source:", "why:", "context:", "decision:", "covered by")
        return [line[2:] for line in capsys.readouterr().out.splitlines()[2:] if not line.strip().startswith(own)]
    return run


def test_show_prints_direct_relations_with_text_and_further_ones_as_ids(show):
    assert show("B2-2") == ["↑ PART-1: The part shall turn.", "  ↑ CORE-1", "    ↑ SYS-1", "      ↑ NEED-1, NEED-2",
                            "(text to the top: --level 4)", "decided in DR-1: Cut cold"]
    assert show("CORE-1") == ["↑ SYS-1: The system shall make widgets.", "  ↑ NEED-1, NEED-2",
                              "(text to the top: --level 2)",
                              "↓ PART-1: The part shall turn.", "  ↓ B2-1, B2-2", "↓ PART-2: The part shall stop.", "  ↓ B2-10",
                              "verified by CORE-V1 (test, unit test): A made widget carries a stamp.",
                              "verified by PART-V1 (test, unit test): Checks PART-V1."]


def test_show_tells_ids_with_a_common_start_apart(show):
    assert show("B2-1")[-1] == "verified by PART-V2 (test, unit test): Checks PART-V2."  # and not decided in DR-1


def test_show_counts_what_is_below_the_ids_it_prints(show):
    assert show("SYS-1") == [f"↑ NEED-1: {NEEDS[0]}", f"↑ NEED-2: {NEEDS[1]}", "↓ CORE-1: The core shall stamp each widget.",
                             "  ↓ PART-1, PART-2 (+3 below)"]


def test_show_lists_what_serves_a_need(show, spec):
    spec.files["elements/SYS/requirements.yaml"].append({"id": "SYS-2", "kind": "constraint", "text": "Ink shall be blue.",
                                                         "serves": ["NEED-2", "NEED-2"], "basis": "derived"})
    spec.write()
    assert show("NEED-2") == ["served by SYS-1: The system shall make widgets.", "  ↓ CORE-1 (+5 below)",
                              "served by SYS-2: Ink shall be blue."]


def test_show_prints_every_direct_child_however_many(show, spec):
    more = [{"id": f"PART-{n}", "text": f"The part shall do {n}.", "traces_to": "CORE-1", "basis": "derived"}
            for n in range(3, 120)]
    spec.files["elements/PART/requirements.yaml"] += more
    spec.write()
    assert [line for line in show("CORE-1") if line.startswith("↓ PART-")][2:] == [f"↓ {r['id']}: {r['text']}" for r in more]
    assert "  ↓ " + ", ".join(f"PART-{n}" for n in range(1, 120)) + " (+3 below)" in show("SYS-1")


def test_show_prints_only_the_ids_of_what_a_check_or_decision_is_about(show, spec):
    assert show("PART-V1") == ["verifies PART-1, PART-2, CORE-1", "(text: --level 1, to the top: --level 3)"]
    assert show("DR-1") == ["about B2-10, B2-2", "(text: --level 1, to the top: --level 5)"]
    spec.files["elements/B2/decisions.yaml"][0]["requirements"] = "NEED-2"
    spec.write()
    assert show("DR-1") == ["about NEED-2", "(text to the top: --level 1)"]


def test_level_prints_an_item_two_paths_reach_in_full_once_where_it_is_nearest(show):
    assert show("PART-V1", "--level", "1") == [
        "verifies PART-1: The part shall turn.", "  ↑ CORE-1 …", "verifies PART-2: The part shall stop.", "  ↑ CORE-1 …",
        "verifies CORE-1: The core shall stamp each widget.", "  ↑ SYS-1", "    ↑ NEED-1, NEED-2", "(text to the top: --level 3)"]
    assert show("DR-1", "--level", "1") == [
        "about B2-10: The bit shall spin.", "  ↑ PART-2", "    ↑ CORE-1", "      ↑ SYS-1", "        ↑ NEED-1, NEED-2",
        "about B2-2: The bit shall cool.", "  ↑ PART-1", "    ↑ CORE-1 …", "(text to the top: --level 5)"]


def test_show_ends_on_requirements_that_refine_each_other(show, spec):
    spec.files["elements/PART/requirements.yaml"][0]["traces_to"] = "B2-1"
    spec.write()
    assert show("B2-1")[:4] == ["↑ PART-1: The part shall turn.", "  ↑ B2-1 …", "↓ PART-1: The part shall turn.",
                                "  ↓ B2-1, B2-2 (+1 below)"]


def test_level_sets_how_many_links_away_text_goes(show):
    assert show("B2-2", "--level", "1") == show("B2-2") and show("SYS-1", "--level", "1") == show("SYS-1")
    way_up = ["↑ PART-1: The part shall turn.", "  ↑ CORE-1: The core shall stamp each widget.",
              "    ↑ SYS-1: The system shall make widgets."]
    assert show("B2-2", "--level", "3") == [*way_up, "      ↑ NEED-1, NEED-2", "(text to the top: --level 4)",
                                            "decided in DR-1: Cut cold"]
    assert show("B2-2", "--level", "4") == [*way_up, f"      ↑ NEED-1: {NEEDS[0]}", f"      ↑ NEED-2: {NEEDS[1]}",
                                            "decided in DR-1: Cut cold"]
    assert show("NEED-1", "--level", "3") == [
        "served by SYS-1: The system shall make widgets.", "  ↓ CORE-1: The core shall stamp each widget.",
        "    ↓ PART-1: The part shall turn.", "      ↓ B2-1, B2-2", "    ↓ PART-2: The part shall stop.", "      ↓ B2-10"]
    assert show("NEED-1", "--level", "2")[2:] == ["    ↓ PART-1, PART-2 (+3 below)"]


def test_level_counts_links_by_the_shortest_path(show, spec):
    spec.files["elements/PART/verification.yaml"].append({"id": "PART-V3", "verifies": ["B2-1", "PART-2"], "method": "test",
                                                          "technique": "unit test", "description": "Checks both."})
    spec.write()
    assert show("PART-V3", "--level", "2") == [
        "verifies B2-1: The bit shall cut.", "  ↑ PART-1: The part shall turn.", "    ↑ CORE-1 …",
        "verifies PART-2: The part shall stop.", "  ↑ CORE-1: The core shall stamp each widget.", "    ↑ SYS-1",
        "      ↑ NEED-1, NEED-2", "(text to the top: --level 4)"]


def test_level_is_refused_where_it_says_nothing(show, spec, capsys):
    for args in (["CORE", "--level", "2"], ["CORE-1", "--constraints", "--level", "2"]):
        assert cli.main(["--spec", str(spec.root), "show", *args]) == 1
        assert capsys.readouterr().out.startswith("spec show: --level says how far to follow an item's trace")
    for level in ("0", "-1", "all"):
        with pytest.raises(SystemExit):
            cli.main(["--spec", str(spec.root), "show", "CORE-1", f"--level={level}"])
        assert "isn't a number of levels, 1 or more" in capsys.readouterr().err
