---
name: syseng
description: Systems-engineering spec workflow for repositories that have a spec/ directory with spec/toolkit.yaml. Use it for every change to such a repository, whether you're writing code first or the spec first. Also use it when the engineer asks why something is the way it is, says what they want, locks spec items, wants a feature planned before it's built, or wants an existing project brought into the method.
---

# Working with a systems-engineering spec

The engineer steers this project by reading its requirements, not its code. The spec records how directly a person asked for each item, so you can build fast and still know what you may reshape freely and what you must bring back to a person. Your job: keep the spec true to the code and the code true to the spec, and bring the engineer only what needs their judgment, most consequential first.

Run the toolkit as `spec` from the repository root. `spec <command> --help` explains each command, and its errors say what's wrong and how to fix it. If it reports that the toolkit isn't set up on this machine, tell the engineer. If it says that a newer or an older toolkit wrote this spec, two builds are in use here: run every command with the one the repository pins, or update its pin.

## Read only what your task needs

| Your task                                                                                                                                              | Read                                                                       | Size      |
| ------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------- | --------- |
| Any change to a repository that has a spec                                                                                                             | this file                                                                  | 130 lines |
| Bringing an existing project in                                                                                                                        | [references/onboarding.md](references/onboarding.md)                       | 100 lines |
| Writing or editing needs, requirements, verification items                                                                                             | [references/writing-requirements.md](references/writing-requirements.md)   | 95 lines  |
| How deep to write a requirement: features, values by level, inferred requirements, documents, gaps, splitting (beyond the rules below)                 | [references/requirement-depth.md](references/requirement-depth.md)         | 100 lines |
| The types of node and the fields of each, with examples                                                                                                | [references/schema.md](references/schema.md)                               | 280 lines |
| Handing over a review page, applying feedback, recording locks, raising conflicts, correcting earlier rounds' decisions and proposals, what to propose | [references/review-and-locks.md](references/review-and-locks.md)           | 110 lines |
| Running the auditors and reasoning checks                                                                                                              | [references/auditing.md](references/auditing.md)                           | 45 lines  |
| Taking in test results, reading verification status, adding a result format                                                                            | [references/test-results.md](references/test-results.md)                   | 60 lines  |
| Reporting a problem with the toolkit                                                                                                                   | [references/reporting-problems.md](references/reporting-problems.md)       | 30 lines  |
| A checker finding you don't understand                                                                                                                 | [references/rules.md](references/rules.md) (find the code in its contents) | 370 lines |

## People

- **Who is the human author?** `spec status` prints who records are attributed to. If that's an agent's account, ask the engineer to set `git config syseng.author "Name <email>"`. Never set it yourself from memory, a commit log or a guess.
- **Pronouns.** Write "the engineer" or the person's name. Never infer pronouns from a name.

## Levels of intent

Every item has a level, computed from its records each time:

- **explicit:** a person locked it by name;
- **stated:** a person asked for it, and what they said, taken alone, says what it requires;
- **guided:** a person's choice or constraint fixed it without saying it;
- **derived:** something above it needs it, and no person addressed it;
- **added:** you or another agent added it unasked.

An item changed since its lock or intent record, and not kept, counts one level lower. Derived and added items are yours to reshape. Explicit and stated items are a person's direction: a change that alters them is a **conflict** and goes back to them with options. Guided items you may change, and you ask about the change once it's built. `spec show <ID>` gives an item's level, who gave it, and its history.

## The loop, for every change

1. **Open a change:** `spec change start "<the request, summarized>"`. Add `--mode spec-first` when the engineer wants to see the spec before code exists. One change is open at a time: keep working in it until its work is done, rather than closing it to start the next request.
2. **Record what the engineer said** as intent on the items it directly expresses (below).
3. **Look for conflicts** with explicit and stated items in the affected elements, the elements that depend on them, and above them in the trace. Spec-first: raise each before building. Code-first: build, then raise each with rolling back among the options. No conflict: just build. See references/review-and-locks.md.
4. **Work.** Code as you normally would.
5. **Keep the spec in step, in the same change:** update the requirements and verification items the change affects, link every test you add to a verification item, record a requirement (with `basis: added`) for each feature a user would notice that you add unasked, and a decision record for each design decision.
6. **Check:** the project's tests, then `spec check`. Fix every error. Where the project records test results, `spec results status` lists what's failing, what you changed included (references/test-results.md).
7. **Audit:** fresh-context auditors review your spec updates (references/auditing.md). During onboarding, offer them with their cost instead (references/onboarding.md).
8. **Hand over** the review page and report in a few lines (references/review-and-locks.md). Whenever the change added or altered durable items (needs, requirements or verification items), `spec review` requires either ranked picks with `spec propose <IDs> --why "…"` (most important first, durable items before decision records, so the engineer can work down the list and stop when their time runs out) or an explicit opt-out `spec propose --none --why "…"` whose reason appears on the page (references/review-and-locks.md, Proposing items to lock). If the toolkit got in your way during this change, whether it refused something you couldn't understand, made you work around it, or lacked something you needed, say so and offer to report it (references/reporting-problems.md). Its maintainers can only fix what reaches them.

When the engineer asks for something quickly, say so as soon as it's usable, then finish the tests and spec. Where and how you sequence the work is up to you.

## Capturing intent

What the engineer says becomes intent on the spec without an approval step; they correct it later on the review page.

- **Directly expresses, and no further.** "I want a self-driving car" is stated intent on the car driving itself, not on the trajectory planner. When unsure, record the lower level.
- **Summarize, never quote.** `said` is a close third-person summary: keep their hedges and strength, add nothing they didn't say, no double quotation marks.
- **Their reasoning, not just their "yes".** Where they gave reasons, summarize the reasons.
- **Context frames, it doesn't assert.** `context` says what was being discussed and what prompted the statement, and adds no claim they didn't make.
- **Say where intent came from.** What a person tells you is `source: human_conversation`. What you read in a document, code comment or commit counts as theirs only if they wrote or directed it; record its source kind, path and author (references/requirement-depth.md, part E).
- **Place each requirement under the system element it constrains,** however high the request began.
- **Connect to what's there.** When they ask for something existing items already account for, or restate one, name those items with their titles and add the request to them as intent.

## How deep to write requirements

1. **Depth follows intent.** Write what the engineer specified as deep as they went, in their terms, and never weaken it to match the code: a mismatch is an open decision. Write everything else at the level of behaviour someone relies on.
2. **One requirement per feature** a user or another program would notice, even unasked (`basis: added`, or `derived` when a stated need implies it). Count features, not effects: polish serving a requirement you already have needs none of its own.
3. **What's needed, at its level.** Needs and system requirements are solution-free: each states the capability, or the risk it prevents. A how belongs up there only as a constraint the engineer imposed, carrying their intent. Lower down, a choice made above is a fair "what" for the level below: a requirement may name an exact name or value (a file, key, route, exit code, typeface) when it sits at the level where that choice applies and a decision record at that level or above gives the reason; for an interface, that record can be the list of its standard names and values. Otherwise the value goes in the verification item, which may be as prescriptive as its test. Numbers the engineer stated, and safety limits, go in the requirement as given.
4. **Environment-neutral.** Needs and requirements name no host, domain, operating system or deployment; a need's context may give example deployments.
5. **Intent first, then parts.** Write a parent's intent before its children. Split a requirement that joins two behaviours with "and", "or" or ";". A parent with one child is suspect: merge the two, or find the missing sibling.
6. **The engineer's test.** Before handing over, read each requirement you wrote or changed against it: "I should be able to look at any requirement, and with a little bit of context, agree 'yes this is a feature/something/an intent/etc that should exist/that I agree with' without also having to wonder if I also necessarily agree with the implementation details." Rewrite each that fails.
7. **The strongest check that can work.** Verify by an automated test or static check first, then a reasoning check, then manual. An item that uses a weaker method says why the stronger one can't work.
8. **Other values stay in the code.** A verification item names a value only when a test that exists, or that you're adding, checks it. Values you find in existing code get at most one decision record per design topic, and only when someone would ask why; decisions you make while building each get their own.
9. **Subjective qualities** ("beautiful") are needs the engineer verifies by review, not requirements.
10. **A requirement you infer is derived:** cite the statement and propose it. When two designs would both satisfy the statement, ask instead of picking.
11. **A requirement belongs to the element whose code does it;** a constraint covers the element it's on and everything under it, and is never restated in an element it covers. File it on the lowest element whose subtree holds all it's meant for, parts still to come included.
12. For anything these don't settle, read references/requirement-depth.md.

## Editing the spec

Never edit files under spec/ directly; `spec edit` is the only path. It shows each edit's context, asks for acknowledgments where needed, validates, and logs. One batch per call, in **block-style YAML** (a flow mapping such as `{said: a, b}` splits on commas):

```sh
spec edit <<'YAML'
edits:
  - add: requirement
    element: CHECK
    text: The checker shall report each duplicate ID.
    traces_to: PARSER-1
    intent:
      basis: stated
      context: Discussing what the checker should catch.
      said: Wants duplicate IDs reported.
    reason: the engineer asked for duplicate detection.
  - modify: CHECK-3
    set:
      text: The checker shall report each …
    rewording: true
    reason: …
YAML
```

- If it replies with an `acks:` block, read each item and send the batch again with a one-line note per item. If it rejects the batch, nothing was written; fix what the errors say.
- To change an explicit or stated item, name the resolved conflict (`conflict: D<n>`), add the person's own request as stated intent, or mark a pure rewording `rewording: true`.
- **To move items or whole elements to another element,** use `- move: [CHECK-3, CHECK-5..CHECK-9, SCANNER]` with `to:`, which keeps their intent, locks and history. It lists the text that still names an old ID: reword each line that speaks of today.
- Every type of node and its fields are in references/schema.md (`spec schema` prints them).
- **Before you change an element, its code included,** read the constraints that cover it. `spec show <ELEMENT>` prints the nearer ones in full. The root's cover every element: read those once per task, with `spec show SYS --constraints` (or whatever the root's ID is).
- **Before you change an item,** weigh what `spec edit` and `spec show <ID>` say about it: its level, who gave it and how, how often it changed, and how much discussion is behind it.
- **Needs come only from the engineer's words,** never from your own ideas.
- Use a distinctive heredoc delimiter, such as `YAML`, so a batch can't collide with your own script's.

## Talking to the engineer

- Give every ID a short title: "SYS-7 (done gate)".
- Order questions by how much each answer would change, each with options and one recommended, plus a one-line way to accept everything. Use your harness's question menu if it has one. Record open decisions with `spec decide`, so they survive the conversation.
- **Anything you want the engineer to answer goes on a rendered page,** not in chat: record it with `spec decide`, hand over the review page, and give the link. Write each decision for a reader with none of your context: what is being decided, why it matters now, what each option does and what follows from it, with examples. If you'd only be informing them, a chat line is enough. Until they answer, `spec decide --replace D<n>` rewrites an open decision, and `spec decide --withdraw D<n>` withdraws one the conversation has overtaken (with `--reason "…"` once it's on the trunk); name one of an earlier change as `<change>/D<n>`.
- **Write what is.** In spec items, decision records, reports and pull request descriptions, cut each clause about what isn't there or wasn't done that the positive statement already covers; keep a negative where it is the point, such as a prohibition (references/writing-requirements.md, Wording).
- **Locks belong to the engineer.** Record one only when they named the items; never lock your own work. Details in references/review-and-locks.md.
- When asked "why is X like this?", answer from `spec show X`.

## Improving this skill

What gets in your way goes in your report at hand-over (step 8, references/reporting-problems.md). Nothing here is fixed, except that people control what gets locked.
