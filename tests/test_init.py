"""`spec init` sets a repository up in one step (SYS-5, CLI-9) and re-runs cleanly (CLI-10)."""

import json
import os
import re
import subprocess

import pytest
from pathlib import Path

from syseng import check, cli, init, model


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    (path / "pyproject.toml").write_text("[project]\nname = 'demo'\n")
    return path


def _statuses(steps):
    return {s.path: s.status for s in steps}


def test_init_sets_up_an_empty_repository(repo, machine):
    init.run(repo, ["claude-code"])
    spec = model.load(repo / "spec")
    assert [f for f in check.check(spec) if f.severity == "error"] == []
    assert spec.config["implementations"][0]["language"] == "python"
    home = Path.home()
    assert (home / ".claude/skills/syseng").resolve() == init.SKILL                 # the machine's toolkit
    for agent in ("spec-auditor", "spec-reasoning-check"):
        assert (home / f".claude/agents/{agent}.md").is_symlink()
    assert not (repo / ".claude/skills").exists() and not (repo / ".agents").exists()   # no copies here
    assert init.installed_harnesses(repo) == ["claude-code"]
    assert os.access(repo / ".syseng/hook", os.X_OK) and not (repo / ".syseng/spec").exists()
    hooks = json.loads((repo / ".claude/settings.json").read_text())["hooks"]
    assert set(hooks) == {"PreToolUse", "Stop", "UserPromptSubmit"}


def test_init_says_when_spec_is_not_on_the_path(repo, tmp_path, monkeypatch):
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    notes = [s for s in init.run(repo, ["claude-code"]) if s.status == "note"]
    assert notes and "pipx install" in notes[0].note


def test_init_removes_the_launcher_earlier_setups_wrote(repo, machine):
    old = repo / ".syseng/spec"
    old.parent.mkdir()
    old.write_text("#!/bin/sh\n# Runs the spec toolkit for this repository. Written by `spec init`; commit it.\n")
    assert _statuses(init.run(repo, ["claude-code"]))[".syseng/spec"] == "removed"
    assert not old.exists()


def test_init_again_changes_nothing(repo, machine):
    init.run(repo, ["claude-code"])
    again = init.run(repo, ["claude-code"])
    assert {s.status for s in again} <= {"unchanged", "kept"}


def test_init_keeps_other_settings_and_hooks(repo, machine):
    settings = repo / ".claude/settings.json"
    settings.parent.mkdir()
    theirs = {"type": "command", "command": "./lint.sh"}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [theirs]}]}}))
    init.run(repo, ["claude-code"])
    init.run(repo, ["claude-code"])
    data = json.loads(settings.read_text())
    assert data["model"] == "opus"
    pre = data["hooks"]["PreToolUse"]
    assert pre[0] == {"matcher": "Bash", "hooks": [theirs]}
    ours = [h["command"] for g in pre for h in g["hooks"] if ".syseng/hook" in h["command"]]
    assert sorted(c.split()[-1] for c in ours) == ["read-guard", "spec-guard"]   # each once, after two runs


def test_init_refuses_unreadable_settings(repo, machine):
    settings = repo / ".claude/settings.json"
    settings.parent.mkdir()
    settings.write_text("{not json")
    with pytest.raises(init.InitError, match="settings.json"):
        init.run(repo, ["claude-code"])
    assert settings.read_text() == "{not json"


def test_init_keeps_other_antigravity_hooks(repo, machine):
    hooks = repo / ".agents/hooks.json"
    hooks.parent.mkdir()
    theirs = {"PreToolUse": [{"matcher": "run_command", "hooks": [{"command": "./lint.sh"}]}]}
    hooks.write_text(json.dumps({"lint": theirs, "syseng": {"Stop": [{"command": "an older setup's"}]}}))
    init.run(repo, ["antigravity"])
    data = json.loads(hooks.read_text())
    assert data["lint"] == theirs and set(data) == {"lint", "syseng"}
    assert set(data["syseng"]) == {"PreToolUse", "Stop", "PreInvocation"} and "older" not in hooks.read_text()
    data["syseng"]["enabled"] = False                                          # a person turned them off
    hooks.write_text(json.dumps(data))
    init.run(repo, ["antigravity"])
    assert json.loads(hooks.read_text())["syseng"]["enabled"] is False


def test_check_reports_installed_files_that_drifted(repo, machine):
    init.run(repo, ["claude-code"])
    (repo / ".syseng/hook").write_text("edited")
    steps = init.run(repo, ["claude-code"], check_only=True)
    assert _statuses(steps)[".syseng/hook"] == "differs"
    assert (repo / ".syseng/hook").read_text() == "edited"                     # check writes nothing


def test_antigravity_gets_its_hooks_subagent_and_skill_link_without_claude_code_glue(repo, machine):
    steps = init.run(repo, ["antigravity"])
    assert any(s.status == "note" and s.path == "~/.gemini/config" for s in steps)      # no Antigravity here yet
    (Path.home() / ".gemini/config").mkdir(parents=True)
    init.run(repo, ["antigravity"])
    assert (Path.home() / ".gemini/config/skills/syseng").resolve() == init.SKILL
    assert os.access(repo / ".syseng/hook", os.X_OK)
    files = {p.relative_to(repo).as_posix() for p in (repo / ".agents").rglob("*") if p.is_file()}
    assert files == {".agents/hooks.json", ".agents/agents/spec-reasoning-check.md",
                     ".agents/agents/spec-reasoning-check.hooks.json"}
    assert not (repo / ".claude").exists() and not (Path.home() / ".claude").exists()


def test_existing_spec_is_left_alone(spec, machine):
    root = spec.write()
    before = (root / "elements/SYS/element.yaml").read_text()
    steps = init.run(root.parent, ["claude-code"])
    assert _statuses(steps)["spec/"] == "kept"
    assert (root / "elements/SYS/element.yaml").read_text() == before


def test_hermes_gets_its_link_and_the_note_that_no_hooks_run(repo, machine):
    steps = init.run(repo, ["hermes"])
    assert any(s.status == "note" and s.path == "~/.hermes" for s in steps)      # no Hermes here yet
    (Path.home() / ".hermes").mkdir()
    init.run(repo, ["hermes"])
    assert (Path.home() / ".hermes/skills/syseng").resolve() == init.SKILL
    text = (repo / "AGENTS.md").read_text()
    assert "no toolkit hooks run" in text and "Spec guard" not in text
    for duty in ("Record the engineer's locks yourself", "only with `spec edit`", "run `spec check` before you report"):
        assert duty in text
    assert not (repo / ".claude").exists() and not (repo / ".agents").exists()


def test_the_instructions_say_what_each_harness_hooks_do(repo, machine):
    init.run(repo, ["claude-code", "antigravity"])
    text = (repo / "AGENTS.md").read_text()
    for hook, does in (("Spec guard", "is refused, and the refusal names the command"),
                       ("Done gate", "you're sent back once"), ("Lock reader", "is recorded as their lock")):
        assert hook in text and does in text
    assert "In Claude Code and Antigravity, the toolkit's hooks" in text and "no toolkit hooks run" not in text
    init.run(repo, ["hermes"])                                # naming one more adds it
    text = (repo / "AGENTS.md").read_text()
    assert "In Claude Code and Antigravity, the toolkit's hooks" in text and "In other harnesses no toolkit hooks run" in text
    assert cli.main(["init", "--repo", str(repo), "--check"]) == 0


@pytest.mark.parametrize("harnesses", [["claude-code"], ["claude-code", "antigravity"]])
def test_older_per_repository_installs_move_to_the_machine(repo, machine, harnesses):
    for rel in (".claude/skills/syseng", ".agents/skills/syseng"):
        (repo / rel).mkdir(parents=True)
        (repo / rel / "SKILL.md").write_text("---\nname: syseng\n---\nold copy\n")
    (repo / ".claude/agents").mkdir()
    (repo / ".claude/agents/spec-auditor.md").write_text("---\nname: spec-auditor\n---\n")
    (repo / ".agents/skills/benchmarking").mkdir()                             # someone else's skill stays
    steps = _statuses(init.run(repo, harnesses))
    for rel in (".claude/skills/syseng", ".agents/skills/syseng", ".claude/agents/spec-auditor.md"):
        assert steps[rel] == "removed" and not (repo / rel).exists()
    assert (repo / ".agents/skills/benchmarking").is_dir() and not (repo / ".claude/skills").exists()
    assert steps["~/.claude/skills/syseng"] == "created"
    assert _statuses(init.run(repo, init.installed_harnesses(repo)))["~/.claude/skills/syseng"] == "unchanged"


def test_skills_and_agents_of_your_own_are_left_alone(repo, machine):
    own = Path.home() / ".claude/skills/syseng"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text("mine")
    steps = init.run(repo, ["claude-code"])
    assert any(s.status == "note" and s.path == "~/.claude/skills/syseng" for s in steps)
    assert (own / "SKILL.md").read_text() == "mine"


def test_a_plain_rerun_refreshes_every_installed_harness(repo, machine):
    init.run(repo, ["claude-code", "hermes"])
    (repo / ".syseng/hook").write_text("stale")
    assert cli.main(["init", "--repo", str(repo)]) == 0
    assert all(s.status != "differs" for s in init.run(repo, ["claude-code", "hermes"], check_only=True))


def test_init_points_every_session_at_the_skill(repo, machine):
    (repo / "AGENTS.md").write_text("# Project rules\n\nBe kind to the build.\n")
    init.run(repo, ["claude-code"])
    text = (repo / "AGENTS.md").read_text()
    assert text.startswith("# Project rules\n\nBe kind to the build.\n\n<!-- syseng:")
    assert "follow the `syseng` skill" in text and "`spec edit`" in text
    init.run(repo, ["claude-code"])
    assert (repo / "AGENTS.md").read_text() == text                  # a re-run changes nothing


def test_the_section_is_spaced_as_markdown_formatters_space_it():
    begin, body, end = re.fullmatch(r"# Instructions for agents\n\n(<!--.*?-->)\n(.*)\n(<!-- /syseng -->)\n", init.merge_instructions(None), re.S).groups()
    assert body.startswith("\n## ") and body.endswith("\n") and "\n\n\n" not in body


def test_markdown_setup_writes_follows_the_linters_rules(repo, machine):
    """What markdownlint asks for that a formatter doesn't put right: a title first (MD041), and a language on each fenced
    block (MD040)."""
    init.run(repo, list(init.HARNESSES))
    written = [*repo.rglob("*.md"), *init.AGENT_DEFINITIONS.glob("*.md")]
    assert {p.name for p in written} == {"AGENTS.md", "spec-reasoning-check.md", "spec-auditor.md"}
    for path in written:
        text = re.sub(r"\A---\n.*?\n---\n", "", path.read_text(), flags=re.S).lstrip("\n")
        assert re.match(r"# \S", text), path
        assert len(re.findall(r"^# ", text, re.M)) == 1, path
        assert all(re.fullmatch(r"```\w+", fence) for fence in re.findall(r"^ *(```.*)$", text, re.M)[::2]), path


def test_init_leaves_a_claude_md_that_includes_agents_md(repo, machine):
    (repo / "AGENTS.md").write_text("rules\n")
    (repo / "CLAUDE.md").write_text("@AGENTS.md\n")
    init.run(repo, ["claude-code"])
    assert (repo / "CLAUDE.md").read_text() == "@AGENTS.md\n" and "syseng" in (repo / "AGENTS.md").read_text()


def test_a_harness_that_ignores_claude_md_gets_an_agents_md(repo, machine):
    (repo / "CLAUDE.md").write_text("rules\n")
    init.run(repo, ["claude-code"])
    assert "syseng" in (repo / "CLAUDE.md").read_text() and not (repo / "AGENTS.md").exists()
    init.run(repo, ["claude-code", "antigravity"])
    assert "follow the `syseng` skill" in (repo / "AGENTS.md").read_text()


def test_init_can_leave_instruction_files_alone(repo, machine):
    init.run(repo, ["claude-code"], instructions=False)
    assert not (repo / "AGENTS.md").exists()
    assert not [s for s in init.run(repo, ["claude-code"], check_only=True) if s.status == "differs"]


def test_agents_may_run_the_everyday_commands_without_asking(repo, machine):
    init.run(repo, ["claude-code"])
    init.run(repo, ["claude-code"])
    allow = json.loads((repo / ".claude/settings.json").read_text())["permissions"]["allow"]
    assert allow == [f"Bash(spec {c} *)" for c in ("status", "check", "show", "render", "edit", "change", "decide",
                                                  "propose")]   # not lock or resolve, which record the engineer's acts


def test_a_toolkit_installed_with_nix_is_linked_through_the_profile(tmp_path, monkeypatch):
    store = tmp_path / "nix/store"
    pkg = store / "abc123-syseng-0.1.0" / "lib/python3.13/site-packages/syseng/skill"
    pkg.mkdir(parents=True)
    profile = tmp_path / "profile"
    (profile / "lib/python3.13/site-packages").mkdir(parents=True)
    (profile / "lib/python3.13/site-packages/syseng").symlink_to(pkg.parent)
    monkeypatch.setattr(init, "NIX_STORE", str(store) + "/")
    monkeypatch.setattr(init, "profile_roots", lambda: [tmp_path / "nowhere", profile])
    assert init.stable(pkg) == profile / "lib/python3.13/site-packages/syseng/skill"   # follows `nix profile upgrade`
    elsewhere = tmp_path / "checkout/src/syseng/skill"
    assert init.stable(elsewhere) == elsewhere                                          # a checkout is linked as is
    monkeypatch.setattr(init, "profile_roots", lambda: [])
    assert init.stable(pkg) == pkg                                                      # no profile: the store path


def test_text_after_the_section_survives_a_refresh_unchanged():
    after = "\n## Our own notes\n\nKeep these.\n"
    text = init.merge_instructions("# Project\n") + after
    assert init.merge_instructions(text) == text                                       # CLI-10: other text unchanged


def test_language_is_guessed_from_tests_when_the_root_has_no_build_file(tmp_path):
    (tmp_path / "app" / "tests").mkdir(parents=True)
    (tmp_path / "app" / "tests" / "test_x.py").write_text("def test_x():\n    pass\n")
    assert init._guess_language(tmp_path) == ("python", "guessed from 1 Python test file")
    assert init._guess_language(tmp_path / "app" / "tests" / "nothing")[0] == "main"
