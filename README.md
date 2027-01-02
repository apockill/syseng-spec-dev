# syseng: a systems-engineering spec toolkit

One engineer directing AI agents on a large codebase reads **requirements**, not code. This toolkit keeps a project's needs, requirements, verification items and decision records in `spec/`, and records how directly a person asked for each one: locked by name, stated, guided, derived from something above, or added by an agent unasked. Agents build fast and reshape what nobody asked for freely; what a person stated or locked comes back to them when a change conflicts with it.

This repository specifies itself with its own toolkit. Run `spec review` and open the page it writes (`.syseng/review.html`): what awaits you, what changed since your last review, the intent captured from your conversations, the items most worth locking, the system as a graph, and the full spec. Copy your feedback from the page and paste it to your agent, or post it on a pull request as your review.

## Install and set up a repository

```sh
pipx install /path/to/syseng-spec-dev   # puts `spec` on your PATH, in its own environment; needs Python 3.11+
cd your-repo
spec init                               # one step: spec/, the skill, your agent's hooks
```

Name the agents you use with `--harness` (repeat it for several); without it, `spec init` refreshes the ones already set up, or sets up Claude Code. It writes, in the repository:

- `spec/`, with a root system element, if the repository has none;
- a short section in `AGENTS.md`, or `CLAUDE.md`, telling every session to follow the skill and what the hooks do. `--no-instructions` leaves those files alone;
- for an agent with hooks, `.syseng/hook` and the file that registers it. The hook uses only Python's standard library, so its guards work even where the toolkit isn't installed;
- for Claude Code, permission rules for the everyday commands, and for Antigravity, its reasoning-check subagent in `.agents/agents/`.

On your machine, it links the skill, and Claude Code's two subagents, into the agent's own folder, so updating the toolkit updates them everywhere.

### Supported agents

The toolkit is meant to work with any agent harness that can start subagents: the `spec` command does the work, and the skill names no harness. These are supported now:

|                                                                              | Claude Code                     | Antigravity                                        | Hermes             |
| ---------------------------------------------------------------------------- | ------------------------------- | -------------------------------------------------- | ------------------ |
| `spec init --harness`                                                        | `claude-code`                   | `antigravity`                                      | `hermes`           |
| The skill, linked in                                                         | `~/.claude/skills`              | `~/.gemini/config/skills`                          | `~/.hermes/skills` |
| **Spec guard:** refuses a direct edit to the spec, naming the command to use | yes                             | yes                                                | no                 |
| **Done gate:** sends the agent back once when the spec has errors            | yes                             | yes                                                | no                 |
| **Lock reader:** records a lock you type in chat, such as `lock SYS-7`       | yes                             | yes                                                | no                 |
| **Reasoning check:** a ready-made subagent that can't read the spec          | yes                             | yes; it reads the files you name, and can't search | no                 |
| A ready-made auditor subagent                                                | yes                             | no                                                 | no                 |
| Everyday `spec` commands run without asking                                  | yes, by rules in the repository | no; allow them in your own Antigravity settings    | no                 |
| Hooks are registered in                                                      | `.claude/settings.json`         | `.agents/hooks.json`                               |                    |

Where a guard is missing, `AGENTS.md` tells the agent to do its job by hand. In Claude Code, a project's permission rules apply once you've trusted the folder, and `lock`, `resolve` and `migrate` still ask, so you see each command that records what you did.

In Antigravity:

- start the session inside the repository. One started in a folder above it runs no hooks;
- hooks run without a trust step in `agy -p` and `agy acp`. The interactive `agy` asks once whether you trust the folder;
- the done gate waits until nothing the agent started is still running, so a server left in the background holds it off;
- pasted text looks like your own typing, so a pasted line such as `lock SYS-7` is recorded. Start the line with `>` to quote it;
- a prompt another program passes to `agy -p` or `agy acp` counts as your message, lock lines included.

To support another agent, add one class to `src/syseng/adapters/hook.py` and list it in `HARNESSES` there: what its tools are called, how it registers hooks, how it reads an answer. The guards stay as they are. If it has hooks, a test fails until `tests/test_hooks.py` can drive it.

Commit what `spec init` wrote in the repository. Agents and hooks run the toolkit as `spec` from your PATH, so install it with `pipx install`, or `uv tool install`, on each machine. To work on the toolkit itself, `pipx install --editable` runs your checkout, so changes apply at once. Run `spec init` again to pick up a newer skill or hook. It leaves your other settings alone, and `spec init --check` reports installed files that are out of date.

## Use

Agents follow the skill, so most of the time you just talk to your agent. The commands:

```sh
spec status           # what's open, what awaits you, and the check's summary
spec check            # everything unfinished in the spec (--todo lists to-dos, --merge before landing a branch)
spec show MODEL-1     # one item: its level of intent, who gave it, its trace, the constraints that cover it, verification and history
spec lock SYS-7 --via chat   # record a person's lock, fingerprinted (`approve` is an alias)
spec review          # write the review page (--against main on a branch; --section NAME for one section as text)
spec diff main       # what changed in the spec since the branch left main (--format yaml for agents)
spec feedback apply  # apply the block copied from the review page; `respond F<n> "…"` answers its comments
spec change show --full      # the open change record, as text
```

What you say about what you want becomes **intent** on the items it directly expresses: a summary close to your words, never a quote, with your name and email, the date and the context. Set who you are once per machine with `git config --global syseng.author "Name <email>"`. In Claude Code and Antigravity, a line of your message that locks items by ID, such as `lock SYS-7, CHECK-3..CHECK-5` or `SYS-7 LGTM`, is recorded as your lock. Anything vaguer gets confirmed first.

Agents change the spec only through `spec edit` (see `spec edit --help`). Every edit is logged, with its reason, in the open change record:

```sh
spec change start "what the engineer asked for"   # opens the change record edits are logged in
spec edit <<'YAML'                                 # a batch of add / modify / move / remove, each with a reason
edits:
  - modify: CLI-3
    set: {text: "The CLI shall …"}
    reason: why
YAML
spec decide --file decision.yaml  # an open decision for the engineer: options, one of them recommended
spec resolve D1 --words "…"       # the engineer's choice (default: the recommended option)
spec friction --workaround "…" --proposal "…"   # tell the engineer what got in your way
spec change close
```

Use a distinctive heredoc delimiter, such as `YAML`, so a batch can't collide with an `EOF` in your own script. When an edit asks for acknowledgments, `spec edit --retry --ack 'ID=note'` sends the same batch again without retyping it.

Verification items link tests as `path::name`: a pytest test (`tests/test_x.py::test_y`) or a GoogleTest (`tests/x_test.cpp::Suite.Test`). The checker confirms each linked test exists.

## Working on the toolkit

```sh
pip install -e . pytest && pytest      # the toolkit's own tests
bin/spec check                         # the CLI straight from this checkout
```

If you use Nix, `nix develop` gives a shell with Python, PyYAML, pytest and the linters, and `nix flake check` runs the linters: Ruff and Pyrefly on the code, markdownlint and Prettier on the Markdown.

## Layout

- `src/syseng/`: the toolkit.
  - `skill/`: the skill `spec init` installs: SKILL.md and its reference pages, including `references/rules.md`, which explains each checker rule.
  - `adapters/`: the supported harnesses and the guards, in `hook.py` (installed as `.syseng/hook`), and the subagents.
- `spec/elements/<ID>/`: one directory per system element, holding `element.yaml`, `requirements.yaml`, `verification.yaml` and `decisions.yaml`.
- `spec/locks.yaml`, `retired.yaml`, `questions.yaml`, `toolkit.yaml`: locks, retired IDs, questions and settings.
- `spec/changes/`: change records, one YAML file per round of changes: every edit with its reason, the conflicts and decisions, and friction reports.

A spec from before intent records (`spec_version: 1`) moves over in two steps: an agent turns each person's words into intent records with `spec edit`, then `spec migrate` does the rest.
