<!-- /plan, Phase 8. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: Problem, Approach, Decisions, Build log -->

## Phase 8 — Refresh, the final card, `ready`, and the PR

### 1. Refresh the anchors, then run the overlap search again

The base may have moved while the plan waited on the owner. One call checks it
against the commit the plan investigated (the fork point of Phase 1, or the
checkout's `HEAD` at Phase 2 in local mode), written as a provisional
`baseline_commit` when it is not set yet, and runs the overlap search again:

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py refresh --root ${RUN_ROOT} --dossier W-NNN --base <base> \
  [--merge] [--local] [--prev <the Phase 1 overlap output>]
```

It fetches `origin/<base>` (`--local`: no fetch, refresh against `HEAD`), runs
`plan_flow.py refresh` and `plan_flow.py overlap`, and prints the refresh
verdict and the overlap lines (with `--prev`, only the ones the Phase 1 output
did not have). `--merge` (committed mode) merges the base into the plan
worktree when an anchor is gone or moved; a conflict aborts the merge and exits
2 with the paths.

- `refresh: clean` → go on.
- `anchor gone` / `anchor moved?` → open the anchors again and fix them in the
  dossier.
- `contract target changed <path>: <names>` (exit 3) → the code a contract
  member builds on changed. Re-check those members against the new base: fix
  the contract where needed, re-materialise the stubs on a fork of the new base
  (Phase 5), and pre-check the changed members (Phase 6, `hashes --diff`).
- A **new file overlap** (another dossier now touches the same files) is a
  DECIDE row: the build order, and `blocked_by` when one must merge first
  (Phase 3, "Scope"). A **new concept overlap** (another dossier now changes
  the same product concept) is an owner question on the final card.

`/work-on` runs the same refresh when it starts, and sends the dossier back to
`/plan` when a contract target changed after this point.

### 2. Propose the product rules

A product rule this plan introduces or relies on that `docs/product/model.md`
does not hold yet is a proposal on the final card, one part per rule, with its
source. Add it to the model only after the owner approves it there; a rejected
rule is a contract or approach question to fix before `ready`. A fitness check
(`Check:` criterion) worth promoting to the repository's own gates is a DECIDE
row, not a card question.

### 3. The final card — one card, or none

`final-card.md` now holds every owner question of the plan after the CONFIRM
card: the product ambiguities of Phase 6, the OWNER-QUESTIONs and PROMOTEs of
Phase 7, a BLOCKING finding still open, the new concept overlaps and the
product-rule proposals. Write each as its own `### <what it is>` block (its
row, member or finding as the heading; the options with their consequences and
your recommendation under it). One call turns the file into the card:

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py card --root ${RUN_ROOT} --dossier W-NNN --why "<why A, in one line>" \
  [--publish-base <base> --publish-key <KEY> --publish-branch <contract branch>] [--dry-run]
```

In committed mode pass the three `--publish-*` flags: the card then carries the
publish consent (option A also pushes `plan/<KEY>` and the contract branch and
opens the plan PR into `<base>`; it merges nothing), so step 5 needs no second
question. An empty or missing file with no `--publish-*` flag prints
`FINAL-CARD: none` and asks nothing; with them it asks one short publish
question instead (A publish, B hold). Otherwise
the script numbers the blocks `Q1..Qn`, builds the question, the
recommendation line and the A/B options, and asks once through `ask_owner.py`
(`--kind product --topic plan-final`, logged in the build log). Whether a block
belongs on the card, and which option you recommend, is yours.

Each part `Qn` follows `owner-questions.md`, "The card layout". Run `ask_owner.py wait <id>` as a
background command and end the turn. Apply every answer: a ruling into the
row's `Ruling` column or an `OWNER-RULING (<date>):` build-log line, a contract
change through Phase 5 and the Phase 6 pre-check of the changed members, an
approved product rule into `docs/product/model.md` with the dossier ID as its
source. A changed contract or approach re-runs the Phase 5 check; it does not
re-open the review unless a change is a new subject.

**The reviewer frame gate.** `review.frame_reviewers` in the profile
(`repo_profile.py get review.frame_reviewers --root ${RUN_ROOT}`) names the
repository's code reviewers. When it is not `[]` and the dossier does any of
these, the owner's approval is not enough:

- adds or redefines a product-model or glossary concept;
- adds a page or route, or a user-visible state (a status, a mode, a
  permission outcome);
- adds a cross-cutting mechanism (a feature-flag or settings system, a
  new permission layer, a shared pipeline others will build on).

The reviewer approves the **frame** before `ready`: the problem, the
approach in a few lines, the new term or mechanism and why the existing
ones do not cover it, and, for a UI change, a mock, a sketch or a screenshot
of the main state. Write it into `.agent-staging/plan-<key>/reviewer-frame.md`
as soon as Phase 4 has written `## Approach` (the review and owner cards run
while the reviewer reads). Owner questions cannot address another person, so
the question reaches the reviewer through the tracker:

```bash
python3 ${PLUGIN_ROOT}/scripts/tracker.py comment --root ${RUN_ROOT} --ticket <KEY> \
  --body-file ${RUN_ROOT}/.agent-staging/plan-<key>/reviewer-frame.md
```

Without a ticket, the file's text is the thing the owner forwards. Then add
one block to `final-card.md`, `### Frame review by <handle>`, with the
options a) the reviewer approved (the owner pastes the reply), b) the
reviewer asked for changes (the owner pastes them: apply them, then re-post),
c) go on without the reviewer's answer (an owner waiver). Recommend a), or c)
only when the reviewer has not answered and the owner has said waiting is
unwanted. Log the outcome as `FRAME-REVIEW (<date>): <handle> — <approved |
changes | waived by owner>`. `ready` waits for a) or c). `[]` skips all of it. With frame reviewers
listed, write `frame_review: required` (or `not-needed` with
`frame_review_reason:`) into the front matter, and the `FRAME-REVIEW` line
into `## Build log`; `plan_mechanics.py ready` refuses without them.

Kanban: when the repo has kanban on (`delivery_flows.py --root ${RUN_ROOT}`),
read `${PLUGIN_ROOT}/references/plan/kanban.md` ("Phase 8") now: it classifies
the dossier and puts the verdict and gate evidence on this card.

### 4. Write `ready`

Apply every owner answer first. Then one call runs the last check
(`plan_flow.py register --ready`, which also checks that every CONFIRM row
carries its ruling, and `validate_pipeline.py`) and, only when both pass,
writes the state:

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py ready --root ${RUN_ROOT} --dossier W-NNN [--baseline-ref origin/<base>] [--build-repo <path>]
```

Before it writes anything, the check requires what the plan rules name:
`### State sources` in `## Approach` when `touches_state: true`, and the
reviewer-frame answer above. They bind a dossier created on or after 2026-12-13
(`scripts/plan_gates.py`); an older dossier stays valid as it is. It sets `status: ready`, bumps `updated` and stamps `baseline_commit` (the
resolved `--baseline-ref`, default `HEAD`), last, so a run that fails part way
never installs a baseline for code nobody checked. A failing check prints the
defects and writes nothing. In committed mode pass `--baseline-ref
origin/<base>`, and stamp **before** the dossier commit below: the base tip is
the commit that survives a squash merge, and the plan commit is not.

**Stamp against the repository the dossier will build in.** `baseline_commit`
and every `anchors:` path must resolve in the checkout `/work-on` will fork
from — normally `${RUN_ROOT}` itself: stamp its current `HEAD`. When you are
planning in a different checkout than the build repository (a plugin clone, a
sibling repo), resolve the sha and the anchor paths in the build repository —
`git -C <build repo>` for the sha, the build repo's tree for the paths — and
add `planning_repo: <that checkout>` to the front matter, so the validator
treats an unresolved anchor as a re-point to make at Phase 2, not a plan
defect. A `baseline_commit` that exists in no repository of the build
checkout was stamped against the wrong one. For that case pass
`--build-repo <the build checkout>`: the sha resolves there and
`planning_repo` is written for you. `ready` then resolves every `anchors:`
entry at that sha in the build repository (`git cat-file -e <sha>:<path>`), never
in `--root`: when `--root` sits on `main` and the dossier builds on a batch
stub, pass `--baseline-ref origin/feature/<batch>` (the branch
`stub_target.py` prints), and an anchor that only an earlier dossier of the
batch added passes. An anchor missing at that sha is a defect.

### 5. Committed mode: commit, push, PR

In local mode you are done — go to step 6. In committed mode the dossier is
a change to review, so finish it as one:

1. **Consent, on record.** One yes covers the commit's push, the contract branch and
   the PR. In a runner session it is the owner's answer to the final card of
   step 3 (option A carries the publish text) or, when the run had no final
   card, to the short publish question the same `card --publish-base` call
   asks; never a second question when the final card already carried it. If
   the owner answered B on the card, ask the short question before publishing.
   In an interactive session ask in chat: "push `plan/<KEY>` and the contract
   branch `<branch>`, and open a PR from `plan/<KEY>` against `<base>`?"
   Compose the one line of review rounds and owner load for the PR body.
2. **Publish in one call**, after the yes. A runner session passes
   `--owner-answer <key of the card that carried the publish consent>` (e.g.
   `config-harness.W-214.Q4`) instead of `--yes`: the script reads that
   question's recorded answer and refuses unless the owner chose A. An
   interactive session passes `--yes` after the chat answer. Exactly one of
   the two is required; never pass `--yes` in a runner session.

   ```bash
   python3 ${PLUGIN_ROOT}/scripts/plan_mechanics.py publish --root <plan worktree> --dossier W-NNN --key <KEY> --title "<title>" \
     --base <base> --branch <contract branch> --review-note "<rounds, owner load>" \
     (--owner-answer <question key> | --yes)
   ```

   It commits the plan by name (the dossier, `.gitignore`, the contract hashes
   and `docs/product/model.md`, whichever changed; never `git add -A`; other
   dirty paths are listed and left out), merges `origin/<base>` and runs
   `validate_pipeline.py --finalize-ids` so a sibling plan that landed your
   number first renumbers yours, re-validates, pushes `plan/<KEY>` and the
   contract branch, builds the PR body from the dossier (`## Problem` and
   `## Approach` verbatim, the decisions with their rulings, the acceptance
   criteria, your review note, the `/work-on W-NNN` handoff and the Jira key),
   opens the PR (not a draft: the plan is reviewed and final; a draft is
   skipped by the dashboard's Merge all) and removes the plan worktree. It
   prints `PR: <url>`. The contract branch gets no PR of its own: `/work-on`
   opens the build PR from it.
3. **When it exits 5** (an ID was renumbered) it has committed the renumbering
   and stopped before the push. When the dossier ID is renumbered and the build
   branch is named after it (no Jira key), rename the branch and the `branch:`
   field the same way, re-run the validator, then call `publish` again with
   `--renumbered-ok`. A provisional ID colliding with a plan PR still open
   cannot be seen from here: once both land, `validate_pipeline.py --all` names
   the two files, `/work-on` Phase 0 stops on them, and the later one
   renumbers in its own PR the same way. With a claimed ID (Phase 1, or Phase 3
   for a batched frame) nothing renumbers.
4. **A host `gh` cannot reach** (Bitbucket): add `--no-pr`. It pushes and
   leaves the body path; give the user the create-PR link and the body, and
   ask for the URL back.
5. A no at step 1 leaves the worktree and the branches in place; name both, so
   the user can push later. A worktree git calls dirty stays too, and the
   script says so.

### 6. Report

The mode, the dossier ID and path, the problem in one sentence, the approach
in one sentence, the decisions (CONFIRM rows with their rulings, the owner
load), the work-package count with the concurrency it allows, the contract
branch and its commit, and the handoff. Local mode: `/work-on W-NNN`.
Committed mode: the plan branch and the PR URL — or, after a no, the worktree
path — and `/work-on W-NNN` once the PR has merged and `<base>` is pulled.
