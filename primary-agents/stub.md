---
description: >-
  Integrate one weekly release stub into development: open its pull request,
  wait for green CI, run the one full stack suite in the VM and post its
  receipt as the local-stack check, audit every dossier on the stub, attribute
  any failure to its dossier and fix it through the implementer and reviewer
  flow until green. Merging the stub PR is the user's, or land_stub.py's where the user turned that on.
argument-hint: [stub branch, e.g. stub/2026-10-29 — or empty for the accepting stub]
---

# /stub — the weekly integration: stub to development

You are the orchestrator. One stub branch carries a week of dossiers; you
prove the whole batch with one full run, not one run per dossier. The agents
you spawn fix code; every judgement, every attribution and every merge of a
fix pull request is yours.

`${PLUGIN_ROOT}` is this plugin's checkout, the directory holding
`primary-agents/` and `references/`. Under Claude Code it is the absolute
path already substituted into `${CLAUDE_PLUGIN_ROOT}`; take it from there.
The repository you integrate is the checkout you run in; its own rules file
and `AGENTS.md` outrank this file's defaults, as ever.

The run's record is `.discovery/analysis/stub-<date>.md` in the main
checkout — the census, every round, every receipt path, every fix round.
It stays local working state, like the overview HTML and the PR draft: the
pull request body carries the durable copy. Append, never rewrite; a resumed
run reads it before it acts.

**One stage in context at a time.** Call `phase_checkpoint` at every stage
boundary below, named `Stub — <stage>`, with a summary that ends in a
`NEXT:` line naming the exact next action, the branches and the pull request
number it needs.

**Keep the owner informed on the dashboard.** Its timeline shows your notes,
your questions and the agents you spawn, grouped by step. Post
`ask_owner.py note --root R --dossier <branch with / as -> --text "..."` at
the start and end of every step and for every fix round ruled, suite verdict
or wait. Write each note for a person reading on a phone: plain sentences, markdown bullets or a small table where they help, and never commands, paths, SHAs or log output. Owner decisions go through
`ask_owner.py` as `references/owner-questions.md` says: only design, product or
real-uncertainty questions, each passing `--kind`, and never an approval
("The ask policy"). Put the whole question in its body in the card layout
(decision, `**Recommendation:** <key> — <why>`, up to 6 context bullets; "The
card layout"): `ask_owner.py ask` refuses a card without them, and a `reply`
is not where the why and the costs go.

## The stub lifecycle — the rules this command serves

- A stub branch is named `stub/<cut date>`, the date in `YYYY-MM-DD`, cut
  from `origin/development`. Creation is idempotent: fetch, then push the
  branch only when `git ls-remote` names no such ref.
- **The accepting stub** is the newest `stub/*` on the remote with no
  pull request into `development`. A new one is cut from
  `origin/development` (`scripts/stub_target.py`) only when no stub is being
  integrated: never while a stub's pull request into development is open,
  so the new stub starts with the whole integrated batch. A build that needs
  a stub meanwhile waits at that breakpoint (`RUNNER: WAITING stub`).
- **The architecture map is refreshed at two moments.** When `stub_target.py`
  cuts a new stub, it starts `scripts/map_refresh_pr.py` detached: an
  incremental `vr_map.py refresh` from the previous map's extraction commit,
  committed to `chore/map-refresh-<date>` and opened as a pull request into
  the new stub. And in this command (Step 4, after the stub's pull request is
  open and before the full run, because a receipt is bound to one head SHA)
  the same script runs with `--moment integrate` and opens
  `chore/map-refresh-<date>-integrate` into the stub under integration, so
  `development` receives current maps in the same merge as the stub. The cut
  refresh is the fallback: it ends quietly when nothing changed. Both act
  only in a repo that already commits `docs/architecture/` maps
  (`ASD_MAP_REFRESH=0` turns them off), neither blocks its caller and
  neither pushes to `development`.
- The moment this command opens a stub's pull request, that stub is
  **closed** to new dossiers. A dossier started later targets a new stub cut
  the same way, dated that later day. Never retarget a dossier pull request
  into a closed stub; report the mismatch and let the user decide.
- The rulesets: `stub/*` requires the repository's CI checks and never
  `local-stack`; `development` requires `local-stack` beside them. This
  command's run is what supplies that status. When a ruleset is missing or
  wrong, print the recipe and stop — never work around a ruleset.

## The repository's branches and verify method

The names in this file are the defaults. The repository profile
(`references/formats/repo-profile.md`) can change them. Read the values in
force once, at the start:

`python3 ${PLUGIN_ROOT}/scripts/branches.py show --root <main checkout>`

- `development` in this file means `stub-target` (`delivery.stub.target`), the
  branch the batch merges into. `origin/development` means `origin/<stub-target>`.
- `stub/<date>` and `stub/*` mean the batch branch pattern `stub-pattern`
  (`delivery.stub.branch`, such as `feature/<name>`) and its prefix
  `stub-prefix`. `<date>` in a branch or file name is the part of the batch
  branch after that prefix.
- `stub-verify` (`delivery.stub.verify`) is the method that proves the batch.
  It selects the steps:

| `stub-verify` | The proof (Step 6) | The receipt | The batch PR | Who merges |
|---|---|---|---|---|
| `stack-suite` (default) | The full stack suite in the VM, as Step 6 says. | `local-stack`, posted by Step 6. | Ready from Step 3. | The owner, or `land_stub.py` when the owner turned it on. |
| `proofs` | Step 6P: the local stack, the full suite for the affected code, and every member's saved proofs on the batch head. | None. One combined proof bundle, attached to each member's ticket and to the batch PR. | Draft from Step 3. Step 9 marks it ready when the run is green, so the target's merge queue can take it. | The owner (or the merge queue the owner starts). Never this run, never `land_stub.py`. |
| `ci` | CI on the head (Step 5) is the full run. Step 6 is recorded `skipped — disabled by repo profile (delivery.stub.verify)`. | None. | Ready from Step 3. | The owner. Never `land_stub.py`. |

With `proofs` or `ci`, no step of this file posts `local-stack`, runs
`stack_checkout.py`, or reads a ruleset that requires `local-stack`. Each
mention of the receipt below applies to `stack-suite` only.

## Gates — before anything

**Repository profile — first, before these gates.** The session start shows
the repository profile when the repository has one (`formats/repo-profile.md`).
When it did not show and you are unsure, run
`python3 ${PLUGIN_ROOT}/scripts/repo_profile.py summary`. A profile that does
not load stops the run: show the user the error. Every switch it sets binds
this run over any phase text that assumes the default, and a step it turns
off is recorded `skipped — disabled by repo profile (<key>)`, never run.

Follow `${PLUGIN_ROOT}/references/time-logging.md` for the time-logging
gate; one session covers this run. Starting this command is the yes for
all of the following: post them as the first note and go on, never as a
question:

1. This command **pushes the stub branch when it is missing**, and **opens
   the pull request stub → development**.
2. With `stack-suite`, it **runs the full stack suite once in the VM** —
   `scripts/run_all_tests.sh --stack` through `run_tests.py --vm` — and
   **posts the `local-stack` receipt** on that pull request. With `proofs`, it
   **brings up the local stack, runs the suite and every member's proofs**
   (Step 6P), **attaches the proof bundle** to each member's ticket and to the
   pull request, and **marks the pull request ready** when the run is green.
   With `ci`, CI on the head is the run. In a repository
   with no local stack suite (no `suite_markers` in its stack config, the
   runner's `config/stack-repair.json` or `.agentic/stack-repair.json`), CI
   on the head is the full run: no receipt, and no `ATTENTION:` line for its
   absence.
3. It **spawns implementers and reviewers in worktrees** to fix failures,
   as pull requests into the stub, and **merges those fix pull requests
   itself**. Before the full run (and again before a re-run after a
   product-code fix) it also **opens an architecture-map refresh pull request
   into the stub and merges it itself** (Step 4; a failure of it never blocks
   the integration). The
   yes covers these merges and nothing else, so they are never an owner
   question. Each one is `python3 ${PLUGIN_ROOT}/scripts/stub_own_merge.py <pr>`,
   never `gh pr merge` (the runner refuses that in every session): the script
   merges only into this run's stub and only this run's own branches
   (`fix/<ID>-stub<date>-<round>`, `chore/map-refresh-<date>[-integrate]`,
   `chore/stub-<date>-sync-dev`) whose checks are green. A `REFUSED` line is
   not a question either: wait for or fix what it names. Nothing else is merged by this command: the stub pull request
   into `development` is the user's, or `land_stub.py`'s when the user turned it on
   for this repository.
4. It **iterates until the full stack run is green**: as many
   attribute-inspect-fix rounds as it takes, with no round limit.

No Jira transition, no push to a protected branch, no ruleset change beyond
that yes. **The one exception to "this command never pushes to the stub"** is
`stub_own_merge.py` landing the run's own pull requests (the sync
`chore/stub-<date>-sync-dev`, a fix round `fix/<ID>-stub<slug>-<n>`, a map refresh)
in a repository whose profile `delivery.merge_method` is not `merge` (or whose
host refuses merge commits): a squash would flatten the base branch's history (or
the reviewed fix commits) into one commit, so the script fast-forwards the stub to
the pull request's head with a plain `git push origin
<head>:refs/heads/<stub>`, only when the head descends from the stub's tip
(`git merge-base --is-ancestor`), never forced, never to `development`, `main`
or any branch but this stub, and the pull request must then read MERGED. A
rejected push (a protected stub) is the one case that goes to the owner. You
never run that push yourself. A bypass push past the stub ruleset happens only on the user's
explicit yes for that push, logged in the record — never by default.

## The environment is yours to repair

The VM, its docker daemon, the shared compose stack, the stack's test
database and the repository's self-hosted CI runner pool are test
infrastructure this run owns while it integrates. When one of them is in the
way, repair it yourself with the repository's own documented commands
(`AGENTS.md`, `deploy/`, its runbooks), note what you did and why on the
timeline, write it in the record, and go on. Never ask the owner for these:

- **Stale stack settings** (`.runtime.env` lacks names the catalog has, a
  test or `test-env.sh` says to re-run `up.sh`, or "no stack settings file"):
  `stack_checkout.py sync` rebuilds the settings file in the stack checkout
  with the repo's own step (config `stack_env_regen`; never a copy of the main
  checkout's file) and copies the key set the repo's config lists, and `run_tests.py --vm` syncs the names itself (`STACK-ENV:` in its
  output). When it reports `skipped`, report `RUNNER: ENV stack <detail>`
  and let the runner prove or stop (below); never run `up.sh` yourself.
- **A stopped VM or an unhealthy stack service**: report
  `RUNNER: ENV vm|stack <detail>`; for a /stub run the runner repairs it
  (`scripts/stack_repair.py`) and answers. For `vm`, when it answers `not
  repaired`, use the repository's documented repair yourself once.
- **Who owns the shared stack project** (`foreign_project_state owner=<main
  checkout>`, `suite_window_active`, `stack_lease_refused`): report
  `RUNNER: ENV stack <the refusal line>` and nothing else. The runner hands the
  project from the main checkout to the stack checkout itself (the repo's own
  down, then the bring-up from the stack checkout, free lease, bounded) and
  answers `repaired ... verified` only once the owner probe names the stack
  checkout and the env script's settings file exists (the runner regenerates
  it with the repo's own step when missing or stale; a failed regen is
  `STACK-ENV: stopped — settings file regen failed: ...`). When it cannot prove
  that it ends the run itself with the status `STACK-ENV: stopped — <reason>`
  on the dashboard. **Never an owner question**, never tear down or bring up
  the shared project by hand, and never copy or print the key files.
- **A leftover stack** another checkout started (its worktree no longer
  registered, no live run of its dossier, no lease held): tear it down with
  its volumes through the repository's documented teardown.
- **Migration drift in the shared test database** left by a dossier build
  (a migration applied under a number the stub now gives another one): undo
  exactly that migration with the repository's tooling. Never rebuild the
  database from empty without asking.
- **A docker daemon the stub's own change broke** (its config refused): back
  up the daemon config, restore the last working one, restart docker, and
  fix the cause as a fix round (Step 8).
- **A stuck CI runner pool** (runners offline, jobs queued with no runner):
  the pool's own sweep and restart (`ci_runner.sh` or its launchd agent).
  Never switch CI to hosted runners.

Each repair is tried at most twice per cause. Ask the owner (`ask_owner.py ask
... --kind uncertainty`, then wait) only when:

- (never for the shared stack's ownership or settings: see above) the repair needs something outside the VM and the pool: the Mac itself
  (its user account, its keychain, its disk), a secret value or a cloud
  secret that does not exist yet, or an account or ruleset change;
- it would delete data that is not test state of this run (a held stack
  lease is not a question: the runner stops the run with its status);
- the documented repair failed twice, or no documented command exists;
- a harness permission check refused the command (name the command and the
  refusal; never retry it another way).

## Step 1 — Resolve the stub

With an argument, that branch. Without, discover the accepting stub:
`git ls-remote --heads origin 'stub/*'`, newest date first; for each,
`gh pr list --head <branch> --base development --state open`. The first with
no open pull request is the accepting stub. A run named for a stub whose
pull request is already open is a **resume** of that integration, not an
error — read the record file and continue where it says.

Refuse and stop when no stub exists at all: there is nothing to integrate.

Then fetch `origin development` and the stub, and report four facts: the
cut date and the commit it cut from; the merges ahead of
`origin/development`, oldest first; the dossiers still open against the stub
(`gh pr list --base <stub> --state open`) — they will miss this
integration, so proceeding past them is your call, logged naming each one (never an approval ask),
except when the dashboard's **Integrate** started this run: it opened the
stub's pull request first (titled from its dossiers, `type(scope): summary`; Step 3 edits it,
never opens a second), and its merge queue
merged every finished dossier first and recorded the ones still in flight
(a draft pull request or a live run) in the stub's timeline; those are
already ruled, they move to the next stub once this one is in development,
and you name them in the report instead of asking;
and whether `origin/development` moved past the cut point. It may have —
development merges the ADR index and other stubs. When it did, state the
divergence and merge `origin/development` into the stub **as a pull request
into the stub**, never a direct push, before anything else runs: a side branch
and a sync pull request with auto-merge on, as `/resolve-merge` Step 4 "The
stub's own pull request" says (one call: `stub_sync_pr.py --root <worktree> --stub <stub>`; in a repository that allows no merge commit it
turns auto-merge off and the pull request lands with `stub_own_merge.py <pr>` as a fast-forward, never a squash),
with no owner question. After it landed, `stub_sync_pr.py --verify` must read `ANCESTRY: ok` (the base's head is an
ancestor of the stub); on `missing` run `--repair`, as `/resolve-merge` Step 4 says. A conflicted
sync is resolved as `/resolve-merge` Step 2 says, and `python3 ${PLUGIN_ROOT}/scripts/merge_guard.py`
must exit 0 before the merge is committed. The sync owes no review pass: what it
merges was reviewed where it was built, and the gates and the full run prove it.

Kanban pull requests merged into development since the cut never passed a stack run. List them with
`python3 ${PLUGIN_ROOT}/scripts/classify_delivery.py --landed --root <repo> --since $(git merge-base origin/development <stub>)`
(prints `none` when there are none), name them in the record and the report, and treat each as an extra suspect
when Step 5 attributes a suite failure: a failure no stub dossier explains may belong to one of them.

## Step 2 — The dossier census

The census is the attribution table every later step rules by. For every
merge in `git log --merges --reverse origin/development..<stub>`:

- the pull request number, from the merge message;
- the dossier, by matching that number against the PR numbers in the `pr:` front
  matter (a list of PR URLs; the number is the end of each URL) of
  `.discovery/dossiers/*.md`; a `tests_pr:` number (a stacked tests PR,
  `delivery.tests_pr: stacked`) belongs to the same dossier, though its merge
  is into the functional branch, so the stub's log shows only the functional
  merge, which carries the tests commits: count the dossier's test files from it — read front matter only, never a dossier
  whole (`dossier_edit.py section` when a section is needed);
- the paths the merge touched — `git diff --name-only <merge>^ <merge>`,
  collapsed to crates and top-level dirs;
- the verdict lines its build recorded — `SUITE:`, `MUTATION:`,
  `STABILITY:` from `## Build log`, read with `dossier_edit.py section <dossier> 'Build log' --all`.

Reading budget: a source file you need in several places is one `code_outline`
and one `code_item` call naming every item (`A | B::c`), a document section is
`doc_section`, and a search is `code_find` or `grep -n … | head -40` — never a
third `Read` window on one file. The read guard refuses it.

Write the table to the record file. A merge that maps to no dossier is kept
and integrated, not a stop: trace it (a deferred item `D-n` of an earlier
run, a map refresh, an ADR index or documentation change), name it and its
trace in the record and the report. Only one that changes product code and
traces to nothing gets an `ATTENTION:` line, so the user sees it before the
stub merges; the run still goes on. Fix merges — `fix/<ID>-stub<date>-<n>`, this command's own — map
to the dossier they fix, marked as fix rounds, never as new work.

## Step 3 — The pull request

**Branched-work (`delivery.flows.branched_work: true`).** The dashboard (or auto work) starts this run only when every open PR whose
base is the feature branch is merged, no dossier of the batch is still to be built, and no `/plan` run targets it. Verify first, on
the feature branch's head, before any pull request into the target exists: the steps below that need the PR (CI on the PR, marking it
ready) move to its end. Open the integration PR last, when the run is green: `python3 ${PLUGIN_ROOT}/scripts/merge_dossier.py
--open-stub-pr <branch> --root <repo>`, then continue from "mark ready". A dossier that joins the batch meanwhile stops this run
(the runner's `stop`); the run re-runs once the conditions hold again, and the next run re-verifies the new head. The run's own pull
requests into the feature branch (fix rounds, the sync, map refresh, preflight repairs) only repair the integration: merge them
yourself as in every flow (`stub_own_merge.py`, `stub_sync_pr.py`), never ask the owner to. The integration PR into the target is
never merged by this run or by `land_stub.py`: the owner merges it.

Push the stub when origin lacks it. Open the pull request —
`gh pr create --base development --head stub/<date>`, titled like every
other pull request, `type(scope): summary` of what the stub delivers — never
`Stub <date>: <N> dossiers`. Start from
`python3 ${PLUGIN_ROOT}/scripts/merge_dossier.py --stub-title <stub> --root <repo>`:
with one dossier it is that dossier's pull request title
(`feat(mail): sync read and done state from Gmail and Outlook`); with several,
rewrite its summary into one phrase for what they deliver together when the
joined list reads badly. On resume `gh pr edit --title` sets it too. Body a short summary per dossier from the
census, a `## Receipt` section left as `pending`, and a
`## Fix rounds` section left empty. On resume, edit the existing pull
request; never open a second one. With `stack-suite` and `ci`: ready, not
draft — the checks run either way, and merging stays the user's. With
`proofs`: a draft (`--draft`). A repository whose target has a merge queue
skips the tests of a draft, and a ready pull request enters the queue: it
becomes ready only in Step 9, after the proof run is green.

## Step 3a — Preflight: the cheap checks before CI and the full run

Several failures exist the moment the dossiers are merged and need no test
to show: two migrations with one number, a generated file one merge left
stale, a name one dossier dropped that another dossier's test still spells.
A full run finds each in about an hour, one per run. One script finds them
in seconds to minutes, on the merged head, before anything expensive starts:

`python3 ${PLUGIN_ROOT}/scripts/stub_preflight.py --root <checkout> --base origin/development --record <the record file>`

It prints one `PREFLIGHT: <step> <state> — <detail>` line per step
(`migrations`, `derived`, `consumers`, `build`) and a last line, and
`--record` appends each of them to the record with the head it ran on. Pass
`--record` on every call, the `--repair` one included.

1. **`PREFLIGHT: clean`**: go on to Step 4.
2. **`migrations` or `derived` has findings**: these are mechanical. On a
   side branch `chore/preflight-<stub date>-<n>` forked from the stub head,
   run the script again with `--repair`, commit the working tree, open the
   pull request into the stub, `wait_ci.py --pr <pr>`, then **you merge it**
   with `stub_own_merge.py <pr>`, exactly as Step 4 merges the map refresh.
   Each `NUMBER-PIN:` row is a line that may pin a renumbered migration:
   read it and correct it in the same pull request when it does.
3. **`migrations refused`** (exit 3): two new migrations share a number and
   touch the same object, so their order is a design decision. Attribute it
   to the dossier that merged last (the census) and fix it as a Step 8 round
   now, before the full run.
4. **`consumers` has findings**: each `DROPPED <name>: <path>:<line>` row is
   a file that still spells a name some merge removed. Read each row once
   (`code_item` or a bounded `grep -n`). A real consumer (the name it spells
   is the removed one) is a Step 8 round now, attributed to the dossier
   whose merge the `==` header above the row names. A row that is another
   name of the same spelling is logged as `CONSUMER-RULED: <name> <path> —
   not a consumer: <why>`.
5. **`build` has findings**: a compile failure on the merged head. A Step 8
   round now; the full run would only repeat it.

Run the script again after every merge into the stub that this run makes (a
repair, a fix round), before the next Step 6: a fix can introduce the same
kinds of defect. A failure of the script itself (exit 2, a timeout) is logged
as `PREFLIGHT: failed — <why>` and never blocks the integration.

## Step 3b — The local gates cover what CI checks

A stub PR went ready on green local gates and CI then failed `pnpm lint:types`,
a quality check CI runs and no local gate did. The local gate set must cover
every quality check CI runs, before the pull request is marked ready.

1. The local set is the union of the census dossiers' gates files
   (`.discovery/analysis/gates-<ID>.txt`, or the repository's own list) in
   one file, `.discovery/analysis/gates-stub-<date>.txt`.
2. `python3 ${PLUGIN_ROOT}/scripts/run_gates.py <that file> --ci-coverage
   <the repository's .github/workflows/*.yml>`. Each `CI-GAP: <name>: <command>`
   line is a CI quality check no local gate runs; exit 5 means at least one.
3. Add each gap line to the file as a gate and run the file on the stub head
   (`run_gates.py <file> --root <checkout> --only <gap names>`). A red gap gate
   is a Step 8 round, attributed like any failure. A gap that cannot run locally
   (a service, a secret) is waived with `--skip-step <name>` only on the owner's
   ruling, logged `CI-WAIVED: <name> — <why>`; never waive one to go on.
4. Record `CI-COVERAGE: <n> of <m> covered, 0 gap(s) on <head>`. Re-run it
   after each fix round that touches a workflow or a gates file.

Step 9 does not mark the pull request ready without that line for the final
head. A repository with no workflow files has nothing to cover: record
`CI-COVERAGE: none — no workflows`. Tell the owner when the repository profile
or its gate lists lack a gap's command, so the list is fixed at its source.

## Step 4 — Refresh the architecture map

A `local-stack` receipt is bound to one head SHA: `local_stack_status.py post`
refuses a receipt whose head differs from the checkout's or the pull
request's, and the status lands on that SHA. A map refresh merged after the
final receipt would move the head and leave the stub pull request without its
required status, costing a second full VM run. So the refresh lands **before**
the full run, and `development` still gets current maps in the same merge as
the stub. The pull request is open, so the stub is closed to new dossiers.

1. `python3 ${PLUGIN_ROOT}/scripts/map_refresh_pr.py --root <checkout>
   --stub <the stub being integrated> --moment integrate --json`. The last
   stdout line is JSON: `status` is `opened`, `exists` (an open pull request
   of that branch, its `pr` number given), `nothing-changed` or `skipped`
   (no committed map, or `ASD_MAP_REFRESH=0`: opt-in and opt-out are the
   script's, unchanged), or `failed` with a `reason`. The branch is
   `chore/map-refresh-<stub date>-integrate`, which never meets the
   cut-time branch of the same stub or the refresh of the next stub.
2. `nothing-changed` or `skipped`: log it in the record and go on; no pull
   request, no cost.
3. `opened` or `exists`: `python3 ${PLUGIN_ROOT}/scripts/wait_ci.py --pr
   <pr>`, then **you merge it** into the stub with `stub_own_merge.py <pr>`, exactly as Step 8 merges a fix
   pull request — the yes from the gates covers this merge and nothing else.
   Re-fetch the stub; Steps 5 and 6 then cover that head.
4. **Again before the full re-run.** When Step 8 has merged a fix that
   touched product code, the full run is repeated once, after the last round
   (Step 8, item 5). Run this step again before that re-run, not after each
   round, so the last receipt's head includes current maps.
5. **A failure never blocks the integration.** Any failure — the script
   (`status: failed`), a red or superseded CI, a merge refused — is logged
   as `MAP-REFRESH: failed — <why>` in the record and in a dashboard note;
   an open refresh pull request is left for the user, and you continue. The
   cut-time refresh remains the fallback.

## Step 5 — CI green

**The ADR index, first.** In a repository whose `docs/adr/index.md` is generated
and no workflow on `development` writes it (no `regen-adr-index.yml` or the like),
the stub branch is the index's one writer: regenerate it with the repository's
generator (`scripts/write_adr_index.py`, else
`python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --write-index`) and, when
it changed, commit that file alone (`chore: regenerate the ADR index`) and
push. Do it again after any fix round that merged an ADR into the stub. Where
a workflow on `development` writes the index, leave it alone: that repository's
CI refuses a pull request that commits it. Never edit the index by hand, not
even to renumber an ADR.

**The architecture diagrams, next.** In a repository with
`docs/architecture/*.json`, after merging `origin/development` into the stub
and after any re-anchor (`check_diagram_anchors.py --fix` moves the `path:NNN`
line numbers in the Mermaid blocks), run `python3
${PLUGIN_ROOT}/scripts/vr_mermaid.py adopt-anchors docs/architecture`: the
JSON takes the new line numbers, so the diagram gate of every branch on the
stub stays green. Commit what it changed alone (`chore: adopt re-anchored
diagram lines`) and push. A file it leaves alone holds a real edit: fix that
JSON, then `vr_mermaid.py sync docs/architecture`. `vr_mermaid.py check
docs/architecture` passes before you push.

`python3 ${PLUGIN_ROOT}/scripts/wait_ci.py --pr <N>`. Exit 4 means a
superseded head: re-run against the head that superseded it. Exit 5 means a
conflicting pull request: resolve per the merge rules, never by force. A red
check enters the Step 8 loop with the failing job's digest as its evidence;
the digest's failing tests map to crates through the census exactly as
suite failures do.

## Step 6 — The one full run

With `stub-verify: proofs`, go to Step 6P instead. With `ci`, record
`skipped — disabled by repo profile (delivery.stub.verify)` in the record and
go to Step 7: the green CI of Step 5 is the run, and a later head needs green
CI again (Step 5), not a run of this step.

The integrated verdict, once per head, in the VM, on the guarded path:

1. **The stack checkout**, the persistent checkout for stack work at the
   stub head: `python3 ${PLUGIN_ROOT}/scripts/stack_checkout.py sync --root
   <main checkout> --ref origin/<stub branch>`. It prints `STACK-CHECKOUT:
   <path> <sha>`; that path is `<checkout>` for every step below and for every
   re-run. It is `<main checkout>-stack`, a local clone (its own `.git`, so a
   repository whose `up.sh` refuses worktrees accepts it) that outlives the
   run, always detached and never removed, so the shared stack may be bound
   to it. `sync` also regenerates its settings file with the repo's own step (config
   `stack_env_regen`, never a copy of the main checkout's `.runtime.env`) and
   copies the key set the config's `stack_state_files` lists, never printing a
   value (`STACK-STATE: copied <paths>`), so its first run has its settings
   file; a project the main checkout owns is handed to it by the
   runner (`RUNNER: ENV stack ...`, never a question).
   **Never check out, detach or switch the main checkout**: it
   stays on development, read-only (the main-checkout lock refuses it, and
   the dashboard reads its dossiers). Exit 2 names a dirty stack checkout or
   an unknown ref: nothing was discarded. Copy your own leftovers under
   `~/.agentic/` before you clean them; anything else is an `ATTENTION:` line.
2. **The stack and the fake-LLM image must match this candidate** — the
   repository's `AGENTS.md` names the check (`docker inspect
   compose-fake-llm-1` shows which checkout built it). Rebuild it from the
   stack checkout when it names another, and bring bind-mounted services up
   from the stack checkout (the repository's host wrapper, as "The
   environment is yours to repair" says) when the stub changed their compose
   files or the stack was last brought up from elsewhere. `run_tests.py`
   itself brings the stack up when its settings lag the stack checkout and
   rebuilds a stale fixture (`STACK-ENV:` lines); a compose-file change is
   yours to bring up.
3. **The run**, through the one door:
   `python3 ${PLUGIN_ROOT}/scripts/run_tests.py --log <file> --vm nightwatch
   --workdir <the stack checkout> -- scripts/run_all_tests.sh --stack` — no
   `--env-script`: the runner builds first with no lease and sources the
   environment itself for each run line, so a pre-sourced file would hold
   the lease before the build. Read the summed counts and each failure
   from what it prints, never the whole log.
4. **The receipt**: `python3 scripts/local_stack_status.py post --root
   <checkout> --pr <N>`. Every `SKIP` outside a ratified waiver class fails
   the post — inspect each one and name it in the record. The posted status
   is the pull request's required `local-stack` context.
5. **Validity**: the verdict describes one head. Any product-code change
   after it — a fix round, a sync merge that touched code — invalidates it:
   the head that goes to `development` needs a full run of its own and a new
   post. Fix rounds do not each pay for one: Step 8 proves a round with a
   selected run and repeats the full command once, on the head that carries
   every fix. Documentation-only changes do not invalidate it; log the ruling
   either way.

## Step 6P — The proof run (`stub-verify: proofs`)

The integrated verdict, once per head, on the batch head, with no VM and no
receipt. It needs `scripts/proof_run.py` of this plugin (the proof phase,
`references/formats/repo-profile.md`, `features.proofs`). When that script is
missing, or it refuses the `stack`, `replay` or `attach` action (exit 2,
unknown action), stop: record `PROOF-RUN: stopped — proof_run.py <action> is
not available`, post it as a note, end Step 9 with `STUB-RESULT: red` and an
`ATTENTION:` line, and leave the pull request a draft. Never fall back to
another method.

1. **The proof checkout.** One build worktree of the batch branch, made
   through the repository's own worktree command:
   `python3 ${PLUGIN_ROOT}/scripts/worktree_cmd.py add --root <main checkout>
   --path <parent>/<repo>-<batch slug>-proofs --branch <batch branch> --start
   origin/<batch branch>`. It prints the path; use that path as `<checkout>`.
   On a later head, `git -C <checkout> pull --ff-only`. Never check out the
   main checkout.
2. **The stack.** `python3 ${PLUGIN_ROOT}/scripts/proof_run.py stack up --root
   <checkout>`.
3. **The suite.** The repository's full test command for every package the
   census touched, with its database tests (`AGENTS.md` and the repository
   standards name it), through the one door:
   `python3 ${PLUGIN_ROOT}/scripts/run_tests.py --log <file> --workdir
   <checkout> -- <that command>`. Read the counts and each failure from what it
   prints.
4. **The proofs.** For each census dossier:
   `python3 ${PLUGIN_ROOT}/scripts/proof_run.py replay --root <checkout>
   --dossier <ID> --out <bundle dir>/<ID>`. It re-runs the dossier's saved
   proofs on this head. A red replay is a failure of that dossier.
5. **Record.** One line: `PROOF-RUN: green|red — head <sha>, suite <passed>
   passed <failed> failed, proofs <green>/<total>`. Every skipped test is named,
   as for a receipt.
6. **The stack down.** `python3 ${PLUGIN_ROOT}/scripts/proof_run.py stack down
   --root <checkout>`, also after a red run.

A red run enters the Step 8 loop. Step 8 item 5 re-runs the failing tests and
the failing dossier's replay; item 6 repeats this step once, on the head that
carries every fix. The bundle that Step 9 attaches is the one of the last
green run, and it names that head. Documentation-only changes do not
invalidate it.

## Step 7 — Audit every dossier against its criteria

For each census row, read the dossier's `## Criteria` and map every
criterion to evidence that exists **now, on this stub**: a CI check, the
dossier's new tests green at its pull request, its mutation kills, or a
suite of this run whose tier covers the criterion's `env`. A criterion
whose only evidence was the deferred full-suite run must be covered by a
tier that ran here — that is what this run is for. One line per criterion
in the record: `covered — <evidence>` or `GAP — <why>`.

Every `GAP`, and every contradiction between a dossier's recorded verdict
and this run's, enters the Step 8 loop attributed to that dossier. A clean
table on a green run ends the loop before it starts.

## Step 8 — Attribute, inspect, fix — until green

One round fixes one attributed failure group; rounds repeat until Step 6
reports a green full run:

1. **Isolate, then attribute.** A failure of the full run is not yet a
   dossier's. First, for every failing spec file (`FILE`, or `FILE::NAME`
   for one test), in this order and before any attribution:
   `python3 ${PLUGIN_ROOT}/scripts/isolate_failures.py --root <checkout>
   --base origin/<target> --test-cmd '<the repo's per-file test command>'
   <spec> ...` (`--log <dossier>` records it; the command is the profile's
   `proofs.integration_tests`, else the one `AGENTS.md` names; with `--vm`
   add `--workdir`, `--base-root`, `--base-workdir`). It (a) reruns the spec
   alone on the stub head: green is `flake`, a load failure no dossier
   owns; (b) reruns it alone on the target at its SHA: red there too is
   `pre-existing`; (c) leaves `attribute` for a spec red alone on the head and
   green alone on the target. Baseline results are cached per target SHA,
   so a spec runs on the target once. Only `attribute` specs continue below.
   `pre-existing` specs are never attributed or fixed here: report them
   apart (`PRE-EXISTING:` in the report, with the script's
   `TICKET-SUGGESTED:` line, offered as a ticket, never filed unasked) and name
   them as waivers in the receipt. A `flake` is not fixed from this
   run either; the flake rule below applies to it. `unknown` (no baseline)
   stops the run and is reported. Do not attribute from the full-run log
   alone, even when a failure looks owned.
   Then attribute the rest: failing tests → owning crates → census rows. One dossier
   owns it: that dossier. Two or more do: resolve it with evidence — merge
   order, `git log -S`, a focused re-run against each candidate's
   merge-base — never a coin flip or a majority. Unresolved stays
   unresolved, reported, and the run stops: a wrong attribution fixes the
   wrong dossier and hides the real cause.
2. **Inspect.** The dossier's criteria and contract sections, the failing
   output bounded, the owning code read whole where the diff is small.
   The six-row arbitration table of `/work-on` Phase 6 applies unchanged:
   a failure may be the test's, the contract's or the code's, and the
   contract decides.
3. **Fix.** Spawn `implementer`, `MODE: fix`, in a worktree forked from
   the stub head — payload from `compose_payloads.py` (the call
   lints it and prints `sha256=`), its return checked by `verify_return.py --mode fix`
   (a fix return with no valid `SWEEP:` line is refused: the implementer
   searched for the other sites of the pattern or it goes back; each
   `SWEEP-OPEN:` site it may not edit is the next round's, same dossier or
   its owner's), its `TEST_COMMAND` the failing test, focused. Branch
   `fix/<ID>-stub<date>-<round>`, pull request into the stub, the five
   checks through `wait_ci.py`, then **you merge it** with
   `stub_own_merge.py <pr>` — the yes from the
   gates covers exactly this merge and nothing else. Under the profile's
   `contract_docs: strip_before_push` a fix carries no contract doc comment:
   the guards refuse its push until `strip_contract_docs.py --root <WT>
   --dossier <ID>` has run and the strip is committed.
4. **Review the fix.** One `reviewer` round, `style` and `architecture`,
   on the fix diff; its change requests go back to the same implementer.
   A fix pull request does not merge past an unresolved change request.
5. **Re-verify.** The focused failing test first; the affected gates; then
   one **selected run** on the new stub head, in the stack checkout synced to
   it: Step 6's run line with `--stack --select-base=<SHA>`, where `<SHA>` is
   the head the last full run described. It runs the stack suites of every
   crate the fixes since that full run can reach, so it covers this round and
   the rounds before it. It posts no receipt. A red selected run is the next
   round, attributed like any failure. A runner that refuses the option
   (exit 2, unknown option) has no selected run: use Step 6 here instead.
6. **The full run, once.** When no failure group of the last full run is
   open and the selected run of the last round is green: Step 4 again (the
   map refresh, so the final head carries current maps), then Step 6 again
   on that head (Step 6P with `proofs`; with `ci`, green CI on that head). The
   fixes changed product code, so the receipt (or the proof run) must
   describe the head that carries all of them before the pull request can be
   called green. A red full run opens the loop again from item 1.

**A test that failed once and passes when run again is a defect, not
noise.** Do not start another full run to see whether it passes. Run only
that test, alone, 20 times through `run_tests.py` (5 times when it needs the
stack). Any red repeat confirms it: log `FLAKE: <test> — <n>/<repeats> red`,
attribute it to the dossier that owns the test, and fix it as a round (the
test's wait, order or shared state, or the product race it found). The fix
is proven by the same loop, all green, and only then does Step 6 run again.
All repeats green and no cause found: log `FLAKE: <test> — not reproduced in
<repeats> repeats`, go on, and name it in the report; a second sighting of
the same test in a later full run is a round with no further proof needed.

Each round appends to the record: the attribution and its evidence, the
fix pull request, the review round, the re-verification. There is no round
limit: the run ends green. It stops early only where this file already says
so — an attribution that stays unresolved, a decision only the owner can make
(asked through `ask_owner.py`, the run waits) — or when two consecutive rounds
change nothing about what is red, which is reported with what each round
tried, never retried blindly.

## Step 9 — Report

In chat, and as the pull request body's final edit: the pull request URL;
the census table with every dossier's final state — CI, new tests,
mutation, audit, fix rounds; the receipt summary — suites passed, failed,
skipped with their waivers, build and run seconds, the head it describes;
the number of fix rounds and what each fixed; the map refresh (pull request merged, nothing changed, skipped, or the `MAP-REFRESH: failed` line); any ADR-worthy lesson as a
`/plan D-n` seed, never an unratified write; and the one act left — the
merge into `development`, which is never yours. Then close the time-logging
session, if one was opened.

**With `stub-verify: proofs`, when the run ended green:**

1. Attach the bundle of the last green Step 6P run (the directory that holds
   each member's replay bundle and the suite log) to each member and to the
   pull request (`scripts/proof_run.py`): for each census dossier,
   `python3 ${PLUGIN_ROOT}/scripts/proof_run.py attach --root <checkout>
   --dossier <ID> --bundle <bundle dir> --member --pr <the pull request URL>`.
   `--member` takes that dossier's replay bundle (`<bundle dir>/<ID>`) and
   writes its own `## Proofs — <ID>` section, so the members do not overwrite
   each other on the one pull request.
2. Write the report and the `STUB-RESULT` block below.
3. Check `CI-COVERAGE` (Step 3b) is recorded with no gap for this head; run
   it now when it is not. Then mark the pull request ready: `gh pr ready <N>`. This puts it in reach of
   the target's merge queue. Adding it to the queue and merging it stay the
   owner's. A red run leaves the pull request a draft.
4. Remove the proof checkout:
   `python3 ${PLUGIN_ROOT}/scripts/worktree_cmd.py remove --root <main
   checkout> --path <checkout>`.

`land_stub.py` merges nothing with `proofs` or `ci`: it records
`skipped — disabled by repo profile (delivery.stub.verify)`.

Recommend, in the report and never as a step you run: once the stub is merged, the user runs
`scripts/trust_report.py --root <repo>` to see how far this stub's dossiers can be trusted.

End the pull request body with this block, every line at the start of its own
line, written last and true of the head it names. `land_stub.py` reads it; with
no block, or any other value, the pull request waits for the user:

```
STUB-RESULT: green
STUB-HEAD: <the full SHA of the head the receipt describes>
STUB-GAPS: <the number of GAP lines left in the Step 6 table, 0 when none>
STUB-UNRESOLVED: <the number of unresolved attributions and change requests, 0 when none>
ATTENTION: <one line per thing the user should see or do before this merges>
```

`STUB-RESULT` is `green` only when the run ended green; otherwise write `red`.
A waived `SKIP` the owner recorded as standing (`land_stub.py --waive`, the
`standing_waivers` of `~/.agentic/stub-auto-merge.json`) is named in the
report, not as an `ATTENTION:` line, and so is a receipt the repository does
not need. Write an `ATTENTION:` line for any other waived `SKIP`, a check
someone must do after deploying, a change other systems see (an event or API
shape), a contradiction you ruled on, or anything else the record calls
surprising. An ADR-worthy lesson is not one: it goes under the report's
`Lessons` heading as a `/plan D-n` seed, and an `ATTENTION:` line holds the
scripted merge. Leave
them out only when there is nothing to say; a dossier in flight is named in the
report and needs none.

## Invariants

- **One full run per head.** Reuse the verdict until relevant inputs
  change; there are no stability repeats without an observed flake, and an
  observed flake is repeated alone (Step 8), never by a second full run.
- **The proof matches `stub-verify`.** `stack-suite`: the receipt. `proofs`:
  the Step 6P run and its bundle. `ci`: green CI. Never another method in
  place of the one the profile names.
- **The receipt comes from a full run on the final head, always.** A
  selected run proves a fix round and nothing more: it posts no receipt, and
  no number of green selected runs replaces the full run that follows them.
- **Cheap checks first.** `stub_preflight.py` runs on every head before its
  full run; what it can find is never left for the full run to find.
- **The receipt is the verdict.** An aggregator's zero exit with skipped
  tiers is not green; every `SKIP` is inspected and named.
- **Attribution is evidence or it is nothing.** An ambiguous failure stops
  the run; it never selects a convenient dossier.
  A failure is isolated first (rerun alone, then alone on the target);
  only one red alone on the head and green alone on the target is attributed.
- **The pipeline merges only its own fix, preflight-repair and map-refresh pull requests.** The stub pull
  request into `development` is the user's, or `land_stub.py`'s where the user turned it
  on and every check it makes holds; never an agent's.
- **No direct push to a protected branch** — creation of the stub and
  pull-request merges only (plus `stub_own_merge.py`'s fast-forward of the stub to
  the head of one of its own pull requests, above); a bypass push needs the user's yes for that
  push, logged.
- **Green is the exit.** Fix rounds repeat until the full stack run is
  green; no round count ends the run, only an unresolved attribution, an
  owner decision, or two rounds that change nothing.
- **Everything surprising goes in the record file.** Chat output dies with
  the session; the record and the pull request do not.

**Follow-ups that need their own dossier.** Log them as one structured line, never free text: `FOLLOW-UP-DOSSIER: <key> — <one-line summary>; seed: <the description>` (key like `W-215 F-2`, `W-213 Q4`). An owner ruling "own dossier" on a question is logged with this line right after the `OWNER-RULING` line (a D-item keeps `DEFERRED-TRIAGE: D-n → dossier`). The runner plans it by itself; the /plan session logs `FOLLOW-UP-PLANNED: <key> → <new ID>` back in the parent (references/runner.md, Follow-up dossiers).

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
