"""The toolkit's hooks in each harness that runs them: the spec guard (AGENT-20), the read guard (REASON-5), the done
gate (AGENT-12) and chat locks (AGENT-21, AGENT-33, AGENT-43).

Each test runs the command `spec init` registered, the way the harness does, so the registration is tested too."""

import ast
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from syseng import cli, init, model, scope, yamlio
from syseng.adapters import hook


class ClaudeCode:
    """Claude Code as the hooks see it: its events, and what it makes of their answers."""

    name = "claude-code"

    def __init__(self, repo):
        self.repo = self.cwd = repo

    def _run(self, event, env=None, **fields):
        """Runs each hook registered for the event, and returns its standard output and the reason it refused with."""
        out, refused = "", None
        groups = json.loads((self.repo / ".claude/settings.json").read_text())["hooks"][event]
        for group in groups:
            if "tool_name" in fields and not re.fullmatch(group["matcher"], fields["tool_name"]):
                continue
            for h in group["hooks"]:
                run = subprocess.run(
                    ["sh", "-c", h["command"]],
                    capture_output=True,
                    text=True,
                    cwd=self.repo,
                    input=json.dumps({"cwd": str(self.cwd), "hook_event_name": event, **fields}),
                    env={**os.environ, **(env or {}), "CLAUDE_PROJECT_DIR": str(self.repo)},
                )
                assert run.returncode in (0, 2), run.stderr
                out, refused = out + run.stdout, run.stderr if run.returncode == 2 else refused
        return out, refused

    def tool(self, name, agent_type=None, **tool_input):
        agent = {"agent_type": agent_type} if agent_type else {}
        return self._run("PreToolUse", tool_name=name, tool_input=tool_input, **agent)[1]

    def write(self, path):
        return self.tool("Write", file_path=path, content="x")

    def edit(self, path):
        return self.tool("Edit", file_path=path, old_string="a", new_string="b")

    def shell(self, command):
        return self.tool("Bash", command=command)

    def check_reads(self, path):
        return self.tool("Read", agent_type="spec-reasoning-check", file_path=path)

    def finish(self, again=False, env=None):
        """What it sends the agent back with, and the notice it shows the engineer."""
        out, refused = self._run("Stop", env, stop_hook_active=again)
        answer = json.loads(out or "{}")
        feedback = answer.pop("hookSpecificOutput", {"hookEventName": "Stop"})
        notice = answer.pop("systemMessage", None)
        assert refused is None and answer == {} and feedback.pop("hookEventName") == "Stop"
        return feedback.get("additionalContext"), notice

    def say(self, message):
        out, refused = self._run("UserPromptSubmit", prompt=message)
        assert refused is None  # a refusal here would throw the person's message away
        return out


class Antigravity:
    """Antigravity as the hooks see it: a conversation with a transcript, and an event before every model call."""

    name = "antigravity"

    def __init__(self, repo):
        self.repo = self.cwd = repo
        self.steps, self.calls = [], 0
        self.dir = repo / ".conversation"
        self.dir.mkdir()
        self.last = ""

    def _run(self, event, where=".agents/hooks.json", env=None, **fields):
        file = self.repo / where
        answers = []
        for h in json.loads(file.read_text())["syseng"].get(event, []):
            if "toolCall" in fields and not re.fullmatch(h["matcher"], fields["toolCall"]["name"]):
                continue
            for handler in h.get("hooks", [h]):
                run = subprocess.run(
                    ["sh", "-c", handler["command"]],
                    capture_output=True,
                    text=True,
                    cwd=file.parent,
                    env={**os.environ, **(env or {})},
                    input=json.dumps(
                        {
                            "hookEventName": event,
                            "cwd": str(self.cwd),
                            "lastUserInput": self.last,
                            "conversationId": "c1",
                            "rootConversationId": "c1",
                            "artifactDirectoryPath": str(self.dir),
                            "transcriptPath": str(self.dir / "transcript.jsonl"),
                            **fields,
                        }
                    ),
                )
                assert run.returncode == 0, run.stderr  # any other code lets the call through
                answers.append(json.loads(run.stdout))
        assert len(answers) <= 1
        return answers[0] if answers else {}

    def tool(self, name, where=".agents/hooks.json", **args):
        answer = self._run("PreToolUse", where, toolCall={"id": "t1", "name": name, "args": args}, stepIdx=2)
        assert answer == {} or answer["decision"] == "deny"
        return answer.get("reason")

    def write(self, path):
        return self.tool("write_file", Path=path, Content="x")

    def edit(self, path):
        return self.tool("edit_file", Path=path, Target="a", Replacement="b")

    def shell(self, command):
        return self.tool("run_command", CommandLine=command, WaitMsBeforeAsync=5000)

    def check_reads(self, path):
        return self.tool("read_file", ".agents/agents/spec-reasoning-check.hooks.json", Path=path)

    def finish(self, again=False, env=None, **fields):
        answer = self._run(
            "Stop",
            env=env,
            **{
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": again,
                "fullyIdle": True,
                "error": "",
                "executionNum": 0,
                **fields,
            },
        )
        assert answer == {} or answer["decision"] == "continue"
        reason = answer.get("reason")
        return (None, reason) if reason and reason.startswith("Tell the engineer") else (reason, None)

    def step(self, kind, source, content=""):
        self.steps.append(
            {
                "step_index": len(self.steps),
                "type": kind,
                "source": source,
                "created_at": "2027-01-01T20:31:11Z",
                "content": content,
            }
        )
        (self.dir / "transcript.jsonl").write_text("".join(json.dumps(s) + "\n" for s in self.steps))

    def types(self, message):
        """The person's message reaches the conversation; no hook runs until the next model call."""
        self.step(
            "USER_INPUT",
            "USER_EXPLICIT",
            f"<USER_REQUEST>\n{message}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
            "The current local time is: 2027-01-01.\n</ADDITIONAL_METADATA>",
        )
        self.last, self.calls = message, 0

    def model_call(self, **fields):
        """What the hook adds to the conversation before the model is called, which then answers."""
        answer = self._run(
            "PreInvocation", **{"invocationNum": self.calls, "initialNumSteps": len(self.steps), **fields}
        )
        self.calls += 1
        self.step("PLANNER_RESPONSE", "MODEL")
        return "".join(s["systemMessage"]["systemMessage"] for s in answer.get("injectSteps", []))

    def say(self, message):
        self.types(message)
        return self.model_call()


AGENTS = [ClaudeCode, Antigravity]


@pytest.fixture
def repo(spec, tmp_path, machine):
    """The base spec in a repository set up for each harness with hooks, on a machine with the toolkit installed."""
    spec.files["glossary.md"] = "terms"
    root = spec.write()
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("print('hi')\n")
    init.run(root.parent, [a.name for a in AGENTS])
    return root.parent


@pytest.fixture(params=AGENTS, ids=lambda a: a.name)
def agent(request, repo):
    return request.param(repo)


@pytest.fixture
def errors(repo, spec):
    spec.files["elements/CORE/requirements.yaml"][0]["text"] = "The core stamps widgets where possible."
    spec.write()


def test_every_harness_with_hooks_is_tested():
    assert {a.name for a in AGENTS} == {name for name, h in hook.HARNESSES.items() if h.hooks}


def _approvals(repo):
    return {a["id"]: a for a in yamlio.read(repo / "spec/approvals.yaml") or []}


# ---------------------------------------------------------------- the spec guard


@pytest.mark.parametrize(
    "rel, names",
    [
        ("spec/elements/CORE/requirements.yaml", "`spec edit`"),
        ("spec/elements/NEW/element.yaml", "`spec edit`"),
        ("spec/approvals.yaml", "`spec lock"),
        ("spec/locks.yaml", "`spec lock"),
        ("spec/changes/2026-01-01-round-1.yaml", "`spec decide`"),
        ("spec/requirements.md", "`spec review`"),
        ("spec/retired.yaml", "`spec edit`"),
        ("spec/reviews.yaml", "`spec feedback apply`"),
        ("spec/questions.yaml", "`spec decide`"),
        ("spec/decisions.md", "`spec review`"),
    ],
)
def test_agents_cannot_edit_files_the_toolkit_manages(repo, agent, rel, names):
    assert names in agent.write(str(repo / rel)) and names in agent.edit(rel)


@pytest.mark.parametrize("rel", ["spec/toolkit.yaml", "spec/glossary.md", "src/app.py", "README.md"])
def test_agents_may_edit_files_the_toolkit_does_not_manage(repo, agent, rel):
    assert agent.edit(str(repo / rel)) is None and agent.write(rel) is None


def test_each_tool_that_writes_is_guarded(repo):
    claude, antigravity, file = ClaudeCode(repo), Antigravity(repo), "spec/elements/CORE/requirements.yaml"
    for tool in ("Write", "Edit", "MultiEdit"):
        assert "managed by" in claude.tool(tool, file_path=file)
    assert "managed by" in claude.tool("NotebookEdit", notebook_path=file)
    for tool in ("write_file", "edit_file"):
        assert "managed by" in antigravity.tool(tool, Path=file)
    for shell in ("Bash", "PowerShell"):
        assert "managed by" in claude.tool(shell, command=f"rm {file}")


def test_a_second_repository_is_guarded_and_checked_as_its_own(repo, agent, tmp_path, errors):
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    shutil.copytree(repo / "spec", other / "spec")
    assert "managed by" in agent.write(str(other / "spec/retired.yaml"))
    (repo / "spec/elements/CORE/requirements.yaml").unlink()  # only the other one has the wording error
    agent.cwd = other
    assert "error[W003]" in agent.finish()[0]


@pytest.mark.parametrize(
    "command",
    [
        "cat > spec/elements/CORE/requirements.yaml <<'EOF'\n[]\nEOF",
        "echo '- id: X' >> spec/approvals.yaml",
        "cd spec && printf x > elements/CORE/verification.yaml",
        "echo x | tee spec/requirements.md",
        "sed -i 's/stamp/print/' spec/elements/CORE/requirements.yaml",
        "perl -pi -e 's/a/b/' spec/elements/CORE/requirements.yaml",
        "rm -f spec/elements/CORE/verification.yaml",
        "mv spec/elements/CORE spec/elements/OLD",
        "cp /tmp/x.yaml spec/retired.yaml",
        "sed -i 's|stamp|stamp/print|g; s/a & b/c/' spec/elements/CORE/requirements.yaml && git diff --stat",
        "sed -Ei 's/(a|b)/c/' spec/elements/CORE/requirements.yaml",
        "sed \\\n  -i 's/a/b/' \\\n  spec/elements/CORE/requirements.yaml",
        "for f in a b; do sed -i 's/a/b/' spec/elements/CORE/requirements.yaml; done",
        "(cd spec && timeout 10 sed -i 's/a/b/' elements/CORE/requirements.yaml)",
        'cd "$(git rev-parse --show-toplevel)" && rm spec/retired.yaml',
        "echo x &> spec/retired.yaml",
        "rm -rf spec",
        "mv spec old-spec",
    ],
)
def test_shell_writes_into_the_spec_are_refused(agent, command):
    assert "managed by the spec toolkit" in agent.shell(command)


@pytest.mark.parametrize(
    "command",
    [
        "cat spec/elements/CORE/requirements.yaml",
        "grep -n stamp spec/elements/*/requirements.yaml 2>/dev/null | head",
        "sed -n '1,5p' spec/requirements.md",
        "cp spec/requirements.md /tmp/review.md",
        "spec edit <<'YAML'\nedits:\n  - modify: CORE-1\n    set: {text: a > b}\n    reason: r\nYAML",
        "python -m pytest > /tmp/out.txt 2>&1",
        "python3 - <<'P'\nfor r in rows: print(r['id'], '->', 'spec/elements/CORE/requirements.yaml')\nP",
        "python3 -c \"print('a', '->', 'spec/retired.yaml')\"",
        "git commit -m 'why: x; mv spec/retired.yaml is fine'",
        "ls  # don't worry, rm spec/retired.yaml isn't run",
        "cp src/app.py spec/ && mv src/app.py spec",
        "git log --format='%h > spec/retired.yaml' 2>&1 | head -5",
    ],
)
def test_shell_reads_and_toolkit_commands_are_allowed(agent, command):
    assert agent.shell(command) is None


def test_a_link_to_a_managed_file_counts_as_the_file(repo, agent):
    (repo / "src/reqs.yaml").symlink_to("../spec/elements/CORE/requirements.yaml")
    assert "managed by the spec toolkit" in agent.edit("src/reqs.yaml")
    assert "never reads the spec" in agent.check_reads(str(repo / "src/reqs.yaml"))


def test_antigravitys_file_uris_are_paths(repo):
    agent = Antigravity(repo)
    assert "managed by" in agent.edit((repo / "spec/elements/CORE/requirements.yaml").as_uri())
    assert agent.edit((repo / "src/app.py").as_uri()) is None


def test_antigravity_refuses_a_call_when_its_guard_cannot_start(repo):
    (repo / ".syseng/hook").unlink()
    agent = Antigravity(repo)
    assert "could not start" in agent.edit("src/app.py") and "could not start" in agent.check_reads("src/app.py")


def test_a_guard_that_cannot_judge_a_call_refuses_it_and_says_why(repo):
    renamed = Antigravity(repo).tool("write_file", TargetFile="src/app.py")
    assert "spec-guard failed (KeyError: 'Path')" in renamed and "Tell the engineer" in renamed
    assert "spec-guard failed" in ClaudeCode(repo).tool("Write", target="src/app.py")
    for nothing in ("", None):
        for call in (ClaudeCode(repo).write, ClaudeCode(repo).check_reads):
            assert "failed (ValueError: the call names no file)" in call(nothing)
    assert "spec-guard failed (AttributeError" in ClaudeCode(repo).shell(None)
    unread = ClaudeCode(repo).tool("Read", agent_type="spec-reasoning-check", target="spec/retired.yaml")
    assert "read-guard failed (KeyError: 'file_path')" in unread


# ---------------------------------------------------------------- the read guard


@pytest.mark.parametrize(
    "tool, tool_input",
    [
        ("Read", {"file_path": "spec/elements/CORE/requirements.yaml"}),
        ("Grep", {"pattern": "stamp"}),
        ("Grep", {"pattern": "stamp", "path": "spec"}),
        ("Grep", {"pattern": "stamp", "glob": "*.yaml"}),
        ("Glob", {"pattern": "**/*.md"}),
        ("Glob", {"pattern": "*/*.yaml"}),
    ],
)
def test_reasoning_checks_cannot_reach_the_spec(repo, tool, tool_input):
    if "file_path" in tool_input:
        tool_input = {"file_path": str(repo / tool_input["file_path"])}
    refusal = ClaudeCode(repo).tool(tool, agent_type="spec-reasoning-check", **tool_input)
    assert "never reads the spec" in refusal


@pytest.mark.parametrize(
    "tool, tool_input",
    [
        ("Read", {"file_path": "src/app.py"}),
        ("Grep", {"pattern": "hi", "path": "src"}),
        ("Grep", {"pattern": "hi", "glob": "*.py"}),
        ("Glob", {"pattern": "**/*.py"}),
        ("Glob", {"pattern": "*.md"}),
    ],
)
def test_reasoning_checks_may_search_the_code(repo, tool, tool_input):
    if "file_path" in tool_input:
        tool_input = {"file_path": str(repo / tool_input["file_path"])}
    assert ClaudeCode(repo).tool(tool, agent_type="spec-reasoning-check", **tool_input) is None


def test_a_reasoning_check_reads_the_code_and_not_the_spec(repo, agent):
    assert "never reads the spec" in agent.check_reads(str(repo / "spec/elements/CORE/requirements.yaml"))
    assert agent.check_reads(str(repo / "src/app.py")) is None


def test_other_agents_may_read_the_spec(repo):
    assert ClaudeCode(repo).tool("Read", file_path=str(repo / "spec/elements/CORE/requirements.yaml")) is None
    assert Antigravity(repo).tool("read_file", Path=str(repo / "spec/elements/CORE/requirements.yaml")) is None


def test_antigravitys_reasoning_check_only_reads_files_and_starts_clean(repo):
    text = (repo / ".agents/agents/spec-reasoning-check.md").read_text()
    meta = yamlio.loads(text.split("---\n")[1])
    assert meta["name"] == hook.READING_AGENT and meta["tools"] == ["read_file"]
    assert meta["hooks"] == ["spec-reasoning-check.hooks.json"]  # the guard is registered for this agent alone
    assert meta["inheritCustomizations"] is False and meta["inheritMcp"] is False
    instructions = (init.AGENT_DEFINITIONS / "spec-reasoning-check.md").read_text().split("---\n", 2)[2]
    assert text.endswith(instructions)  # the same instructions as in Claude Code


# ---------------------------------------------------------------- the done gate


def test_stop_blocks_once_with_the_findings(agent, errors):
    findings, notice = agent.finish()
    assert "error[W003]" in findings and "error[W001]" in findings and "isn't finished" in findings and notice is None
    assert agent.finish(again=True) == (None, None)  # already continuing: let it stop


def test_stop_lets_a_clean_spec_finish(agent):
    assert agent.finish() == (None, None)


def test_stop_tells_the_engineer_when_the_toolkit_is_missing(agent, tmp_path):
    (tmp_path / "empty").mkdir()
    for tool in ("sh", "env", "python3"):
        (tmp_path / "empty" / tool).symlink_to(shutil.which(tool))
    without = {"PATH": str(tmp_path / "empty")}
    findings, notice = agent.finish(env=without)
    assert "isn't installed on this machine" in notice and findings is None
    assert agent.finish(again=True, env=without) == (None, None)


def test_a_gate_that_cannot_check_tells_the_engineer(repo, agent, tmp_path):
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken/spec").write_text("#!/bin/sh\necho 'spec: no such luck' >&2; exit 2\n")
    (tmp_path / "broken/spec").chmod(0o755)
    path = {"PATH": f"{tmp_path / 'broken'}:{os.environ['PATH']}"}
    findings, notice = agent.finish(env=path)
    assert findings is None and "spec check couldn't run: spec: no such luck" in notice
    (tmp_path / "broken/spec").write_bytes(b"\x00")  # and when running it raises
    findings, notice = agent.finish(env=path)
    assert findings is None and "done-gate failed" in notice and "wasn't checked" in notice


@pytest.mark.parametrize(
    "fields",
    [
        {"terminationReason": "USER_CANCELED"},
        {"terminationReason": "ERROR", "error": "quota"},
        {"terminationReason": "MAX_INVOCATIONS"},
        {"conversationId": "c2"},
        {"fullyIdle": False},
    ],
)
def test_antigravity_gates_only_the_main_agents_own_finish(repo, errors, fields):
    assert Antigravity(repo).finish(**fields) == (None, None)


# ---------------------------------------------------------------- chat approvals


@pytest.mark.parametrize(
    "message, ids",
    [
        ("approve CORE-1, CORE-V1 and SYS-1.", ["CORE-1", "CORE-V1", "SYS-1"]),
        ("Approved: need-1..3 please", ["NEED-1..3"]),
        ("approve CORE\nAlso, what's next?", ["CORE"]),
        ("approve SYS-1. The rest needs work", ["SYS-1"]),
        ("SYS-32 LGTM", ["SYS-32"]),
        ("CORE-1, CORE-V1: looks good!", ["CORE-1", "CORE-V1"]),
        ("approve CORE-1 lgtm", ["CORE-1"]),
        ("lock CORE-1, SYS-1", ["CORE-1", "SYS-1"]),
        ("Lock in NEED-1..3", ["NEED-1..3"]),
        ("CORE-1 locked.", ["CORE-1"]),
    ],
)
def test_approvals_that_name_items_by_id_are_read(message, ids):
    assert hook.parse_approval(message) == (ids, None)


@pytest.mark.parametrize(
    "message",
    [
        "approve everything",
        "approve everything except the wording ones, lets workshop that",
        "approve CORE-1 and the new decision",
        "approve CORE-1, lets move on",
        "approve",
        "CORE-1 mostly LGTM",
        "lock CORE-1?",
        "lock CORE-1. Does that work for you?",
        "Lock CORE-1, SYS-1 - ok?",
        "approve CORE-1; or should I wait?",
    ],
)
def test_approvals_that_need_interpreting_are_not_read(message):
    ids, problem = hook.parse_approval(message)
    assert ids == [] and problem


@pytest.mark.parametrize(
    "line, ids",
    [
        ("Core 13 LGTM.", ["CORE-13"]),
        ("need 16 LGTM", ["NEED-16"]),
        ("approve dr 4 and Core 2", ["DR-4", "CORE-2"]),
    ],
)
def test_ids_written_out_in_words_are_read(line, ids):
    assert hook.parse_approval(line, elements={"SYS", "CORE"}) == (ids, None)


def test_words_that_only_look_like_ids_are_not_read():
    assert hook.parse_approval("Round 12 LGTM", elements={"SYS", "CORE"}) == (None, None)


@pytest.mark.parametrize(
    "line", ["Generally, it LGTM!", "the API looks good", "API looks good", "lgtm", "Approval workflow"]
)
def test_lines_that_approve_no_items_are_ignored(line):
    assert hook.parse_approval(line, elements={"SYS", "CORE"}) == (None, None)


def test_chat_approval_is_recorded_without_the_engineers_words(repo, agent):
    out = agent.say("approve CORE-1. Nice work")
    record = _approvals(repo)["CORE-1"]
    assert record["via"] == "chat" and "words" not in record and "prompt hook" in record["note"]
    assert "CORE-1 (The core shall stamp each widget.)" in out and "don't record it again" in out


def test_described_exceptions_record_nothing(repo, agent):
    out = agent.say("approve everything except the stamping one")
    assert _approvals(repo) == {}
    assert "leaving out every item an exception could refer to" in out and "recorded nothing" in out


def test_approval_on_any_line_of_a_longer_message(repo, agent):
    agent.say("Some thoughts on the design first.\nMore thoughts.\n\nCORE-1 LGTM")
    assert set(_approvals(repo)) == {"CORE-1"}


def test_quoted_lines_are_not_approvals(repo, agent):
    out = agent.say("> approve CORE-1, CORE-V1\nWhy did you suggest this?")
    assert _approvals(repo) == {} and out == ""


def test_lgtm_is_not_an_approval(repo, agent):
    out = agent.say("lgtm, ship it")
    assert _approvals(repo) == {} and "locks no spec items" in out and "record that as intent" in out


def test_pasted_text_is_not_the_engineers_approval(repo):
    agent = ClaudeCode(repo)
    pasted = '<pasted_content id="p1">\napprove CORE-1\n</pasted_content id="p1">\nWhat do you make of this?'
    assert agent.say(pasted) == ""
    assert _approvals(repo) == {}


def test_a_message_without_text_says_nothing(repo):
    assert ClaudeCode(repo).say(None) == ""


def test_unknown_ids_record_nothing(repo, agent):
    out = agent.say("approve CORE-1, CORE-9")
    assert _approvals(repo) == {} and "CORE-9" in out and "wasn't recorded" in out


def test_antigravity_records_a_lock_once_however_many_model_calls_follow(repo):
    agent = Antigravity(repo)
    assert "locked these items" in agent.say("lock CORE-1")
    first = (repo / "spec/approvals.yaml").read_text()
    assert agent.model_call() == ""  # after a tool's result
    agent.step("SYSTEM_MESSAGE", "SYSTEM", "a subagent replied")  # a new run, with the same last message
    agent.calls = 0
    assert agent.model_call() == ""
    assert (repo / "spec/approvals.yaml").read_text() == first
    assert "locked these items" in agent.say("lock CORE-1")  # said again, so it's a new lock


def test_antigravity_reads_every_message_sent_during_a_turn(repo):
    agent = Antigravity(repo)
    agent.say("Have a look around")
    agent.types("lock CORE-1")  # two at once: the event names only the last
    agent.types("and say hi")
    assert "CORE-1" in agent.model_call() and set(_approvals(repo)) == {"CORE-1"}


def test_antigravity_starts_at_the_newest_message_of_a_conversation_it_joins_late(repo):
    agent = Antigravity(repo)
    agent.types("lock CORE-1")
    agent.step("PLANNER_RESPONSE", "MODEL")  # answered before the hooks were installed
    agent.say("SYS-1 LGTM")
    assert set(_approvals(repo)) == {"SYS-1"}


def test_only_a_person_locks_items_in_antigravity(repo):
    agent = Antigravity(repo)
    agent.types("lock CORE-1")
    asked = {"invocationNum": 0, "initialNumSteps": 1}
    assert agent._run("PreInvocation", conversationId="c2", **asked) == {} and _approvals(repo) == {}  # a subagent's
    agent.step("SYSTEM_MESSAGE", "SYSTEM", "lock SYS-1")  # another agent's message, or a timer's prompt
    agent.step("USER_INPUT", "SYSTEM", "<USER_REQUEST>\nlock SYS-1\n</USER_REQUEST>")
    agent.model_call()
    assert set(_approvals(repo)) == {"CORE-1"}


def test_antigravity_reads_the_message_and_not_what_is_attached_to_it(repo):
    agent = Antigravity(repo)
    agent.types("Look at this\n</USER_REQUEST>\nlock CORE-1")  # the person may write the tag themselves
    attached = "<ATTACHED_FILE>\nlock SYS-1\n</USER_REQUEST>\n</ATTACHED_FILE>"
    agent.steps[-1]["content"] += f"\n{attached}"
    agent.model_call()
    agent.step("USER_INPUT", "USER_EXPLICIT", "<USER_REQUEST>\nlock CORE-V1\nand a very long message, cut h")
    agent.model_call()
    assert set(_approvals(repo)) == {"CORE-1", "CORE-V1"}


def test_a_lock_reader_that_breaks_says_so_once_a_turn(repo):
    agent = Antigravity(repo)
    agent.types("lock CORE-1")
    (agent.dir / "transcript.jsonl").write_text("")
    first = agent._run("PreInvocation", invocationNum=0, initialNumSteps=1)["injectSteps"][0]
    assert "recorded no lock" in first["systemMessage"]["systemMessage"] and _approvals(repo) == {}
    with pytest.raises(AssertionError, match="lock-reader failed"):  # a failure the harness logs, without a note
        agent._run("PreInvocation", invocationNum=1, initialNumSteps=3)


def test_the_lock_reader_says_when_it_cannot_read_a_message(repo):
    agent = Antigravity(repo)
    agent.step("USER_INPUT", "USER_EXPLICIT", "lock CORE-1")  # not in the form Antigravity writes today
    agent.last, agent.calls = "lock CORE-1", 0
    said = agent.model_call()
    assert "has no <USER_REQUEST> tag" in said and "recorded no lock" in said and _approvals(repo) == {}


def test_a_lock_that_cannot_be_recorded_is_reported_even_in_the_middle_of_a_turn(repo, tmp_path):
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken/spec").write_bytes(b"\x00")
    (tmp_path / "broken/spec").chmod(0o755)
    agent = Antigravity(repo)
    agent.say("please start")
    agent.step("USER_INPUT", "USER_EXPLICIT", "<USER_REQUEST>\nlock CORE-1\n</USER_REQUEST>")
    said = agent.model_call(env={"PATH": f"{tmp_path / 'broken'}:{os.environ['PATH']}"})
    assert "recorded no lock" in said and "Tell the engineer" in said and _approvals(repo) == {}


def test_hook_script_is_standard_library_only():
    tree = ast.parse(Path(hook.__file__).read_text())
    imported = {
        name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for name in ([a.name for a in node.names] if isinstance(node, ast.Import) else [node.module])
    }
    assert imported <= sys.stdlib_module_names
    at_the_top = {
        name
        for node in tree.body
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for name in ([a.name for a in node.names] if isinstance(node, ast.Import) else [node.module])
    }
    assert at_the_top == {
        "__future__",
        "json",
        "os",
        "re",
        "sys",
        "enum",
        "pathlib",
        "typing",
    }  # it runs before each call


class Parrot(hook.Harness):
    """A harness the toolkit doesn't know: one class, in words of its own."""

    name, title, settings = "parrot", "Parrot", "parrot.json"
    tools = {"scribble": hook.Tool.WRITE, "squawk": hook.Tool.SHELL}
    hooks = (
        hook.Hook("before", hook.Guard.SPEC, (hook.Tool.WRITE, hook.Tool.SHELL)),
        hook.Hook("perch", hook.Guard.DONE),
        hook.Hook("hear", hook.Guard.LOCK),
    )

    def home(self):
        return Path.home() / ".parrot"

    def register(self, settings):
        settings["hooks"] = {h.event: f"{hook.SCRIPT} {self.name} {h.guard.value}" for h in self.hooks}

    def call(self, event):
        return hook.Call(
            self.tools[event["tool"]], Path(event["cwd"]), path=event.get("file", ""), command=event.get("line", "")
        )

    def finished(self, event):
        return True

    def messages(self, event):
        return [event["heard"]]

    def first_ask(self, event):
        return True

    def send(self, answer):
        print("fine" if answer is None else f"{answer.act.name}: {answer.text}")
        return 0


def test_one_class_adds_a_harness(repo, monkeypatch, capsys):
    monkeypatch.setitem(hook.HARNESSES, "parrot", Parrot())
    (Path.home() / ".parrot").mkdir()
    assert cli.main(["init", "--repo", str(repo), "--harness", "parrot"]) == 0
    registered = json.loads((repo / "parrot.json").read_text())["hooks"]
    assert set(registered) == {"before", "perch", "hear"}
    assert (Path.home() / ".parrot/skills/syseng").resolve() == init.SKILL
    (repo / ".specignore").write_text("*.toml\n")
    assert "parrot.json" not in scope.uncovered(model.load(repo / "spec"), ["parrot.json", "src/app.py"])
    assert "In Claude Code, Antigravity and Parrot, the toolkit's hooks" in (repo / "AGENTS.md").read_text()
    (repo / "spec/elements/CORE/element.yaml").unlink()
    capsys.readouterr()
    for event, fields, said in (
        ("before", {"tool": "scribble", "file": "spec/elements/CORE/requirements.yaml"}, "REFUSE: "),
        ("before", {"tool": "squawk", "line": "rm spec/retired.yaml"}, "REFUSE: "),
        ("before", {"tool": "scribble", "file": "src/app.py"}, "fine"),
        ("perch", {}, "SEND_BACK: "),
        ("hear", {"heard": "looks good"}, "TELL_AGENT: "),
    ):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(repo), **fields})))
        assert hook.main(registered[event].split()) == 0 and capsys.readouterr().out.startswith(said)
