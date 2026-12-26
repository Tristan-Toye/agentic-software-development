<!-- /work-on, Phase 6. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Contract, Build log -->

## Phase 6 — Run the tests, and arbitrate with the contract

### Rules that hold in this phase

- **The contract decides every test-versus-implementation dispute**, by the
  six-row table in Phase 6. Row 4's boundary is mechanical
  (`check_harness_edit.py`: exit 0 harness, exit 1 assertion, exit 2 unknown
  and ruled conservatively); row 5 is never ruled from the shape of the error,
  only from a reproduction on the pristine merge-base; row 6 (intermittent) is
  ruled on a named mechanism, product first, and never settled by a retry, a
  longer sleep or a rerun until green. Never edit a test
  yourself — you have read the implementation, so you are the wrong party, and
  every CR on a test file is its author's work, cosmetic ones included.

- **Under `contract_docs: strip_before_push`, nothing pushed carries the
  contract's doc comments.** Strip them before the first push (below). After
  the strip, the contract is the dossier's `## Contract` section: read it
  there, compose payloads from it, and quote it in a ruling. The files carry
  no contract docs and no `promise:` citation lines any more. A test author
  that runs after the strip (a fix round, a proof test) writes citations again:
  run the strip again before the push.

- **One verdict, one run.** The suite runner is decided at the contract
  commit (`SUITE-RUNNER:`), and every full-suite verdict from Phase 6 on
  comes from that runner's coverage-complete run on the relevant inputs.
  Under the profile's `tests.full_suite: once` (default) that run happens one
  time: CI's on each pushed head (`ci`), the `/stub` run (`stub`), or one local
  run on the final head (`local`, Phase 9). Phase 6 and the fix rounds run the
  tests named below, and "green" means those tests are green.
  Choose by actual coverage and repository policy: partial CI gates can run
  alongside a required full local suite. Under `SUITE-RUNNER: stub` this
  build owes no full-suite verdict: the integrated verdict is the `/stub`
  run of the release stub this branch merges into, and this build's proof
  is the green round check over the whole change, the new tests and the
  mutation check, with CI's run when CI ran a check on this head. Reuse a green
  verdict until relevant
  inputs change; there are no unconditional whole-suite stability repeats.
  The stub red-run, targeted flake investigations, mutants, a row-5 proof and
  implementers' focused checks stay local. (Phase 2, Phase 6, Phase 7, Phase 9)

**Spawning and workflows.** The rules for spawning an agent and for the two plugin
workflows are in `phase-4-conditional.md`: `ref_section` with `phase-4-conditional` and the headings
"Spawning under Claude Code" and "Under Claude Code — two workflows".

Get the suite's verdict on `X`. **This is the first time the code and the
tests meet each other**, so expect failures. A failure here is the design
working, not the design breaking.

**A skipped test is not a green test (#488).** A subset run whose new tests
were all skipped (the digest's `skipped N (NOT VERIFIED, not passed)` line,
from `run_tests.py --skip-banner`) does not count as the new tests going green:
treat the subset as not run, record those tests NOT VERIFIED, and take the
verdict from a run that has the environment.

**Read the summary, not the log.** `run_tests.py` prints the totals, each failing
test (name, first assertion or panic with `file:line`), the failing test binary
(`failed in:`) or failing files, and deduplicated compile errors; `run_gates.py`
prints, under each `FAIL` line, the parsed first errors (`file:line  error[CODE]:
message`, rustfmt diffs per file, ruff/tsc findings, failing tests). Open the log
only when the summary carries a `truncated` or `see log` marker, and then only
the slice it points to; a green or fully listed failure needs no `grep`, `tail`
or `cat` of the log, and no second run.

**Which tests run.** Under `tests.full_suite: once` the first test round runs
every test the build wrote plus the affected tests (the importer graph, below),
in one focused `run_tests.py` call without `--build-log`, and skips the rest of
the suite: under `local` log `FULL-SUITE: skipped — disabled by repo profile
(tests.full_suite); it runs on the final head, Phase 9`. Under `ci` these tests
run locally before the push too; CI's run is the verdict and holds the full
suite. A later round, and a base merge, runs the selection of `phase-7`, "A
round after the first". CI under `ci` still runs what it runs on each push.

**The verdict comes from the runner `SUITE-RUNNER:` names (Phase 2), once
per head, never twice.** Under `local` with `tests.full_suite: once` there is
no runner verdict before Phase 9. Under `ci`: sync first (below). Under the profile's
`contract_docs: strip_before_push`, strip before the first push, in this
order: `python3 ${PLUGIN_ROOT}/scripts/strip_contract_docs.py --root <X>
--dossier <ID>` (it prints each comment it removes, and the `@invariant` and
`@external-contract` lines it keeps; it also removes the
`promise: <id>/<category>` citation comments (`//`, `#` or `/* */`, whole line or
after code on the same line; TypeScript/JavaScript, Go, Java, Kotlin, C#, Rust,
Python, Ruby) that the build added to its files, the test authors' citations,
and keeps the test code); the ROUND CHECK (`run_gates.py ... --round
--affected-since <sha of the last round's head>`: its lint gates, deferred
until now, run for the first time and print `CONTRACT-DOCS: none in the tree`;
fix what they find before the commit); commit the stripfix what they find before the commit; a gate marked `[deferred: strip]` runs
here too, and again on every later round check, after each Phase 7 fix round);
commit the strip
through the hooks; log `CONTRACT-DOCS: stripped <N> comment(s) on
<sha>`. A `MIXED` line is a comment that holds base lines: edit it by hand,
then run the strip again. The guards refuse a push that still carries the
docs (`references/formats/repo-profile.md`, "Contract docs that are stripped
before the push"). Then push `X`'s branch
(`git push -u origin <branch>`; committed mode commits the dossier first),
open the draft PR on the first push (on a Bitbucket repository, `delivery.host`, through
`python3 ${PLUGIN_ROOT}/scripts/git_host.py` with the same arguments) — `gh pr create --draft --title
"<TICKET-KEY>: <title>" --body "build in progress; description follows"`
(under the profile's `commits.subject: conventional` the title is
`type(scope): <summary>` and the body names the ticket), or
the host's equivalent; on a host with no CLI the push alone triggers a
pipeline whose branch pattern matches — and wait for the run in one call:
`python3 ${PLUGIN_ROOT}/scripts/wait_ci.py --pr <N> --log <live dossier>` (under the
runner, end the turn with `RUNNER: WAITING ci:<N>` instead: the runner runs it and answers
`CI RESULT <N>: green|red|timeout|never-started|vacuous ...` (`vacuous`: every check was skipped, so CI verified nothing and this is not a green; take the verdict from the gates and the tests you run yourself and never wait on CI for that head again; `never-started`: CI did not run, it did not fail; never wait on that PR again, end `RUNNER: FAILED CI never started on PR <N>: ...`; a conflicting parent PR never reaches you while the runner can resolve it: it starts the resolve-merge run itself and waits; if you still get a never-started naming the parent, do not resolve it yourself or ask the owner, end with `RUNNER: FAILED CI not started on PR <N>: its parent PR still conflicts`); the rest of this paragraph then reads the same). It polls silently,
exits with the checks' verdict, and prints each failed job's log as a
bounded digest parsed from the whole log. The exit status is the runner's
and the counts are summed from the whole log by the parser, never a verdict
through `grep` or `tail`; open a failing job's full log only in slices, for
a line the digest names. With `--log` it appends `SUITE: ci run <url> on <sha> —
<N> failed / <N> passed` to `## Build log` itself; never retype it. A run
that did not start, or that failed before the suite ran — a checkout error,
a missing secret, a cache step — is not a verdict: exit-2 semantics. Fix the
CI wiring on your branch, or fall back to `local` for this head and log why.
**`vacuous` is not green.** `wait_ci.py` exits 9 (the runner sends `CI RESULT <N>: vacuous <check names>`) when no check ran a job: every check was skipped, for example a PR stacked on a feature branch whose quality workflow triggers only on pull requests into the main branch. Nothing was verified. Never log `CI: green`; log `CI-COVERAGE: vacuous — <check names> skipped; evidence: <the local round checks that ran>` and do not wait on that head again. The full `SUITE-COMMAND` then runs once, locally, on the final head (Phase 9, step 2). Phase 9 states it in the PR description. The gates evidence on that head is the Phase 9 `--round --affected-since <baseline>` run; do not also run the gates list without `--round` (it repeats the same gates on the same tree).
**Restore the comments after a stripped push.** Run `python3
${PLUGIN_ROOT}/scripts/restore_contract_docs.py --root <X> --dossier <ID>`, so
every later round reads each contract in the code; a non-zero exit stops the
round before it commits or pushes.
**A repository-declared recovery is not a question.** A repo can declare, in
`.agentic/ci-recover.json`, a check that only its own command clears (the sealed
secrets backup lacking a name this change made required: the command reseals it in
the VM). Two moments, both through `python3 ${PLUGIN_ROOT}/scripts/ci_recover.py`,
and neither asks the owner:
- *Prevent*: before the push that carries a change adding a required name (a new
  entry in the repo's secrets catalogue), run `ci_recover.py prevent --worktree <WT>
  --trailer '<the commit attribution line>'`; it runs the declared `detect`, and
  reseals and commits through the hooks when it fails. The dossier PR never goes red.
- *Recover*: when the PR's only red checks are a declared check whose failed log
  matches the declared pattern (inherited from the dossier branch, a stacked PR
  included), run `ci_recover.py recover --pr <N> --worktree <WT of the dossier branch>
  [--branch <dossier branch>]`: it reseals, commits through the hooks, pushes, and you
  wait with `wait_ci.py` again. Any other red check, or a log that does not match, exits
  1: that stays the ordinary red-check path, never a reseal.

Detail: `ref_section` with `phase-6-conditional` and the heading "Under local and stub, and the coverage check on every verdict". (read it for the runner you are under.)

**Select the affected tests by the importer graph, not by file names.** For every
file the branch changes, every spec that imports it, directly or through one
re-export, is in the affected set: a sibling such as `preview-server.spec.ts`
that builds the config from `server.ts` counts as much as `server.spec.ts`
next to it. Run `python3 ${PLUGIN_ROOT}/scripts/affected_literals.py importers
--root X --base <sha of the last round's head>` (or `--changed FILE ...`): it
prints one row per spec with the reason (`imports <file>`, or `imports <index>,
which re-exports <file>`) and a `NO-IMPORTER` row for a changed file no spec
imports. Paste the block into `## Build log` and pass the specs to
`--round-tests`. A spec the list names but the file-name guess missed is a stale
test the contract changed: route it like any other row-1h test.

**A round check after every round, and one over the whole change on the final
head.** After each
wave and each arbitration fix round run the ROUND CHECK (Phase 2, `run_gates.py
<gates file> --root X --round --affected-since <sha of the last round's head>
--round-tests <new or affected test gates> --build-log <live dossier>`; the script
appends its own `GATES: run <green|red> on <sha> — <counts>; <scope>` line to `## Build
log`, do not write that line by hand): the new or affected tests (with the
feature-flag variants where needed), compile, lint and format, the `[kind:
check]` gates (each runs on every changed tree, whatever `--affected-since`
selects), the feature-axis compiles, and the self-tests or script gates
whose own files changed. Release the slot while it runs. The first time all new
tests are green, run the mutation check, then review; under
`tests.full_suite: every_round` run the full service-free test suite once before
them. Later rounds follow `phase-7`, "A round after the first". The push runs nothing extra. The final head gets the round check over
the whole change (Phase 9, step 2).

**A red gate is answered by a change, never by a sentence.** The PR gate reads
the newest `GATES: run` line on the final source tree and refuses a red one,
whatever the build log says beside it.

- A gate red on a file of this change: fix the file.
- A gate red only on files that are not part of the change (`.agent-staging/`,
  a local artefact): exclude those paths in that gate's command in the gates
  file, log `GATES-FILE: <gate> — excluded <paths>: <why they are not part of
  the change>`, and run it again. Never drop a check the gate makes on the
  change.
- A gate that fails the same way on a checkout of the baseline: the target
  has the defect. Ask the owner once (`--kind uncertainty`) whether this
  change fixes it or the gate leaves this branch's list, and log the answer
  as `GATES-FILE: <gate> — removed: <the OWNER-RULING id>`.

Detail: `ref_section` with `phase-6-conditional` and the heading "First, check whether the target branch has moved, and sync now". (before you arbitrate anything.)

**After a sync that merged a moved base, census the merged-in files before the next suite run.** Run the Phase 3 `CENSUS:` searches again over `git diff --name-only <pre-sync head>..HEAD` and route each hit like Phase 3: an owner per hit, a test file to the test-author correction, a harness script a row-4 fix. Log `CENSUS-SYNC: <files the merge added or changed> — <literal searched> — <hits and owner | none>` before the next `SUITE:` or `GATES: run` line; `validate_pipeline.py` warns on a `SYNC: merged` line followed by a `SUITE:` or `GATES: run` line with no `CENSUS-SYNC:` between them.

**Rule on the whole round, then correct once per package.****Run the repository's autofix before arbitrating a lint or format finding on a
test file (#859).** Blind test authors cannot run the linter. When the gates
file has an `autofix:` line, `run_gates.py --round --affected-since` runs it on
the changed test files before the gates and prints `AUTOFIX: ran on N changed
test file(s)`; only the findings it leaves go to a correction. Without the line,
run the repository's lint `--fix` and formatter on the changed test files
yourself, then re-run the round check. An edit the formatter alone produced
(whitespace, wrapping, trailing commas, quotes, braces) is a harness edit:
`check_harness_edit.py` exits 0 on it (`formatter-only`), so a formatting-only
finding never goes back to a test author as a correction round.

**Probe the whole file before ruling a failure in a test case that holds several
assertions (#869).** The runner stops a test case at its first failed
expectation, so each round shows only the next failing one (several page
budgets in one `it`, a table of cases in one test). Before a row 1h or row 2
ruling on such a test, list every failing assertion of the file: run each
assertion alone, or relax the failed expectation temporarily on a scratch copy
and re-run. Rule once on the whole list, ask the owner at most one question
covering all of it, and write every failing assertion into the `CORRECTION:`
(one correction per file, not one per round). When the test is a pre-existing
one a contract change broke, `whole_value_census.py` (Phase 2) names the
assertions before the first run.

**A fault of the test file itself is not an arbitration.** A failure caused by
the file's own set-up (a fixture, mock, import, data builder or environment it
builds), lint, types or format goes back to its author with the error, with at
most one build-log line for each file: `TEST-FAULT: <test file> — <first error
line>`. It gets no `ARBITRATION:` line and is never a referee question. Send it
with the round's test-author correction; `check_test_return.py --root <X> --base
<contract commit> --test-file <file> --gates <gates file>` shows its lint and
type errors (no `--test-one`: the bodies are filled, and its output would show
the author an implementation).

**Rule on the whole round, then correct once per package.** Collect every
failing test of the round before you rule on any; rule on each one by the
table; then group the corrections by owning package (a failing test belongs
to the work package whose `OWNED_PATHS` its subject reaches, and the test
author's file to that package's author) and send **one** fix agent per
package per round, carrying all of that package's failures in a single
payload (`FAILURES:` lists every failing test with its output; one
`CORRECTION:` for a test author). Never spawn one agent per failing test.

For each failure, decide who was wrong. **The contract is the referee**, and the
rule is mechanical so you cannot drift toward whichever side is easier to
change. Under `contract_docs: strip_before_push`, once the docs are stripped,
the referee is the dossier's `## Contract` section, not the files:

| The failure shows | Who is wrong | What you do |
|---|---|---|
| The test asserts something the contract does not promise | **the test** | Re-spawn the test author (once per package, carrying every test of the round it must correct) with a corrected payload by the Phase 4 mechanic: it reads the file, then rewrites it whole with one `Write`. Never edit the test yourself — you have read the implementation, so you are exactly the wrong party to fix a test. **A re-spawn of a pre-existing test's author** — its hoisted expected value is assertion-bearing, so you may not edit it — carries `FAILURES:` (the failing output, verbatim) and `CORRECTION:` (the ordered edits: read the whole file, then `Write` it back with exactly those changes, nothing else) instead of folding the fix into `DELIVERY_CHANGE` (`references/payloads/integration-test-author.md`). Compose it again with the script: `.agent-staging/sealed-paths.txt` is rewritten, and the integration author's hook keeps refusing the implementation files the merge filled. |
| The implementation does not do what the contract promises | **the implementation** | Re-spawn the implementer for that package once in `MODE: fix`, with every failure of the round in that package, working in `X` directly — its own worktree is gone (Phase 5) and the tests are committed, so blindness no longer applies. The failure output travels as `FAILURES:` in the payload (`references/payloads/implementer.md`); `CRS:` carries any review change requests still open for it, or is omitted. Compose it with one line: `python3 "${PLUGIN_ROOT}/scripts/compose_payloads.py" --kind implementer --set MODE=fix --failures-from <log> --dossier <live dossier> --root <X> --host claude --out <X>/.agent-staging/payloads/<id>.md --test-command '<verified command>' --log`. A test-author correction uses the Phase 5 line. The call lints and prints `sha256=`; several packages go in one `--batch` call with this round's own batch file (`phase-4.md`). A bad call prints its own usage; never run `--help`. **It runs alone in `X`**: never concurrently with a test author editing uncommitted files there — commit the author's work first, or wait for it. The recorded fix implementer saw the test file change under its `TEST_COMMAND`, reverted it with `git checkout --`, and destroyed a whole uncommitted fix round. |
| The contract is ambiguous enough to justify both readings | **you** | Before rewriting a sentence on a member that delegates to a third-party library, read the library at the pinned version and cite `lib=<path>:<line>@<version>` on the `ARBITRATION:` line; a rewrite with no library line is not a ruling. Fix the contract (and `PROMISE_CHECKLIST`, if a unit promise is involved) in the files and the dossier (after a strip: in the dossier only, never as a doc comment in a file), commit on `X`, re-spawn the affected test author onto its file (Phase 4), and re-spawn **both** sides. |
| The test fails on harness noise outside its own file — shared support or configuration: a compile error, a missing fixture, an import | nobody | Fix the harness yourself. It is mechanical. |
| The failure reproduces on the **target branch at the merge-base**, untouched by this build | nobody — **upstream** | Prove it first (below), then fix it on your branch to keep green, log `UPSTREAM:` with the proof, and say in the PR description that the fix belongs upstream independently of this change. |
| The failure is **intermittent** — `FLAKY` in a repeat run, or a red that a rerun of the same head turns green | **unknown until the mechanism is found** | Find the race (below), then rule on the mechanism: rows 1–3, or row 5 with a repeated proof. Never "nobody", and never a rerun until green. |

**A failing property test is ruled on its shrunk counterexample.** Quote the
smallest failing input the library reports against the checklist line the
test cites. An input outside the line's `domain:`, or outside what the
docstring promises for it, is row 1 (the test): the property asserted more
than the contract states. An input inside both is row 2 (the
implementation). An input the docstring leaves open is row 3 (the
contract). Expect row 1 often: about one LLM-written property in five is
unsound against its documentation (Vikram et al.).

**Row 1 is two rulings with one action.** Name which on the line: **1a** — the test
asserts beyond the contract (an exact type, the whole set, an extra order, a value the doc
comment leaves open): a contract-quality signal, reported with row 3. **1h** — the test holds a
stale expectation (a literal the contract commit changed) and you may not edit it because it feeds
an assertion: harness craft, not contract quality. Both re-spawn the test author, as the table
says. A bare `row 1` is the old label; write 1a or 1h.

Write every arbitration as one `ARBITRATION:` line — the failure, the ruling, and which
of the six rows applied (`row 1a`, `row 1h`, `row 3`, …; a row-3 line adds `site=<path>::<member>`,
the key of the member whose doc comment was silent or two-readable; when the member wraps a third-party call, also `lib=<path>:<line>@<version>`, the library's own source at the lockfile's version, read before the rewrite) — and hand the round's lines to its checkpoint as `log`
(below); if the round runs on past a tool call, put them in the same message as the next call.
A ruling that decides something a future agent must know (a contract choice, a
trade-off accepted) is also written as a decision record, the source Phase 8
reads for ADRs: `python3 scripts/build_records.py decision add <ID> --decision
'...' --alternatives '...' --why '...' --evidence '...' --phase 6`.

**Proofs, once the suite is first green.** When the profile turns
`features.proofs` on and `PROOFS-PLAN:` does not say skipped: `ref_section` with
`phase-proofs` and the heading "Phase 6 — after: prove the green head". The
integration-test proof, the after capture and its check land before the review.

Scan the test files for flake risk. `flake_loop.py` (repeated, throttled runs) is off unless the profile's `tests.flake_loop` is `final_head`, and then runs in Phase 9 only; off, log `FLAKE-LOOP: skipped — disabled by repo profile (tests.flake_loop)`. Detail: `ref_section` with `phase-6-conditional` and the heading "Investigate flake risk before mutation checks and review". (once the verdict is green; it sets `status: review`.)

### Triggered parts — read the section only when its trigger fires

`ref_section` with `phase-6-conditional` and the heading:

- A suite run with `--vm`: "A `--vm` suite run gets a tier-calibrated timeout floor and a post-kill sweep".
- More than three failures in a round, or a ruling that rests on a count, a timing or a probe: "Past three failures, build the case files; a ruling rests on a measurement".
- A round with corrections to send (rows 1-3): "Correction rounds: carry the rulings, one workflow call, resume or re-spawn".
- A ruling of row 5 (upstream) or row 6 (intermittent), the proofs the table calls below: "Rows 5 and 6: the proof and the mechanism".
- A ruling of row 4 (harness noise): "Row 4: land your fix first, and the boundary is mechanical".
- A ruling of row 3 (ambiguous contract): "Row 3 is a lesson, not just a count".

**Checkpoint after each arbitration round.** A round ends when its rulings are
written, its re-spawns have returned and been verified, and the round's result
on the new head is in `## Build log` (the runner's verdict where one is due:
`wait_ci.py --log` or `run_tests.py --build-log` put it there; else the round
check's `GATES:` line). Then call `phase_checkpoint` with
`Phase 6 — round <n>`, `dossier`, the round's `ARBITRATION:` lines as `log`, the round's owner
note as `note`, and the hand-off: the head SHA, the verdict counts, every
ruling so far with its site (the repeat-fingerprint needs them), the rounds
spent against the budget, and what the next round runs. The next round reads
its failures from the runner, not from the last round's transcript.

**Budget: 3 arbitration rounds.**
After the third, when one more correction round is your recommendation, take
it once without asking and log `BUDGET-EXTENDED: <why>` in `## Build log`; if
that round fails too, stop and put the failures and your rulings to the owner
as one question (`--kind uncertainty`). Most budget exhaustion is one repeated
ambiguity or a criterion this machine cannot observe; the owner names the
substitute.

**Repeat-fingerprint — the early stop one round before the budget.** Track
the site of every arbitration: the contract member and the test file. When
the same member or the same test file is arbitrated a **second** time — even
with a different symptom — stop and take it to the owner there as one question (`--kind uncertainty`), one round
before the budget. Distinct failures across rounds are healthy convergence;
the same site twice means something is stuck — a promise that cannot be made
observable, a criterion this machine cannot check — which is a `/plan`
question wearing an arbitration costume.

Detail: `ref_section` with `phase-6-conditional` and the heading "Mutation check: default on, scale it honestly". (the moment the suite first goes green.)

**Each local or VM round in one call.** When the round's tests run locally or in a VM (under `every_round`: not `ci`), run it through `test_round.py`, from the build worktree X (`<ID>` is the bare dossier ID, e.g. `W-014`; `<N>` the round number): `python3 "${PLUGIN_ROOT}/scripts/test_round.py" --dossier <ID> --worktree <X> --round <N> [--gates <gates file> --affected-since <sha of the last round's head>] [--run-tests-arg=<run_tests.py flag> ...] --log <live dossier> -- <the round's test command>` (under `tests.full_suite: once` the focused command of "Which tests run"; the gates step is then the round check and no `SUITE:` line is written); a VM round passes `run_tests.py`'s VM flag through `--run-tests-arg`, its value joined with `=`. It runs the gates and the tests once (through `run_gates.py` and `run_tests.py`; under `every_round` the `SUITE:` line lands in the build log), and prints per-failure evidence: file, package, kind hint, first line, and whether the same file failed in an earlier round (the repeat-fingerprint above). It never rules: arbitrating each failure stays yours. Exit 0 green, 1 failures (evidence printed), 2 a surprise: a suite that exits non-zero with no parseable failure, or a missing flag. On 2, read its `stopped at` line and run the round by hand with `run_gates.py` and `run_tests.py` as above. Copy the command whole.

## Phase 6b — Stress test through the real entry points

**Optional, behind `features.stress_test` (default `false`).** When the switch
is off, log `STRESS: skipped — disabled by repo profile (features.stress_test)`
and go to Phase 7. When it is on, run this step once: after the verdict is
green and the mutation check is done, before Phase 7.

The suite proves the contract at its seams. A stress test proves the change
through the entry point a user reaches: the CLI, the HTTP route, the UI flow
or the job. A direct call to a function, a helper or a mock is not a
scenario; use a query, a log or a file only to prove a durable effect.

**Design: one pass, before any run.** Read the diff from the merge-base and
write the scenario list yourself. Two to four scenarios is usual; one deep
scenario is better than three shallow ones. Take a category only when the
diff gives a reason:

- boundary inputs: empty, maximum size, malformed, unusual encoding;
- concurrency: the same action from two callers at once, ordering, idempotency;
- failure injection: a dependency down, a timeout, a partial write;
- permission edges: the wrong user, a missing role, an expired credential;
- large volumes: many records, a long history, a large payload;
- restart and replay: an interrupt mid-action, a restart, the same request again.

Each scenario has an `id`, the change it covers (`path:line`), the entry point
and why it is the strictest one available, the preconditions, test data with
a unique run name, numbered actions with the observable result each one
expects, the durable-state check, the cleanup, and `concurrent: yes|no` (shared
state says no). Write the list to `.agent-staging/stress/scenarios.md` and log
`STRESS-PLAN: <n> scenarios — <ids>`. The expected results are fixed now: a
run may adapt a selector or an identifier, never an expected result.

**Run each scenario as written.** Use local, test or sandbox state only, never
production. A scenario whose target is unclear, or whose cleanup can touch
data it did not make, is `BLOCKED`, not guessed. Start every `concurrent: yes`
scenario at the same time (one background shell command each); run the others
one after another. A concurrency or repeat action runs as written, never as
one sequential call. Clean up what the run made, and keep the evidence of a
failure.

Log one line per scenario:
`STRESS: <id> PASS|FAIL|BLOCKED — <entry point> — <command>; <output excerpt>; <path:line>`.

- `PASS` only when the run observed every expected result and no unexpected
  error. A response, an exit 0 or a file that exists is not a PASS by itself.
- `FAIL` when the observed behaviour contradicts an expected result.
- `BLOCKED` when the environment, a credential, data or authority stops the
  run. A `BLOCKED` is never counted as a `PASS`: it is a coverage gap, and the
  PR description names it.

**A `FAIL` is a failure of this phase's arbitration.** Rule it by the six-row
table, with the contract as referee: an expected result the contract does not
promise is the scenario's error (log `STRESS: <id> withdrawn — <why>`); a
broken promise is row 2, and the scenario and its evidence travel as
`FAILURES:`; a case the contract leaves open is row 3. The round counts
against the arbitration budget and the repeat-fingerprint. On the fixed head,
run the round check and the round's tests ("Which tests run"), then run each
failed scenario once more. Then call `phase_checkpoint` with `Phase 6b — stress test`, the
`STRESS:` lines as `log`, and `NEXT: Phase 7`.
