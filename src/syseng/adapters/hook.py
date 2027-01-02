#!/usr/bin/env python3
"""The toolkit's hooks, and the agent harnesses it supports. `spec init` copies this file to .syseng/hook.

    hook <harness> spec-guard    refuses agents' direct edits to the files the toolkit manages (AGENT-20, DR-3)
    hook <harness> read-guard    keeps the reasoning-check subagent out of the spec directory (REASON-5, DR-42)
    hook <harness> done-gate     runs the checker when the agent tries to finish (AGENT-12, DR-4)
    hook <harness> lock-reader   records the locks a person names in chat (AGENT-21, AGENT-33, DR-41, DR-62)

A harness sends each event as JSON on standard input. Its class below reads the event into what a guard judges, and
puts the guard's answer in the form the harness expects, so the guards are the same everywhere. To support another
harness, add a class and list it in HARNESSES: `spec init` and the instruction file's text follow from it (DR-91).

It uses only the standard library, so the guards keep working on a machine where the toolkit isn't set up (DR-40). It
runs before each tool call, and in Antigravity before each model call, so it leaves slow imports to where they're used.
"""

from __future__ import annotations

import json
import os
import re
import sys
from enum import Enum
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
SPEC = "spec"  # the toolkit's command, which agents and this script find on the PATH
NOT_SET_UP = 127  # how a missing toolkit is reported below
SCRIPT = ".syseng/hook"  # where `spec init` puts this file in a repository
READING_AGENT = "spec-reasoning-check"  # the only agent the read guard applies to
CANNOT_START = (
    f"The guard of the spec toolkit could not start, so this call is refused. Tell the engineer: {SCRIPT} "
    "needs python3 on the PATH, and `spec init` puts the script back."
)

# ---------------------------------------------------------------- what guards judge, and what they answer


class Guard(Enum):
    SPEC = "spec-guard"
    READ = "read-guard"
    DONE = "done-gate"
    LOCK = "lock-reader"


class Tool(Enum):
    """What a harness's tool does, whatever it's called there."""

    WRITE = "write"
    SHELL = "shell"
    READ = "read"
    GREP = "grep"  # searches the text of files
    GLOB = "glob"  # finds files by name


class Call(NamedTuple):
    """A tool call an agent wants to make."""

    tool: Tool
    cwd: Path
    path: str = ""  # the file, or the directory a search starts in
    command: str = ""  # SHELL
    pattern: str = ""  # GLOB
    file_filter: str = ""  # GREP: a glob the files searched must match


class Act(Enum):
    REFUSE = "refuse the tool call"
    SEND_BACK = "send the agent back to work"
    TELL_AGENT = "add a note to the conversation"
    TELL_ENGINEER = "show the engineer a notice"


class Answer(NamedTuple):
    act: Act
    text: str


# ---------------------------------------------------------------- the harnesses


class Hook(NamedTuple):
    """One hook `spec init` registers: the harness's event, the guard that answers it, and the tools it's for."""

    event: str
    guard: Guard
    tools: tuple[Tool, ...] = ()
    timeout: int | None = None  # seconds, where the harness's default is too short to run the checker


class Harness:
    """An agent harness the toolkit supports. Without `hooks`, it gets the skill and an instruction to do by hand
    what the guards do elsewhere."""

    name: str  # what `spec init --harness` calls it
    title: str  # what people call it
    tools: dict[str, Tool] = {}  # its tools the guards watch
    hooks: tuple[Hook, ...] = ()
    settings = ""  # the repository's file that registers the hooks
    links_subagents = False  # whether its user-level agents folder takes links to the toolkit's definitions
    may_create_home = False  # whether setup links the skill even before the harness has run on this machine
    instruction_files: tuple[str, ...] = ("AGENTS.md", "CLAUDE.md")  # the repository's files it takes instructions from

    def home(self) -> Path:
        """Its user-level folder; the skill is linked in skills/."""
        raise NotImplementedError

    def register(self, settings: dict) -> None:
        """Puts the hooks in its parsed settings file, replacing what an earlier setup put there."""

    def subagent_files(self, instructions: str) -> dict[str, str]:
        """Files that define the reasoning-check subagent in the repository, where no link can."""
        return {}

    def call(self, event: dict) -> Call:
        raise NotImplementedError

    def reads_for_a_check(self, event: dict) -> bool:
        """Whether the agent making this call is the reasoning-check subagent."""
        raise NotImplementedError

    def finished(self, event: dict) -> bool:
        """Whether the main agent is ending its work, for the first time since the engineer's message."""
        raise NotImplementedError

    def messages(self, event: dict) -> list[str]:
        """What the engineer wrote that no earlier event has brought."""
        raise NotImplementedError

    def first_ask(self, event: dict) -> bool:
        """Whether a hook that keeps failing would say so for the first time this turn."""
        raise NotImplementedError

    def send(self, answer: Answer | None) -> int:
        """Prints the answer (None: nothing to say) as the harness reads it, and returns the exit code."""
        raise NotImplementedError

    def matcher(self, hook: Hook) -> str:
        return "|".join(name for name, tool in self.tools.items() if tool in hook.tools)


class ClaudeCode(Harness):
    name, title = "claude-code", "Claude Code"
    tools = {
        "Edit": Tool.WRITE,
        "Write": Tool.WRITE,
        "MultiEdit": Tool.WRITE,
        "NotebookEdit": Tool.WRITE,
        "Bash": Tool.SHELL,
        "PowerShell": Tool.SHELL,
        "Read": Tool.READ,
        "Grep": Tool.GREP,
        "Glob": Tool.GLOB,
        "NotebookRead": Tool.READ,
    }
    hooks = (
        Hook("PreToolUse", Guard.SPEC, (Tool.WRITE, Tool.SHELL)),
        # Here rather than in the subagent's own definition, whose hooks Claude Code skips in untrusted folders.
        Hook("PreToolUse", Guard.READ, (Tool.READ, Tool.GREP, Tool.GLOB)),
        Hook("Stop", Guard.DONE),
        Hook("UserPromptSubmit", Guard.LOCK),
    )
    settings = ".claude/settings.json"
    links_subagents = may_create_home = True
    # Toolkit commands agents may run without asking (CLI-20). `lock` and `resolve` record a person's locks and
    # decisions, and `migrate` rewrites records, so they stay with the permission prompt.
    everyday = ("status", "check", "show", "render", "edit", "change", "decide", "propose")

    def home(self) -> Path:
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")

    def register(self, settings: dict) -> None:
        allowed = [f"Bash({SPEC} {cmd} *)" for cmd in self.everyday]
        ours = {*allowed, *(f"Bash(.syseng/spec {cmd} *)" for cmd in self.everyday)}  # this and earlier setups' rules
        permissions = settings.setdefault("permissions", {})
        permissions["allow"] = [r for r in permissions.get("allow") or [] if r not in ours] + allowed
        events = settings.setdefault("hooks", {})
        for event in dict.fromkeys(h.event for h in self.hooks):
            kept = []
            for group in events.get(event) or []:
                theirs = [h for h in group.get("hooks") or [] if SCRIPT not in str(h.get("command", ""))]
                if theirs:
                    kept.append({**group, "hooks": theirs})
            for hook in self.hooks:
                if hook.event == event:
                    run = {
                        "hooks": [
                            {
                                "type": "command",
                                "command": f'"$CLAUDE_PROJECT_DIR"/{SCRIPT} {self.name} {hook.guard.value}',
                            }
                        ]
                    }
                    kept.append({"matcher": self.matcher(hook), **run} if hook.tools else run)
            events[event] = kept

    def call(self, event: dict) -> Call:
        tool, args = self.tools[event["tool_name"]], event["tool_input"]
        if tool is Tool.SHELL:
            return Call(tool, _cwd(event), command=args["command"])
        if tool in (Tool.WRITE, Tool.READ):
            return Call(tool, _cwd(event), path=args.get("notebook_path") or args["file_path"])
        return Call(
            tool,
            _cwd(event),
            path=args.get("path") or "",
            pattern=args.get("pattern") or "",
            file_filter=args.get("glob") or (f"*.{args['type']}" if args.get("type") else ""),
        )

    def reads_for_a_check(self, event: dict) -> bool:
        return event.get("agent_type") == READING_AGENT

    def finished(self, event: dict) -> bool:
        return not event.get("stop_hook_active")

    def messages(self, event: dict) -> list[str]:
        return [event.get("prompt") or ""]

    def first_ask(self, event: dict) -> bool:
        return not event.get("stop_hook_active")

    def send(self, answer: Answer | None) -> int:
        if answer is None:
            return 0
        if answer.act is Act.REFUSE:  # exit code 2 refuses, and standard error tells the agent why
            print(answer.text, file=sys.stderr)
            return 2
        if answer.act is Act.SEND_BACK:  # feedback, which Claude Code doesn't show as an error
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": answer.text}}))
        elif answer.act is Act.TELL_ENGINEER:
            print(json.dumps({"systemMessage": answer.text}))
        else:
            print(answer.text)
        return 0


class Antigravity(Harness):
    """Runs each hook in the folder of the file that registers it. Any exit code but 0 lets the call through, so every
    answer is JSON with exit code 0."""

    name, title = "antigravity", "Antigravity"
    tools = {"edit_file": Tool.WRITE, "write_file": Tool.WRITE, "run_command": Tool.SHELL, "read_file": Tool.READ}
    hooks = (
        Hook("PreToolUse", Guard.SPEC, (Tool.WRITE, Tool.SHELL)),
        Hook("Stop", Guard.DONE, timeout=120),
        Hook("PreInvocation", Guard.LOCK, timeout=120),
    )
    settings = ".agents/hooks.json"
    instruction_files = ("AGENTS.md",)
    # A message in the transcript. What's attached comes after it, and a very long one is cut before its end tag.
    _MESSAGE = re.compile(r"<USER_REQUEST>\n(.*?)(?:\n</USER_REQUEST>(?:\n<ADDITIONAL_METADATA>|\s*\Z)|\Z)", re.S)

    def home(self) -> Path:
        return Path.home() / ".gemini" / "config"

    def _registration(self, hooks: tuple[Hook, ...], script: str) -> dict:
        events: dict[str, list] = {}
        for hook in hooks:
            command = f"{script} {self.name} {hook.guard.value}"
            if hook.tools:  # the script answers with exit code 0, so this speaks only when it couldn't start
                command += f" || echo '{json.dumps({'decision': 'deny', 'reason': CANNOT_START})}'"
            run = {"type": "command", "command": command, **({"timeout": hook.timeout} if hook.timeout else {})}
            events.setdefault(hook.event, []).append(
                {"matcher": self.matcher(hook), "hooks": [run]} if hook.tools else run
            )
        return events

    def register(self, settings: dict) -> None:
        before = settings.get("syseng", {})
        off = {"enabled": False} if before.get("enabled") is False else {}  # a person turned them off
        settings["syseng"] = {**off, **self._registration(self.hooks, f"../{SCRIPT}")}

    def subagent_files(self, instructions: str) -> dict[str, str]:
        """An event doesn't name the agent it comes from, so the read guard is registered in the subagent's own
        definition. Antigravity finds no definition through a link, so the repository holds it."""
        hooks = (Hook("PreToolUse", Guard.READ, (Tool.READ,)),)
        registration = json.dumps({"syseng": self._registration(hooks, f"../../{SCRIPT}")}, indent=2)
        return {
            f".agents/agents/{READING_AGENT}.hooks.json": registration + "\n",
            f".agents/agents/{READING_AGENT}.md": f"""---
name: {READING_AGENT}
description: Runs one reasoning-check verification item from the syseng spec in a fresh context. Give it only the item's prompt and its declared inputs, naming each file to read, since it can't list or search directories. It reads the product's code, never the spec, and returns pass or fail with quoted evidence.
tools: [{", ".join(name for name, tool in self.tools.items() if tool is Tool.READ)}]
hooks: [{READING_AGENT}.hooks.json]
mainAgent: false
inheritCustomizations: false
inheritMcp: false
---

{instructions}""",
        }

    def call(self, event: dict) -> Call:
        call = event["toolCall"]
        tool, args = self.tools[call["name"]], call["args"]
        if tool is Tool.SHELL:
            return Call(tool, _cwd(event), command=args["CommandLine"])
        path = args["Path"]
        if path.startswith("file://"):  # Antigravity's file tools take these too
            from urllib.parse import unquote

            path = unquote(path[len("file://") :])
        return Call(tool, _cwd(event), path=path)

    def reads_for_a_check(self, event: dict) -> bool:
        return True  # only the subagent's own definition registers the read guard

    def finished(self, event: dict) -> bool:
        return (
            _top_level(event)
            and event["terminationReason"] == "NO_TOOL_CALL"  # not canceled, failed or cut off
            and event["fullyIdle"]  # a subagent or background command still running wakes the agent when it ends
            and not event["continuationActive"]
        )

    def messages(self, event: dict) -> list[str]:
        """Reads the person's messages from the transcript. The event's `lastUserInput` can't tell a new message from an
        old one: a subagent's reply starts a run that carries the person's last message again, and a message sent while
        the agent writes its answer may never be the last one (DR-92)."""
        if not _top_level(event):
            return []
        sent, answered = {}, 0  # the person's messages by position and time, and how many the model had answered
        with open(event["transcriptPath"], encoding="utf-8") as transcript:
            for line in transcript:
                if '"USER_INPUT"' in line or '"PLANNER_RESPONSE"' in line:
                    step = json.loads(line)
                    if step["type"] == "PLANNER_RESPONSE":
                        answered = len(sent)
                    elif step["type"] == "USER_INPUT" and step["source"] == "USER_EXPLICIT":
                        sent[f"{step['step_index']} {step['created_at']}"] = step["content"]
        if event["lastUserInput"] and not sent:
            raise ValueError("the transcript holds none of the engineer's messages")
        state = Path(event["artifactDirectoryPath"]) / "scratch" / "syseng-messages-read.json"
        read = json.loads(state.read_text()) if state.exists() else list(sent)[:answered]
        new = [self._typed(text) for key, text in sent.items() if key not in read]
        if list(sent) != read:
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps(list(sent)))
        return new

    def _typed(self, text: str) -> str:
        """What the person wrote in a message of the transcript."""
        message = self._MESSAGE.match(text)
        if message is None:
            raise ValueError("a message of the engineer's in the transcript has no <USER_REQUEST> tag")
        return message[1]

    def first_ask(self, event: dict) -> bool:
        return not event.get("invocationNum") and not event.get("continuationActive")

    def send(self, answer: Answer | None) -> int:
        if answer is None:
            said = {}
        elif answer.act is Act.REFUSE:
            said = {"decision": "deny", "reason": answer.text}
        elif answer.act is Act.SEND_BACK:
            said = {"decision": "continue", "reason": answer.text}
        elif answer.act is Act.TELL_ENGINEER:  # a finishing agent is the only one that can tell them
            said = {"decision": "continue", "reason": f"Tell the engineer this, then finish: {answer.text}"}
        else:
            said = {"injectSteps": [{"systemMessage": {"systemMessage": answer.text}}]}
        print(json.dumps(said))
        return 0


class Hermes(Harness):
    name, title = "hermes", "Hermes"

    def home(self) -> Path:
        return Path.home() / ".hermes"


HARNESSES: dict[str, Harness] = {h.name: h for h in (ClaudeCode(), Antigravity(), Hermes())}


def _cwd(event: dict) -> Path:
    """Where the agent works, or this repository when the event leaves it out."""
    return Path(event.get("cwd") or HERE.parent)


def _top_level(event: dict) -> bool:
    """Whether an Antigravity event comes from the conversation a person is in, rather than from a subagent's."""
    return event["conversationId"] == event["rootConversationId"]


# ---------------------------------------------------------------- finding spec directories


def spec_root_of(path: Path) -> Path | None:
    """The spec directory a path lies in: the nearest ancestor holding toolkit.yaml and elements/."""
    for d in [path, *path.parents]:
        if (d / "toolkit.yaml").is_file() and (d / "elements").is_dir():
            return d
    return None


def _abs(raw, base: Path) -> Path | None:
    if not raw or not isinstance(raw, str):
        return None
    p = Path(os.path.expanduser(raw))
    return Path(os.path.normpath(str(p if p.is_absolute() else base / p)))


def _spec_roots_near(base: Path) -> list[Path]:
    """Spec directories a search from `base` could reach: spec/ beside this repository and its ancestors."""
    found = []
    for d in [HERE.parent, base, *base.parents]:
        root = d / "spec"
        if root not in found and spec_root_of(root) == root:
            found.append(root)
    return found


# ---------------------------------------------------------------- the spec guard


def managed(path: Path) -> str | None:
    """How to change a file the toolkit manages, or None when agents may edit it directly."""
    root = spec_root_of(path)
    if root is None or path == root:
        return None
    head = path.relative_to(root).parts[0]
    if head == "elements":
        return (
            f"Change the spec with `{SPEC} edit`, a YAML batch on standard input (`{SPEC} edit --help` "
            f"shows the format). It shows each edit's context, asks for acknowledgments where they're "
            f"needed, validates the result and logs your reason in the open change."
        )
    if head == "changes":
        return (
            f"Change records are written by `{SPEC} change`, `{SPEC} decide` and `{SPEC} resolve`, "
            f"and `{SPEC} edit` logs every spec edit in them."
        )
    if head in ("locks.yaml", "approvals.yaml"):
        return (
            f"Only a person locks items. When they have locked named items, record it with "
            f"`{SPEC} lock <IDs> --via <how>`, adding `--words` with a summary of what they said, never "
            f"their exact words."
        )
    if head == "reviews.yaml":
        return f"Reviews are recorded by `{SPEC} feedback apply`, from the block the review page copies."
    if head == "retired.yaml":
        return f"Removing an item with `{SPEC} edit` retires its ID."
    if head in ("requirements.md", "decisions.md"):
        return (
            f"The Markdown views are gone: `{SPEC} review` writes the review page. Change the spec with `{SPEC} edit`."
        )
    if head == "questions.yaml":
        return f"Questions for the engineer go in the open change, with `{SPEC} decide`."
    return None


_SHELL = re.compile(
    r"""
      (?P<comment>(?<![^\s;|&()])\#[^\n]*)
    | (?P<redirect>(?:\d+|&)?>{1,2}[|&]?)
    | (?P<end>[;|&()\n]+)
    | (?P<word>(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|[^\s'"\\;|&<>()])+)""",
    re.X | re.S,
)
_QUOTING = re.compile(r"""\\(.)|'([^']*)'|"((?:\\.|[^"\\])*)\"""", re.S)
_WRITE_ALL = {
    "rm",
    "mv",
    "truncate",
    "unlink",
    "shred",
    "tee",
    "remove-item",
    "move-item",
    "set-content",
    "add-content",
    "clear-content",
    "out-file",
}
_WRITE_LAST = {"cp", "install", "ln", "rsync", "copy-item"}
_PREFIXES = {"sudo", "command", "env", "exec", "nice", "time", "timeout", "do", "then", "else", "if", "while", "!", "{"}
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")


def _without_heredoc_bodies(command: str) -> str:
    """A heredoc's body is data on standard input, so a `>` inside it is never a redirection."""
    lines, out, ends = command.split("\n"), [], []
    for line in lines:
        if ends:
            if line.strip() == ends[0]:
                ends.pop(0)
            continue
        out.append(line)
        ends += [m.group(2) for m in _HEREDOC.finditer(line)]
    return "\n".join(out)


def _simple_commands(command: str) -> list[tuple[list[str], list[str]]]:
    """The simple commands in a shell command: each one's words, and the files it redirects into. Separators and
    redirections inside quotes are text."""
    found: list[tuple[list[str], list[str]]] = [([], [])]
    into = False  # the next word is a redirection's target
    for m in _SHELL.finditer(_without_heredoc_bodies(command).replace("\\\n", "")):
        if m.lastgroup == "end":
            found.append(([], []))
        elif m.lastgroup == "word":
            word = _QUOTING.sub(lambda q: next(g for g in q.groups() if g is not None), m.group())
            found[-1][1 if into else 0].append(word)
        into = m.lastgroup == "redirect"
    return found


def shell_targets(command: str, cwd: Path) -> list[Path]:
    """Files a shell command plainly writes: redirections, tee, rm/mv/cp and in-place sed or perl.

    A script that opens files itself (python, awk) isn't caught, and neither are find -exec, xargs, git and paths in
    variables. The change log and the auditors are the backstop for those."""
    out: list[Path | None] = []
    base = cwd
    for words, redirects in _simple_commands(command):
        out += [_abs(target, base) for target in redirects]
        skipped = False  # a prefix's own options and numbers, as in `timeout 10` and `nice -n 19`
        while words and (
            words[0] in _PREFIXES or re.match(r"\w+=", words[0]) or (skipped and re.match(r"-|\d", words[0]))
        ):
            words, skipped = words[1:], True
        if not words:
            continue
        cmd = os.path.basename(words[0]).lower()
        args = [w for w in words[1:] if not w.startswith("-")]
        paths = [_abs(a, base) for a in args]
        if cmd == "cd" and args:
            base = base if "$" in args[0] else paths[0] or base
        elif cmd in _WRITE_ALL:
            gone = paths[:-1] if cmd in ("mv", "move-item") else paths
            out += paths + [p / "elements" for p in gone if p is not None]  # the spec directory itself, too
        elif cmd in _WRITE_LAST and args:
            out.append(paths[-1])
        elif (cmd in ("sed", "gsed") and any(re.match(r"-[a-zA-Z]*i|--in-place", w) for w in words[1:])) or (
            cmd == "perl" and any(re.match(r"^-[pnlaws0-9]*i", w) for w in words[1:])
        ):
            out += paths
    return [p for p in out if p is not None]


def spec_guard(call: Call) -> Answer | None:
    paths = shell_targets(call.command, call.cwd) if call.tool is Tool.SHELL else [_abs(call.path, call.cwd)]
    if call.tool is not Tool.SHELL and not paths[0]:
        raise ValueError("the call names no file")
    for p in paths:
        hint = (managed(p) or managed(p.resolve())) if p is not None else None  # a link to a file counts as the file
        if hint:
            return Answer(Act.REFUSE, f"{p} is managed by the spec toolkit, so agents don't edit it directly. {hint}")
    return None


# ---------------------------------------------------------------- the read guard: reasoning checks


def _glob_regex(pattern: str) -> re.Pattern:
    """A path glob as the Glob and Grep tools read it: `**` crosses directories, `*` doesn't."""
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
            continue
        if pattern.startswith("**", i):
            out, i = out + ".*", i + 2
            continue
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "{":
            j = pattern.find("}", i)
            if j > i:
                out += "(?:" + "|".join(re.escape(alt) for alt in pattern[i + 1 : j].split(",")) + ")"
                i = j + 1
                continue
            out += re.escape(c)
        else:
            out += re.escape(c)
        i += 1
    return re.compile(out + r"\Z")


def _reaches(where: Path, roots: list[Path], pattern: str | None, basename_only: bool) -> bool:
    """Whether a search from `where`, filtered by `pattern`, could return a file inside the roots."""
    if not pattern:
        return True
    rx = _glob_regex(pattern)
    for root in roots:
        for dirpath, _, files in os.walk(root):
            for name in files:
                rel = (Path(dirpath) / name).relative_to(where).as_posix()
                target = name if basename_only and "/" not in pattern else rel
                if rx.match(target):
                    return True
    return False


def read_guard(call: Call) -> Answer | None:
    refusal = None
    if call.tool is Tool.READ:
        p = _abs(call.path, call.cwd)
        if p is None:
            raise ValueError("the call names no file")
        if spec_root_of(p) or spec_root_of(p.resolve()):
            refusal = f"{p} is inside the spec directory."
    elif call.tool in (Tool.GREP, Tool.GLOB):
        where = _abs(call.path, call.cwd) or call.cwd
        if spec_root_of(where):
            refusal = f"{where} is inside the spec directory."
        else:
            hidden = [r for r in _spec_roots_near(call.cwd) if where in r.parents]
            if call.tool is Tool.GREP:
                reaches = _reaches(where, hidden, call.file_filter, basename_only=True)
            else:
                pattern = call.pattern or "**"
                if pattern.startswith("/"):  # an absolute pattern searches from the filesystem root
                    where, hidden = Path("/"), _spec_roots_near(call.cwd)
                    pattern = pattern.lstrip("/")
                reaches = _reaches(where, hidden, pattern, basename_only=False)
            if hidden and reaches:
                refusal = (
                    f"this search would include the spec directory ({hidden[0]}). Search a directory that "
                    f"doesn't contain it, such as the source directory, or narrow the file pattern."
                )
    if refusal:
        return Answer(
            Act.REFUSE,
            f"Refused: {refusal} A reasoning check reaches its verdict from the product's code "
            f"alone, so it never reads the spec.",
        )
    return None


# ---------------------------------------------------------------- the done gate


class Run(NamedTuple):
    returncode: int
    stdout: str
    stderr: str


def _toolkit(args: list[str], cwd: Path) -> Run:
    import shutil
    import subprocess

    exe = shutil.which(SPEC)
    if exe is None:
        return Run(NOT_SET_UP, "", f"`{SPEC}` isn't on the PATH")
    run = subprocess.run([exe, *args], cwd=str(cwd), capture_output=True, text=True, timeout=100)
    return Run(run.returncode, run.stdout, run.stderr)


def _work_dir(cwd: Path) -> Path:
    """The repository the agent works in: the one with a spec around its directory, else the one this script is in."""
    for d in [cwd, *cwd.parents]:
        if (d / "spec" / "toolkit.yaml").is_file():
            return d
        if (d / ".git").exists():  # a repository without a spec; one around it isn't the agent's
            break
    return HERE.parent


def _setup_notice(what: str) -> str:
    return (
        f"The spec toolkit isn't installed on this machine, so {what}. Install it with `pipx install` or "
        f"`uv tool install`, so that `spec` is on the PATH."
    )


def done_gate(cwd: Path) -> Answer | None:
    run = _toolkit(["check"], _work_dir(cwd))
    if run.returncode == 0:
        return None
    if run.returncode == 1 and "error[" in run.stdout:
        return Answer(
            Act.SEND_BACK,
            "The spec has errors, so this work isn't finished. Fix each one, then finish. If "
            "you're stopping to ask the engineer something, ask now.\n\n" + run.stdout.strip(),
        )
    if run.returncode == NOT_SET_UP:
        return Answer(Act.TELL_ENGINEER, _setup_notice("the spec wasn't checked"))
    detail = (run.stderr or run.stdout).strip().splitlines()
    return Answer(Act.TELL_ENGINEER, "spec check couldn't run: " + (detail[-1] if detail else "no output"))


# ---------------------------------------------------------------- the lock reader

_PASTED = re.compile(r'<pasted_content id="[^"]*">.*?</pasted_content id="[^"]*">', re.S)
_LOOSE = re.compile(r"\b(lgtm|looks good|sgtm|ship it|approved?|lock(?:ed)?)\b", re.I)
_ID = r"[A-Za-z][A-Za-z0-9]*-[Vv]?\d+"
_TOKEN = re.compile(
    rf"\s*(?:(?P<filler>\bplease\b|\bthanks\b|\bthank you\b|\blgtm\b|\bsgtm\b)|"
    rf"(?P<id>{_ID}(?:\.\.(?:{_ID}|\d+))?)|(?P<word>(?-i:\b[A-Z][A-Z0-9]*\b))|"
    rf"(?P<sep>,|&|\+|\band\b))\s*",
    re.I,
)
_CLAUSE_END = re.compile(r"[.!?;:](?=\s|$)|\n| [-\u2013\u2014] ")
_LEAD = re.compile(r"^\s*(?:approved?|lock(?:ed)?(?:\s+in)?)\b:?", re.I)  # "lock CHECK-3" is the current form
_ENDORSE = re.compile(
    r"^(?P<clause>.*?)[\s,:\-\u2013\u2014]*\b(?:lgtm|sgtm|approved|locked|looks? good)\b[\s.!]*$", re.I
)


def _spelled_out(clause: str, elements: set[str] | None) -> str:
    """'Change 13' or 'need 16' as CHANGE-13 or NEED-16, when the word is a system element, NEED or DR (AGENT-57)."""
    if elements is None:
        return clause
    prefixes = {e.upper() for e in elements} | {"NEED", "DR"}
    return re.sub(
        r"\b([A-Za-z]+)[ ](V?\d+)\b",
        lambda m: f"{m.group(1).upper()}-{m.group(2).upper()}" if m.group(1).upper() in prefixes else m.group(0),
        clause,
    )


def _ids_only(clause: str, elements: set[str] | None) -> tuple[list[str], str | None]:
    """The IDs a clause names, if it names nothing else. Bare capitalized words count as
    system element IDs only when they are elements (any, when `elements` is None)."""
    clause = _spelled_out(clause, elements)
    ids, pos = [], 0
    while pos < len(clause):
        m = _TOKEN.match(clause, pos)
        word = m.group("word") if m else None
        if not m or m.end() == pos or (word and elements is not None and word not in elements):
            return [], f'"{clause.strip()}" doesn\'t name its items by ID only'
        named = m.group("id") or word
        if named:
            ids.append(named.upper())
        pos = m.end()
    if not ids:
        return [], "it doesn't name any items"
    return ids, None


def parse_approval(line: str, elements: set[str] | None = None) -> tuple[list[str] | None, str | None]:
    """The items one line of the engineer's message approves (DR-41).

    A line approves when it starts with "approve" and its first clause names only IDs and ranges
    ("approve CHECK-3, CHECK-5..7."), or when it is only IDs followed by LGTM, "approved" or "looks
    good" ("SYS-32 LGTM"). Returns (None, None) for a line that approves nothing, and ([], why)
    for one that needs the engineer to confirm a list, such as "approve everything except …"."""
    if _LEAD.match(line):
        clause = _LEAD.sub("", line, count=1)
        end = _CLAUSE_END.search(clause)
        if (end and end.group() == "?") or line.splitlines()[0].rstrip().endswith("?"):
            return [], "it asks a question"
        return _ids_only(clause[: end.start()] if end else clause, elements)
    m = _ENDORSE.match(line)
    if m:
        ids, problem = _ids_only(m.group("clause"), elements)
        if ids or re.search(_ID, _spelled_out(m.group("clause"), elements)):
            return ids, problem
    return None, None


def lock_reader(messages: list[str], cwd: Path) -> Answer | None:
    words = "\n".join(_PASTED.sub("", m).strip() for m in messages)  # pasted text isn't the engineer's words
    where = _work_dir(cwd)
    edir = where / "spec" / "elements"
    elements = {d.name for d in edir.iterdir() if d.is_dir()} if edir.is_dir() else None
    own = [line.strip() for line in words.splitlines() if not line.lstrip().startswith(">")]  # quotes aren't
    ids, unclear, notes = [], [], []  # approvals
    for line in own:
        found, problem = parse_approval(line, elements)
        if problem:
            unclear.append(f'"{line.strip()}": {problem}')
        ids += [i for i in found or [] if i not in ids]
    if unclear:
        notes.append(
            "the engineer's message reads as a lock the toolkit can't pin to exact items, so it recorded "
            f"nothing for it: {'; '.join(unclear)}. Show the engineer the exact items you'd approve, leaving "
            "out every item an exception could refer to, and ask them to confirm. Use a menu if you have one. "
            f"Then record their answer with `{SPEC} lock`."
        )
    elif not ids and _LOOSE.search("\n".join(own)):
        notes.append(
            'this message locks no spec items by name (a lock names them, as in "lock CHECK-3" or '
            '"CHECK-3 LGTM"), so record no lock from it. If it says what the engineer wants, record that as '
            "intent on the items it directly expresses."
        )
    if ids:
        notes.append(_record_locks(ids, where))
    return Answer(Act.TELL_AGENT, "\n".join(f"Note from the spec toolkit: {n}" for n in notes)) if notes else None


def _record_locks(ids: list[str], where: Path) -> str:
    """Records the locks and says what came of it. The record holds no words: conversation stays out of what the
    repository publishes (DR-62)."""
    run = _toolkit(
        ["approve", *ids, "--via", "chat", "--note", "recorded by the prompt hook from the engineer's own message"],
        where,
    )
    if run.returncode == NOT_SET_UP:
        return _setup_notice("this lock wasn't recorded") + " Tell the engineer."
    if run.returncode != 0:
        detail = (run.stdout + run.stderr).strip().rstrip(".")
        return f"the engineer's lock wasn't recorded ({detail}). Tell the engineer."
    return (
        "the engineer locked these items in this message, and the lock is recorded, so don't record it again.\n"
        f"{run.stdout.strip()}\nIf you changed any of them after you last showed them to the engineer, say so now: "
        "the lock covers them as they are."
    )


# ---------------------------------------------------------------- entry point


def answer(harness: Harness, guard: Guard, event: dict) -> Answer | None:
    if guard is Guard.SPEC:
        return spec_guard(harness.call(event))
    if guard is Guard.READ:
        return read_guard(harness.call(event)) if harness.reads_for_a_check(event) else None
    if guard is Guard.DONE:
        return done_gate(_cwd(event)) if harness.finished(event) else None
    messages = harness.messages(event)
    try:
        return lock_reader(messages, _cwd(event))
    except Exception as e:  # each message is read once, so this is the only chance to say so
        return failed(guard, e)


def failed(guard: Guard, error: Exception) -> Answer:
    """What a guard that broke answers: it refuses the call it couldn't judge, and otherwise says what it didn't do."""
    what = f"The spec toolkit's {guard.value} failed ({type(error).__name__}: {error})"
    if guard in (Guard.SPEC, Guard.READ):
        return Answer(
            Act.REFUSE,
            f"{what}, so it can't tell what this call would touch, and the call is refused. "
            f"Tell the engineer: `{SPEC} init` installs the current hook.",
        )
    if guard is Guard.DONE:
        return Answer(Act.TELL_ENGINEER, f"{what}, so the spec wasn't checked.")
    return Answer(
        Act.TELL_AGENT,
        f"{what}, so it recorded no lock from the engineer's message. Tell the engineer, and "
        f"record each lock they named there with `{SPEC} lock`.",
    )


def main(argv: list[str]) -> int:
    try:
        _, name, asked = argv
        harness, guard = HARNESSES[name], Guard(asked)
    except (KeyError, ValueError):
        print(
            f"usage: hook {{{'|'.join(HARNESSES)}}} {{{'|'.join(g.value for g in Guard)}}} < event.json",
            file=sys.stderr,
        )
        return 1
    event: dict = {}
    try:
        event = dict(json.load(sys.stdin))
        said = answer(harness, guard, event)
    except Exception as e:  # a hook that crashes would let the call through without a word
        said = failed(guard, e)
        if not harness.first_ask(event):
            print(said.text, file=sys.stderr)
            return 1
    return harness.send(said)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
