<!-- /plan, Phase 0. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: none -->

## Phase 0 — Mode: is `.discovery/` committed? Then the quick-fix gate

**Repository profile — first, before the gates.** The session start shows
the repository profile when the repository has one (`formats/repo-profile.md`).
When it did not show and you are unsure, run
`python3 ${PLUGIN_ROOT}/scripts/repo_profile.py summary`. A profile that does
not load stops the run: show the user the error. Every switch it sets binds
this run over any phase text that assumes the default, and a step it turns
off is recorded `skipped — disabled by repo profile (<key>)`, never run.

Right after the time-logging hand-off, before you read `$ARGUMENTS`, settle
the one fact that decides where this run writes. Run it in the checkout
`/plan` was started from (`formats/README.md` § "Two modes for `.discovery/`"):

```bash
python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --root . --mode
```

Its first line is the answer — `mode: local`, `mode: committed` or
`mode: conflict` — and the lines after it are the checks that mode relies on.

- **`local`** (the default) — `.discovery/` is untracked working state. Keep
  the **gitignore guarantee**: check that git ignores `.discovery/`, and when
  it does not, add it to `.git/info/exclude`, never to the tracked
  `.gitignore` (`--mode` warns when it is not ignored). The
  dossier never lands in a commit, and the run works in this checkout.
- **`committed`** — the repository tracks its dossiers, so a dossier is a
  reviewable change like any other. The run writes the dossier in **its own
  worktree on a `plan/` branch** (made at the end of Phase 1) and ends by
  opening a PR with it (Phase 8). `--mode` warns for each of the three paths
  that stay local in either mode — `.discovery/analysis/`,
  `.discovery/pr-draft-*.md`, `.discovery/deferred-ledger.md` — when
  `.gitignore` does not cover it. Add the missing patterns to `.gitignore`
  inside the plan worktree once it exists, so the plan PR carries them.
- **`conflict`** (exit 1) — tracked files under `.discovery/` while
  `.gitignore` also ignores a new dossier: a repository in two minds, where
  the dossier would vanish from its PR. Stop and show the user the
  conflicting `.gitignore` line; never pick a side yourself (a real uncertainty, `--kind uncertainty`).

State the mode in one line before Phase 1. Every later phase names
`${RUN_ROOT}`: **the checkout `/plan` was started from in local mode, the plan
worktree in committed mode.** Every relative path from Phase 2 on resolves
against `${RUN_ROOT}`, and every payload path is its absolute expansion.
Then run the quick-fix gate (next section). When it does not pass, make the first
checkpoint, `Phase 0 — plan: mode`, so the learned rules for `plan` reach you
before intake (`primary-agents/plan.md`, "Checkpoint each phase"). Put the gate's
`QUICK-FIX-GATE:` line in its summary.

### The quick-fix gate

A small bug fix does not need a dossier. `/quick-fix`
(`skills/quick-fix/SKILL.md`) fixes it with one commit on the open PR that owns
the cause, or with one PR into the integration branch. This gate decides between
the two paths before any plan work: it is the first step of every `/plan` run.

**Skip the gate** and go to the checkpoint when:
- the arguments hold `--full-plan` (remove it from them);
- the hand-off says that the quick fix sent this input back ("The quick-fix gate
  of this /plan run passed, but ..."), or an interactive `/quick-fix` that this
  `/plan` started refused;
- the input is a dossier ID (a re-plan), a research document, or a grouped
  follow-up seed that lists several keys.

Log the skip as `QUICK-FIX-GATE: skipped — <which>`.

**Read the input, lightly.** Classify `$ARGUMENTS` as Phase 1's intake does,
and only read what it points at: the ticket (`tracker.py get`, or the tracker's
MCP; not its relations, not the research lookup), the deferred item's ledger
line, the brief file, the stack trace or the log. Ask no ticket question here:
the quick fix asks it, and Phase 1 asks it on the plan path. You may open the
suspected area: a few reads, or one `code-scout` question. Do not investigate.

**The test.** It is a quick fix only when every condition of
`skills/quick-fix/SKILL.md` Step 1 holds (a defect that a test can show failing,
one work package, no public contract or migration change, no one-way decision,
about 5 production files or fewer, Playwright proofs possible for a UI fix), and
also:
- No dossier that is still to be built (`planned` or `ready`) covers the same
  problem: `python3 ${PLUGIN_ROOT}/scripts/plan_flow.py overlap --root . --files
  <paths> --terms <concepts>`. That dossier takes it: Phase 1's overlap step
  says how. An open PR, or a dossier that is building, that changed the faulty
  code is no reason to refuse. The quick fix goes onto that PR's branch.
- You can name the cause in one line, from what you read, with the place where
  it shows. "Somewhere in the sync code" is not a cause.

When in doubt, it is not a quick fix: a wrong "small" costs a hand-back and a
second session, and a wrong "big" costs a plan.

**The gate does not pass.** Log `QUICK-FIX-GATE: not a quick fix — <the condition
that failed, in one line>` and continue as above. The owner gets no question and
no note.

**The gate passes.** Write the gate brief
`./.agent-staging/plan-<key>/quick-fix-brief.md`, in the checkout `/plan` started
from (there is no plan worktree yet). `<key>` is the ticket key, else two to five
lowercase words of the bug. Keep the brief on one page, one line for each field:

```
# Quick-fix gate brief
INPUT: <the arguments verbatim; for a seed or brief file, its path and its text>
KIND: ticket <KEY> | deferred <source ID> D-<n> | brief | stack trace | log | free text
TICKET: <KEY, or none>
BUG: <one sentence: what is wrong, and where it shows>
CAUSE: <the cause in one line, with the path:line you opened, or "not opened">
SUSPECTED: <path:line, one per line, that you opened>
BASE: <the branch or PR where the bug shows, as the evidence says, or "integration branch">
OWNER-PR: <#n when the evidence names an open PR where the bug shows, else none>
GATE: defect <why> | one package <why> | no contract or migration <why> | no one-way door <why> | about <N> production files | UI <yes or no>
```

Then:
- **Under the runner** (`ASD_RUN_KEY` set): make the checkpoint `Phase 0 — plan:
  quick-fix gate`. Its summary is the brief's path and its `BUG`, `CAUSE` and
  `GATE` lines, and its last line is `NEXT: /quick-fix from the gate brief`. End
  the turn with the line `RUNNER: QUICK-FIX <the brief's path>`. The runner ends
  this `/plan` run and starts a `/quick-fix` run from a copy of the brief, in
  place of Phase 1. Write no dossier and claim no ID. When the quick fix finds
  that the fix is not small after all, the runner starts this `/plan` again and
  the hand-off tells it to skip the gate.
- **Interactive**: tell the owner in one line that the gate passed, and why.
  Then follow `skills/quick-fix/SKILL.md` in this session from its Step 0, with
  `the gate brief in <path>` as its argument. This `/plan` ends with the quick
  fix's report. When the quick fix refuses (its gate re-check, a fix that grows,
  a bug that does not reproduce), go on with Phase 1 here and skip the gate.
  What it found seeds Phase 2.

### Resuming: a fresh phase session

Under the runner each phase runs in a session of its own: the session ends at the
phase's checkpoint and the next phase starts fresh. When the message after the
command starts `RUNNER HAND-OFF` and holds a `RESUME PACK for /plan phase <N>`,
you are that fresh session, and the pack replaces everything this file and the
dossier would otherwise make you read:

1. **Skip the mode check.** The Phase 0 checkpoint in the pack states the mode
   and `${RUN_ROOT}`; use them as written. Do not run `validate_pipeline.py --mode`
   again, and do not make the Phase 0 checkpoint again.
2. **Read only the pack and the phase doc.** The pack holds the last
   checkpoint summaries, the dossier sections this phase needs, the paths of the
   findings, register and frame files, and the owner's answers since the last
   checkpoint. Then read `references/plan/phase-<N>.md` whole, once, at the path
   the pack gives. Never read the whole dossier, another phase's doc, or
   the investigation again.
3. **Open more only on a named need**: a section the pack left out
   (`dossier_edit.py section <dossier> '<heading>'`), the findings file when the
   phase works from it (Phase 3 on: it holds conclusions), the register file in
   Phases 4-5.
4. Carry on from the `NEXT:` line. Your first `phase_checkpoint` returns the
   learned rules for `plan`: open the ones that bear with `doc_section`.

A start with no pack (the runner's plain hand-off, or `/plan` run by hand) goes
through Phase 0 as above and reads the phase file of the phase it resumes in.
