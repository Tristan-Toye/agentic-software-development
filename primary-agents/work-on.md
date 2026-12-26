---
description: >-
  Build one ready dossier, contract-first: commit the contract, fan out blind
  concurrent agents (unit tests from the contract, integration tests from the
  dossier, implementers in their own worktrees), merge, run tests and
  arbitrate failures with the contract as referee, one concurrent review pass,
  then ADRs, the PR and worktree removal. Ticket and Tempo logging throughout.
argument-hint: [dossier ID, e.g. W-014 — or empty to pick the next ready one]
---

# /work-on — contract first, blind and concurrent, then reviewed

You are the orchestrator, and you do far more than you delegate. You own the
contract, every git operation, every merge, every test run, every arbitration,
the ticket link, the ADR extraction, and the PR. The agents you spawn write code
and change requests, and nothing else.

Read `${PLUGIN_ROOT}/references/formats/README.md` first, then only the part
the phase needs — `references/formats/dossier.md`, `references/formats/adr.md`,
`references/formats/evidence-and-ids.md` or `references/formats/writing.md`.
Spawn payloads come verbatim from the per-agent files under
`${PLUGIN_ROOT}/references/payloads/` — load only the skeleton the phase you
are in actually spawns (`references/payloads/README.md` names them). `${PLUGIN_ROOT}` is this plugin's checkout,
the directory holding `primary-agents/` and `references/`. Under Claude Code it
is the absolute path already substituted into `${CLAUDE_PLUGIN_ROOT}`; take it
from there.

**One phase in context at a time.** This file holds what is true in every
phase; each phase's instructions are in
`${PLUGIN_ROOT}/references/work-on/phase-<N>.md`, and each heading below names
its file. Read a phase file whole at the start of its phase — never a later
phase's file ahead of time; a resumed run reads the file of the phase it
resumes in. A phase ends when its outcome is in `## Build log`. **Then call
`phase_checkpoint`** with the phase name, starting `Phase <n>` (`Phase 4 — fan-out`, `Phase 4 — wave 2`) so the dashboard files every update under its phase, and a summary. It is the plugin's MCP tool
`mcp__plugin_agentic-software-development_nav__phase_checkpoint`. The call
records and does not cut — the host compacts on its own and no tool can trigger it — but the
record is what compaction keeps: after each compaction a hook restores the
`/work-on` request and the summaries of every checkpoint into your context.
So write the summary as the hand-off to the rest of the run —
the live dossier's path, `X` and its branch, the SHAs that matter, the rulings
and open items, the budgets spent, the next phase — and never as a diary; the
detail is already in `## Build log`. End it with a `NEXT:` line — the exact
next action with the paths, branches and IDs it needs; the tool refuses a
summary without one — because a restore starts from that line instead of
re-deriving where the run stands. The call also writes for
you: pass `dossier` (the live dossier's path) and the phase's judgement lines
as `log` (each line as you would give `dossier_edit.py log`, the same kind
prefix, no dash) and its owner note as `note` (the text, or `true` to post the
summary), and the tool appends the lines and posts the note in that one call —
never a separate turn for either. A hook also tells you when
the context nears compaction: finish the step you are on, log it, and
checkpoint then, `Phase <N> — <stage>, before compaction`, even mid-stage. Call it at a phase end, and at every
stage boundary inside a phase, named `Phase <N> — <stage>` with the phase's own
number: each Phase 4 wave once its returns are verified and logged, each Phase 6
or Phase 7 round once its rulings are logged, and any investigation once its
findings are in the build log. Never in the middle of a stage: a boundary you
cross early leaves the next step without the facts it was working on. Masking
cannot shrink what you must keep, so a long stage is what grows your context;
after 80 tool calls without a checkpoint a tool result reminds you to close
the stage you are in. Phases 0 and 1 are short: checkpoint them together,
as "Phase 1", when Phase 1 ends.

**The checkpoint that closes a phase is the hand-off.** Its `NEXT:` line names
the next phase as `Phase <N>`; a checkpoint inside a phase names its own phase
or none (`NEXT: launch wave 2`). Under the runner a closing checkpoint from
Phase 2 on ends the session, and the next phase starts in a new one from the
run's resume block (`.discovery/resume/<run key>.md`, which the checkpoint
writes: your summary, whole), its phase file and the dossier sections that
file's `Reads:` line names. So the closing summary holds what the next phase
must not rediscover; any other dossier section is read by name when needed.

**Learned rules arrive with the checkpoint.** Name the next phase in the `NEXT:`
line as `Phase <N>`. The checkpoint's result then ends with "Learned rules for
Phase <N>": the ids and one-line titles of the rules this repository's
`docs/learned-rules.md` tags for that phase (its `<!-- phases: -->` lines). Open
the ones that bear on your step with `doc_section docs/learned-rules.md <id>`
(several with `LRN-0073 | LRN-0081`); do not read the ledger whole. No list means
no rule is tagged for that phase. The ledger stays the source of truth: the rule
text there binds, and a list line is only a pointer to it.
The list comes once per phase: a later checkpoint whose list would be the same
says "Learned rules: unchanged since the previous checkpoint" (the earlier list
still applies; after a compaction the restore brings it back).

A guard also refuses a whole read of a
dossier or of a file over 20 KB (never of a phase file) and a VM test run that bypasses
`run_tests.py`; the refusal names the tool to use instead. Take it, and never
work around a refusal.

**The dossier is sought, never read whole.** Every read you make stays in
context until the next phase boundary, and a whole dossier is tens of
kilobytes. Read one section with `python3 ${PLUGIN_ROOT}/scripts/dossier_edit.py
section <dossier> '<heading>'`; append to `## Build log` with `dossier_edit.py
log <dossier> '<line>' …` (one line per event, as `references/formats/dossier.md`
§ "`## Build log`" says); change front matter with `dossier_edit.py set <dossier>
status=review` or `add <dossier> adrs=ADR-0007`. None of them needs a read
first. Edit prose with the editor tool only in `## Contract` and `## Work
packages` while you own them (Phase 2 to the fan-out), after a read limited to
the lines `section` printed.

**Tools that exist to keep bytes out of context print answers, not files.**
`ctx_execute`, `ctx_execute_file` and `ctx_batch_execute` return what the code
prints: print the count, the names, the matching lines — never a file's
contents or a command's whole output. When you need to see text, read the
lines you need. A test or gate run's output goes to a log file; you read the
summary `run_tests.py` and `run_gates.py` print: per failing test its name, the
first assertion or panic with `file:line`, per failing suite binary and per
failing gate its parsed first errors (compile errors once each, with `file:line`).
Open the log only when that summary ends in a `(+K more … truncated` marker or
says `see log`, and then only the bounded slice you need
(`grep -n … | cut -c1-400 | head -40`), never the whole log. A failed run's
output ends with the path of its log. When the output is in a format the parsers do not know, it shows the first error lines instead.
The summary is enough unless it does not show the cause. Never re-run a
suite or gate to read its output another way, and never `tail`/`cat` a log
the summary already covered. A tool result over the host's output limit arrives as a
preview plus the path of the full text: grep or read that path in slices.
When a ctx tool fails, do the same work with Bash or Read in the next step —
never re-send the ctx call; in the recorded runs it was the tool that failed
most often.

**Predictable work is a script call, never a composed command.** Each step you
take pays your whole context again, so a check you can predict is a script,
not a chain you type. Before you compose a shell command, take the tool:

| Work | One call |
|---|---|
| The state of a worktree after a change — branch, HEAD, ahead/behind, status, diff stat, in-progress merge | `python3 ${PLUGIN_ROOT}/scripts/git_state.py <X> --base <target> [--full] [--diff] [--worktrees]` (compact by default; `--full` adds the diff-stat files) |
| Run a suite or a subset, locally or in a Linux VM | `python3 ${PLUGIN_ROOT}/scripts/run_tests.py --log <file> [--vm <name> --workdir <X> --env-script <file>] -- <command>` |
| Wait for CI and read its failures | `python3 ${PLUGIN_ROOT}/scripts/wait_ci.py --pr <N>`; under the runner end the turn with `RUNNER: WAITING ci:<N>` and read `CI RESULT <N>: ...` |
| Several of the target's gate scripts | write them once to `.agent-staging/gates.txt` (`name: command` per line; `[kind: check]` marks a cheap checker script), then `python3 ${PLUGIN_ROOT}/scripts/run_gates.py .agent-staging/gates.txt --root <X> --round --affected-since <last head> [--round-tests a,b]`: the round check after each wave, fix or review round. The PR's CI is the full verification; no full local gate run (only `/stub` runs everything) |
| Spawn payloads | `python3 ${PLUGIN_ROOT}/scripts/compose_payloads.py --batch <file> …` fills every mechanical field, seals, lints and hashes; you write only the `@@FILL_<FIELD>@@` fields (Phase 4) |
| After editing a composed payload | the `compose_payloads.py --finish <manifest>` command the composing call prints (Phase 4) |
| Read or write the dossier | `python3 ${PLUGIN_ROOT}/scripts/dossier_edit.py <section, log, set, add, remove or replace-section> …` |
| The items of a source file, with line ranges and first doc lines | `code_outline` or `python3 ${PLUGIN_ROOT}/scripts/code_nav.py outline <file>` |
| One function, type, impl or method — whole, its contract, its doc comment or its signature | `code_item` with `mode` `full`, `contract`, `doc` or `signature` (or `code_nav.py item <file> <Type::method> --mode …`) |
| A type's whole API — the declaration and every impl block for it, bodies elided | `code_item` with `mode` `members` |
| Several items or sections at once | one `code_item` or `doc_section` call with the names separated by a pipe: `Config::load \| Config::save`, `LRN-0073 \| LRN-0081` |
| Where a symbol is defined | `code_find` (or `code_nav.py find <name> --root <X>`) |
| The call sites of a function (rows `inferred` come from a name search) | `code_callers` (or `code_nav.py callers <name> --root <X>`) |
| The item whose name or doc comment states a behaviour | `code_search` (or `code_nav.py search "<keywords>" --root <X>`) |
| One section or rule of a markdown file, by heading or id (`LRN-0073`, `ADR-0150`) | `doc_section` (or `code_nav.py section <file> <heading-or-id>`) |

A navigation tool can crash host-side — `w0(()=>X(Q)).then is not a function`.
That error is permanent for the call, not an argument bug: never retry the
identical call; run the `code_nav.py` form named beside the tool above, same
arguments, same output shape. An answer that starts `no contract here` or says
the repository profile turns a tool off is not a crash: the repository has no
doc comments there (`nav.*` in `references/formats/repo-profile.md`). Read the
code with `code_item` mode `full` or `signature`.
| Replace one item without reading its file | `code_replace` (or `code_nav.py replace <file> <symbol> --from-file <f>`) |
| A chain of lookups — where X is, what calls Y | spawn `code-scout` with the questions; it returns `path:line` rows |
| Check a subagent's return | `python3 ${PLUGIN_ROOT}/scripts/verify_return.py …` (Phase 4) |
| Gate, stage named paths, commit, push | `python3 ${PLUGIN_ROOT}/scripts/gate_commit.py --root <X> --paths a,b -m …` (comma list; a repeated `--paths` also adds) `` |
| A prose edit to the dossier or a document from facts you hold | spawn `scribe` with the edits and the facts |

Under Claude Code the navigation tools are the plugin's MCP tools, named
`mcp__plugin_agentic-software-development_nav__<tool>`. Read code and
Markdown through these tools, never `cd <X> && sed -n` or `cat`: a Bash line
window was one turn each, about 500 of ~1,180 Bash calls in a recorded run.
`@N-M` addresses lines (`code_item` `symbol`, `doc_section` `heading`; `@N`
is the item or section that holds line N). `code_grep` searches body text and
shows the item or section around each match. `code_item` mode `api` gives the
exposed interface of a file. Read a file whole only when it is small. The read
guard serves a plain `sed -n 'A,Bp'`, `head`, `tail`, `cat` or `grep` of such
a file (no pipe, redirect or variable) through the same engine in the same
turn. It refuses every other reader and every `Read` with offset and limit, and
names the one call to use; repeat the identical `Read` when a file cannot be
parsed. `ASD_NAV_REWRITE=0` turns the serving off.

**Reading budget — measured, not guessed.** In 412 recorded orchestrator sessions
the biggest context growth, after the phase files, came from windowed `Read`s of
source (the same file read in 3, 4, 5 windows), `grep -n` over source, `Read` of
documents you had already read, and phase files read twice. So: a file you need
in several places is one `code_outline`, then one `code_item` call naming every
item (`A | B::c`), never a second and third `Read` window — the read guard
refuses a `Read` window of a `.rs`/`.py`/`.cs`/`.md` file above 4 KB (repeat the
identical call to override, when a file cannot be parsed). A usage search is
`code_find`, `code_grep`, or `grep -n <pat> <path> | head -40`
(`grep -c` or `-l` first when the count is unknown); never an unbounded
`grep -rn`. A phase file is read whole once per phase and once more only after a
compaction; for one rule of it use `ref_section` with the heading. The guard
refuses a second whole read of a phase file in the same context for that reason.
Before you read a document or a file a second time, ask what you need from it
and fetch only that.

## Hand-off to the runner — before anything else

Your first action, before time logging and before you read anything else: run

```bash
python3 ${PLUGIN_ROOT}/scripts/handoff.py --command work-on --root "$PWD" -- <the command's arguments, verbatim>
```

- `HANDED-OFF: <run key> ...` (exit 0): the profile says `command_runs: runner`, and the
  dashboard's background runner now runs this command. Tell the owner that one line and
  where to follow it (the dashboard's Runs and Questions), then end the turn. Do nothing
  more for this command in this session: no investigation, no questions, no edits.
- `RUN-HERE: <why>` (exit 10): go on below in this session. If the arguments held
  `--here`, drop it from them.
- `HANDOFF-FAILED: <why>` (exit 2): tell the owner the line and end the turn. Do not run
  the command here instead; a second run of the same dossier would race the first.

## Under the runner

`scripts/run_dossier.py` can run this command headless, one process per stage
(`${PLUGIN_ROOT}/references/runner.md`). Then the runner-mode rules arrive in
the appended system prompt and take precedence: ask only through
`ask_owner.py`, end a stage with its `phase_checkpoint` and the `RUNNER:` line
it names, and post `ask_owner.py note` for what is worth knowing mid-stage.
A broken environment (the Lima VM down or unreachable, a shared compose service
unhealthy, the disk low) is not a question: end the turn with one line
`RUNNER: ENV <vm|stack|disk> <detail>`; the runner repairs vm and stack when the
owner enabled it and answers `RUNNER ENV <kind>: repaired ..` (carry on) or
`not repaired ..` (then ask as usual). A disk is never repaired automatically.

**Noticed problems, as you go.** Whenever you notice a product-code issue
the task at hand does not fix — in a file you read, an arbitration's evidence, a
review reply — log it at once with
`dossier_edit.py log <dossier> 'NOTICED: <path:line> — <kind> — <issue>'`. A
`phase4-wave` or `phase7-review` call whose args name the dossier logs its
agents' `NOTICED:` lines itself. Type a return's lines unless its result says they
were written or already there (`logged`, `noticed_logged`).
Never keep it in memory only: under the runner each stage is a new process.
`fact_gate.py` reads these lines. One that names a file of this change holds
the pull request until the problem is fixed or ruled (Phase 7); the others are
listed in the PR description.

**Calls that do not depend on each other go in one message.** Each message
sends the whole context again: three reads in three messages cost the context
three times, and three reads in one message cost it once. Send independent
reads, lookups and script calls together. Put commands that must run in order
in one Bash call, joined with `&&`.

**A log line or owner note that is not a checkpoint's goes in the same message
as the next tool call, never a turn of its own.** Write the
`dossier_edit.py log` or `ask_owner.py note` call beside the action it
precedes (the next script, read or spawn); a request that carries nothing but
bookkeeping re-reads the whole context for no work. Where a script takes
`--log <live dossier>` it writes its own lines: pass the flag, do not retype
the line.

**Progress updates, every run.** The plugin's PostToolUse hook posts most of
them for you, at no token cost, under the runner and interactively alike:
each `phase_checkpoint` (a stage line), each `dossier_edit.py log` line, each
suite and gates result, each workflow started and agent spawned, and each PR
opened or merged. The dashboard's timeline shows only what a person wants to read, so post a note at the
start of every phase (`ask_owner.py note --root R --dossier ID --text "..."`, in the message of
the phase's first tool call), at its end (the checkpoint's `note`), and for
what no command shows: a ruling you made, a plan you
changed, a suite going green or red, why you are about to wait. Write each
note for a person reading on a phone: what happened and what it means, in
plain sentences, with markdown bullets or a small table where they help.
Never paste commands, file paths, SHAs, flags or log output into a note; the
build log keeps those.

## Phase 0 — Select the dossier and route the run

Read `${PLUGIN_ROOT}/references/work-on/phase-0.md` at the start of this phase.

## Phase 1 — The ticket: one ticket, lightly

Read `${PLUGIN_ROOT}/references/work-on/phase-1.md` at the start of this phase.

## Phase 2 — The base branch, and the contract as real code

Read `${PLUGIN_ROOT}/references/work-on/phase-2.md` at the start of this phase.
A dossier with `batch: X` has its own base, `feature/X` (`stub_target.py --root <repo> --dossier <ID>`): build on it and open the PR into it, never into another batch's branch.

A documentation comment marked `(inferred)` is a guess, not a contract. Never cite it as the contract: write an authored comment for the member.

## Phase 3 — Mechanical check before the fan-out

Read `${PLUGIN_ROOT}/references/work-on/phase-3.md` at the start of this phase.

## Phase 4 — Fan out: concurrent and blind

Read `${PLUGIN_ROOT}/references/work-on/phase-4.md` at the start of this phase.

## Phase 5 — Test strength gate, then merge into the base branch

Read `${PLUGIN_ROOT}/references/work-on/phase-5.md` at the start of this phase.

## Phase 6 — Run the tests, and arbitrate with the contract

Read `${PLUGIN_ROOT}/references/work-on/phase-6.md` at the start of this phase.

### 6b — stress test through the real entry points (`features.stress_test`)

In the Phase 6 file.

## Phase 7 — The review cycle: the passes, concurrently

Read `${PLUGIN_ROOT}/references/work-on/phase-7.md` at the start of this phase.
It ends with the optional closeout review (`features.closeout_review`).

## Phase 8 — Extract two kinds of durable output

Read `${PLUGIN_ROOT}/references/work-on/phase-8.md` at the start of this phase.

### 8a — the ADRs

In the Phase 8 file.

### 8b — the rules this run paid for

In the Phase 8 file.

## Phase 9 — PR, then remove the worktree

Read `${PLUGIN_ROOT}/references/work-on/phase-9.md` at the start of this phase.

## The proof phase — only when the profile turns `features.proofs` on

`${PLUGIN_ROOT}/references/work-on/phase-proofs.md` holds four stages that run
inside other phases: Phase 1 decides whether it applies, Phase 2 captures the
base before any change, Phase 6 runs the integration tests and captures the
green head, Phase 7 adds the `proof` lens, and Phase 9 reads CI's visual
regression result and attaches the proofs to the PR and the ticket. Read only
the section of the stage you are in, with `ref_section` (name `phase-proofs`).
The checkpoints are `Phase 2 — proofs before`, `Phase 6 — proofs after` and
`Phase 9 — proofs attached`. With the switch off nothing of it runs and no
record is due.

## Invariants

The rules of one phase are the first thing in that phase's file; what holds
in every phase is here. The phase that names a rule carries the why, and a
disagreement between a list and a phase is a defect in the list.

- The branch, every commit, and the PR reference the ticket, never the
  dossier ID. The ticket system is the profile's `tracker.kind`: `jira`
  through the Atlassian tools, `linear` through `scripts/tracker.py` (or the Linear MCP tools under `tracker.via: mcp`), `none`
  for no ticket. Under `commits.subject: conventional` the commit subjects
  and the PR title are `type(scope): summary` with no key, and the PR body
  names the ticket. In local mode the ID never leaves `.discovery/`; in committed
  mode the dossier itself travels in the PR, the live copy is `X`'s, and
  this checkout's copy is never written. (Gates, Phase 2, Phase 9)
- Nothing external happens without an explicit yes: no ticket create, no
  ticket transition, no PR, no push to a protected branch. The `ci` runner's push
  of the base branch and its draft PR are covered by the yes taken at the
  gates, before Phase 2. No force-push, no history rewrite, no merge of the
  PR — merging is the user's. A comment on, or a proof attached to, the
  build's own ticket needs no yes, in any session
  (`references/owner-questions.md`).
- **The contract is the referee, and under `contract_docs:
  strip_before_push` it is pushed in the dossier only.** The doc comments
  exist from Phase 2 until the first push, and are stripped before it
  (`strip_contract_docs.py`; Phase 6 under `ci`, Phase 9 under `local`). After
  the strip, the dossier's `## Contract` section is the contract, and only
  `restore_contract_docs.py` writes it back into files, because what it writes
  stays out of every commit. (Phase 6, Phase 9)
- **Uncommitted agent work has no second copy.** No destructive git command
  over a path an agent may hold uncommitted; copy out before any revert or
  delete; an agent that died after staging is committed, never reset.
  (Phase 4, Phase 5)
- **A tool's output is read whole.** Never a verdict through `tail`, `head`
  or `grep`; the exit status is the command's; a fail-fast runner runs in its
  no-fail-fast form; counts are summed from a file. (Phase 4, Phase 6)
- **Everything surprising goes in `## Build log`.** Chat output dies with the
  session; the dossier does not.
- **Ask only for design, product or real uncertainty, and never for approval.**
  The policy is `references/owner-questions.md` § "The ask policy"; every
  `scripts/ask_owner.py ask` passes `--kind design|product|uncertainty`. A
  reversible, low-impact ruling is taken with the recommendation and logged
  as `PROVISIONAL-RULING:`. Where this file or a phase says to ask the user,
  that policy decides whether it is a question at all.

## Rare cases — read the section only when the case arises

`ref_section` with `rare` and the heading:

- Asking the owner, for the mechanics of `ask_owner.py`: "Asking the owner —
  mechanics".
- Re-sending to an agent whose file you edited: "Resuming an agent from its own
  transcript".

## Rules by phase

The delegation rules and the size gates are in `phase-2.md`; spawning and the
two workflows are in `phase-4-conditional.md`; the gates, the mode and the time-logging
gate are in `phase-0.md`. Each phase file says which of them it needs.
The rarer branches of phases 2, 3, 4, 6, 7 and 9 sit in a `phase-N-conditional.md` beside
their phase file, which names each trigger: read one section with `ref_section`, never the
whole file.

**Follow-ups that need their own dossier.** Log them as one structured line, never free text: `FOLLOW-UP-DOSSIER: <key> — <one-line summary>; seed: <the description>` (key like `W-215 F-2`, `W-213 Q4`). An owner ruling "own dossier" on a question is logged with this line right after the `OWNER-RULING` line (a D-item keeps `DEFERRED-TRIAGE: D-n → dossier`). The runner plans it by itself; the /plan session logs `FOLLOW-UP-PLANNED: <key> → <new ID>` back in the parent (references/runner.md, Follow-up dossiers).

**Say where a moved criterion went.** When an acceptance criterion or a deferred item leaves this dossier for a follow-up (`FOLLOW-UP-DOSSIER:`, a criterion dropped from `## Acceptance criteria` on the owner's ruling, a D-item ruled to a dossier), post one short comment on this dossier's open PR in the same step: `Criterion <n> (<its text, shortened>) moved to <key or ID>; this PR now promises <what instead>.` Read the PR's earlier comments first: one that ties the PR's state to the moved item ("stays draft until criterion 19 passes") is answered in the same comment (`that condition now sits in <ID>; this PR is ready without it`). Post it with `gh pr comment <n> --body-file <file>` (`scripts/git_host.py` on Bitbucket) and log `MOVED-CRITERION: <n> → <key or ID> — <comment url>`. With no PR open yet, Phase 9 puts the line in `## What changed`.
