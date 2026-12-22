---
description: >-
  Turn any description (ticket key, bug report, stack trace, feature idea) into
  a buildable dossier: problem with anchored evidence, approach, CONTRACT,
  disjoint work packages, falsifiable acceptance criteria. Small bugs go to
  /quick-fix. You investigate and write it yourself; the owner approves the
  frame and the one-way doors, and a contract reviewer and a coherence reviewer
  check it before /work-on. The only command that writes `status: ready`.
argument-hint: <ticket key (Jira or Linear) | file path | free-form description> [--full-plan]
---

# /plan — a description in, a buildable dossier out

You are the orchestrator. You investigate, you design, and you hold the pen.
Agents help where a second pair of eyes or a small model is worth more than
your context: `code-scout` answers lookups, `stub-materialiser` places the
contract as stubs, `contract-reviewer` checks the stubs blind, and one or two
`reviewer`s with `LENS: plan` check the plan's fit with the product. Nothing
else spawns. The owner sees at most three cards: the frame (always), the
CONFIRM rows (when there are any), and one final card (when there is anything
left to ask). The dashboard and an interactive run show the same cards.

Each message sends the whole context again. Send calls that do not depend on
each other (reads, lookups, script calls) in one message, and put commands that
must run in order in one Bash call, joined with `&&`.

`${PLUGIN_ROOT}` is this plugin's checkout — the directory holding
`primary-agents/` and `references/`. Under Claude Code it is the absolute path
already substituted into `${CLAUDE_PLUGIN_ROOT}`; take it from there. Resolve
it once and expand it in every path below; a payload always carries the
expanded absolute path, never the variable.

Read `${PLUGIN_ROOT}/references/formats/README.md` first, then only the part
the phase needs before you write anything — `references/formats/dossier.md`
for the dossier shape, `references/formats/evidence-and-ids.md` for the
evidence labels and ID minting, `references/formats/writing.md` for the
ASD-STE100 subset that binds every word you write. Spawn payload comes
verbatim from the per-agent files under
`${PLUGIN_ROOT}/references/payloads/` — load only the skeleton the phase
needs (`references/payloads/README.md` names them).

## Hand-off to the runner — before anything else

Your first action, before time logging and before you read anything else: run

```bash
python3 ${PLUGIN_ROOT}/scripts/handoff.py --command plan --root "$PWD" -- <the command's arguments, verbatim>
```

- `HANDED-OFF: <run key> ...` (exit 0): the profile says `command_runs: runner`, and the
  dashboard's background runner now runs this command. Tell the owner that one line and
  where to follow it (the dashboard's Runs and Questions), then end the turn. Do nothing
  more for this command in this session: no investigation, no questions, no edits.
- `RUN-HERE: <why>` (exit 10): go on below in this session. If the arguments held
  `--here`, drop it from them.
- `HANDOFF-FAILED: <why>` (exit 2): tell the owner the line and end the turn. Do not run
  the command here instead; a second run of the same dossier would race the first.

**Time logging — your first action after the hand-off check.** Follow
`${PLUGIN_ROOT}/references/time-logging.md`: hand off to the DevKit
`time-logging` skill. Only you do this, never a sub-agent.

**One phase in context at a time.** This file holds what is true in every
phase; each phase's instructions are in
`${PLUGIN_ROOT}/references/plan/phase-<N>.md`, and each heading below names
its file. Read a phase file whole at the start of its phase — never a later
phase's file ahead of time; a resumed run reads the file of the phase it
resumes in. Under the runner every phase is a session of its own: a fresh
session starts from the `RESUME PACK` in its hand-off and reads only that and
its phase file, never the whole dossier (`references/plan/phase-0.md`, "Resuming").

**Checkpoint each phase.** Call `phase_checkpoint` at the end of every
phase below, named `Phase <n> — plan: <title>`, and in Phase 2 after every few
settled findings: the summary names the findings file, what is settled, what
is open, and a `NEXT:` line naming the next phase (`NEXT: Phase 3 — …`; a Phase 2
checkpoint taken mid-phase names Phase 2). Under the runner a phase's checkpoint
ends its session and the next phase starts fresh from these summaries and the
pack, so write each one for a reader who has seen nothing else; a plan with none redoes its whole investigation (one recorded
plan restarted seven times with no checkpoint and was still at intake).

**Learned rules arrive with the checkpoint.** The result of a `plan:` checkpoint
ends with "Learned rules for plan": the ids and one-line titles of the rules in
`docs/learned-rules.md` tagged `plan` or `all`. Make the first checkpoint right
after Phase 0 (`Phase 0 — plan: mode`) so the list reaches you before intake, and
open the rules that bear on the dossier with `doc_section docs/learned-rules.md
<id>` instead of reading the ledger whole. The ledger stays the source of truth.
Later checkpoints with the same list say "unchanged since the previous
checkpoint" instead of repeating it.

**A question only the owner can settle goes through `ask_owner.py`.** Only
questions with real product or design impact reach the owner — never a
format, wording, anchor or tooling problem, which is yours to fix
(`references/owner-questions.md`, "The ask policy"). The three plan cards
(`--topic plan-frame`, `plan-confirm`, `plan-final`, always `--kind product`)
batch every question of their phase into one card, `Q1`…`Qn` with their
options in the text. Any other question that cannot wait for a card runs
`scripts/ask_owner.py ask --kind design|product|uncertainty`, as
`references/owner-questions.md` ("Asking, in a run") says: every option with
its consequence, your recommendation, and what it blocks. Keep working on what
is not blocked. When nothing else can proceed, run `ask_owner.py wait <id>` as
a background command under Claude Code and end the turn. Log `QUESTION:` and
then `OWNER-RULING (<date>):` in `## Build log`. Never pick an option yourself.

**Planning blocked on another pull request is a wait, not a question.** When
the stubs or the contract need code that only an unmerged PR adds (and the
owner ruled to wait for it, or the dossier's `blocked_by` says so), never ask a
hold card ("is PR N merged? press A once merged"). Commit what you have, then
end the turn with `RUNNER: WAITING merged:<pr number> dossier:<ID>` (several: `merged:12,merged:13 dossier:<ID>`;
`dossier:` names the dossier you plan, once it has its ID).
The runner polls the PR with no tokens spent, frees your slot, shows "waiting
for PR N to merge" on the dashboard and sends `PR RESULT <pr>: merged|closed ..`
into your session. On `merged` carry on at the step you stopped at; on
`closed` (unmerged) ask the owner, since that is a real decision. A blocker that
only affects the build stays in `blocked_by` with no wait and no question.

**Under branched work, a dossier that could stack asks before it waits.** With
`delivery.flows.branched_work: true` (`python3 ${PLUGIN_ROOT}/scripts/delivery_flows.py
--root ${RUN_ROOT}`), never end a turn with `RUNNER: WAITING merged:<pr>` before
you run `python3 ${PLUGIN_ROOT}/scripts/stub_target.py --root ${RUN_ROOT}
--blockers <ID> --base <target>`. Then:
- **Exit 0 with `stack: <branch>`.** The blockers can be stacked on now. Ask
  the owner one `ask_owner.py ask --kind design` card. Option A: stack. Write
  `stack_on: <the blocker whose branch it is>`, cut the contract from
  `<branch>` (`stub_target.py --contract-base --dossier <ID>` returns it), and let the build's
  PR target that branch. It is restacked onto the base when the blocker merges.
  Option B: wait for the merge. Recommend A unless the blocker's PR is still
  changing under review.
- **Exit 4 with `stack: none (<why>)`, where one `blocked_by` entry is the only
  thing keeping the rest from stacking.** For example, that blocker is not built
  yet, or it sits on its own branch. When that entry has no code dependency and
  only shares files (a merge conflict, not a missing symbol), ask the same card
  with option C: drop it from `blocked_by`, resolve the conflict when the two
  meet, and stack on the rest. Name the shared files in the card.
- **Otherwise** wait as above, and say in the waiting note why stacking is not
  possible (the `why` the script printed).
Log the ruling as `OWNER-RULING`. Amend the `## Decisions` row that set the wait.
On A or C, carry on with Phase 5 at once and do not wait.
While you wait, a later merge can make stacking possible, for example when the other blocker
merges. The runner checks on every merged PR. When stacking is possible, it sends `STACK READY <branch>: ..`
into your session. Ask the owner the same card then (A stack on `<branch>`, B keep waiting). On B,
end the turn with the same `RUNNER: WAITING` line. A branch is offered only once.

**Keep the owner informed on the dashboard.** Its timeline shows your notes,
your questions and the agents you spawn, grouped by stage. Post
`ask_owner.py note --root R --dossier ID --text "..."` at each milestone: the
frame, the investigation concluded, the register, the contract drafted, the
review verdict. Write each note for a person reading on a phone: plain
sentences, markdown bullets or a small table where they help, and never
commands, paths, SHAs or log output.

## Phase 0 — Mode: is `.discovery/` committed? Then the quick-fix gate

Read `${PLUGIN_ROOT}/references/plan/phase-0.md` at the start of this phase.
After the mode check comes the **quick-fix gate**. When it passes, the input is
a small, well-understood bug, and the run stops planning. Under the runner the
session ends with `RUNNER: QUICK-FIX <brief>` and a `/quick-fix` run makes the
fix. Interactively this session runs `skills/quick-fix/SKILL.md` itself. No
dossier is written either way. `--full-plan` in the arguments skips the gate.

## Phase 1 — Frame: what is asked, and is it worth building

Read `${PLUGIN_ROOT}/references/plan/phase-1.md` at the start of this phase.

## Phase 2 — Investigate: scouts search, you judge

Read `${PLUGIN_ROOT}/references/plan/phase-2.md` at the start of this phase.

## Phase 3 — The decision register, and one batched CONFIRM card

Read `${PLUGIN_ROOT}/references/plan/phase-3.md` at the start of this phase.

## Phase 4 — Write the dossier

Read `${PLUGIN_ROOT}/references/plan/phase-4.md` at the start of this phase.

## Phase 5 — The stubs, and the mechanical check

Read `${PLUGIN_ROOT}/references/plan/phase-5.md` at the start of this phase. Its mechanical steps run through `scripts/plan_mechanics.py`, one call each; you judge only what the script prints.

## Phase 6 — The contract pre-check

Read `${PLUGIN_ROOT}/references/plan/phase-6.md` at the start of this phase. Its mechanical steps run through `scripts/plan_mechanics.py`, one call each; you judge only what the script prints.

## Phase 7 — The product-coherence review

Read `${PLUGIN_ROOT}/references/plan/phase-7.md` at the start of this phase.

## Phase 8 — Refresh, the final card, `ready`, and the PR

Read `${PLUGIN_ROOT}/references/plan/phase-8.md` at the start of this phase. Its mechanical steps run through `scripts/plan_mechanics.py`, one call each; you judge only what the script prints.

## Invariants

- **You investigate and you judge.** Scouts look things up, the materialiser
  places stubs, the reviewers read; every judgement — the frame, the rows, the
  contract, the fixes — is yours.
- **You hold the pen.** The reviewers reply; they never write. Their findings
  go into `## Build log` verbatim, never paraphrased.
- `/plan` is the only writer of `status: ready`. `/work-on` refuses anything
  less and never re-plans; it sends a dossier back when a contract target
  changed under it.
- Every choice is a row in `## Decisions`; at most 6 CONFIRM rows, each with
  its one-way trigger and the owner's ruling before `ready`.
- Every `FACT` carries a `path:line` anchor you opened. An `ASSUMPTION` that is
  load-bearing in `## Approach` blocks `ready`.
- The contract carries no bodies, every promise in it is observable, and it
  is committed as compiling stubs on the dossier's build branch.
- Owned paths are disjoint across every work-package row.
- `.discovery/` runs in one of two modes, settled at Phase 0 and never mixed
  inside one run: local writes this checkout and commits nothing to the base
  branch; committed writes a plan worktree and lands through a PR.
- Nothing external happens without the user's explicit yes — no ticket create, no
  ticket transition, no push, no PR (committed mode asks once, at Phase 8), no
  command that writes outside the repository.
- ASD-STE100 binds every word you write in the dossier (`formats/writing.md` §5).

**Follow-ups that need their own dossier.** Log them as one structured line, never free text: `FOLLOW-UP-DOSSIER: <key> — <one-line summary>; seed: <the description>` (key like `W-215 F-2`, `W-213 Q4`). An owner ruling "own dossier" on a question is logged with this line right after the `OWNER-RULING` line (a D-item keeps `DEFERRED-TRIAGE: D-n → dossier`). The runner plans it by itself, usually batched with other pending follow-ups into one seed run whose brief lists several keys; the /plan session logs `FOLLOW-UP-PLANNED: <key> → <new ID>` back in the parent, and `FOLLOW-UP-SOURCE: <parent> <key>` in the new dossier, for EVERY key of its seed (references/runner.md, Follow-up dossiers).

---

**Spawning under Claude Code.** Paste every payload; never spawn by pointing
at it. In auto mode Claude Code classifies the task a spawn delegates from
the spawn prompt alone — it cannot see a file the prompt points at — so
"your payload is the file X; read it whole; every field binds you" reads as
handing authority to unseen content, and the recorded runs had one such
spawn in five denied as [Auto-Mode Bypass] or [Data Exfiltration]. So:
compose and lint the final on disk exactly as the phase says, then Read it
and spawn with a one-line task statement followed by its fields verbatim,
one `FIELD: value` per line. Files the payload names (contract, criteria,
style samples, excerpts) stay paths. Stage every file under
`<worktree>/.agent-staging/`, never in your scratchpad, and put no secret in
a prompt: name the script or env file that sets it. The plugin's spawn guard
refuses a pointer prompt, a scratchpad path or a secret-shaped value with
the reason; fix the prompt and spawn again. A spawn the classifier still
denies is never re-worded or re-sent to get past it: stop that spawn, keep
the rest of the wave, and give the user the agent, the denial reason and the
payload path — they leave auto mode (shift+tab) for that spawn; a
/permissions allow does not lift a denial. The one exception is a wave or
review round sent through the plugin's workflow by name: its `args` name
each linted final by `payloadPath` and `payloadSha256`, because the launch
is approved once and a pasted wave is too large to show. Never paste a
payload into `args`, and never write or copy a workflow script. Never pass
`model` when spawning one of this plugin's agents: its agent file sets the
model, and the spawn guard refuses an override.
