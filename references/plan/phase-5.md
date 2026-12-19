<!-- /plan, Phase 5. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: Approach, Decisions, Contract, Work packages -->

## Phase 5 — The stubs, and the mechanical check

The contract stops being prose here: it becomes compiling stub files on the
branch `/work-on` will build on, so the contract pre-check (Phase 6) reads
real code and the build starts from a commit that already compiles.

### 1. The mechanical check

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py check --root ${RUN_ROOT} --dossier W-NNN
```

One call runs `validate_pipeline.py` and `plan_flow.py register` and prints
only the `DEFECT` and `WARNING` lines (`check: ok` when there are none). Read
those lines, fix the dossier, call it again. The validator checks the front matter, the section set (with `## Decisions`
for `flow: 2`), path disjointness, the criterion shapes (EARS, quality
scenario, a non-empty `Check:` command), anchor existence and the ASD-STE100
rules. For a dossier that is not yet `done` it also runs the review-cluster rules, each
named in its message: `[approach-rejected]` (`## Approach` names a rejected option; a DEFECT),
`[package-guard]` (a changed file's existing sibling test belongs to no work package; a DEFECT), `[contract-covers-paths]` (a file the contract or a criterion's `(owner: ...)` names is under no
work package; a DEFECT), `[contract-failure-doc]` (a member that can fail or takes a key/id/path
documents its failure or absent case; a WARNING) and `[anchor-symbol]` (the backticked symbol of
the sentence appears within 8 lines of the cited `path:line`; a WARNING). Fix a WARNING of these
too: each one is a finding the reviewer raised on earlier dossiers. `register` checks the decision register: the seven mandatory rows and
their subsections, the CONFIRM cap and triggers, every deferral naming who
decides and when, and every FIX row's token present in `## Contract` or
`## Work packages`. Fix every DEFECT either reports. Never spend a review on
mechanically broken input.

**You fix; you have three rounds.** A format, wording or anchor defect is
yours to fix, never the owner's. The script counts the failing calls
(`.agent-staging/plan-W-NNN/mechanical-rounds`). On the fourth it prints
`MECHANICAL-FAIL: check — <the defect lines>` and exits 4: a tooling failure
or a defect you cannot see. Log that line and stop the run as failed; never
ask the owner about it. Only a real issue with product or design impact
that the check exposed (two criteria that cannot both hold, a FIX that needs
an owner choice) goes to the owner, as `ask_owner.py ask --kind design` or
`--kind uncertainty`.

### 2. Materialise the stubs on the build branch

Name the branch now, by the rule `/work-on` Phase 2 uses:
`<type>/<TICKET-KEY>-<slug>` (`fix/` for a defect, `feat/` for new behaviour,
`chore/` for mechanical work; the dossier ID only when no ticket exists).
A Linear key may be lower case in the branch (`feat/eng-123-<slug>`), as
Linear names its own branches; every reader matches the key without case.
Write it as the dossier's `branch:`. It is the dossier's final build branch:
`/work-on` builds on it under this name, so nothing is renamed later.

Before you stop here to wait for a blocker's pull request under
`delivery.flows.branched_work`, ask whether to stack instead
(`primary-agents/plan.md`, "Under branched work, a dossier that could stack asks
before it waits"). With `stack_on:` written, `--contract-base` gives the fork.

Make a short-lived worktree for it, forked from the commit the plan is
anchored to (committed mode: `origin/<base>`, the plan worktree's fork point;
local mode: the checkout's `HEAD`):

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py contract-open --root ${RUN_ROOT} \
  --dossier W-NNN --branch <branch> --fork <fork point>
```

It makes `../<repo>-<ID>-contract` and prints its path. A dossier with
`batch: X` (profile pattern `feature/<name>`) is cut from `origin/feature/X`
when that branch exists, so a plan of a later issue in the batch sees the
earlier issues' merged code; it prints the fork it used. Without `batch:`, or
before the batch branch exists, the fork point you passed holds. Pass the fork
it printed to `contract-commit --fork`.

Place the contract there as stubs, by the route `/work-on` Phase 2 uses
(`references/work-on/phase-2.md`, "Write the contract into real files" and the
`STUB-GATE` routes): `materialise_stubs.py` for a signature-only contract or
one that edits existing members, `stub-materialiser` (payload in
`references/payloads/stub-materialiser.md`, linted by `check_payload.py`) for
its `GAP:` members, your own typing for non-code or four members or fewer.
Close with `materialise_stubs.py --verify` (signature and documentation diff,
definitions, build check): a byte of drift is a defect. A `GAP:` from the materialiser is a
contract defect: fix the contract and materialise again.

Read the repository's commit hooks first (`/work-on` Phase 2, step 4): the
stubs compile, so a compiling hook passes; revert anything an auto-fixer wrote
into a stub. Then commit the stubs alone on the branch, with the ticket key and
no dossier ID (under the profile's `commits.subject: conventional` the
script writes `chore(contract): <title>` and no key), and record the facts, in one call:

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py contract-commit --root ${RUN_ROOT} \
  --dossier W-NNN --worktree ../<repo>-<ID>-contract --paths <stub files, comma list> \
  --key <KEY> --title "<title>" --route <transform|stub-materialiser|self> \
  --members <N> --why "<why this route>" --fork "<fork point>"
```

It runs `gate_commit.py` (`--forbid-id W-NNN`), writes `branch` and
`contract_commit` into the dossier and appends the two log lines to its build
log, then prints them:

```
STUB-GATE: <transform | transform-edits | stub-materialiser | non-code | self> — <N> members, <why>
STUB-GATE: reused — stubs from /plan at <sha>, verified
CONTRACT-BRANCH: <branch> @ <sha>, forked from <fork point>
```

Keep the contract worktree until Phase 6 has read it, then remove it
(`git worktree remove`); the branch stays. In committed mode Phase 8 pushes it
with the plan branch, under the same yes. In local mode it stays a local
branch.

**When the contract changes later in this run** (a Phase 6 ambiguity, a Phase 7
fix, an overturned DECIDE row), amend the stubs on the branch and run
`contract-commit` again (a new commit, the new `contract_commit`), then
re-run this phase's `check`.

**A re-plan of a dossier whose branch already carries build commits** (a
dossier `/work-on` sent back) leaves that branch alone: set
`contract_commit: null` and log `CONTRACT-BRANCH: none — <branch> carries
build commits`; `/work-on` then materialises the contract itself. A branch
that carries only an earlier plan's contract commit is reset to the new one.
