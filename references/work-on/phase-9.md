<!-- /work-on, Phase 9. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Problem, Approach, Build log -->

## Phase 9 — PR, then remove the worktree

1. **Sync the base last.** Inside `X` (committed mode: commit the dossier
   first): `git fetch origin <target> && git merge origin/<target>`, where
   `<target>` is the branch the PR merges into — the branch `baseline_commit`
   was taken from, usually the default branch. Then
   run the bookkeeping ritual — it is mechanical, never a judgement call:

   ```bash
   python3 "${PLUGIN_ROOT}/scripts/validate_pipeline.py" \
     --finalize-ids --base origin/<target>
   python3 "${PLUGIN_ROOT}/scripts/validate_pipeline.py"
   git restore docs/adr/index.md
   git commit --no-edit    # only when finalize renumbered something
   ```

   `--finalize-ids` settles the provisional ID space: it renumbers the ADRs
   and LRNs this branch minted that a concurrent branch landed first, rewrites
   them in the branch's own files and dossiers, and regenerates the index.
   A conflict on `docs/adr/index.md` cannot happen — branches never commit
   it (Phase 8a), CI owns it on the target. The LRN ledgers carry a
   `merge=union` driver, so they merge clean locally and finalize renumbers
   what the union left duplicated.

   **Profile `adr.format: envoy-bin-adr`: the repository's own ADR tool owns
   the ids and the index.** The timestamp of `bin/adr` is the id, so there is
   nothing to renumber: `--finalize-ids` prints `ADR ids skipped — disabled
   by repo profile (adr.format)` and still settles the LRN ids. Do not run
   `claim_id.py` or `git restore` on an index. Nothing regenerates the index
   on the target, so the branch commits it itself, after the merge:

   ```bash
   python3 "${PLUGIN_ROOT}/scripts/validate_pipeline.py" \
     --finalize-ids --base origin/<target>
   python3 "${PLUGIN_ROOT}/scripts/validate_pipeline.py" --base origin/<target>
   bin/adr index
   git add <adr.dir>/INDEX.md && git commit -m "docs(adr): regenerate the ADR index"
   ```

   Commit only when `bin/adr index` changed the file. A conflict on
   `INDEX.md` at the merge is resolved by running `bin/adr index` on the
   merged tree, never by hand. With `features.adr: false` the index step is
   `skipped — disabled by repo profile (features.adr)`.

   **Review every `updated dossier` line the finalizer prints before you
   commit** — read the diff (`git diff --stat`, or `git_state.py --full`) for each
   one it names. It rewrites only dossiers this branch added or modified; a
   `NOTICE` line about a dossier it left alone is informational, never a
   rewrite to chase.

   When `<target>` is a blocker's branch, this merge brings its current head: log
   `BLOCKER-HEAD: <id> <target>@<sha>` and go on, without waiting or asking for
   that head to be final, since a later one arrives by the same merge and only
   that merge's delta is reviewed (`review_shards.py --delta <merge sha>`).

   **Conflicts on code** → show the user the conflicted files, resolve them
   (through `implementer` for code, with the user for a judgement call),
   run `python3 ${PLUGIN_ROOT}/scripts/merge_guard.py` before committing the merge (it must
   exit 0; `/resolve-merge` Step 2 says how to read it), and
   if the resolution touched a file of the review's shard plan, **test the
   merged head** (`phase-7`, "A round after the first"; CI's run
   under `ci`) before you go on.
   **Bookkeeping-only merges re-run nothing**: when the sync (merge plus finalize) touched only `docs/adr/**`
   and `docs/learned-rules*.md`, the suite and review evidence already in the
   dossier stands — run the validators, not the tests.

   **After a merge, review its delta, never the whole sweep again.** The sweep's
   coverage stands, because the merged-in code was reviewed where it was built.
   After every merge of the base, the target or an upstream change's head,
   conflicted or not, once it is committed, make no new shard plan and run:

   ```bash
   python3 "${PLUGIN_ROOT}/scripts/review_shards.py" --root <X> --delta <merge sha> \
     --out <X>/.agent-staging/reviews/delta-<merge sha>.json --log <live dossier>
   ```

   The delta is (a) the conflicted files, (b) the files both sides changed since
   the merge base to different content, (c) the direct callers and callees,
   one hop, of the members the merged-in side changed, in this change's own
   files, and (d) the files edited by hand in the merge commit. The script finds
   (a), (b) and (d); give it the sweep's `--add` globs. For (c), spawn `blast-radius-scout` on the `.incoming.json` beside `--out` (five
   files or fewer in all: do it yourself, `code_callers` for the callers of
   their changed members, `code_find` for what those call), then run the command
   again with one `--hop '<path:line> (caller|callee)'` per location. When that
   leaves `none`, no review is owed. Else one `defects` reviewer
   reads each delta shard, with no pass over the whole change: compose with `--set
   LENS=defects --set ROUND=<next round> --review-base origin/<target>
   --review-shard <delta file>:<n>` (its `DIFF` holds what each side had and
   what the merge kept), and send it and apply its returns as Phase 7 does.
   As there, each delta shard is its own `phase7-review` call, its item
   carrying `shard: <n>`, and every call goes in the same message: one call
   refuses two items of a lens that name the same shard, or none.
   Done when `review_shards.py --coverage
   <live dossier> --root <X>` exits 0.

   **Git's silence at this merge is not agreement — three checks before the
   merge commit.** Compile the merged tree once per gated configuration
   before committing it: two files both sides changed can auto-merge into
   code that does not compile, and a check that skips a platform-gated file
   reports zero errors over code it never read. Run the repository's
   decision-id collision check: two branches can mint one ADR or rule number
   under two filenames, and git sees one file added on each side. Stage
   resolved files by name and grep the tree for `<<<<<<<` before committing,
   because `git add -A` stages marker-carrying files and `--diff-filter=U`
   then reports zero unmerged paths. All three were paid for in one recorded
   sync.

   **After the sync, the cheap cross-dossier checks, on the merged tree.**
   `python3 ${PLUGIN_ROOT}/scripts/stub_preflight.py --root <X> --base origin/<the merge target> --dossier <dossier> --log <dossier> --repair`
   The other dossiers on the target are now in your tree, so this is the
   first moment these defects can be seen, and the last cheap one: the next
   is the weekly full run. It renumbers a migration of yours that now
   collides (never when both touch one object: that prints `REFUSED` and is
   a ruling), regenerates the generated files the repository lists, and
   lists every file that still spells a name your change removed
   (`DROPPED <name>: <path>:<line> (… owner: UNOWNED)`), with the test files
   that call a shared test helper you changed (`RUN <path>`). `--log` writes each
   `PREFLIGHT:` line to the build log. Commit a repair with the sync. A `DROPPED` row with no
   owner is a consumer nobody updated: fix it through the census package
   form of Phase 3, or log `CONSUMER-RULED: <name> <path> — not a consumer:
   <why>`. Run every `RUN` file, focused. A bookkeeping-only sync skips this.

   Detail: `ref_section` with `phase-9-conditional` and the heading "Re-derive every derived id and count the sync could have moved". (when the repository derives ids or counts from position or a file census and the sync merged a target that added files.)

   Detail: `ref_section` with `phase-9-conditional` and the heading "Architecture diagrams must match the code: the c3 close gate". (for a Rust repository with `docs/architecture/c3-components-*.md`.)

   Architecture diagrams (c1 to c4, sequence) are JSON files beside their
   `.md` (`docs/architecture/<name>.json`): the JSON is the source and the
   Mermaid block in the `.md` is generated. Edit the JSON, never the block,
   then run `python3 "${PLUGIN_ROOT}/scripts/vr_mermaid.py" sync docs/architecture`;
   the prose around the block stays hand-written. A diagram still only in
   Mermaid is converted once with `vr_mermaid.py import <file>.md --write`.
   When a tool rewrote a block (`module_graph.py regen`,
   `check_diagram_anchors.py --fix`), or a sync merged code that moved
   anchored lines, run `vr_mermaid.py adopt-anchors docs/architecture` (it
   adopts every block that differs from its JSON only in `path:NNN` line
   numbers) and, for a block a tool rewrote beyond that,
   `vr_mermaid.py import --adopt --write <file>.md`, so the JSON follows; a
   `sync` before that would revert the tool's edit.

   **Diagram gate (close gate).** After the sync, still inside `X`:

   ```bash
   python3 "${PLUGIN_ROOT}/scripts/validate_pipeline.py" \
     --diagram-gate --base origin/<target> --dossier <W-NNN> [--pr-body <file>]
   ```

   It runs `vr_mermaid.py check docs/architecture` (a block that differs from
   its JSON, or an unmarked Mermaid block, is a DEFECT: **the session does not
   close** until it exits 0), then lists every diagram whose source anchors
   point into a file this branch changed and which the branch did not modify,
   as `REVIEW: <diagram> anchors <path>` (unless the Phase 3 review already settled it: an approved draft of the
   update, applied with `vr_promote.py` as in `phase-9-conditional`, or a `Diagram <stem> unchanged: <why>`
   statement, printed as `SETTLED at stage 3`), plus every diagram the dossier's
   `Diagrams affected:` line lists that the branch left alone. Pass
   `--pr-body` with the drafted PR description once it exists: a listed
   diagram it does not mention is then a DEFECT. A `SKIP` line (no
   `docs/architecture/*.json`) is a stated skip: copy it into the PR
   description.

   The gate also runs `flow_coverage.py --changed`: each new entry point in a
   changed file with no seq diagram and no exemption is a DEFECT. Anchor it in
   a `seq-*` diagram, or exempt it with a `why` in
   `docs/architecture/flow-coverage.json`. A repository with no
   `docs/architecture/seq-*.json` gets a `SKIP flow-coverage` line, stated in
   the PR description like the other `SKIP` lines.

   Every `REVIEW` line is settled before the PR opens, one of two ways. Open
   the diagram with `arch_find` (`query` the path, `diagram` the stem), and if
   the change altered what it shows, edit its JSON (never the generated block),
   `vr_mermaid.py sync docs/architecture`, commit, rerun the gate. Or the
   diagram still holds: write one line in the PR description,
   `Diagram <stem> unchanged: <why it still holds>`. A REVIEW line left
   unanswered in both places is an open defect for Phase 8's reviewers and the
   owner.

   Detail: `ref_section` with `phase-9-conditional` and the heading "New diagrams: create the stems the dossier lists". (when the dossier's `Diagrams new:` line lists a stem.)

2. **Get the final verdict on the head the PR will carry** and keep the
    evidence — it goes in the PR description and in the ticket comment. Under
    `ci` the run is CI's on the pushed final head: push, wait, and keep the
    run URL and the counts read from its log; there is no local run beside
    it. Under `local`, use the recorded full `SUITE-COMMAND` when relevant
    inputs changed since the last green run, and keep the output and coverage
    evidence as in Phase 6 (under the profile's `tests.full_suite: once` this
    is the build's one full run; a red test is a Phase 6 failure: fix it with
    that round's focused tests, then run the full command on the new final
    head; the PR gate refuses a `local` build with no green `SUITE: local` line
    on that tree). Under `ci` with a `vacuous` CI, run it the same way. Under
    `stub` there is no full run here; the gate needs on that
    tree a `SUITE: stub-deferred` line (log it with the final sha), a green
    `SUITE: local` line or a CI run with a passed check. A repository with no
    test suite records `SUITE-COMMAND: none — <why>` and owes no suite line
    when no gate runs tests. Reuse that run when the
    relevant inputs are unchanged; entering Phase 9 does not require a duplicate run. A
    bookkeeping-only sync does not invalidate the earlier run: record the
    tested commit and final head with that explanation, run validators, and
    retain the existing suite evidence. **Name the configuration each check
    covered when the tree carries platform gates:** conditional compilation
    removes code from every tool downstream of the compiler and none of them
    says so, so a green on a host that never compiled a gated file is no
    verdict for that axis. Run the check once per gated configuration the host
    can build, or leave the axis to CI and say so; when a struct gains a field,
    sweep its literal construction sites by text, because no build on the wrong
    platform names the misses.

    **Run the gates over the whole change on that head**, after the last
    commit that changes a source file. Add to `--round-tests` every gate the
    round check lists as `held back` whose command `SUITE-COMMAND` does not
    wholly run (under `ci`, CI covers them):
    `python3 ${PLUGIN_ROOT}/scripts/run_gates.py <gates file> --root <X> --round --affected-since <baseline_commit> --round-tests <the new and affected test gates> --build-log <live dossier>`.
    The round checks of Phase 7 each ran on a part of the change; this run is
    the one the PR gate reads, also when CI
    was vacuous: do not run the list a second time without `--round` on the
    same head. A red gate is answered by a change to the code,
    or to the gate's command when it reads files that are not part of the
    change, never by a line that explains it. Under `SUITE-RUNNER: ci` a CI
    run on that tree with no failed check and at least one passed check
    stands in for this run; a run in which every check was skipped is no
    verdict. A document committed after the run does not make it stale; a
    source file does.

    **The flake loop, on this head.** Under the profile's `tests.flake_loop:
    final_head`, run `flake_loop.py` on the build's marked test files
    (`phase-6-conditional`, "Investigate flake risk before mutation checks and
    review"). A flaky test is a row-6 arbitration; fix it before the PR and run
    the loop again on the new head. Off
    (default): `FLAKE-LOOP: skipped — disabled by repo profile
    (tests.flake_loop)`, already logged in Phase 6.

    **Write down every problem you know of, before the description.** Ask
    working memory: *what product-code issues are you aware of that this run
    did not tackle?* Sweep everything the run laid eyes on — the
    primary-surface files you read in full, every arbitration's evidence,
    every review reply, every change request demoted for missing evidence,
    every `TOUCHED_BEYOND` path you accepted — verify each `path:line`, and
    log each one that has no line yet: `dossier_edit.py log <dossier>
    'NOTICED: <path:line> — <kind> — <issue>'`. The PR gate reads these lines.
    One that names a file of this change holds the pull request until the
    problem is fixed or ruled (`phase-7`, "Answer the measured facts"); the
    others are listed in the description. A problem you keep in memory only
    reaches nobody.

    **Produce the review packet** on the head the PR will carry: one command,
    `python3 ${PLUGIN_ROOT}/scripts/review_packet.py all --dossier <ID> --base <BASE> --log`,
    writes six JSON files under `.discovery/review-packet/<ID>/` and one
    `REVIEW-PACKET:` receipt per file into `## Build log`. It never blocks: a
    producer that cannot run writes `skipped: <reason>`.

    Detail: `ref_section` with `phase-9-review-packet` and the heading "The review packet: six data producers, run before the PR". (every run that reaches the PR.)

 3. **Write the PR description** and post it as a note (it is not an approval step). Delegate the draft to
    `document-drafter` (`MODE: pr`, dossier excerpts verbatim, `TARGET_PATHS`
    naming a file under `.discovery/` in the main checkout — in committed
    mode under `X`'s `.discovery/`, where nothing is staged by pattern —
    `SCRUB` carrying the worktree names, and in local mode also the dossier
    ID and every `.discovery/` path) — it writes the draft file
    itself and self-checks the written bytes; then grep the written file
    yourself for every scrub token before you show it; two checks, because a
    leaked dossier id is a leaked local path. Two sections:
   `## Summary` — the problem and what this change does, from `## Problem` and
   `## Approach`, for a reviewer who has never seen the dossier.    `## What
   changed` — grouped by theme, with the non-obvious choices explained and the
   verification stated. When Phase 8b drafted a rule, add a `## Pending
   ratification` section carrying the rule text, why, and its trail. Reference
   the **ticket** (its key, and its URL under `tracker.kind: linear`).
   **Open with `## Why not the built-in / simplest option`** (before `##
   Summary`, and under the `## Proofs` section of a GUI change, which
   `proof_run.py attach` puts first) when the dossier's `STANDARD:` lines or decision rows record a
   choice against a library default or a smaller shape: what the default or
   simplest option provides, what it lacks, in three lines at most, each
   with its evidence. No such decision → no section. In the same section
   name every other dossier that will remove or replace code this PR
   touches (`plan_flow.py overlap --root <repo> --files <the PR's changed
   paths>`, dossiers not `done`, and the retiring ones among them: "W-0NN
   retires the device-code flow this PR also hardens"), so a reviewer sees
   what is temporary. Add one line per `DEP-AUDIT:` advisory the build log
   records as new (Phase 7). **Append what the build kept, as the script
   prints it**:
   `python3 ${PLUGIN_ROOT}/scripts/fact_gate.py --root <X> --base origin/<target> --dossier <live dossier> --pr-section`
   prints `## Kept exceptions` (each measured fact the build ruled and did not
   fix) and `## Known issues` (each noticed problem it kept). Never shorten or
   reword them: the person who reviews the PR decides on what the build kept.
   Check the written description before it is
   posted: `python3 ${PLUGIN_ROOT}/scripts/validate_pipeline.py --root <X>
   --pr-gate --dossier <ID> --base origin/<target> --pr-body <draft>`. It
   refuses a description with
   no `## Why not the built-in / simplest option` section when the dossier's
   `Built-in:` line is not `none` (under `delivery.tests_pr: stacked` add `--tests-head`/`--tests-body`, see the stacked block below), and a
   `MOVED-CRITERION:` build-log line with no comment URL. **It also refuses
   what no profile switch turns off**: an open `fact_gate.py` item, a kept
   exception or known issue the description does not list, no green gate run
   over the whole change on the final source tree, a lens pass of the
   shard plan with no complete return, and a kind of finding that an earlier
   review already had with no route (`phase-8.md`, 8c). Each refusal names the command that
   answers it. A build-log line you type answers none of them. The gate also writes the size it measured
   to the build log (`SIZE: built <n> production lines (estimate <n>)`): a record that tells a later
   plan what its estimate comes to. No check reads it against a number. The PR title is `<TICKET-KEY>: <title>`; under the profile's `commits.subject:
   conventional` it is `type(scope): summary`, and the key goes in the body
   only. **In local mode scrub the dossier ID and every
   `.discovery/` path** — they are local and gitignored. In committed mode
   the dossier is inside this PR, so the description may name it; the
   worktree names are scrubbed in both modes. In local mode run `gate_commit.py --scrub-check --root X --scrub-dossier <ID>` before the push: it refuses a dossier `W-NNN` id in any added line or commit message of the branch. When `## Build log` holds any
   `PROVISIONAL-RULING:` line, add a `## Rulings to review` section that lists
   each one with its what, why and how to reverse, so the owner can overrule
   after the fact. The PR itself is covered by the standing authority
   (`references/owner-questions.md`); nobody approves the description first.
4. **Push the branch and open the PR — or, under `ci` and `stub`, finish the draft.**
   Before the PR is marked ready, the PR gate above must pass: it refuses a
   `MOVED-CRITERION:` line with no comment URL. Check the build log for a
   `FOLLOW-UP-DOSSIER:` line with no PR comment yet too, and read the PR's
   earlier comments for a condition on a moved item ("stays draft until X"):
   post the comment `primary-agents/work-on.md` ("Say where a moved criterion
   went") describes first, so the state change never contradicts a comment.
   Under `ci` and `stub` the branch is already on the remote and the draft PR
   already open from Phase 6: set the description as its body (`gh pr edit
   --body-file <draft>`; on a Bitbucket repository (`delivery.host`) through
   `python3 ${PLUGIN_ROOT}/scripts/git_host.py` with the same arguments).
   **Never mark it ready yourself** (no `gh pr ready`): draft or ready is
   **the draft rule** (`scripts/pr_draft_state.py`), and it keys on the
   dossier's `status: done`, which step 5 writes. Draft is a signal only on
   a PR into a long-lived branch. Every done dossier's PR into a stub or a
   stacked branch is ready, and a stub's PR into the target is a draft while
   its tree holds a draft or its card a dossier still to build (then the stub
   is due for /stub), and until /stub's receipt passed on its current head.
   Under the runner the runner applies it after the run ends (a session's own
   `gh pr ready` is refused by the auto-mode check, and would be a question
   for nothing); in an interactive session run it once after step 5 (below).
   Under `local`,
   open it programmatically now when the host supports it. Under the
   profile's `contract_docs: strip_before_push` this is the first push:
   strip the contract docs first, exactly as Phase 6 says for `ci` (strip,
   the round check, whose deferred lint gates now run, commit, log `CONTRACT-DOCS:
   stripped ...`).
   Under `ci` the strip was done in Phase 6, and the guards refuse a push
   that carries the docs again. **On Bitbucket
   it does not**: push the branch, then hand the user
   the create-PR link and the description as the body, and **ask for the
   PR URL back**. Set `status: pr` while you wait — a run that ends here is
   resumable from exactly this point. Committed mode: commit the dossier
   before the push, so the PR opens with the build record in it.
   **A stacked PR** (this build on an open plan PR, or a `/fix-deferred` PR
   on this one) keeps the stack's order. The foundation PR sits at the
   bottom and merges first. A finished layer is ready whatever the layer
   below it is (the draft rule): the stack into a short-lived branch is
   active work, and the merge queue refuses a stack with a draft in it. Move a stack onto a new base with the stack tool
   (`gh stack rebase`, or `git rebase --update-refs`), never one branch at a
   time by hand; a sync of one branch with its base stays a merge (step 1).
   Never flatten a stack into one PR, or retarget an upper layer to the
   target, to make it merge.
   **Under `local`, wait for the PR's own CI before step 5** when the host
   runs CI on it: `python3 ${PLUGIN_ROOT}/scripts/wait_ci.py --pr <N> --log <dossier>`
   (under the runner: end the turn with `RUNNER: WAITING ci:<N>` and read the
   `CI RESULT <N>: ...` it sends back; no loop of waiting calls).
   On `vacuous` (no check ran a job) CI verified nothing: write one line in the PR description,
   "CI ran no check on this head (<check names> skipped); verified by <the local round checks>",
   next to the `CI-COVERAGE:` log line (phase-6.md), and never call the PR CI-green.
   Run the full `SUITE-COMMAND` once on that head with `run_tests.py
   --build-log` (step 2), unless that line is there already.
   The local suite does not run in CI's environment (a tool installed here
   but not on the runner, another OS), so a green local run does not prove
   the PR is green. Green: log `CI: green on <sha> (<run URL>)`. Red because
   of this change, its tests or its test helpers: treat it as a Phase 6
   failure. Under `contract_docs: strip_before_push`, first run
   `python3 ${PLUGIN_ROOT}/scripts/restore_contract_docs.py --root <X> --dossier <ID>`
   (a non-zero exit stops the round), so its agents read the contract in the code.
   Fix it on this branch, test first, through the implementer flow,
   then push and wait again. Never declare the run done on a red PR. A red
   check this branch does not touch (a network error, or a check that is red
   on the base too): never ask the owner. Re-run its failed jobs yourself
   (`gh run rerun <id> --failed`, or `wait_ci.py --rerun-failed`), **at most 2
   re-runs per head**. A test that fails outside the files this change touched
   and passes locally is a suspected flake: log `CI: red <check> — suspected
   flake: <evidence>`, note it in the PR description (or as a deferred item).
   When the 2 re-runs are used and it still fails outside the change, end the
   CI wait with `CI: red <check> — not this change, 2 re-runs used` in the
   log and the PR description, and go on; the stub integration (`/stub`) owns
   cross-dossier red. Only a red check inside this change's own files stays a
   fix-it item (above).
   **Proofs, before `status: pr`.** When the profile turns `features.proofs`
   on: `ref_section` with `phase-proofs` and the heading "Phase 9 — the VRT
   result and the attachment". CI's visual-regression result is ruled, the
   proofs go to the PR's `## Proofs` section and to the ticket, and the build
   log gets its `PROOFS:` line. The validator refuses `status: pr` without it.
   The ticket comment of step 6 then names the proofs too.
   **Signed local verdict (profile `delivery.evidence: signed`).** CI gives no
   verdict for a pull request when every check is skipped (`wait_ci.py` exit
   9). The verdict is then the local gate run. `run_gates.py --build-log`
   writes the `GATES: run` line and, below it, an `EVIDENCE:` line that it
   signs with the key of this machine. Copy both lines into the PR description
   under `## Local verdict`. The PR gate refuses a local run when the build
   log or the description has no `EVIDENCE:` line that `evidence.py` accepts.
   Never type or edit an `EVIDENCE:` line. When the machine has no key, stop
   and ask the owner to run `python3 ${PLUGIN_ROOT}/scripts/evidence.py
   keygen` once.

   **Stacked tests PR (profile `delivery.tests_pr: stacked`).** `python3
   ${PLUGIN_ROOT}/scripts/repo_profile.py get delivery.tests_pr --root <repo>`
   says which; `inline` (the default) skips this block and the PR is one, as
   above. Under `stacked`, do it in this step, before the functional PR is
   marked ready:

   ```bash
   python3 "${PLUGIN_ROOT}/scripts/split_tests_pr.py" --worktree <X> \
     --target origin/<target> --tests-branch <branch>-tests \
     --subject "test(<scope>): tests for the change" --verify "<the repository's check, e.g. pnpm check>"
   ```

   It adds one commit to the functional branch that takes the test files
   off (a file the build added is removed; a test file that already existed
   on the base and was modified or deleted is restored to its base version,
   never deleted), cuts the tests branch from that commit with one commit that
   brings the tests back, runs `--verify` on the functional branch and prints
   `TEST-LINES:`, `PRODUCTION-LINES:` and `RATIO:`. `TESTS-BRANCH: none` means
   the build changed no test file: there is no tests PR. The tests PR takes
   spec and test files and the helpers under `testing/`, `__mocks__/` and
   `e2e/`. A story (`*.stories.*`) stays on the functional branch and is not
   counted as production.

   The verdict of the check belongs to the tree that lands, and that is the
   tests branch. Exit 3 with `VERIFY: split-only` means that only the
   functional branch fails: a test that left was the one user of an export or
   a helper. Copy the `VERIFY: split-only` line into the functional PR
   description under `## What changed`. Do not add a suppression, an ignore
   entry or a new export for it. When the target's CI checks the functional
   branch alone (the target is not a stub branch), pass `--strict-functional`:
   on that failure the script undoes the split and exits 4. Run it again with
   `--keep <test file>` for each test that uses the named export or helper,
   and those tests stay in the functional PR. Exit 1 is a failure of the whole
   tree: fix it. Then:

   1. Open the functional PR as step 4 says.
   2. Push `<branch>-tests` and open the tests PR **ready, never draft**
      (`pr_draft_state.py` does not own it), with base = the functional branch,
      title `test(<scope>): tests for #N` (N the functional PR), the **same
      review label** as the functional PR when it is `owner review` or `fast
      review` (`pr_review_label.py --pr M --same-as N --apply`; it never copies
      `full review`: the size rule decides then), and a description with the test lines,
      the production lines and their ratio, as `split_tests_pr.py` printed
      them.
   3. Edit the functional PR's description to add `Tests: #M (stacked on
      this PR)`.
   4. Run the PR gate with the tests branch: `--pr-gate ... --tests-head
      <branch>-tests --tests-body <tests PR description>`.
   5. A PR that builds on this one (a `/fix-deferred` PR, a blocked dossier under
      `delivery.flows.branched_work`) stacks on the **tests branch**, not the
      functional one; the tests PR merges into the functional branch first
      (`merge_dossier.py`), and the merge retargets what stacked on it.

   A functional branch whose existing tests the change breaks keeps them red:
   that is the finding, reported in the PR description, never a reason to
   keep test files on the functional branch. Proofs (`features.proofs`) stay on
   the functional PR.
5. **Record the URL and remove the worktree.** Once the URL is in hand, write it
   to the front matter as `pr: [<url>]` (the canonical form: a list of full PR URLs, `dossier_edit.py set <dossier> pr=<url>` writes it) and set `status: done`. Under a stacked tests PR also `dossier_edit.py set <dossier> tests_pr=<url>` (`pr:` stays the functional PR). Committed mode: commit that
   final state on `X` and push it — the branch is yours, the PR picks the
   commit up, and the record would otherwise die with the worktree. In an
   interactive session (no runner) then run
   `python3 ${PLUGIN_ROOT}/scripts/pr_draft_state.py --root <repo> --apply`
   once, so the PR leaves draft; under the runner, leave it to the runner. Do the
   same with `python3 ${PLUGIN_ROOT}/scripts/pr_review_label.py --root <repo> --apply`:
   it puts `fast review` (a small change, no risky path) or `owner review` on the
   dossier's PR when it has no review label. **Never put `full review` on a PR, by
   hand or by script: only the owner sets it, after the owner's own review.** The
   terminal write (`status`, `pr`, `adrs`, the closing build-log line) goes on
   the branch that ships, as the last commit before the PR, never only into
   the main checkout, where a later copy of the branch's file over it reverts
   it. Before any delete of a worktree's resources (its build directory above
   all), read `git worktree list` in full: a listing filtered to your own
   worktree removes exactly the rows that prove the others still exist.
   Then remove the base worktree, and every fan-out worktree of this run, with
   `python3 ${PLUGIN_ROOT}/scripts/remove_worktree.py --root <main checkout> <path>...
   --branch` — never a bare `git worktree remove --force`, which auto mode
   refuses: the script removes only this repository's `<repo>-…` worktrees,
   refuses uncommitted work unless `--save` saves it first (under
   `~/.agentic/leftovers/`; a `--copy-to DIR` inside any checkout of the
   repository is refused), and deletes a fan-out branch only once it is merged.
   **Leftovers and staging go under `~/.agentic/`, never into the repository's
   main checkout.** The branch stays on the remote; the PR is the
   user's from here.
   **Do not wait for the merge and do not track it.** Review comments on the PR
   are new work, and they get a **fresh worktree** — `/fix-pr-comments` for the
   unresolved review threads and, with `--findings`, the owner's findings files, a new `/work-on` run on this dossier, or a new
   dossier. Never reopen the worktree that produced the PR.

   Detail: `ref_section` with `phase-9-conditional` and the heading "Post-merge cleanup, and the rule that a cleanup never stashes another run's state". (only when the user reports the merge and asks for it, or `/after-merge` starts it; never as part of this run.)

 6. **Comment on the ticket** one time: what changed, the review rounds, the
   test result, and the PR URL. Narrative only, no duration — Tempo holds the
   time. Transition the ticket only if the user confirms. By `tracker.kind`:
   `jira` → the Atlassian tools (`addCommentToJiraIssue`); `linear` → write
   the comment to a file and run `python3 ${PLUGIN_ROOT}/scripts/tracker.py
   comment --root <X> --ticket <KEY> --body-file <file>` (exit 1: log the
   message and give the comment text in the report; the PR stands);
   `none`, or no ticket → `skipped — disabled by repo profile (tracker.kind)`
   or `skipped — no ticket`. A proof file the run made (`features.proofs`)
   goes on the ticket with `tracker.py attach --root <X> --ticket <KEY>
   --file <path> --title <title>`, and the comment links what it printed.
   Under `tracker.via: mcp` post the comment with `mcp__linear-server__save_comment`
   (issueId `<KEY>`, the text as body) instead; `tracker.py` exits 3 there.
7. **Finalize the Tempo session** (`references/time-logging.md`) and report the
   block. If finalize refuses — below the floor, or across a day boundary — say
   so and let the user hand-log. Never invent a duration.
 8. **Record the deferred issues.** The list is the `## Known issues` section
    of the PR description (step 3): every noticed problem the build kept. The
    recall is step 2's, before the gate. A problem you remember only now is
    one more `NOTICED:` line, and step 3's gate command runs again before you
    go on. With `features.deferred: false` this step is `skipped — disabled
    by repo profile (features.deferred)`: the PR description is then the only
    list, and the gate has asked a tracker key for each follow-up. Record
    each listed issue that has no `D-<n>` yet in the structured record
    `.discovery/deferred/<ID>.yaml`:

    ```
    python3 scripts/build_records.py deferred add <ID> --kind <bug|latent-bug|architecture|performance|duplication|ssot|security> --title '<title>' \
        --loc <path:line> --evidence '<path:line — what you saw>' --fix '<proposed fix>' \
        --boundary '<none|internal|external>' --blast-radius '<risk>' \
        --note 'effort: <S|M|L>' --source '<own reads|NOTICED harvest|review replies>' --log <dossier>
    ```

    Every item carries `boundary` and `effort`: the dashboard and
    `/fix-deferred` triage on them. The script admits a problem in product
    code only (`bug`, `latent-bug`, `architecture`, `performance`,
    `duplication`, `ssot`, `security`). A naming, style or test note is fixed
    in this change or dropped. A tooling, CI or pipeline problem goes to a
    tracker issue or the report's footer. `boundary` is what a fix crosses
    (`none`; `internal` — a signature or module seam; `external` — a route,
    schema, event, config key or CLI with consumers); `effort` is `S` (under
    an hour), `M` (hours) or `L` (days), as `/deferred` defines them. `--log`
    appends one summary line to the build log for a human reader; nothing
    reads it.

    No issue is a real answer: `build_records.py deferred none <ID>
    --source 'own reads' --log <dossier>` writes `items: []` plus the
    sources. Defend it or do not write it. A follow-up that Phase 7 ruled
    already has its `D-<n>`; the `/deferred` run that
    follows — normally the very next command — reuses the ids and appends what
    its own recall adds. Capture only; `/deferred` renders the report.
 9. **Report**: the ticket, the branch, the PR URL (and the tests PR's, when stacked), the suite runner and
    its final run (the CI run URL, or `local`), the arbitration count by
    kind, the review rounds spent, the mutation kill table (mutants killed and
    survived, or skipped and why), the ADRs extracted, the drafted rules
    awaiting ratification, any graduation issues (created or awaiting your
    yes), the Tempo block, which dossiers this
    unblocks, how many kept exceptions and known issues the PR description
    lists, and the deferred
    count from step 8 — `N deferred issues captured; /deferred renders them`
    — with the worst risk named in one clause when N is not zero.

**Finalize.** `python3 scripts/finalize_pr.py --dossier ID --worktree PATH --target BRANCH` does the merge of the target, finalize-ids, validation, conflict-marker and duplicate-ADR checks and prints evidence; a merge conflict aborts and exits 2 for you to resolve. Act on its output instead of repeating those steps by hand.
