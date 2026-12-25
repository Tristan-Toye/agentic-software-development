## implementer

`MODE: build` — one work package, in its own worktree, blind to every test:

```
WORKTREE_DIR: /abs/path/repo-W-014-P1
BRANCH: fix/PROJ-142-flush-coalescing-p1
MODE: build
CONTRACT: |
  <the same contract text, verbatim — not a path>
PACKAGE: P1 flush coalescing — make concurrent flush() calls coalesce behind a
         single drain, so each queued item reaches the store one time.
SHARED_IDIOM: |
  <when two or more agents will write the same concept — a type, a helper, a
   error-mapping shape — paste the ONE named idiom here, identically in every
   such payload. Blind agents cannot converge; invented idioms diverge, and
   the collapse is paid for later. Omit when no concept is shared.>
OWNED_PATHS: src/flush.py
CRITERIA: |
  1. With 3 parallel flush(batch_size=10) calls and 5 queued items, the store
     receives each item one time.
  2. flush() on an empty queue returns 0 and writes nothing.
TEST_COMMAND: pytest -q            # the EXISTING suite, for collateral damage
                                   # red by design on this machine? carry the
                                   # exact shape — "198 failed / 443 passed,
                                   # 23 suites, every failure a panic at
                                   # tests/common/mod.rs:140 (DATABASE_URL
                                   # absent)" — any deviation is the agent's
SELF_CHECK: python3 ${PLUGIN_ROOT}/scripts/fact_gate.py --self --root /abs/path/repo-W-014-P1
                                   # written by compose_payloads.py: the measured facts on
                                   # the lines this branch wrote, run before the report
HOOKS: |
  <what this repository's commit hooks do to a partly migrated tree, from
   the Phase 2 hook decision — e.g. "the pre-commit hook lints the whole
   workspace and will refuse; stop and report, leave the work staged".
   `HOOKS: none` when the repository has no commit hooks; never omitted.
   When a named hook step rewrites paths outside the code on every commit,
   close the block with the sub-list the Phase 2 decision recorded, one
   `<hook step name>: <path glob>` per line:
   EXPECTED_HOOK_OUTPUTS:
     anchor-fixer: docs/architecture/*.md>
COMMIT_ENV: |
  <only when the run passes --path-prepend / --env-script to run_tests.py: the
   shell lines to run before `git commit`, e.g. export PATH="$HOME/.cargo/bin:$PATH".
   compose_payloads.py fills it from --path-prepend / --env-script.>
VERIFY_EMBEDDED: |
  <only when an owned path is a shell script that embeds a program in a
   heredoc, written to a file and executed — the embedded-program parse
   idiom below, one line per embedded program, its sed adapted to the
   script's real write line and marker. Omit when no owned path has that
   shape.>
STANDARDS: ${PLUGIN_ROOT}/skills/standards/engineering-standards.md
PACKS: |
  <only when a technology pack applies: one absolute path per pack, written by
   compose_payloads.py (skills/standards/packs/README.md)>
REPO_STANDARDS: |
  <only when the profile's `standards` names files for this role: one absolute
   path per file>
REPO_KNOWLEDGE: |
  <only when the profile's `knowledge` has area files for this role and change
   (in fix mode and for every lens: the CR and review footprint paths count):
   the `# Repository knowledge for the <role>` section with the text of each
   file inlined, lint-rules files first (references/formats/repo-knowledge.md);
   a file past the inline byte share is listed by path in that section.
   Read the section before you act: a repository rule there outranks style taste>
COMMENT_RULE: |
  <MODE fix only, and only when a knowledge area file says `prose_comments: refused` (the
   repository's lint refuses prose comments): written by compose_payloads.py. Add no comment
   and no doc comment on a new helper; the gate round refuses it>
VOCABULARY: <only with the profile's `glossary`: its absolute path>
TICKET_KEY: PROJ-142      # the dossier's ticket: (Jira or Linear); the old name JIRA_KEY still reads
COMMIT_SUBJECT: <when TICKET_KEY is none, or always under the profile's commits.subject:
   conventional: the subject form, e.g. `feat: <what>` or `type(scope): summary`>
# the report must end with a TOUCHED_BEYOND section (see the field rules)
```

**The contract's non-code sections travel with it.** When `## Contract`
holds subsections no stub file can carry — a Terraform table, a state
machine — compose with `--contract-extra <heading>` per subsection: the
subsection is appended to `CONTRACT` verbatim, and `CONTRACT_HASH` covers
the combined text, so it stays identical across every author given the same
files and extras.

**A payload over the read guard's 20 KB whole-read limit ships staged.**
`compose_payloads.py` writes the large fields itself under
`<worktree>/.agent-staging/contract-support/` and the field names that
absolute path with a read-it-whole note — read it in parts with offset and
limit — while the small fields stay pasted. The staged form lints clean
without `--allow-path`, the spawn guard admits it, and `CONTRACT_HASH`
still verifies: the staged file holds the contract text itself.

`MODE: fix` — apply the review change requests, in the base worktree, with the
tests present and green:

```
WORKTREE_DIR: /abs/path/repo-W-014
BRANCH: fix/PROJ-142-flush-coalescing
MODE: fix
CONTRACT: |
  <the dossier's `## Contract` section, verbatim — the files hold the merged
   code by now, so they are not the source; `compose_payloads.py` reads the
   section and refuses `--contract-paths` in this mode>
CRS: |
  <the merged change-request documents from the review passes, verbatim,
   plus any user arbitration that overrides one of them>
CR_EXCERPTS: |
  <optional; `compose_payloads.py --crs` fills it: the lines now at each CR's
   Location (a few before, a few after, line-numbered, `# path:A-B (CR-n)`
   headers), so the implementer opens the spot, not searches for it. CRS is
   the authority; never paste it by hand>
FAILURES: |
  <verbatim test output, when this fix answers a Phase 6 arbitration ruling
   rather than review change requests — the implementation broke a promise,
   and the failing output is the work order. CRS is then omitted; either
   field alone is valid>
  TEST-DEFECTS:                # sub-list, when a Phase 6 round ruled tests defective
    - <test name> — ruled a test defect — do not change code for this test
                               # one line per row-1 ruling of the round whose test
                               # this package's OWNED_PATHS reach; omit when none
BASELINE_COUNTS_FROM: 9c2f1ab
                              # the tree the FAILURES counts came from: a sha,
                              # or `pre-change tree re-run`. An earlier phase's
                              # numbers are stale by construction after any
                              # merge or sync; the lint refuses them unnamed
OWNED_PATHS: src/flush.py, src/reload.py
TEST_COMMAND: pytest -q            # now the invariant: it is green, keep it green
                                   # a file outside OWNED_PATHS that changes
                                   # while it runs: STOP AND REPORT, never revert
LINT_COMMAND: python3 ${PLUGIN_ROOT}/scripts/run_gates.py <gates file> --root <worktree> --round --round-kinds lint --affected-since <base>
                                   # fix mode only, written by `compose_payloads.py --crs` from the
                                   # gates list's lint entries, scoped to the paths changed since the
                                   # base; omitted when the run has no gates file (--set LINT_COMMAND=)
SELF_CHECK: python3 ${PLUGIN_ROOT}/scripts/fact_gate.py --self --root /abs/path/repo-W-014 --base 9c2f1ab
                                   # MODE fix names the commit the round starts at:
                                   # the agent answers for the lines it writes now
HOOKS: |
  <same as build mode; the tree is whole now, so a hook that passes is
   simply obeyed, and one that refuses is still reported, never bypassed.
   A formatter named here runs over OWNED_PATHS only — `rustfmt <owned
   files>`, `prettier --write <owned files>` — never tree-wide (`cargo fmt
   --all`, `prettier --write .`)>
VERIFY_EMBEDDED: |
  <same rule as build mode — and never omitted from a fix that touches the
   heredoc itself: the fix round is the recorded escape, where re-indented
   except clauses passed bash -n and killed every invocation at parse time>
STANDARDS: ${PLUGIN_ROOT}/skills/standards/engineering-standards.md
PACKS: |
  <only when a technology pack applies: one absolute path per pack, written by
   compose_payloads.py (skills/standards/packs/README.md)>
REPO_STANDARDS: |
  <only when the profile's `standards` names files for this role: one absolute
   path per file>
REPO_KNOWLEDGE: |
  <only when the profile's `knowledge` has area files for this role and change
   (in fix mode and for every lens: the CR and review footprint paths count):
   the `# Repository knowledge for the <role>` section with the text of each
   file inlined, lint-rules files first (references/formats/repo-knowledge.md);
   a file past the inline byte share is listed by path in that section.
   Read the section before you act: a repository rule there outranks style taste>
VOCABULARY: <only with the profile's `glossary`: its absolute path>
TICKET_KEY: PROJ-142
```

**A fix-mode implementer runs `LINT_COMMAND` before it commits (#879).** The fix
itself can introduce a lint error (a nested ternary from "one prop instead of the
repeated label"); the round check then costs a second fix spawn. The report carries
one `LINT: <result>` line (`LINT: pass`, or `LINT: fail — <rule at path:line>`). A
commit whose owned files fail the lint is not done: fix it first. `verify_return.py
--mode fix` flags a `LINT:` line that reports a failure, so the return is not
verified clean.

In `fix` mode the suite is the invariant, not a collateral-damage check: a red
test after a fix means the fix was not behaviour-preserving. Never widen
`OWNED_PATHS` to include a test path — the implementer never edits a test.

**A fix-mode implementer greps the config before it renames or moves a file.**
It searches the test, build and lint config files for a pattern that matches the
old path: vitest aliases, module-name regexes, lint globs, knip entries. The
name is necessary when a pattern treats the old path and the new path
differently: it matches one and not the other. Then it does not rename or move
the file. It stops and returns a note with that config line.

**A formatter instruction is scoped to `OWNED_PATHS`, never tree-wide.** A
payload that says "leave `tests/perf_baseline_test.rs` exactly as it is" and
"run `cargo fmt --all` before you commit" cannot be obeyed whole: the
tree-wide formatter rewrites the carved-out file, the agent picks which
instruction loses, and the orchestrator does not learn which. Give the scoped
form beside any formatter you name — `rustfmt src/flush.rs src/reload.rs`,
`prettier --write src/flush.ts` — and when a carve-out of an uncommitted file
is truly unavoidable (commit it first instead, `work-on.md` Phase 6), say in
the payload which instruction wins.

**A file outside `OWNED_PATHS` that changes while the agent runs is reported,
never reverted.** In `fix` mode the agent shares `X` with nobody by rule
(`work-on.md` Phase 6 and Phase 7), but the rule in its payload is the
backstop: a test file that changes under `TEST_COMMAND` is another agent's
uncommitted work with no second copy, and `git checkout --` over it destroys
a round. The recorded case did exactly that.

A Phase 6 row-2 re-spawn — the implementation does not do what the contract
promises — is also `MODE: fix` in the base worktree: the implementer's own
worktree is gone, the tests are committed, and blindness no longer applies.
`CRS:` is omitted and `FAILURES:` carries the verbatim failure output.
`FAILURES:` carries every failing test of the round that belongs to this
package, one block per test (the test name on its own line, then its verbatim
output indented beneath): a round sends one fix payload per package, never one
per failing test.

**Both modes end their report with a `TOUCHED_BEYOND` section** listing every
path they changed outside `OWNED_PATHS`, one line per path with a one-line
reason — `TOUCHED_BEYOND: none` when the diff is clean. The orchestrator
diffs mechanically and never trusts the section alone, but the section turns
drift into a stated claim: a path the implementer touched, did not list, and
cannot justify is a defect in the implementer's work, not just package-table
noise. Two hard limits the section cannot excuse: another package's owned
paths, and the contract files. A path the commit hook rewrote under an
`EXPECTED_HOOK_OUTPUTS` glob is listed as `hook output (<step>)`.

**`MODE: fix` also returns `SWEEP:` lines**: one per pattern fixed,
`SWEEP: <pattern> — <search run> — <N> sites: <M> fixed, <K> not applicable`
(or `SWEEP: none — <why this fix has no second site>`), and one
`SWEEP-OPEN: <path>:<line> — <why it is not this package's>` line per site
outside `OWNED_PATHS`. `verify_return.py --mode fix` refuses a return without a
valid `SWEEP:` line and echoes the `SWEEP-OPEN:` lines; the orchestrator routes
each one.

**A script that embeds a program must parse that program.** When an owned
path is a shell script that writes a program to a file in a heredoc and
executes it, the file is two languages in one path, and every shell-level
check covers only one of them: `bash -n` parses the shell text and never
opens the heredoc, and the script's own suite runs against stubs that never
execute the embedded program. So a whitespace-only defect inside the heredoc
passes every mandated check and still collapses the program's exit channels
at run time — every invocation dies at parse time, and the surrounding shell
reports that as whatever it reports failures as, which means an unusable
check reads as a real finding. Both modes carry `VERIFY_EMBEDDED` for
exactly that file shape; paste the idiom, never a paraphrase of it.

**The embedded-program parse idiom** — extract the heredoc, strip the write
line and the terminator, parse what remains:

```sh
sed -n "/cat >\"\$prog\" <<'PYEOF'/,/^PYEOF\$/p" "$script" | sed '1d;$d' \
  | python3 -c "import ast,sys; ast.parse(sys.stdin.read())"
```

Adapt the first `sed`'s pattern to the script's real write line and marker
(`"$script"` is the embedding script's path), and the final parser to the
embedded language's parse-only equivalent — `ruby -c`, `perl -c` — never a
command that runs the program: parsing is the check, running is the suite's
job.

## Field rules that matter

- **`SELF_CHECK` is the measurement the return meets.** `compose_payloads.py` writes the
  `fact_gate.py --self` command on every implementer payload; the wave runs the same producers
  over the return (`verify_return.py --facts`). The agent fixes each `OPEN` line, or keeps it with
  a `FACT-KEPT: <kind> <key> — <path:line that shows why>` report line that the orchestrator rules.
- **`TEST_COMMAND` emits progress inside the runtime's no-progress window,
  in a build directory that worktree owns**; a cold cross-platform or
  virtual-machine compile never appears in a payload (`work-on.md` Phase 4).
- **A contract input is never relaxed to get past a type error (#868).** The
  payload carries the repository's input-shape rule (a line of `REPO_KNOWLEDGE`
  or `REPO_STANDARDS` when the profile or AGENTS.md has one; else say so in the
  `PACKAGE` text, for example "only library inputs may be optional"). A type
  error at a caller is fixed at the caller. Adding `?:` or a default
  (`.default(...)`, `= []`) to a contract member's input is a `CONTRACT-CHANGE:`,
  never a fix, and in `MODE: fix` a default that fails open (an absent gate
  input read as "nothing to check") is a defect the review lenses flag. When
  composing a `MODE: fix` payload, the returned diff is checked mechanically:
  `verify_return.py` flags `OPTIONAL-INPUT: <file>:<line> <member>` for an added
  `?:`, parameter default, zod `.optional()` / `.default(` / `.nullish()` or Python
  `Optional[...]` / `| None` on a member the dossier's CONTRACT names. Only a
  ruling that cites the repository rule clears it (`--optional-ok MEMBER=RULING`).
- **The implementer never polls.** Compile, lint and its own package's tests run in the
  foreground; a long run is waited on with the blocking `--wait` of `run_tests.py` /
  `run_gates.py`. The no-polling hook (`shared/claude/no-poll.ts`) refuses
  `run_in_background`, a `sleep` loop, `watch` and `tail -f` in the agent's Bash.
- **`COMMIT_ENV` carries the hook's toolchain `PATH` (#458).** When the hook
  runs toolchain binaries (`cargo fmt`, `cargo clippy --fix`) and the agent's
  shell lacks them, every commit is refused with exit 127. The lines in
  `COMMIT_ENV` run before `git commit`; it is an environment, not a bypass,
  and the hook still runs and may still refuse. `check_payload.py` warns on a
  toolchain `HOOKS` with no `COMMIT_ENV`.
- **`TICKET_KEY: none` comes with `COMMIT_SUBJECT` (#431).** With no ticket by
  the owner's ruling the subject is a conventional-commit line with no key
  and never the dossier ID. The repository profile's `commits.subject:
  conventional` puts `COMMIT_SUBJECT` (`type(scope): summary`, no key) on
  every implementer payload, with a key or without; the PR body names the
  ticket. `TICKET_KEY` was `JIRA_KEY`: `check_payload.py` accepts either
  name, and `compose_payloads.py --set JIRA_KEY=` sets `TICKET_KEY`; `verify_return.py --dossier-id ID` flags a new
  commit whose subject carries it as `COMMIT-ID-LEAK`.
- **`HOOKS` is always present, `none` allowed, and the agent's rule under it
  changes only for `EXPECTED_HOOK_OUTPUTS`**: stop and report on a refusal,
  leave the work staged, never bypass and never edit a hook. A bypass flag in
  a payload or a resume is not a permission grant; the orchestrator commits on
  the agent's branch with the hook skipped (`work-on.md` Phase 2). The one
  exception is the optional `EXPECTED_HOOK_OUTPUTS:` sub-list, `<hook step
  name>: <path glob>` per line (`compose_payloads.py --hook-outputs
  STEP:GLOB`): when the commit hook rewrote only paths matching those globs,
  and only through the step named beside the glob, the agent commits through
  and lists those paths under `TOUCHED_BEYOND` as hook output. Any other
  rewrite, a path matching no glob, and every refusal still stop and report
  as above.
- **`TEST_COMMAND` carries the known-red shape when the baseline is red by
  design.** Failed and passed counts, the failing-suite count, and the shared
  failure signature, copied from the orchestrator's own run of the tests —
  with the rule that any deviation is the implementer's defect. "The baseline
  held" becomes a mechanical comparison; three recorded implementers held a
  198-failure baseline exactly, and one proved a two-test discrepancy
  pre-existing.
- **`TOUCHED_BEYOND` turns silent drift into a stated claim.** The
  orchestrator still diffs `git diff --name-only` against `OWNED_PATHS`
  mechanically; the section is what the diff is checked *against*. An
  unlisted path is an implementer defect; a listed one is a decision the
  orchestrator makes — accept and update the package table, or reject and
  revert. A `TOUCHED_BEYOND` entry never excuses another package's owned
  paths or the contract files.
- **`VERIFY_EMBEDDED` parses what `bash -n` cannot see.** An owned path
  that is a shell script embedding a program in a heredoc — written to a
  file and executed — is two languages in one file, and neither `bash -n`
  nor a stub-backed suite ever parses the second one. When any owned path
  has that shape, in either mode, the payload carries the
  embedded-program parse idiom, one line per embedded program, and the
  implementer runs it before reporting: a fix round touching the heredoc
  cannot verify green on `bash -n` alone.
