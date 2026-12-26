<!-- /work-on, Phase 2. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Approach, Contract, Work packages, Acceptance criteria, Build log -->

## Phase 2 — The base branch, and the contract as real code

### Rules that hold in this phase

- **You own the contract.** You write it, materialise it, and referee with it;
  no agent changes it. An implementer needing a different signature returns
  `CONTRACT-CHANGE:` and stops. (Phase 2, Phase 6)

- **You write the docstrings, so you read the docstring rules first** — the
  observability checklist and this repo's rules file, every run, before the
  first documentation comment. Phase 8b writes that file and Phase 2 reads
  it; a loop with no reader is a log line pretending to be a lesson.

- **A workspace-wide hook is decided at the contract commit.** Agents stop
  and report on a hook refusal; you commit on their branch with the hook
  skipped and the fixers run by hand; no payload ever names a bypass.
  (Phase 2)

### Delegation — mechanical work only, evidence never verdicts

**Delegation — mechanical work only, evidence never verdicts.** You run on the
large model; the fan-out runs on small ones. Two flash support agents carry
mechanical work off your context — `stub-materialiser` and
`blast-radius-scout` — and each returns a **guidance doc**: a pointer
(`path:line`), a verbatim quote, a neutral flag. Never a ruling, a row label,
or a spawn recommendation; a support agent that starts deciding has stopped
being auditable. `document-drafter` drafts the end-of-run documents from
decisions you already made. `scribe` writes the prose of a dossier or document
edit from the facts and rulings you hand it — never tests, docstrings or code —
and `code-scout` answers lookup chains with `path:line` rows. Neither takes a
linted payload: give `scribe` `TARGETS`, `EDITS`, `FACTS` and `STYLE`, and
`code-scout` `ROOT` and `QUESTIONS`. Three rules govern them all:

1. **Only mechanical work is delegated** — placing stubs, listing the direct
   callers of a review shard, drafting documents from decisions you already made. Every
   judgement — rulings, re-spawn triggers, contract fixes, merges, commits,
   the PR scrub check — stays with you.
2. **Investigate a flag before you act on it.** A flag is a place to read,
   not an instruction. Read windows to rule; read the whole file when in
   doubt.
3. **Gate on size, and log the decision either way.** Below a gate you do
   the work yourself — a small build stays single-model on purpose.

Residue guarantees, so the run's quality never rests on the support agents'
summaries: the primary surface's test file(s) and implementation you read
**in full**, never windowed; every support report ends with a `NOTICED:` line
(`none` allowed) that reaches `## Build log` (you log it unless a wave's result
says it was written or already there); when `NOTICED` runs
thin or your sampling stops finding anything, raise the sampling. No agent
ever talks to another — work moves only as artifacts in `X`, after you commit
or merge them.

### The gate table

Every gate below is a **size** gate: past it you may delegate, below it you do
the work yourself, and **either way you write the decision into `## Build
log`**.

| Work | Agent | Gate — delegate only past it | Below the gate |
|---|---|---|---|
| Place the contract as stubs | `materialise_stubs.py`, else `stub-materialiser` | route by the contract's **shape** first (below); `stub-materialiser` only for what the script reports as `GAP:` or has no profile for | type the stubs yourself only at **four members or fewer**, or for non-code |
| List a review shard's direct callers | `blast-radius-scout` | the shard holds **more than five files** (`review_shards.py` lists them) | run `code_callers` on the shard's changed, exported members yourself |
| Draft ADRs / the PR description | `document-drafter` | ADRs are due, or the PR description is being written | write them yourself |
| Write the unit tests of one package | `unit-test-author` | **no gate to delegate — but a package past 20 `PROMISE_CHECKLIST` lines is split before the spawn**: the harness file first, then one author per further `TEST_PATHS` file, concurrently once they share no file (`check_payload.py` refuses it) | — |
| Review the materialised contract | `contract-reviewer` | **no gate — it runs on every build** (below) | — |

This is the step everything else depends on.

1. **Make the base worktree.** `X` is the shared base that every fan-out branch
   forks from and merges back into:

   ```
   python3 ${PLUGIN_ROOT}/scripts/worktree_cmd.py add --root <main checkout> \
     --path ../<repo>-<ID> --branch <type>/<JIRA-KEY>-<slug> --start <baseline>
   ```

   It runs `git worktree add`, or the repository's own `worktree.create`
   command when its profile names one (that command can also set up a
   database, `.env.local` and ports). It prints the worktree's path: that path
   is `X`, also when the repository's command put it somewhere else. Never run
   a bare `git worktree add` for `X`.

   `fix/` for a defect, `feat/` for new behaviour, `chore/` for mechanical work.
   The branch keys off the **Jira key**, never the dossier ID; fall back to the
   dossier ID only when no ticket exists. Record `worktree` and `branch` in the
   front matter.

   **Committed mode forks from the target tip, not from `<baseline>`.** The
   dossier reached the target through its own PR, after `baseline_commit`
   was stamped, so a worktree at `<baseline>` has no dossier in it. Run
   `git fetch origin <target>` and fork from `origin/<target>` (a dossier with
   `batch: X` forks from `origin/feature/X` instead, the branch
   `stub_target.py --root <repo> --dossier <ID>` returns; if that branch lacks
   the dossier file, copy it in from `origin/<target>` and commit it); log
   `FORK: <target>@<sha>, baseline <baseline>, <N> commits behind`, then run
   the validator on `X`'s copy (`--root <X> --dossier <ID>`) — an anchor the
   target moved is a defect to fix before you write a docstring. Then write
   `status: building`, `worktree` and `branch` into `X`'s copy; it is the
   live dossier from here.

   Detail: `ref_section` with `phase-2-conditional` and the heading "Making X when stacked on a plan PR, or when the plan already committed the stubs". (when `plan-branch=` is in `$ARGUMENTS`, or the dossier has `flow: 2` with `contract_commit` set.)

   **The before capture, now.** When `## Build log` holds `PROOFS-PLAN: gui yes`,
   capture the base in `X` before the contract commit: `ref_section` with
   `phase-proofs` and the heading "Phase 2 — before: capture the base". This is
   the last moment the base is in `X`.

2. **Write the contract into real files.** You write the docstrings that every
   downstream agent builds against, so **read the contract-craft rules first** —
   every run, before you type a documentation comment:

   - `${PLUGIN_ROOT}/references/formats/dossier.md` § "The observability
     checklist" — return meaning, named errors, order, the empty case, the
     invalid case, concurrency semantics, and the unmeasurable words that are
     never promises.
   - **This repo's own rules file** (`docs/adr/RULES.md`, a rules section in
     `CLAUDE.md`, a conventions doc — there may be none yet) — the rules
     earlier runs paid for, each one bought with a row-3 arbitration or a
     `GAP:` return. **This is the read side of Phase 8b.** A repo rule
     outranks `skills/standards/engineering-standards.md`. The files the
     profile names for `orchestrator`, and the packs this change selects, are
     listed by `python3 ${PLUGIN_ROOT}/scripts/compose_payloads.py --standards-for orchestrator --root <X> --dossier <live dossier>`;
     every sub-agent gets its own layers in its payload, so the contract
     never has to restate them.
   - **Architecture tests.** Does the repo have architecture or convention
     tests that constrain the names or types you introduce (a namespace-filtered
     suite, a naming or visibility rule)? Read them before you name a public
     member, and run them before the first push: they are repository-wide gates
     (below).

   **With the plan's stubs reused (`CONTRACT-REUSED:` above)**, the files
   already hold the contract: run the build check (`BUILD_CHECK`) on `X`,
   diff the stubs against `## Contract` for any drift since the plan, and go
   on to step 3. Everything below about materialising applies only when
   nothing was reused.

   Then materialise `## Contract` in `X` as actual source: the types, the
   signatures, and the documentation comments, in the language's own
   documentation form. Bodies are stubs that fail loudly —
   `raise NotImplementedError`, `unimplemented!()`,
   `throw new NotImplementedException()` — and nothing else; `todo!()` reads
   as unfinished work, so the failing-loud marker is the default unless this
   repo's rules file names another.

   Detail: `ref_section` with `phase-2-conditional` and the heading "A new test file's runner registration is contract wiring you own". (when the contract creates a test file the target's gates require to be registered; log `RUNNER-REG:` either way.)

   **Restate a borrowed rule in place; never cite it by name only.** A
   documentation comment that says a member follows a rule defined elsewhere
   (a rule of an earlier change, an ADR, "the edit-required rule of X") also
   states that rule's observable clauses in the comment: which calls, how many
   times, in what order relative to status writes and events. A blind test
   author and an implementer cannot read the earlier dossier, so a by-name
   reference gets the call left out. The contract reviewer reports a member
   documented by reference only as an `AMBIGUITY`.

   **A composed value cites its parser.** A composed value is a value that one
   member produces and another component parses (a minted identifier, a cron
   expression, a decimal text, a slug). The documentation comment of the member
   cites that parser by `path:line`. It carries one literal that the parser
   accepts and one literal that the parser refuses. For a dependency, cite the
   parser at the locked version. For a parser that this change writes, cite its
   stub. "Unique", "short" or "a standard cron" are not a form. A test from the
   same contract agrees with a wrong form, so only a real server refuses it.

   **Never cite an `(inferred)` comment as the contract.** A comment that
   starts with `(inferred)` is a guess about the code. A member the contract
   relies on needs an authored comment: write it here, and it replaces the
   marker. The stub materialiser keeps any marker you leave byte-identical.

   **Carry the definitions.** Every term `### Definitions` (under `## Contract`)
   defines goes into the documentation of each type or member that uses it: a
   blind author and the contract reviewer read the stubs alone. A term meant
   for the dossier only is logged `DOSSIER-ONLY-TERMS: <term>, <term>`.
   `--pre-fanout` refuses a term found in no owned stub file.

   **Write a constant that the documentation describes by content at its
   final value.** A `const` or `static` whose doc comment names its members (a
   list of check names, a column list, a table of codes) holds that value in
   the contract commit, never a placeholder (`&[]`, `""`, `0`): no package owns
   the constant, so no implementer will fill it, and a blind test author who
   reads the empty stub and the doc together finds them in conflict and
   returns `GAP:`. `--pre-fanout` warns on such a constant.

   **Every stub body has an owner.** Each placeholder body that the contract
   writes must sit in a file that some package owns (a shared error type, a
   code map and a seed are the usual misses). Add the file to a package now;
   Phase 3 refuses a body whose file nobody owns. The package text does not
   list its members: `verify_return.py` counts the placeholder bodies that an
   implementer leaves in its owned files (`STUBS_LEFT`) and flags the return.

   **Every changed file's byte-identity pins have an owner (#736).** A file a
   package changes may sit in a checksum manifest (`SHA256SUMS`, `*.sha256`,
   `checksums*`), have a tracked copy with the same bytes, or be named in a
   test that asserts two files are identical. `/plan` lists these pins
   (`plan_flow.py pins`); give each one to the package that edits the file, so
   the copy and its hash change in the same package. Phase 3 refuses a pin no
   package owns. A pin that stays valid is logged `PIN-OK: <pin path> — <why>`.

   **A measured pin is never planned (#774).** A size, token, byte or query
   budget that a test pins is a measured value. Assign the budget spec to the
   work package that changes the measured artifact (its owned paths), and write
   the value as `measure at merge`: never a guessed number in a contract, a
   work-package row or a payload. The package's return sets the value from a
   measurement of the merged code. An author never treats the pin as a `GAP:`.
   `check_payload.py` warns on a numeric budget beside a `*budget*` spec.

3. **Refine the contract AND the packages while you write.** Materialising a
   contract exposes what a text section hides: a missing type, an unstated
   error, a return value that cannot express the promise, or a file that turns
   out to belong to a different package than `/plan` guessed. Fix both sections
   now — in the files and in the dossier — and note the change in
   `## Build log`. Land the files' revision in the dossier with
   `dossier_edit.py sync-contract <dossier> --root X`: it rebuilds each
   `### <path>` block of `## Contract` from that file and fails, member by
   member, on any block that is missing or truncated against the file. A block
   keeps the members it names, plus the file's members added or changed since
   `baseline_commit` and those the dossier's work packages, criteria, approach
   or checklist mention in backticks; the rest of the file stays out. Name an
   unchanged member in its block when a blind author needs it. A Rust block
   keeps its module docs (`//!`), item-level macro invocations and free `//`
   comments; a block of a file that is not source (SQL, TOML) is left as
   written, or copied in when its heading says "the file verbatim". Nothing is
   saved, demoted or restored around a sync. Never hand-copy a block.

   **Probe a dependency's failure-path promise before the commit.** A doc
   comment that states which error a third-party call returns, its text or
   class, or when it arrives needs a `PROBE: <command> -> <observed output>
   (<package>@<locked version>)` line beside its source citation, from a test or
   scratch binary built with the lockfile. One that `/plan` left marked
   `(unproven)` gets its probe now; if the output differs from the promise,
   change the promise (`CONTRACT-CHANGE` at this phase costs nothing). A
   contract that still carries `(unproven)` at the commit is not committed: the
   fan-out would hand a test author a promise the dependency may override
   (`check_payload.py` refuses that payload). Also check, per exported member,
   that a non-test module imports it, and per `KEPT:` line that it cites the
   base body (`references/plan/phase-4.md`, `## Contract`).

   Detail: `ref_section` with `phase-2-conditional` and the heading "A stub that extends a base class outside the contract inherits that base's decisions". (when a stub overrides a hook of a template method.)

   **Check what the contract names against the manifests.** The package that
   will implement it must reach every type it names from its own declared
   dependencies (a stub body names no dependency, so a green check over stubs
   proves nothing); for every type whose shape the contract changes, find each
   package whose tests construct it and check that package's test
   dependencies too, since a struct without a default is built field by field
   wherever it is used.

   **Re-check the `Depends on` column specifically.** `/plan` wrote it against
   a prose contract, where package B genuinely needed package A's types to
   exist. Once you materialise the contract they DO exist, as stubs that
   compile — so a dependency survives only when one package cannot be
   **written** without another's implementation, which is rare. A serial chain
   inherited from the prose costs one full agent round trip per link and buys
   nothing.

   Detail: `ref_section` with `phase-2-conditional` and the heading "A shape change compiles every library at the contract commit". (when `## Contract` changes a type other code builds or matches on.)

   **This is the last cheap moment to change either.** `## Contract` and
   `## Work packages` **freeze** when Phase 4 spawns anything: after that a
   contract change costs a re-spawn of every agent that read it, and a package
   change means a merge already went wrong. A revision the plan reviewer would
   have judged differently — a new type, a changed signature, a repartitioned
   package table — is ruled before you spawn: a contract you rewrote
   here has been reviewed by nobody. Never ask the owner to approve the
   revisions as a batch. A revision with a recommended reading and a low
   impact (it changes no behaviour the dossier promises and no public
   contract another dossier depends on) is taken: write it into the dossier,
   log `PROVISIONAL-RULING: <what>, <why>, <how to reverse>` in `## Build
   log`, and list it under "Rulings to review" in the PR description. A
   high-impact or product-level revision goes to the owner as one question
   (`--kind design` or `--kind product`), under the ask policy
   (`references/owner-questions.md`, "The ask policy").

   **Lint the stubs' documentation comments, then sweep the tests the contract
   breaks — both before the commit, both scripts, no agent.**

   - `python3 ${PLUGIN_ROOT}/scripts/lint_stub_docs.py --root X --paths <the
     contract files, comma list>` reads the stubs alone and lists the words a
     blind reader resolves two ways (rounds with no mode, equal on a record
     holding a list, blank, sorted with no key, exactly/only, discarded,
     coalesces), an error variant no comment names, a rule cited by name with
     no quoted clause, and an `(inferred)` marker. **Fix the comment, or
     accept the finding knowingly, before `contract-reviewer` is spawned**
     (Phase 3): the reviewer then spends its budget on readings a script
     cannot find. Log `DOC-LINT: <N> finding(s), <M> fixed`. The script also
     lists a member that returns a string or an id, names a composed value and
     cites no parser. It reads words and one signature. It misses a value in a
     record or a list, and a member with no return type. The contract reviewer
     stays the check of record.
   - `python3 ${PLUGIN_ROOT}/scripts/affected_literals.py --root X --dossier
     <dossier> [--literal <count or constant the diff cannot show> ...]` lists
     every pre-existing test that spells a literal the contract changes
     (column, key or kind list, count, hoisted expectation) with its owning
     package. Paste its `AFFECTED_TESTS:` block into `## Build log`. A test
     with `owner: UNOWNED` (exit 1) is added to the owned paths of the package
     that changes the behaviour (or to a package of its own) before the
     commit, so its fix lands in the first fan-out and not as a row-3
     arbitration after it. Never hand a blind author an affected test's old
     literal; the owning implementer package updates it.
   - **Factory-mocked specs of changed imports are a required CENSUS row
     kind.** For each module whose imports the contract changes (it now calls
     a member, or a module, it did not call before), list every existing spec
     that replaces that dependency with a factory mock and does not name the
     new member: `vi.mock(path, () => ({...}))`, `jest.mock` with a factory,
     `mock.patch` with `spec`. Such a spec fails with `<member> is not a
     function` before any assertion, and Phase 6 would arbitrate it as
     test-wrong. Run `python3 ${PLUGIN_ROOT}/scripts/affected_literals.py
     factory-mocks --root X --module <path of the dependency> --member <new
     member> [--member ...]` once per changed dependency. Record each
     `FACTORY_MOCK:` row as a `CENSUS:` row assigned to a package or to a
     correction author of the same wave (exit 1 means rows exist).
     correction author of the same wave (exit 1 means rows exist).
   - **Census the whole-value assertions on a type the contract widens
     (#858).** When the contract adds a member to an existing returned type
     (a field on a union variant, a key on a result object), run
     `python3 ${PLUGIN_ROOT}/scripts/whole_value_census.py --root X --member
     <producer> [--member ...]` with the producers that return it. Each
     `CENSUS:` row is a pre-existing test asserting the value whole
     (`toEqual`, `toStrictEqual`, an inline snapshot, `assert_eq!`); give each
     to a test author or a correction before the fan-out. A `SAME-TEST` row
     marks a test with several such assertions: the runner stops at the first
     failure, so a correction built from the failing line misses the rest.
   - **Read the repository's input-shape rules before any ruling that makes an
     input optional (#868).** A contract input is never relaxed to optional
     (`?`, a parse or argument default) to skip a caller census: the census of
     callers is done instead. A `PROVISIONAL-RULING:` that makes a required
     input optional cites the repository rule that allows it (AGENTS.md, the
     profile's `knowledge`: for example "only library inputs may be optional")
     on the same line; without that citation it is refused, and the callers
     and specs are updated. A default that fails open (an absent gate input
     treated as "nothing to check") is never the safe way out.

4. **Commit it on `X`.** Prefix with the Jira key. Every fan-out branch forks
   from this commit, so the contract is the one thing all of them share. In
   committed mode the dossier is in this commit too — `status: building`, the
   revised sections, and their build-log lines. In local mode commit through
   `gate_commit.py --root X --paths <contract files> -m MESSAGE --forbid-id
   <dossier id>`: the id is local, and a contract commit that carries it in
   its message or its text is refused with the file named, before any
   fan-out branch forks from it (removing it later rewrites every commit on
   top). Add `--contract` for the contract commit: it refuses a gates file whose only compile gate is
   one package (`cargo check -p X`, one csproj), because every fork's base must compile the whole workspace (LRN-0032).

   Detail: `ref_section` with `phase-2-conditional` and the heading "Read the repository's commit hooks before the contract commit, and decide the hook policy". (every run records `hooks=none` or `hooks=<hook> — <policy>` before the fan-out (`--pre-fanout` refuses without it) and `contract_commit=$(git rev-parse HEAD)` right after the contract commit; read it when the repository has commit hooks.)

   Kanban: a dossier with `delivery: kanban` takes `SUITE-RUNNER: ci` on base `<kanban target>` (`branches.py get kanban-target`; `development` without a profile), no stub or stack run; read `ref_section` `phase-2-conditional`, heading "Kanban delivery", instead of choosing below.

   **Decide the suite runner by coverage, beside the hook policy.** Inspect
   the target's repository instructions, full-suite entry point and CI
   commands. Check the feature axes, service and host requirements, and
   explicit skips; the presence of a workflow alone establishes nothing.
   Choose **CI** only when its run covers the required integrated suite.
   Push and open the draft PR at Phase 6 with the authorization taken at the
   gates. Choose **local** when repository policy requires it, CI covers only
   part of the suite, CI is absent, or the user constrains its minutes.
    Keep partial CI gates running, but take the integrated verdict from the
    full local command. For example, a repository whose CI opts out of
    services can require its local full command with `--stack` instead.
    Choose **stub** when the repository defers its integrated verdict to a
    weekly release stub: the pull request then merges into the accepting
    stub. Take it from `python3 ${PLUGIN_ROOT}/scripts/stub_target.py --root
    <repo> --dossier <ID>`. A dossier with `batch: X` (profile pattern
    `feature/<name>`) gets `feature/X` alone: the script uses `origin/feature/X`
    when it exists, else cuts it from `origin/<target>` and pushes it (the same
    call twice is safe). Another batch's branch is never taken, and another
    batch's integration never makes this build wait; exit 3 applies to
    `feature/X` only. A profile with `delivery.stub.unbatched: "own"` gives a dossier without
    `batch:` a batch of its own, named after its file (`W-001-some-slug.md` is `some-slug`,
    `feature/some-slug`): the same rules, `stub_target.py` reads it through `branches.dossier_batch`.
    With `delivery.flows.branched_work: true` a named batch whose stub PR is open is joined, not waited for: the script
    prints that branch (and a note on stderr), the PR goes into it, and the stub PR grows; a dossier stacked on a done
    blocker gets the blocker's branch instead (`stack: <branch>`, see phase 0). A newest PR that is CLOSED means the batch
    branch is closed: the next branch is cut, as after a merge.
    Otherwise, without `batch:` the rule is: the newest `stub/<date>` with no pull request into
    `development`, or a new one it cuts from `origin/development`, but only
    when no stub is being integrated. Exit 3 (`wait <stub>`) means that stub's
    pull request into development is open: a new stub must start with its
    batch, so it is cut only once that one has merged. This is a breakpoint:
    under the runner end the turn with `RUNNER: WAITING stub` (the runner
    waits without tokens and sends `STUB READY: <branch>`); in a terminal run
    `stub_target.py --wait`, or stop and tell the user. Never cut a stub by
    hand. The worktree forks
    from the accepting stub, and `/stub` proves the whole batch later with
    one full run. This build owes green CI on its pull request, the new
    tests and the mutation check. A service-backed new test may hold the
    stack lease for one suite window when its criterion demands runtime
    proof; log the window in the build log. A dossier run never rebuilds,
    restarts or `up`s a shared stack service (the fake-llm fixture included)
    from its worktree: that binds the shared compose project to a path that
    vanishes and breaks every other run. A stale fixture is the runner's: tests
    run through `run_tests.py --vm` rebuild it from the persistent checkout when
    safe, else skip the DB-backed tests under `STACK-ENV: skipped` (runner.md,
    "A stale shared fixture"). Never an owner question.
    A bring-up that a foreign or leftover compose project refuses
    (`foreign_project_state owner=...`, `suite_window_active holder=...`) is
    reported as `RUNNER: ENV stack <the refusal line>`; never tear down, bring
    up or restart that project yourself and never ask the owner. The runner
    tears a provably dead leftover down and answers `repaired`, or answers to
    skip the live stack tests under `STACK-ENV: skipped — ...` and leave those
    criteria to the /stub full suite (runner.md, "A leftover compose project").

   **The profile's `tests.full_suite` (default `once`) runs the full suite one
   time per build.** `ci`: CI's run on the pushed head, no local full run.
   `stub`: the `/stub` run. `local`: one run on the final head (Phase 9, step
   2). So a repository whose CI runs the suite on every push takes `ci`, and a
   PR into a stub or feature branch (`delivery.stub`) that `/stub` verifies
   with a suite takes `stub`, not `local`.

   Record the exact full-suite command separately from implementers' focused
   `TEST_COMMAND`s, plus its required coverage, before the fan-out.
   `validate_pipeline.py --pre-fanout` requires the runner line:

   ```
   SUITE-RUNNER: ci — <workflow file>, <trigger>, required coverage; push and draft PR: yes
   SUITE-RUNNER: local — <reason CI cannot supply the required verdict>
   SUITE-RUNNER: stub — <policy source>; target <stub branch>; integrated verdict deferred to the /stub run; push and draft PR: yes
   SUITE-COMMAND: <exact full-suite command, working directory and VM/env options>
   SUITE-COVERAGE: <required feature, service and host axes; expected opt-outs and where they are covered>
   ```

   A repository with no test suite records `SUITE-COMMAND: none — <why>`: a
   `local` build then owes no full-suite line when no gate runs tests.

   Run one full suite for a verdict on an integrated candidate (under
   `tests.full_suite: every_round`, one per head that needs a verdict). Reuse that
   verdict until relevant code, tests, dependencies, deployment inputs or a
   target merge change; do not repeat the suite just to enter another phase.
   Focused implementation checks, the stub red-run, mutant runs, merge-base
   proofs and targeted flake investigations still run locally. They do not
   replace the full-suite verdict.

   **Record the gate list from the same read of CI.** One gate per feature
   axis a CI job compiles (`cargo check --workspace --all-targets --locked`,
   and once more per `--features` set a job uses) plus every doc and lint gate
   CI runs (`cargo doc` under its `RUSTDOCFLAGS`, clippy, fmt) — never the
   repo's local aggregator alone, which covers fewer. Generate them with
   `run_gates.py --from-workflow <workflow files>` (it lists every skipped step;
   a `uses:` step that checks the source is a gate too, `crate-ci/typos` becomes
   `typos .`, and an unknown non-setup action is listed `# skipped:` by name —
   commits made with `LEFTHOOK=0` skip the repo's hooks, so the gate list is the
   only local cover of a hook check; `run_gates.py <file> --ci-coverage <workflow files>`
   lists every CI quality gate the file lacks as `CI-GAP:`, exit 5),
   or write them by hand in `run_gates.py`'s format to `.discovery/analysis/gates-<ID>.txt`, run
   `python3 ${PLUGIN_ROOT}/scripts/run_gates.py <file> --root <X> --compile-lint-only`
   before the contract commit (stubs fail loudly, so only compile and lint can
   be judged there; the other gates print `skipped`), and log one line; `--pre-fanout` refuses without it (the
   failure lines it prints are the parsed first errors with `file:line`; open the
   gate's log only when the last line says `truncated`):

   ```
   GATES: <gates file> — <N> gates; axes: <default, fault-inject, ...>
   GATES: none — <why CI builds nothing to gate>
   ```

   Do not print the gates file back to check it. `run_gates.py <file> --list` shows the parsed gates.
   A failed gate prints its first error lines and the path of its log last; open the log only when those lines do not show the cause.

   The list is fixed for the branch; the mode is not. No run of `/work-on` runs
   the whole list at the start or at the push. The contract commit runs
   `--compile-lint-only`. After each wave, fix or review round the orchestrator
   runs the ROUND CHECK, `--round --affected-since <sha of the last round's
   head>` (`--round-tests NAME,...` names the new or affected test gates): the
   compile, lint, format and `check` gates, the gates a changed path touches, and
   those tests. Under `tests.round_scope: affected` (default) a gate with no
   `[paths:]` that is a test gate or holds a test command is held back from every
   round, a scoped one too (`pytest tests/a.py`, `cargo test -p x`), unless
   named. Write lint and tests as two gates, not `cargo clippy && cargo test`,
   or the lint is held back with them. Mark an umbrella script that runs tests
   (`pnpm check:ci`) `[kind: test]`, or it runs every round. The final head gets the same check over the whole change,
   `--affected-since <baseline_commit>` (Phase 9, step 2): the PR gate reads
   the line that run logs and refuses a pull request without a green one. Every other gate prints `skipped: not part of the round check`;
   a gate already green on the same inputs prints `REUSED`. Mark a cheap checker
   script ` [kind: check]` when you write the list, so the round check runs it:
   a docs, schema or dossier checker; a checker of a document derived from
   source lines (an architecture process view, an inventory table keyed to
   `file:line`); and a checker of a path-keyed choke point. A `check` gate
   reuses a result only on an identical tree, whatever its `[paths:]` say,
   because a line shift in any file can make its document stale.
   `--from-workflow` writes that mark for a repository script whose file name
   says check, verify, validate, guard or lint, or that gets `--check` or
   `--verify`. Mark each other checker yourself. A script gate of unknown
   kind runs in each round check, because it can be a checker that nobody
   marked, and the round check prints a `NOTE` for it: write its kind, so
   that the round check skips it when it is not a checker. A gate with no
   `[kind:]` that runs no well-known tool also reuses a result only on an
   identical tree. A self-test
   or script gate runs in the round only when its own files changed, so give it
   ` [paths: glob,glob]`.
   Under the profile's `contract_docs: strip_before_push`, every gate run
   before the strip skips the lint gates, because the contract's doc comments
   are in the tree (`CONTRACT-DOCS: present`, `SKIP <gate> — deferred`). Lint
   runs on the stripped tree: the round check after the strip before the
   first push (Phase 6), and CI.
   **A gate deferred for the strip names when it comes back (#836).** A gate
   that cannot pass while the contract's doc comments exist, and is not a lint
   gate the script already recognises (a docs checker, a repository rule suite),
   carries ` [deferred: strip]` in the gates file. The lines above say what runs
   when: it is skipped while the tree holds contract docs, and once the strip has
   run it joins every round check, whatever its kind or paths: the round check
   before the first push (Phase 6) and after every fix round (Phase 7).
   **An autofix line (#859).** A gates file with a format gate carries one line
   `autofix: <command> {files}`: it holds the repository's formatter in write
   mode, not a linter's fix mode, and skips file types it does not know
   (`pnpm exec prettier --write --ignore-unknown {files}`). `--from-workflow`
   does not write it: add it, unless the profile's `gates.autofix` names the
   command. `gate_commit.py` (`--gates`, or `--autofix <gates file>`, which runs
   no gate) applies it to the files of the commit, `merge_packages.py` to the
   files a merge brought in, and `run_gates.py --round --affected-since` to the
   changed test files. Do not run the formatter by hand.
   **Repository-wide checks are gates whatever the work packages touch.** Read
   every CI job, not only the touched projects' builds and tests: an
   architecture or convention suite, a repository-wide infra plan or validate
   (`terraform plan`) stays in the list even when no package touches its
   project, and a namespace-filtered architecture suite is named in the `GATES:`
   line. `--from-workflow` keeps them and prints `# repo-wide:` lines; a step you
   leave out (`--skip-step`) is logged with why.
   Set ` [lock: GROUP]` on every gate whose command runs in a shared tool
   directory (`terraform init` or any gate in one `.terraform`, a fixture or
   image stage directory two test gates write): gates of one group run one at a
   time, every other gate stays parallel, so never fall back to `--jobs 1` for
   the whole list.
   Annotate a gate ` [paths: glob,glob]` when its command is not one plain tool
   (`cargo`, `ruff`, `mypy`, `tsc`, `eslint`, `go` ... are inferred; a script or
   `make` target is path-unknown and never part of a round check).

   Detail: `ref_section` with `phase-2-conditional` and the heading "The repository's PATH needs on a gates run". (when the repository's toolchain is not on a non-interactive shell's PATH, a gate exits 127, or the gate list is too long for one tool call.)

You write this yourself. Do not delegate it: the contract is what you will
referee with in Phase 6, and a contract you did not write is one you cannot
referee with.

The contract stays yours; the transcription need not. Pick the route by the
contract's **shape first, size second**; `self` means only "small":

- **Signature-only code, new files** (C# or Rust: `;`-terminated signatures
  with documentation comments): run
  `python3 ${PLUGIN_ROOT}/scripts/materialise_stubs.py --root X
  --contract-paths <the contract files> --owned <stub targets> --check
  [--definitions-from <live dossier>] [--build-check '<compile>']`. It copies
  every contract line byte-for-byte, gives each member that needs one the
  repo's placeholder body (`<root>/.agentic/stubs.json`, or `--placeholder` and
  `--hold-line`), places `### Definitions` terms (refusing one in no contract
  byte), and runs the mechanical diff itself, at any size. A 53 KB contract is
  as cheap as a 5 KB one.
- **The contract edits existing members** (changes a signature or a
  documentation comment, adds a member to an existing type): the same command.
  When the target file exists it is edited in place: the contract's docs and
  signature replace the member's, an existing body stays, a missing member is
  appended in its container with the placeholder.
- **A member the script reports as `GAP:`** (exit 3), or code it has no
  profile for: spawn `stub-materialiser` (payload in
  `references/payloads/stub-materialiser.md`) for those members only, to place
  them verbatim as compiling stubs in `X` while you refine the packages.
- **Not typed code** (shell, SQL, config, docs): type it yourself.
- **Stubs `/plan` already materialised**: type nothing; verify them.
- **Four members or fewer** and no script route fits: type the stubs yourself.
  A contract revision in a later phase that touches a few members takes the
  script route too; it is the same command.

On every route the closing step is the same call, before the contract commit:

```
python3 ${PLUGIN_ROOT}/scripts/materialise_stubs.py --verify --root X
  --contract-paths <the contract files> --owned <stub targets>
  [--definitions-from <live dossier>] [--build-check '<compile>']
```

It writes nothing and prints one result line each for the signature and
documentation-comment diff, the `### Definitions` check and the build check
(exit 1 on any failure). Hand-typing skips exactly these checks, and a
`### Definitions` term that reaches no stub and a contract commit that does not
build lint-clean are the defects that recur. Each contract doc sentence lands
verbatim or is reconciled with a `## Build log` note, because you referee with
this text and a byte of drift is a defect, not a style issue. Log the gate
decision and the result line of the verify call:

```
STUB-GATE: transform — <N> members, materialise_stubs.py (<profile>)
STUB-GATE: transform-edits — <N> members, <M> existing edited in place
STUB-GATE: stub-materialiser — <N> members, <why the transform cannot run>
STUB-GATE: non-code — <N> members, <shell|sql|config|docs>, typed by the orchestrator
STUB-GATE: reused — stubs from /plan at <sha>, verified
STUB-GATE: self — <N> members, under the gate
```
