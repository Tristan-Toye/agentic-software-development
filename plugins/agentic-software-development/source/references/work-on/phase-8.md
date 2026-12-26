<!-- /work-on, Phase 8. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Decisions, Contract, Build log -->

## Phase 8 — Extract two kinds of durable output

### Rules that hold in this phase

- **ADRs are extracted, not generated.** Zero is a valid answer.

- **A contract failure teaches something an ADR cannot hold.** Row-3
  arbitrations and `GAP:` returns are evidence about how to write contracts, not
  about this code; a recurring one becomes a user-ratified rule in this repo's
  rules file (Phase 8b), never an ADR and never an unratified write.

**Spawning and workflows.** The rules for spawning an agent and for the two plugin
workflows are in `phase-4-conditional.md`: `ref_section` with `phase-4-conditional` and the headings
"Spawning under Claude Code" and "Under Claude Code — two workflows".

**Delegation and its size gates** are in `phase-2.md`: `ref_section` with `phase-2`
and the headings "Delegation — mechanical work only, evidence never verdicts" and "The gate table".

Now, while the evidence is in front of you. A build produces two things worth
keeping, and they go to different places:

| Output | Question it answers | Where it goes |
|---|---|---|
| **ADR** | why is *the code* like this? | `docs/adr/` — committed, ships with the PR |
| **Rule** | how should we *write code here*? | this repo's rules file — committed, ships with the PR |

Both are repo-local and both ship in the PR. The plugin's
`skills/standards/` holds the cross-repo standard and this run never writes
to it: a lesson this build paid for belongs to the repo that taught it.

### 8a — the ADRs

Read the whole `## Build log` (`dossier_edit.py section <dossier> 'Build log' --all`; the default shows only the last 120 lines) and the review replies and ask: **what did this build decide
that would change how a future agent writes code here?**

Start from the decision records, `.discovery/decisions/<ID>.yaml`
(`python3 scripts/build_records.py decision show <ID>`): each entry is a
`decision`, its `alternatives`, `why`, `evidence` and the `phase` that ruled
it, written at ruling or checkpoint time. Select from them and give the chosen
entries to `document-drafter` as `DECISIONS`; scrape `## Build log` only for a
run that predates the records. The material is already there: the contract choices and the alternatives
`/plan` rejected, every `CONTRACT-CHANGE:` ruling, every ambiguous-contract
arbitration, the answered objections, and the trade-offs the review passes
surfaced.

- **Extract selectively.** Zero ADRs is a correct outcome for a defect fixed as
  specified, a rename, or mechanical work. An ADR per dossier means you filled a
  template instead of extracting a decision.
- **Write one only when the decision passes all three gates** of
  `references/formats/adr.md`: hard to reverse, surprising without context, and
  the result of a real trade-off. One gate missing → no ADR.
- **When ADRs are due, `document-drafter` drafts them** (`MODE: adr`): you
  select the decisions and their evidence, give it `TARGET_PATHS` under
  `docs/adr/` in `X`, and it writes those files itself in the validated
  format — its Write tool admits `docs/adr/`, `.discovery/`, and
  `.agent-staging/` only — then re-opens each written file and self-checks
  the scrub list over the bytes on disk. You then read each file,
  run the validator, fix every DEFECT, and commit — drafting is mechanical,
  selecting and validating never are.
  The script cannot compose a drafter payload. Write the payloads by hand and one `kind=document-drafter payload=<path>` line each into their own manifest (only the drafts to launch now), then run `python3 "${PLUGIN_ROOT}/scripts/compose_payloads.py" --finish <manifest> --root <X> --dossier <live dossier> --log`: it seals, lints and prints each `sha256=`.
  **Under Claude Code, send every ADR draft in one `phase4-wave` call** (`--finish`
  first): the `args` are the item array, the same shape as
  `phase-4-conditional.md` (or `{ "pluginRoot": ..., "items": [...] }`, the one
  object form the workflow accepts; any other wrapper key dies as `bad-args`), one item per draft, each carrying every field the workflow
  refuses an item without: `agentType` (`agentic-software-development:document-drafter`),
  `label`, `payloadPath` (the linted final, absolute, under `X/.agent-staging/`),
  `payloadSha256` (the `sha256=` of that payload's `ready` line), `root`
  = `X`, `branch` (its branch), `base` (`X`'s HEAD at the spawn), `pluginRoot`
  (`${PLUGIN_ROOT}`; or once on the object), plus `kind: document-drafter` and `owned` = its
  `TARGET_PATHS`; `reportDir` is optional (default `<root>/.agent-staging/reports`). Without `payloadPath`/`payloadSha256` the spawn guard refuses the
  launch. Do not type that array: pass that manifest, each of its lines with
  `preexisting=` and `orchestrator-paths=` (below), and `args`
  `{ "manifest": "<that file>", "root": "<X>", "pluginRoot": "<${PLUGIN_ROOT}, absolute>" }` plus the
  `dossier` key, so that the drafters' `NOTICED:` lines are logged; the script makes the
  items. The drafter never commits, so the wave verifies it with
  `--uncommitted`: written files raise no flag, a path outside `TARGET_PATHS` or a
  target never written does. `X` is your own tree and you dirty it too (the
  `WORKFLOW:` build-log line, an ADR you amend), so before the launch run
  `python3 ${PLUGIN_ROOT}/scripts/verify_return.py --root X --snapshot
  .agent-staging/pre-drafters.json` and set `preexisting` to that file on every
  item (a path dirty then and unchanged is not the drafter's); list in
  `orchestratorPaths` what you keep writing while it runs (the live dossier, an
  ADR you amend). A real stray write still flags. The PR description is drafted in Phase 9
  (`phase-9.md`), outside this call.
- A decision an existing ADR already covers is an **amendment**: add the
  constraint to that ADR's `## Consequences` and bump its `date`. Do not mint a
  near-duplicate.
- Write `## Consequences` for the agent who will read it: state the constraint a
  future change must respect, not a summary of the work.
- Claim each ADR number with `claim_id.py --kind ADR --for <dossier ID>`
  (`formats/evidence-and-ids.md` §4; mint atomically only when it exits 1) and set `jira` to the ticket key (never the dossier ID — an
  ADR is read by people who never open a dossier, and in local mode the
  dossier is not even in the repository). A claimed number is final; a number minted here is provisional
  until the Phase 9 sync, where `--finalize-ids` settles a collision with a
  concurrent branch. Then run
  `python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py` with no arguments, in
  `X`, and fix every DEFECT in what you just wrote — you wrote prose under the
  plan's own language rules with no reviewer behind you, and `--write-index`
  regenerates the index and checks nothing. Only then regenerate the index
  with `--write-index`, validate once more, and record the ADR IDs in the
  dossier's `adrs` front matter field (committed mode: `X`'s copy, committed
  with the ADRs below).
- **Commit the ADRs on `X` — never the index.** Commit them with the ticket key
  prefix (under `commits.subject: conventional`: `docs(adr): <title>`). Regenerate the index locally
  to validate, then `git restore docs/adr/index.md` before committing: CI
  owns the index on the target branch, so a committed index would collide
  with every concurrent branch. The ADRs ship inside the PR, so the humans
  who review the code review the decision record with it.

#### Profile `adr.format: envoy-bin-adr` — the repository's own ADR tool

The profile can name a repository that keeps ADRs with its own tool
(`references/formats/adr.md`, "The repository's own ADR tool"). The
selection above holds. These steps replace the ADR-number, amendment and
index steps of the list above:

- **Create each ADR with the tool:** `bin/adr new "<title>"` in `X`. It
  prints the path, `<adr.dir>/<YYYYMMDDHHMM>-<slug>.md`, with the scaffold.
  The timestamp is the id. Do not run `claim_id.py`; there is no number to
  claim and no collision to settle at Phase 9.
- **The id is per minute: one scaffold per minute.** `bin/adr new` takes its
  id from the local clock to the minute. Two calls in one minute print the same
  id, and `bin/adr link` and `bin/adr supersede` cannot tell the records apart.
  Create the scaffolds one at a time. After each call, check its printed id
  against the ids already under `adr.dir`; on a match, delete that scaffold,
  wait until the minute turns and create it again. Create every scaffold
  before any drafter fills one. `validate_pipeline.py --base origin/<target>`
  reports a DEFECT when two ADRs this branch added share one id.
- **The drafter fills the scaffold.** Give `document-drafter` that path as
  `TARGET_PATHS` and `ADR_FORMAT: envoy-bin-adr`. It replaces the three
  scaffold comments and keeps the H1, the Status line and the Date line.
- **Amend by a new record, never by an edit.** A published ADR (one on the
  target branch) is never rewritten. A decision that changes one runs
  `bin/adr supersede <id> "<new title>"`; a decision that adds to one runs
  `bin/adr link <id-a> <id-b> "<relation>"` from the new record. An ADR this
  branch created and has not published yet may still be edited.
- **Validate, then the index.** Run `python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py
  --base origin/<target>` in `X`: it checks the ADRs this branch added under
  `adr.dir` and leaves the older records alone. Then `bin/adr index`, and
  commit the ADRs and `INDEX.md` together. Nothing regenerates the index on
  the target, so the branch commits it (`--write-index` and the
  `git restore` of the list above do not apply).
- Record the ADR file names (without `.md`) in the dossier's `adrs` field.

ADRs are the part of a build that outlives the machine it ran on, and the
reason `/plan` checks `index.md` before it investigates anything. Dossiers
stay in `.discovery/` — local by default, inside the PR in committed mode —
and the index never lists them.

### 8b — the rules this run paid for

Two kinds of evidence feed this step, and both are the same species: **a place
where something you wrote or did failed, and a rule would have prevented it.**

1. **Contract craft** — the row-3 arbitrations from Phase 6 and the `GAP:`
   returns from Phase 4: a place where your contract failed to say something
   observable, and an agent could not proceed.
2. **Orchestration** — anything **you** got wrong that a rule would have
   prevented: a payload convention that fought the toolchain, a criterion no
   test file owned, a false statement made to a resumed agent, a check skipped
   before a commit.

Neither is an ADR — an ADR says why the code is like this, and these say how
the next person should write code here. Without this bin, the lesson stops at
a `## Build log` line, which no future run reads.

Ask: *is this lesson a one-off, or a pattern that will recur on the next
dossier?*

- **A one-off** — the lesson stays in `## Build log`. Done. This is the common
  answer; most runs extract no rule at all.
- **A pattern** — one this run hit more than once, or that you recognise from
  an earlier dossier's build log — draft a rule and **present it to the user
  for ratification**. You never write one unratified.

**Ratification rides the PR.** The drafted rule is committed on the branch
and shown in the PR description under a `## Pending ratification` section:
the rule text, why it exists, and the trail that bought it. PR approval
ratifies the rule with the code; PR rejection means you remove the section —
and the rule — before anything merges. The humans already reviewing the code
are the ratifiers, and the record of their yes is the PR itself, so a rule
never waits on a conversation that may never happen.

**Where it goes, with a `knowledge` directory.** When the profile names one
(`references/formats/repo-knowledge.md`), a lesson about this repository is
knowledge: write it as a fact bullet with its `Source:` into the area file
whose `paths:` cover it (a new area file only when none fits), and end it with the
`Why:` trail below. Then also correct every fact an agent reported this run as
`KNOWLEDGE-STALE:` (check the code first; a report can be wrong). Both ride the
PR under `## Pending ratification`, like a rule. The rest of this step (the
bar, check or rule text, graduation) applies unchanged, and the rules file
below is not used.

**Keep it dense.** Write the lesson only when the code does not show it
(`repo-knowledge.md`, "Rules for the text": no restating the code, fewer
and denser files). A lesson a reader finds by opening the `Source:` file is
dropped; one that fits an existing bullet extends it.

**Where it goes, without one.** The repo's own rules file, committed with the ADRs. Look
for one first (`docs/adr/RULES.md`, a rules section in `CLAUDE.md`, an
existing conventions doc). If the repo has none, **take `docs/adr/RULES.md` without asking and log
`PROVISIONAL-RULING:` for the location** — next to the ADRs it is
extracted alongside — and record the answer in the dossier's front matter so
later runs on this repo do not ask again. Never create the file silently, and
never write to the plugin's `skills/standards/`.

**Write it minimal, and in this repo's language**, per
`references/writing-for-agents.md`. One rule is:

```
### <rule, imperative, one line>
<The testable statement — precise enough to cite in a blocking CR and to
conform to without asking. Define any ambiguous term inline.>

<A NO/YES example pair, in the language this repo is written in — never
the plugin's C# if the repo is Python, TypeScript, or anything else.>

Why: <the failure, with its trail: the dossier ID, arbitration number, or
GAP: return — enough to reconstruct it.>
```

Nothing else. No priority table, no scope field, no supersedes bookkeeping —
the repo's file is read by whoever is about to write code in it, not
audited. One exception: where the repo's ledger tags its entries with a
`<!-- phases: ... -->` line right under each heading (the `/work-on` phases
`0`-`9`, `plan`, or `all` the rule bears on), the new entry carries one too —
`phase_checkpoint` lists rules by that tag, and the repo's own check may
refuse an entry without it.

**The bar is high, and it is what keeps the file worth reading**: a rule
earns its place only by being non-obvious *for this repo*, or by having a
real failure behind it. A rule any competent engineer already follows is not
a learned rule — do not draft it. Before drafting, check the file for
overlap: an entry covering part of this lesson gets rewritten to cover both,
never joined by a near-duplicate.

Recurring `GAP:` returns of the same shape are the same signal from the
cheaper side — a test author told you the contract was thin *before* any code
was written — and that closes the loop: a failure that cost a double re-spawn
today makes the next contract in this repo sharper, shipped in the PR where
the humans reviewing the code see the rule it bought.

**Then route each new or updated rule: check or rule text.** A rule a machine can
enforce should not sit in the file for agents to re-learn. A mechanical
violation (a fixed pattern a script, lint or test could detect: a banned API,
an import shape, a file location) becomes a deterministic check, never prose.
A judgement call (cross-file consistency, fit with the surrounding design)
becomes a rule in the rules file. For each rule you
drafted or rewrote above, answer in this order and stop at the first yes:

1. **Checkable in this repo?** A grep or lint rule, a clippy or analyzer config, or
   a checker script in the repo that fails on a violation. Then it becomes a
   check in this run's PR:
   - add the check (a repo checker script plus its self-test, or a lint config);
   - register it in the repo's gates list as `[kind: check]`;
   - **do not add the rule text.** If the check covers only part of the lesson,
     add a shortened rule for the judgement part that names the check in its
     `Why:` line.
2. **Checkable only in the plugin?** A plugin-side check (`check_payload.py`,
   `check_docs.py`, `validate_pipeline.py`, a producer of `fact_gate.py`) would
   catch it. Never a rule text: it is a graduation issue (below), and you write
   nothing in this repo's rules file.
3. **Judgement only?** It stays a rule, as above.

Log one line per rule in `## Build log`: `ROUTE: <rule one-line> -> check <path> |
graduation | rule`. A check you add is committed with the ADRs and
shows in the PR description next to the Pending ratification section.

**Then ask the graduation question: does this rule stop at this repo?** A
rule about this codebase (`use the Lima VM for database tests`) stays. A rule
about the *craft* — a payload field the skeleton lacks, a contract shape that
always fails, an orchestration step that always pays — will be re-learned by
every repo this pipeline touches, and belongs in the plugin's flow documents
instead. You never write the plugin from inside a build. Record a
`GRADUATION: <one line>` entry in `## Build log`, and at Phase 9 report time
**draft a graduation issue** for the plugin repository:

- Title: `[graduation] <the rule, one line>`; label: `graduation`.
- Body sections, in order: `## Lesson` — the imperative one-liner plus the
  testable statement. `## Failure shape` — the `GAP:` or row-3 shape it
  prevents and what it cost in re-spawns. `## Trail` — target repo, date,
  phase; **never the dossier ID** — the plugin repository has no use for it. `##
  Proposal` — which flow document, payload field, or script the lesson
  should land in. `## Acceptance` — what must change in the plugin for the
  issue to close.

One issue per lesson, so each closes independently. **Under the runner,
create the issue without asking**: the plugin repository is the owner's, and
the run's Start is the yes for it (`references/owner-questions.md`, "What is
worth asking"); name it in your next update. In a terminal run without the
runner, create it only on the user's explicit yes.
Log lines are not schedulable and nobody closes a log line; the issue is the
forcing function that makes the graduation loop actually close.

**Then write the outcome back onto the `GRADUATION:` line in `## Build log`,
before you leave Phase 8b.** A resolved line ends in exactly one of three
suffixes:

- `— issue <owner>/<repo>#<n>` — the user said yes and `gh issue create`
  returned that number. Owner and repo, never a bare `#<n>`: the line is read
  from a different repository than the one the issue lives in.
- `— absorbed: <commit>` — a later flow change already landed every clause of
  the lesson, so no issue is owed. Not hypothetical, and the reason an issue
  link alone cannot close the loop: a lesson can be settled by a change that
  never knew it was owed.
- `— declined: <one line>` — the user said no, and why, so the next run does
  not re-ask.

A line carrying none of the three means the decision is still open, and that
— not the existence of an issue — is what keeps it visible:
`/overview-dossiers` mines bare `GRADUATION:` lines as a health signal, so an
awaiting-yes graduation appears on every overview until its line is closed.
Improvise no fourth form. A suffix a grep cannot match reads as no suffix,
and the signal then reports a finished lesson on every run until it is
skipped for being wrong every time.

### 8c — a kind of finding that the review finds again gets a check

A kind of finding that reviewers raise in a second run is a check nobody
wrote. This step is mechanical; do not weigh it. Run, after the last review
round:

```bash
python3 "${PLUGIN_ROOT}/scripts/review_categories.py" report --root X \
  --dossier <live dossier> --log
```

It groups this run's accepted ledger lines by family (`[cat: <slug>]`,
`phase-7.md`) and counts the earlier runs of each family over every dossier
of the repository. It prints one line per family. The PR gate runs it again
and refuses a `DUE` family.

- **`DUE`: an earlier run has this kind, and nothing answers it.** Give it a
  route, and try them in this order:
  1. **A check in this PR.** One rule that the repository's linter already
     has, one grep, or a checker script of about 50 lines with its self-test.
     Register it in the gates list as `[kind: check]` (8b step 1) and log
     `CHECKER-GATE: <family> runs=<n> -> added <path>`.
  2. **A tracker issue**, when the check is larger than that. Log
     `CHECKER-GATE: <family> runs=<n> -> tracked <key or URL>`. When the `DUE`
     line names the route of an earlier run, use that key. Otherwise the owner
     creates or names the issue: a ticket create is outside a run's authority
     (`references/owner-questions.md`). Draft its title (the family and the
     check that would hold it) and its body (this run's finding locations,
     the count of runs).
- **Old code breaks the rule: switch the rule on for the lines a change
  writes**, with the linter over the changed files or the script over the
  diff. A check never waits for a baseline of old violations.
- **Never log a judgement.** When no script can tell a violation, say so in
  the question to the owner. The owner rules it in the profile
  (`review.judged`), and the family then prints `JUDGED`.
- **`DUE` beside a pipeline check** (`beside the check for ...`): the check
  missed what the review found. The same two routes apply, and the PR gate's
  message says how to widen the check.
- **`FIRST`: nothing is owed.** When one grep or one lint rule tells the
  violation, add the check now: the second occurrence costs a fix round.
- **`ROUTED`, `JUDGED`, `GATED`: nothing to do.**

**A `FACT-RULED: ... — rule-misfit:` line of this run is a graduation issue
(8b).** It says that a producer flags code that is right. The producer is a
script of `fact_gate.py`, or the agent that wrote a `NOTICED:` line. Only a
change to the producer stops the next run from ruling it again. For an agent,
change the payload or the text that briefs it.
