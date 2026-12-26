<!-- /work-on, Phase 6, triggered parts. phase-6.md names each trigger; read the
     one section with ref_section, never the whole file. -->

# /work-on Phase 6 — triggered parts

Parts of Phase 6 that apply only when their case arises. `phase-6.md` names each trigger.

### A `--vm` suite run gets a tier-calibrated timeout floor and a post-kill sweep

**A `--vm` suite run gets a tier-calibrated timeout floor and a post-kill
sweep.** `run_tests.py --vm` tears the remote runner down on host-side exit;
that is the first line of defence, not the only one. Set the timeout from the
tier, never the default: a `--stack` tier that has once taken more than 2h gets
at least 3h plus margin. After any kill or timeout, and before any re-run,
sweep the VM: look for a living runner process, the lease `.holder` sidecar,
and the suite-window flock. Kill the runner, remove the stale `.holder`, and
release the flock (or wait for its owner) before starting again. A resumed run
never starts a suite into a window another runner still holds.

### Past three failures, build the case files; a ruling rests on a measurement

**Past three failures, build the case files before you rule on any of them.**
One fixed-field case file per failure, written into `## Build log`: the
failing assertion verbatim, the implementation region, the governing contract
promise verbatim, the output tail, an `INSIDE-ASSERTION` yes/no (yes: the
output shows an evaluated assertion; no: harness noise fired before any
assertion ran; `UNKNOWN` only when the output is silent), and a factual note.
Assembling the evidence for all of them first is what stops you ruling on
failure one with failure four's cause still unread.

**A ruling rests on a measurement only after the harness that took it was
shown to fail and shown to run.** When a ruling depends on a count, a timing
or a probe you took yourself, run the check on a known-bad input first and
watch it fail, confirm it prints one result line per case, and derive every
label it prints from the measurement rather than from the loop variable that
names a step. Prefer the repository's own verdict scripts to a throwaway
probe, and paste the negative control into the case file beside the reading.
A harness that reports a verdict per run reports a run with no result line
as its own outcome, never as a failure: it refuses the whole verdict, and it
prints what it read (a false FAIL sends the reader to debug a subject that
never ran). A run that exits 0 but stopped early is a suspected abort: read
stderr, because interpreters differ on the exit code of an abort under a
trap. Any check reporting pass or fail on the repository itself must also be
shown to pass against the real subject, in its own test suite, since a
fixture written by the same author encodes one misunderstanding twice. A
check on a generated artifact (a contract view, an extracted fixture, a
derived index) asserts the shape of what it claims, not a token naming it,
and the artifact is regenerated and re-checked when its source moves. A key
you derive from text or a path (a mutation needle, a target name, a map key
parsed from output) is proven unique against the real corpus and the
collisions counted before anything keys on it. An environment or permission
checklist is derived from the operations the code performs, read off the code,
never from the ones you remember; the real suite against the real environment
beats a hand-written probe.
The recorded failure ruled on labels that were never elapsed times, re-spawned
both sides twice, and reversed itself two rounds later; a ruling reversed
because the harness lied counts against the arbitration budget twice.

### Correction rounds: carry the rulings, one workflow call, resume or re-spawn

**One agent per package per round, carrying all its failures.** A correction
round is batched by package: every failing test of the round is ruled first,
the rulings are grouped by the work package that owns the code or the test
file, and each package gets one fix payload whose `FAILURES:` holds all of
its failures (test name, then its verbatim output, one block per test) and,
for a test author, one `CORRECTION:` listing every edit in order. A package
with no failure gets no agent. A package that fails again in the next round
is batched again the same way.

**A fix round carries its row-1 rulings to the implementers.** When you
compose a fix round, put each row-1 ruling of that round (a test ruled a test
defect) into the payload of every implementer whose owned paths that test
exercises, under `FAILURES` as a `TEST-DEFECTS:` sub-list: the test name, then
"ruled a test defect — do not change code for this test". Without it the
implementer bends the code to a test that is already wrong.

**Under Claude Code, a round of two or more corrections in rows 1–3 is one
`phase4-wave` call** with every corrected payload (`FAILURES` + `CORRECTION`
folded in, composed and linted as today; an implementer's payload carries the
`WORKTREE_DIR` it now works in). Its `args` are the round's manifest (`phase-4-conditional.md`, "Pass the
manifest"). That is a new file for every launch and every round, `p6-r<n>.txt`, holding only the payloads to spawn now. A round of one agent is a **resume** whenever the
agent's ID is known and the contract is unchanged: `SendMessage` to the test
author or the implementer with only the correction (for the implementer, the
`WORKTREE_DIR` it now works in), per `phase-4.md` ("Under Claude Code, resume
instead of re-spawn"). A re-spawned test author after the merge takes its
`CONTRACT` from the dossier's `## Contract`, never from the contract files
(they hold implementation bodies now): compose with `--dossier <live dossier>`
and `--contract-extra "<subsection heading>"` (repeatable) and no
`--contract-paths`, which pastes those `## Contract` subsections as CONTRACT and
hashes them; or `--refresh-contract` with `--dossier`, which refuses the files
route once its status is `review`. An agent spawned by a workflow has no resumable id —
not even one scavenged from its transcript directory; correct it with a full
re-spawn through the same workflow (a single one too), `FAILURES` + `CORRECTION`
folded into the payload. A row-3 contract fix changes the contract, so the
affected agents are re-spawned with the full payload and the new
`CONTRACT_HASH`.

### Rows 5 and 6: the proof and the mechanism

**Row 5 needs its proof, or it is not row 5.** Row 4 — "it's only a compile
error, it's mechanical" — has no proof obligation and tempts every failure
that feels like somebody else's fault, so row 5 carries one: check out the
pristine merge-base in a throwaway worktree, run the failing test there —
one test, locally, under either runner — and record the result. Under `ci`
the target's own run at the merge-base commit, where CI kept one (`gh run
list --branch <target> --commit <sha>`), is the same proof at no cost; read
its log whole before you cite it. Reproduces → row 5, and the `UPSTREAM:` line names the
merge-base commit and the upstream cause. Does not reproduce → the failure is
yours, routed through rows 1–4. Never rule row 5 from the shape of the error;
a target branch that moved under you breaks code in ways that look exactly
like your own defects. **For an intermittent failure one run proves
nothing**: a flaky test passes at the merge-base most of the time. Run it
there with the same `--repeat N` that showed it flip here, and rule row 5 only
when it flips there too.

**A cause in the environment (sibling-run interference, migration drift, a
stale container) is a hypothesis until the named repair turns the red green:**
apply it, re-run the red, and close the arbitration as environment only when it
passes; if it stays red, the next mechanism is investigated, and a minimal
repro against the live stack is faster than re-reading the test.

**A ruling that changes what a phase does to an input is swept across every
criterion and checklist line that names the precondition, in the same commit.**
Grep the criteria and the staged checklist for each phrase naming it and
rewrite them, stating the precondition as the derived property the code now
checks, never as a fixture shape (an author told "one unit left" builds the
case the ruling made impossible and files a red test against faithful code).
A ruling that grants one construct another's invariant names the pass class
it carries over.

**Row 6 needs a mechanism, or it is not a ruling.** An intermittent failure is
a race between two things, and a ruling names both: the interleaving or the
load condition, and where it lives. Reproduce it first with `run_tests.py
--repeat N` on the smallest reproducing test group under the relevant load;
use the whole suite when that load is necessary to reproduce it. Put the
`FLAKY name (failed X/N)` line and reproduction command in the case file. Then rule on where the race lives, **product first**:

- **In the code under test** — the contract promises an outcome and the code
  does not deliver it on every interleaving → row 2. The recorded "flaky" lock
  test failed only under full-suite load and was settled by a retry inside the
  test across five builds; the cause was a product fault — a child process
  forked by another thread inherited the lock's descriptor and held the lock.
- **In the contract** — it is silent about concurrency, ordering or when an
  effect becomes visible, and the test and the code read that silence
  differently → row 3, and the lesson names the missing promise.
- **In the test** — it sleeps to wait for something, asserts a wall-clock bound
  under one second, shares a resource, a name or global state with another
  test, depends on test order, uses unseeded randomness, or reads before the
  signal that ends the background work → row 1. The author's correction names
  the mechanism and the deterministic form (join, await, poll with a deadline,
  an own resource, a seed); `STANDARDS` rule `TCG 4001` is the citation.

A fix is proven by the same repeat: the test that failed `X/N` passes `N/N` at
a count no smaller than the one that showed it. **Never accept a fix that only
hides the race**: a retry loop in the test, a longer sleep, a bound raised to
absorb the slowness that was observed (raising a sub-second bound to one second
is the rule, not a workaround), an ignored or skipped test, or a CI rerun until
green. When a round ends with no mechanism found, take the case file to the
owner as one question (`--kind uncertainty`); "flaky" is not a ruling.

### Row 4: land your fix first, and the boundary is mechanical

**Land your own row-4 fix before any fix agent enters `X`.** A `MODE: fix`
payload that carves out an uncommitted file of yours while also naming a
formatter conflicts with itself: `cargo fmt --all` reformats the carved-out
file, and the agent must pick which instruction to disobey — the recorded
agent chose well and said so; a quieter one reformats your work, and you find
out when your own diff is dirty for a reason you cannot place. Commit the
harness fix first, so no carve-out is needed; where one is unavoidable, the
payload says which instruction wins, and the formatter is scoped to
`OWNED_PATHS` in every case (`references/payloads/implementer.md`).

Row 4 covers shared support and configuration only; a fault of the test file itself goes to its author (`phase-6.md`).

**Row 4's boundary is mechanical, not a judgement call.** The fuzzy edge of
"harness noise" is where silent test-editing hides, so settle it with
`scripts/check_harness_edit.py`: before you class a failure as row 4 and fix
it yourself, capture the fix as a diff and run
`check_harness_edit.py --diff ORIG MOD` (or `--patch` over the patch).
Exit 0: only harness lines —
imports, module setup, fixtures, collection wiring — and row 4 stands. Exit
1: an assertion-bearing line, so the failure belongs to rows 1–3 however
noise-like it looked, which means a re-spawn, never your own edit. Exit 2:
the check could not read the change, or a changed binding is read by an
assertion it cannot place — rule conservatively (rows 1–3). The
`INSIDE-ASSERTION` field on each case file asks the same question from the
output side; **when the two disagree, the conservative ruling is mandatory** —
rows 1–3, a re-spawn, never your own edit — and you read the test and the
output before you record it. **A hoisted expected value is assertion-bearing
whatever the checker returns**: `let embedded = (1..=14).collect();` one line
above `assert_eq!(applied, embedded)` is the assertion's value, and changing
the `14` rewrites what the test demands. The checker flags a changed binding
an assertion in the same function reads (exit 1) and one read elsewhere in
the file (exit 2); the rule stands where it misses. Row 5 narrows this check
rather than escaping it: an upstream failure
is still fixed by you, so the same `check_harness_edit.py` gate decides what
your fix may touch. Row 5 changes who *caused* the failure, never who may
edit an assertion.

### Row 3 is a lesson, not just a count

**Row 3 is a lesson, not just a count.** When the contract was ambiguous, record
*what kind* of ambiguity it was — the promise you failed to make observable, and
the sentence that would have prevented the failure. The lesson is a git
trailer on the commit that fixes the contract, not a build-log line:

```
Fix flush() contract: name the return value

Failure: test asserted flush() returns the count; implementation returned None.
Ambiguity: the docstring said "drains the queue" and never named a return value.
Lesson: a method with a return type states what the value MEANS, not just that
one exists.
```

When the site is a member that delegates to a third-party library (an OIDC client, a parser, an SDK), re-read the library at the lockfile's version (its source, not its README) before you rewrite the sentence, and put the evidence on the line as `lib=<path>:<line>@<version>`. A repeat of the same site without it goes to the owner. `validate_pipeline.py` warns on a `lib=` that is not `<path>:<line>@<version>`.

Name the member on the row-3 line as `site=<path>::<member>`, the same key the
reviewer's `SETTLE-MAP:` and your `AMBIGUITY-SETTLED site=` lines use.
Match them by hand: a row 3 whose site was settled earlier is "ruled
wrong" (the reviewer flagged it and the reading chosen failed), one whose site
never was is a "reviewer miss". Report row 3 and row 1a as the contract-quality
health signal; row 1h goes to the test-author payload backlog.

`validate_pipeline.py` counts the row-3 `ARBITRATION` lines in the build log
and refuses the dossier when fewer commits after the contract commit, touching a
contract file, carry a `Lesson:` trailer. Implementer bodies and row-1/2 fixes
need no trailer. Write the ruling itself as a decision record too
(`build_records.py decision add <ID> --decision ... --alternatives ... --why ...
--evidence ... --phase 6 --log <dossier>`, which appends a `DECISION` line);
the `ARBITRATION:` line naming row 3 still goes in the round's checkpoint `log`.

That lesson is **not ADR material** — an ADR records a decision about the code,
and this is a decision about how we write contracts. Phase 8 routes it to the
right place. Two or more row-3 rulings in one run means the next `/plan` needs a
sharper contract, and `/overview-dossiers` surfaces the count as a health signal.

### Under local and stub, and the coverage check on every verdict

Under `local`: run the full `SUITE-COMMAND` recorded in Phase 2 in `X` (under
the profile's `tests.full_suite: once`, only on the final head, Phase 9 step 2;
under `every_round`, at each verdict),
through `python3 ${PLUGIN_ROOT}/scripts/run_tests.py --log <file> --build-log <live dossier>
--suite-base <baseline sha> -- <full-suite command>` (add `--vm <name> --workdir <X> --env-script <file>`
when the command itself does not manage its required VM). Under the runner, a VM
that is down or a compose service that is unhealthy is reported as the single line
`RUNNER: ENV <vm|stack|disk> <detail>`, not asked about (see runner.md). A digest
headed `STACK-ENV: skipped` (the stack's settings are behind this branch and cannot
be brought up yet) is not a red verdict and not an owner question: record the line
in the build log and the PR note, and the stub's full suite runs those tests. The same head with `fake-llm fixture` means the shared fixture was stale and could not be rebuilt safely: same handling. An implementer's
focused `TEST_COMMAND` is not a substitute. Keep the complete output and
record the candidate commit, target baseline, exact command, environment,
counts and log path as `SUITE: local on <sha>, base <sha> — <counts>; <log>` —
`--build-log` appends that line itself; never retype it.
Verify that the tested tree matches that commit and that relevant inputs did
not change during the run; otherwise the evidence cannot describe that head.
Under `stub`: the same mechanics as `ci` — sync, push, draft PR,
`wait_ci.py` — and this build's own proof stays local and focused: the stub
red-run, the new tests green, the mutation check. No full local suite runs
for a verdict; the integrated verdict is the `/stub` run of the release stub
this branch merges into. Log `SUITE: stub-deferred on <sha> — CI green, new
tests <counts>, mutation <killed>/<survived or skipped>; full suite deferred
to /stub on <stub branch>`. A service-backed new test may hold the stack
lease for one suite window for its own green run, through `run_tests.py
--vm`; that run is this build's evidence, never the integrated verdict.

Under either runner, inspect the complete log for skipped or `NOT VERIFIED`
coverage and compare executed tiers with `SUITE-COVERAGE`. An aggregator's
successful exit can include skipped required tiers. Record each omission
and reason; missing required coverage leaves the verdict incomplete. A
service-free tier's opt-outs are acceptable only when the required service
and host tiers actually ran. Every later full-suite verdict means this same
coverage-complete run on the relevant inputs. Keep a green verdict while
those inputs are unchanged; a new phase alone does not require another run.

### First, check whether the target branch has moved, and sync now

**First, check whether the target branch has moved — and if it has, sync
now.** Phase 9 syncs last, which is right for a build that finishes the same
day; a build spanning more than a day absorbs other people's merges the whole
time, and a sync deferred to Phase 9 lands them *after* the suite is green,
the review is closed and the ADRs are written — exactly when a conflict can
invalidate all three. So compare the target's tip against `baseline_commit`
— in committed mode against the `FORK:` sha, the tip `X` already carries —
here, and merge it in **before** you arbitrate anything: the tests are about
to run anyway, no review has been spent, and a conflict found here costs one
suite run where the same conflict at Phase 9 costs a suite run, a delta review
of the merge, and possibly an ADR rewrite. Phase 9 still syncs — the
target can move again; this is an early payment, not a replacement. Log it
either way — `SYNC: target unmoved at <sha>` or `SYNC: merged
<target>@<sha> mid-run, <N> conflicts`.

After a merge, test what `phase-6`, "Which tests run", names for a base merge.

### Investigate flake risk before mutation checks and review

**Investigate flake risk before mutation checks and review.** Run
`python3 ${PLUGIN_ROOT}/scripts/flake_risk.py --log <live dossier> <every test file this build
added or changed>`, which appends `FLAKE-RISK: <n> markers in <files> | none` to `## Build log`.
A marker that the repo's `.flake-risk-exempt.md` covers does not count (the
summary line ends `(<e> exempt)`): a review has already ruled on it, with the
mechanism. When the scan warns `stale exempt row`, this build changed the line
that row named. Delete the row in this build, and the scan reads the line
afresh.

The three `property-*` kinds are the unit-test author's own rules, read
mechanically. `property-unseeded` and `property-health-off` are a
test-form correction to that author with the next round, never a lens question: the
test must be fixed-seed and keep its health checks. `property-filter` is a
reason to look. Route it as a weak line only when the library's health check
or its statistics show the filter discarding most cases, or when the line's
mutant survived (the mutation check below).

The profile's `tests.flake_loop` (default `off`) decides the loop. Off: log
`FLAKE-LOOP: skipped — disabled by repo profile (tests.flake_loop)`. Under
`final_head`, run it once, on the final head (Phase 9, step 2), not here and
not after a round. When the scan reports markers, run
`python3 ${PLUGIN_ROOT}/scripts/flake_loop.py --root <X> --test-cmd '<the suite command, with {test} or {file}>' --log <live dossier> <the marked test files>`
(add `{seed}` where the runner shuffles order; `--tier stack` for stack tests;
read `--help` for the throttle and VM flags). It repeats only the tests of
files that carry a marker, 20 times, with the test process throttled, and logs
`FLAKE-LOOP: ...`. A run that dies with no per-test line is a `RUN-FAILED` whole-run failure (log kept, `WHOLE-RUN-FAILURES: n of m`), not a flaky test: run it again. A test that fails any repeat is a flaky or broken test: fix
it before review, as a row-6 arbitration to its author; it does not go to the
integration branch as a follow-up. It costs seconds to a couple of minutes for
unit tests; the stack tier is capped at 5 repeats. No marker, no run.

There is no mandatory two- or three-run whole-suite stability gate. One green
run is a suite verdict, not proof that every test is stable.

When a test flips, or a changed test's risk needs runtime investigation,
repeat the affected test or smallest reproducing group under the relevant
conditions with `run_tests.py --repeat N`. Preserve the command, conditions,
logs and outcomes. Expand to the full suite only when reproducing the risk
requires it. Log one line:

```
STABILITY: not repeated — no observed flake or runtime investigation due
STABILITY: targeted <command>, <N> runs on <sha> — <outcomes and log>; FLAKY <name> (failed X/N), ...
```

Each observed `FLAKY` test is a row-6 arbitration and counts against the
budget. An untouched test still needs the repeated row-5 proof before it is
called upstream. Keep the flake-risk markers and observed flips available to
the Phase 7 tests lens. Resolve observed flakes before treating mutant kills
as evidence.

Set `status: review` once the runner's verdict on the current relevant inputs
is green (under `tests.full_suite: once` and `local` or `stub`: the Phase 6
tests and the round check) and the flake-risk scan and any required
investigation are logged.

### Mutation check: default on, scale it honestly

**Mutation check — default on, scale it honestly.** The stub red-run proves
every test *can* fail; this check proves the suite catches *faults* — and
weak oracles are the known weakness of LLM-written tests, so skipping needs a
reason, not the other way round. Default on the **primary surface** (the
surface with the most `PROMISE_CHECKLIST` lines, or the one with branching,
concurrency, or a security or money path) **and the usage surface** every
build; skip only mechanical work, and log the reason.

**The usage surface is the one the acceptance criteria exercise most.** Run
`python3 scripts/build_records.py checklist usage <ID> --dossier <dossier>
--surface <name>=<member>,<member> ...` with one `--surface` per Phase 3
unit-author surface (every checklist member in exactly one; a member name may
hold commas, inside brackets or exactly as the checklist names it) and `--log
<dossier>`: it counts, per surface, the distinct criteria that name one of
its members, and logs `USAGE-SURFACE: <name>`. When it names the primary
surface, or `none`, the check runs on the primary surface alone; on a tie,
take the tied surface with the most checklist lines. The usage surface is
added to the primary surface, never in its place: the primary rule keeps a
rarely exercised security or money path in scope, and the usage rule puts
the mutants where the criteria say the change is used. The count is a proxy
for an operational profile (inputs weighted by how often they occur), drawn
from the criteria's text rather than measured, and Google's mutation
service, the largest recorded deployment, chooses what to mutate by changed
and covered lines, not by usage. So it widens the check, and never narrows
it.

**A surviving mutant is a finding only after you show it changes behaviour:**
the mutant and the original must differ on at least one input the contract
names. An equivalent mutant survives because there is nothing to observe;
routing it as a test gap sends an author hunting for a checklist line that
must not exist. Record the equivalence and move on. A real survivor is a
missing checklist line: ask which line should have existed.

**Every other surface gets a floor of one mutant.** A surface with checklist
lines that is neither the primary nor the usage surface would otherwise get
no mutant at all, and nothing would show whether its tests can fail on a
fault. Give it one, on its riskiest line: a named-guard line (dropped guard)
first, else a return-meaning line (wrong constant). One mutant cannot prove
a test file strong; it catches the file that asserts nothing that matters,
and tests that kill simple mutants kill almost all compound ones (Gopinath
et al.). At most **4** floor surfaces per build, the ones with the most
checklist lines; log the rest as `MUTATION: floor skipped <surfaces> — cap`,
never silently. A floor mutant is routed like any other below.

**Run it yourself, the moment the suite first goes green.** On a throwaway
branch off `X` (`<branch>-MUT`, never merged, never pushed, removed when the
table is in — mutants run locally under either suite runner, because a
mutant is not a head anyone wants CI to remember),
derive the mutants from `PROMISE_CHECKLIST` in its strong form: **one mutant
per checklist line on each chosen surface** — a return-meaning line gets a
wrong constant, an order line a swap, a named-guard line a dropped guard —
each a fault a real body could plausibly hide, never line noise a formatter
would catch, and — where a schema binds the surface — one the schema's own
constraints permit: a mutant the database rejects is killed by the
constraint, not by the test's assertion, and says nothing about the oracle.
You write the mutants; `scripts/mutation_run.py` runs them. Write the table
(JSON, one row per mutant: `id`, `surface`, `checklist`, `file`, an exact `find`
text that occurs once in the file, its `replace`, the mutated `member`, and
optionally `specs`; `--help` shows the format) and run:

    python3 ${PLUGIN_ROOT}/scripts/mutation_run.py --root . --table mutants.json \
      --test-cmd '<the repository test command with {files}>' --log <dossier> [--max N]

Never apply a mutant by hand. The script refuses a dirty tree, runs the baseline once
on the union of the specs (a red baseline exits 2 with nothing applied), applies one
mutant at a time, runs its specs, records `KILLED` or `SURVIVED`, reverts byte for
byte in a `finally` (an interrupt reverts too), proves `git status --porcelain` clean at
the end, and logs `MUTATION: <k> killed, <id> SURVIVED at <file>:<line> [surface <name>]`
per surface. A surface with more lines than one sitting is comfortable is **split across
sittings, never truncated**: `--max N` caps how many mutants this sitting applies, never how
many the surface is entitled to, and the rows it did not reach print and log as `UNREACHED`,
so run it again for them — an unproven line is exactly what this check exists to find.

**The spec column of the kill table comes from the importer graph, never from the
source file's name.** The script does it for each row: it calls the
`affected_literals.py importers` logic for the mutated file and keeps the specs that
reference the member. A function is often tested in a spec named after another file
(repository list functions tested in a screening spec); the recorded run took the spec
named after the repository file, ten mutants all survived, and the false weak-test signal
nearly sent test authors back. A row that lists `specs` none of which imports the mutated
file is refused (`REFUSED: <id> — no listed spec imports <file>`, exit 1, before any mutant
runs): fix the row. A row no spec imports (or none that names the member) is `NO-IMPORTER`:
the mutant says nothing about any test, it is never reported as a survivor, and the member
goes on the CI-only line.

Route each result:

- **`SURVIVED`** — first ask whether any reachable state distinguishes the
  mutant from the original. **None does → an equivalent mutant**: evidence
  about the code, not about the tests. Record it in `## Build log` as one
  line, `MUTANT-EQUIVALENT: <surface> <checklist member> — <mechanism>`, the
  mechanism being the proof — the constraint or invariant that makes the two
  behaviours identical (the fixed form lets equivalent mutants be counted
  across builds, to see whether the mutant rules waste runs); the recorded case dropped a `status = 'running'` conjunct under
  a check constraint tying `status` to `claimed_by` — and route nothing: a
  blind author asked to distinguish two behaviours that cannot differ
  returns `GAP:` by construction, and the round is spent. **Some state does
  → a missing or weak checklist line**: route it to the owning test author
  exactly like a `GAP:`, with the mutant and the surviving test named (a
  refused tool call on the way back follows the load-time rule: Phase 4).
  **Unclear → route it**: a wasted round beats an unexamined survivor.
- **A baseline that is not green** — the check did not run. That is exit-2
  semantics and never a pass: fix the baseline, or log why the check could
  not run.
- **Killed** — one `## Build log` line and done. On a `[property: …]`
  line, name which test killed it. A property counts as covering its line
  only when a generated input kills the line's mutant. When the only
  failing input is the line's pinned example, the property is vacuous or
  restates the body: route it to the owning author like a weak line, with the mutant
  named, so the property is strengthened or turned back into an example
  test.

**The script reverts every mutant and proves the tree clean before you leave the
branch.** Nothing ever commits there, so a clean status is the whole check; a mutant left
behind by an interrupted run silently corrupts whatever runs next, and the script exits 2
if the tree is not clean at the end (revert it by hand and say so). One `## Build log`
line either way: mutants killed and survived (per surface: primary,
usage and floor), or skipped and the reason.
