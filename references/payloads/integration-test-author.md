## integration-test-author

```
WORKTREE_DIR: /abs/path/repo-W-014
DOSSIER: /abs/path/repo-W-014/.agent-staging/W-014.excerpt.md
          # a file YOU generate: ## Problem, ## Approach and ## Acceptance
          # criteria copied verbatim, nothing else — never the dossier itself.
          # Regenerated from the live dossier in the turn that spawns, and
          # linted against it: check_payload.py --live-dossier <live copy>
CONTRACT: |
  <the same contract text as every other author's, pasted verbatim from the
   files on the base worktree — never read out of the dossier>
PROMISE_CHECKLIST: |
  <only when this Read + Write author is the routed shape for a UNIT surface
   — under Claude Code, a shell suite or a compiled-language test file
   (work-on.md Phase 4): that surface's checklist, tags included, exactly as
   the unit author would receive it. Also the `[IT]`-tagged lines of
   `.discovery/checklists/<ID>.md` (the integration slice): the composer
   fills them, and fills the whole checklist (with CITATION) when every
   contract path is the author's own TEST_PATHS or the dossier has no
   implementation package (a test-only change: the test file holds the
   contract). check_payload.py refuses an empty one while `[IT]` lines exist,
   unless it says `none (<payload that carries them>)`; `validate_pipeline.py
   --pre-fanout` fails (`IT-SLICE`) while an `[IT]` line is in no integration payload. Omit only for a pure
   flow with no such line. SUPPORT_PATHS / SUPPORT
   travel with it, same rule as the unit author's: check_payload.py flags a
   checklist line naming a type in neither CONTRACT nor SUPPORT_PATHS /
   SUPPORT (nor STYLE_SAMPLE, SHARED_IDIOM) as a defect, naming the line.>
BASE_LINES: |
  <only for a dossier that moves code and promises no behaviour change: the
   base body each `KEPT:` line of the checklist or the criteria cites, pasted
   verbatim beside its `path:line`, as for the unit author. Omit otherwise.>
TEST_PATHS: /abs/path/repo-W-014/tests/integration/test_flush_flow.py
           # ONE PATH PER FLOW — the default, not a hint. A GAP: or a vacuous
           # test then re-spawns one flow, not the whole set, and no single
           # Write runs long: the recorded 646-line single-file deliverable
           # returned empty twice and took three shrink rounds to land. Gate
           # it before the spawn — check_permission_maps.py --agent
           # sub-agents/integration-test-author.md --test-paths … --flows N
           # --expected-lines N warns when flows outnumber paths or the size
           # passes the single-write cap.
TEST_FRAMEWORK: pytest; run with `pytest tests/integration -q`
CITATION: |
  // promise: <member>/<category>
  One comment per test, the line above the test, in exactly this shape.
  Where a file names its ticket, cite the Jira key `PROJ-142`; never a
  planning id (the dossier id is local and gitignored). The Phase 5 index is
  built by grepping these citations across all new test files. The composer
  fills it; check_payload.py warns when a PROMISE_CHECKLIST has none.
COMMENT_RULE: |
  <only when a knowledge area file says `prose_comments: refused`: the repository's lint
   refuses prose comments. compose_payloads.py writes it and then sets CITATION to `none: ...`;
   the checklist id goes in the test's title. check_payload.py warns when CITATION still asks
   for a comment beside it>
HARNESS: |
  The `app_client` fixture in tests/integration/conftest.py stands up the real
  app against a throwaway Postgres from testcontainers. Seed with
  `seed_publication(client, items=N)`.
  PARSED-FORMS: the server parses a schedule with six fields (accepts "0 0 3 * * *",
    refuses "0 3 * * *", src/schedule.rs:41). Paste every literal that a test sends
    to a real server from the accepted form that CONTRACT cites.
CI_ENVIRONMENT: |
  services: none (the CI runner has no postgres, no broker)
  skip: SKIP_STACK_TESTS=1
  guard: require_stack!();
          # THE TARGET REPOSITORY'S CI, not the local stack: the services its
          # runner has (`none` when it has none), the skip / opt-out tokens it
          # sets, and the guard line a stack-backed test opens with. Required
          # whenever a test reaches a live service (database, broker, compose
          # stack): check_payload.py refuses the payload without it, because a
          # test that passes on the full local stack fails on CI's first
          # environment read. The composer fills it from the repository's
          # `.agent-pipeline/ci-environment.txt` and leaves
          # `@@FILL_CI_ENVIRONMENT@@` when there is none — write `none` there
          # when the tests reach no live service.
TEST_FORM_RULES: |
  env!("CARGO_MANIFEST_DIR") -> testsupport::repo_root()
          # the repository's refused test-code forms, `refused form -> use
          # instead` per line, from `.agent-pipeline/test-forms.txt`; the
          # sentence `none declared (...)` when the repository has no such
          # file. check_payload.py refuses a payload that omits it (or says
          # `none declared`) for a repository that declares forms.
STYLE_SAMPLE: |
  <one existing integration test, verbatim>
STANDARDS: /abs/path/repo-W-014/.agent-staging/standards-integration-test-author.md
          # written by compose_payloads.py: the core's test rules and the packs
          # that apply to this change (skills/standards/packs/README.md)
REPO_STANDARDS: /abs/path/repo-W-014/.agent-staging/repo-standards-integration-test-author.md
          # only when the profile's `standards` names files for this role
REPO_KNOWLEDGE: /abs/path/repo-W-014/.agent-staging/repo-knowledge-integration-test-author.md
          # only when the profile's `knowledge` has area files for this role and change
SUPPORT_DIGEST: /abs/path/repo-W-014/.agent-staging/support-digest.md
          # written by compose_payloads.py (support_digest.py), never by hand: the
          # signatures and doc comments of the test support the author may read,
          # bodies replaced by `…`. Built from `.agent-staging/sealed-paths.txt`, the
          # hook's own read policy, so it never covers a sealed file; check_payload.py
          # refuses a digest that does. Omitted when the repo has no test support.
BOUNDARIES: IClock (time), IPaymentClient (external API) — substitute these two
            only. Everything else runs for real.
SHARED_IDIOM: |
  <same rule as the unit author: present, byte-identical, whenever a test
   touches a concept two or more agents write. Omit otherwise.>
SEAM_FACTS: |
  <optional. Existing code the tests must use whose doc comments say NOTHING about
   what it refuses or requires: one short line each, `<function> refuses|requires <X>
   (path:line)`, e.g. `Queue::flush refuses an empty batch with Err(Empty)
   (src/flush.rs:41)`; plus at most one `EXAMPLE_TEST: /abs/path/to/an_existing_test`
   to copy the setup from (a path, never its text). A rule, never a body: no code
   block, no statement; check_payload.py refuses either. At most 8 fact lines. Fill
   it only when the docs are silent: when they state it, the author finds it
   with code_item in contract mode. Omit when there is nothing to say.>
CONTRACT_HASH: 3f2611f0a91c4d8e
```

Same `CONTRACT_HASH` rule as the unit author: stamp at spawn, re-hash at
return, re-spawn unconditionally on a mismatch.

`DOSSIER` is an excerpt you generate under `.agent-staging/` — `## Problem`,
`## Approach` and `## Acceptance criteria`, verbatim and nothing else — never
the live dossier. An instruction not to read `## Build log` in a file the
agent can open is not blindness: a `Read` with no limit returns the whole
file, and the recorded dossier past 900 lines handed its build log to every
reader and voided two review rounds. The contract never comes from the
dossier either: `CONTRACT` is pasted verbatim from the materialised files —
the same text every other author builds against, and the same text
`CONTRACT_HASH` stamps — so the dossier section can never drift from what the
tests were written against. The excerpt goes with the rest of
`.agent-staging/` before the commit. The orchestrator commits its output; it
has no `Bash`.

**FIXTURES: every literal sent to a real server is pasted from the parser's
accepted form (#902).** The rule covers a composed value that this change
defines or changes. The contract cites its parser by `path:line`, with one
accepted and one refused literal (`references/work-on/phase-2.md`). Paste those
forms into the `PARSED-FORMS:` lines of `HARNESS`. If the contract cites no
parser for such a value, fix the contract before the spawn. For an existing
endpoint that this change does not alter, a literal that a seed, a fixture or a
passing test already sends is the accepted form. The author cites it by
`path:line`. Never type a literal from a word such as "unique" or "a standard
cron".

**The sealed files.** `compose_payloads.py` also writes
`.agent-staging/sealed-paths.txt` beside the payload: the implementation paths
of every work package in the dossier plus the `--contract-paths` files, one
repo-relative path per line, rewritten on each compose. A test file that a
work package lists (a path in a test family, a test file name, or a .NET test
project) is never sealed: it can be the file this author must extend. The plugin's hook
refuses this author's Read, Edit and Write of those files, and a content-mode
Grep over one, at any time, so after the Phase 4 merge (and in Phase 5/6
correction runs) it still cannot see a body. It never needs to open them: the
stub text is pasted in `CONTRACT`.

**The excerpt is derived state, regenerated at spawn time.** Like the staged
contract and its `CONTRACT_HASH`, it equals the live dossier's three
sections at the moment the payload ships — not at the moment the file was
first written. Regenerate it from the live dossier (`X`'s copy in committed
mode) in the same turn as the spawn, after every Phase 2–4 edit: the
recorded excerpt was written early in Phase 3, an owner ruling then moved
one criterion from three measured shapes to five, the contract and the
criteria were updated and the excerpt was not, and the author received
"three lines" beside a `CONTRACT` saying five. `check_payload.py --kind
integration-test-author --live-dossier <live copy>` compares the three
sections byte for byte and refuses any difference; linted without the flag,
the payload warns that the excerpt was not compared.

**A member that writes a committed, drift-checked generated file gets one
required case: build it in a copy of the tree under a different folder name.**
The test copies the working tree to a new folder with another name, runs the
member there with the flags the committed file was built with, and compares
the bytes with the committed file. It fails when the output holds the folder
name, a path, a commit stamp, or a value from a toolchain found outside
`PATH`. Where the contract names a missing-toolchain behaviour, a second case
runs the member with that tool absent and asserts the stated result (the same
bytes, or a refusal that names the missing tool). The contract lists these
environment inputs (`references/plan/phase-4.md`, the contract rules); if it
does not, return `GAP:` and name the member.

**A measured pin is never guessed, and is not a `GAP:` (#774).** A size,
token, byte or query budget that a test pins is set by measuring the merged
code, by the package that changes the measured artifact. The dossier's value
is `measure at merge`: the author does not invent a number, does not return
`GAP:` for it, and asserts against the budget spec's own constant.
`check_payload.py` warns on a numeric budget beside a `*budget*` spec.

**A negative step's input passes every other documented guard.** A flow step
whose outcome is refused, `None`, `Ok(None)` or no event uses an input that
every other guard on that path admits (the `input:` of its checklist line), so
deleting or weakening that guard alone turns the test red.

**A corrective round on a pre-existing test** carries `FAILURES` and
`CORRECTION` instead of folding the fix into `DELIVERY_CHANGE`, which is
written for a delivery-shape change, not a correction:

```
FAILURES: |
  <the failing run's output, verbatim>
BASELINE_COUNTS_FROM: <the sha the counts were taken at, or `pre-change tree
  re-run` — never an earlier phase's numbers: after a merge or sync lands,
  they are stale by construction>
CORRECTION: |
  1. <the first edit, exact and ordered>
  2. <the next edit>
  Read the whole file, then change it with scoped Edits, exactly these
  changes, nothing else — never a whole-file Write, and never a new test.
```

**A census round on existing files** (issue #392) carries `CENSUS` (the Phase 3
`CENSUS:` rows, `<path>:<line> — <change>`, one per line) in place of
`CORRECTION`: `TEST_PATHS` lists the existing test files or shell checks the rows
name, the author edits those lines in place with `Edit`, and
`verify_return.py --census-paths` checks the return stayed on them. The field and
its rules are the unit author's (`unit-test-author.md`, "A census round").

Routing note: a Phase 6 row-1 ruling on a pre-existing test — its hoisted
expected value is assertion-bearing, so the orchestrator may not edit it,
and the implementer never edits a test — or a census literal a sync merge
moved onto the same test, is this author's round, every time.

**Write assertion lines that pass the usual lint rules (#859).** A blind author
cannot run the linter; the rules that most often fail on assertion lines are
string coercion of a non-string (`no-base-to-string`: format the value
yourself or compare the field), `.sort()` with no comparator
(`require-array-sort-compare`: pass `(a, b) => a.localeCompare(b)` or a numeric
comparator), a one-line `if` or arrow body with no braces (`curly`: write the
braces), and a long assertion the formatter wraps (write it wrapped). A
repository whose profile lists other rules in `REPO_KNOWLEDGE` outranks this
list. The orchestrator runs the repository's autofix on the file after the
return, so only a finding the autofix cannot fix comes back as a correction.
