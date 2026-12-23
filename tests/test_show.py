"""What `spec show` prints around an item, by level (CLI-54, CLI-55; DR-90)."""

import pytest

from syseng import cli


@pytest.fixture
def show(spec, capsys):
    """A spec four layers deep, and a function giving the trace lines `spec show` prints for an item, indentation kept."""
    f = spec.files
    req = lambda i, text, up: {"id": i, "text": f"{text}.", "traces_to": up, "basis": "derived", "why": "w"}
    element = lambda i, parent: {"id": i, "title": i, "parent": parent, "depends_on": [], "purpose": "p"}
    vi = lambda i, *what: {"id": i, "verifies": list(what), "method": "test", "technique": "unit test", "description": f"Checks {i}."}
    f["elements/SYS/needs.yaml"].append({"id": "NEED-2", "text": "The engineer needs ink.", "origin": "engineer"})
    f["elements/SYS/requirements.yaml"][0]["serves"] = ["NEED-1", "NEED-2"]
    f["elements/PART/element.yaml"], f["elements/B2/element.yaml"] = element("PART", "CORE"), element("B2", "PART")
    f["elements/PART/requirements.yaml"] = [req("PART-1", "The part shall turn", "CORE-1"), req("PART-2", "The part shall stop", "CORE-1")]
    f["elements/B2/requirements.yaml"] = [req("B2-1", "The bit shall cut", "PART-1"), req("B2-2", "The bit shall cool", "PART-1")]
    f["elements/PART/verification.yaml"] = [vi("PART-V1", "PART-1", "PART-2", "CORE-1")]
    f["elements/B2/decisions.yaml"] = [{"id": "DR-1", "title": "Cut cold", "decided_by": "agent", "elements": ["B2"], "context": "c",
                                        "decision": "d", "requirements": "B2-1 and B2-2"}]
    root = spec.write()

    def run(*args):
        capsys.readouterr()
        assert cli.main(["--spec", str(root), "show", *args]) == 0
        marks = ("↑", "↓", "verifies", "about", "served by", "verified by", "decided in")
        return [line[2:] for line in capsys.readouterr().out.splitlines() if line.strip().startswith(marks)]
    return run


def test_show_prints_direct_relations_with_text_and_further_ones_as_ids(show):
    assert show("B2-1") == ["↑ PART-1: The part shall turn.", "  ↑ CORE-1", "    ↑ SYS-1", "      ↑ NEED-1, NEED-2",
                            "decided in DR-1: Cut cold"]
    assert show("CORE-1") == ["↑ SYS-1: The system shall make widgets.", "  ↑ NEED-1, NEED-2",
                              "↓ PART-1: The part shall turn.", "  ↓ B2-1, B2-2", "↓ PART-2: The part shall stop.",
                              "verified by CORE-V1 (test, unit test): A made widget carries a stamp.",
                              "verified by PART-V1 (test, unit test): Checks PART-V1."]


def test_show_counts_what_is_below_the_ids_it_prints(show):
    assert show("SYS-1")[2:] == ["↓ CORE-1: The core shall stamp each widget.", "  ↓ PART-1, PART-2 (+2 below)"]
    assert show("NEED-2") == ["served by SYS-1: The system shall make widgets.", "  ↓ CORE-1 (+4 below)"]


def test_show_prints_every_direct_child_however_many(show, spec):
    more = [{"id": f"PART-{n}", "text": f"The part shall do {n}.", "traces_to": "CORE-1", "basis": "derived", "why": "w"}
            for n in range(3, 120)]
    spec.files["elements/PART/requirements.yaml"] += more
    spec.write()
    assert [line for line in show("CORE-1") if line.startswith("↓ PART-")][2:] == [f"↓ {r['id']}: {r['text']}" for r in more]


def test_show_prints_an_item_two_paths_reach_in_full_once_where_it_is_nearest(show):
    assert show("PART-V1") == ["verifies PART-1: The part shall turn.", "  ↑ CORE-1", "verifies PART-2: The part shall stop.",
                               "  ↑ CORE-1", "verifies CORE-1: The core shall stamp each widget.", "  ↑ SYS-1",
                               "    ↑ NEED-1, NEED-2"]
    assert show("DR-1") == ["about B2-1: The bit shall cut.", "  ↑ PART-1", "    ↑ CORE-1", "      ↑ SYS-1",
                            "        ↑ NEED-1, NEED-2", "about B2-2: The bit shall cool.", "  ↑ PART-1"]


def test_level_sets_how_many_links_away_text_goes(show):
    assert show("B2-1", "--level", "1") == show("B2-1")
    assert show("B2-1", "--level", "3") == ["↑ PART-1: The part shall turn.", "  ↑ CORE-1: The core shall stamp each widget.",
                                            "    ↑ SYS-1: The system shall make widgets.", "      ↑ NEED-1, NEED-2",
                                            "decided in DR-1: Cut cold"]
    assert show("NEED-1", "--level", "3") == [
        "served by SYS-1: The system shall make widgets.", "  ↓ CORE-1: The core shall stamp each widget.",
        "    ↓ PART-1: The part shall turn.", "      ↓ B2-1, B2-2", "    ↓ PART-2: The part shall stop."]
    assert show("PART-V1", "--level", "2") == [
        "verifies PART-1: The part shall turn.", "  ↑ CORE-1", "verifies PART-2: The part shall stop.", "  ↑ CORE-1",
        "verifies CORE-1: The core shall stamp each widget.", "  ↑ SYS-1: The system shall make widgets.", "    ↑ NEED-1, NEED-2"]


def test_level_is_refused_where_it_says_nothing(show, spec, capsys):
    for args in (["CORE", "--level", "2"], ["CORE-1", "--constraints", "--level", "2"]):
        assert cli.main(["--spec", str(spec.root), "show", *args]) == 1
        assert capsys.readouterr().out.startswith("spec show: --level says how far to follow an item's trace")
    for level in ("0", "-1", "all"):
        with pytest.raises(SystemExit):
            cli.main(["--spec", str(spec.root), "show", "CORE-1", f"--level={level}"])
        assert "isn't a number of levels, 1 or more" in capsys.readouterr().err
