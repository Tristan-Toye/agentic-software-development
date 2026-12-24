## unit-test-author

Its world is its tool set. The author has `Write`, `Edit` and a `Read` the plugin's PreToolUse
hook confines to `.agent-staging/` and the test families (the hook confines its
`Edit` to the same boundary) — no `Glob`, no `Grep` (`sub-agents/unit-test-author.md`, `shared/blind-read.ts`): a path
field outside that boundary is a dead letter, and the skeleton
pastes `CONTRACT`, `STYLE_SAMPLE` and `SUPPORT`. The recorded wave shipped four payloads
with all three as paths; two blind authors built from `PROMISE_CHECKLIST`
alone and guessed the rest — 20 compile errors. `check_payload.py --host claude` refuses a path the author cannot reach.

**The skeleton** — everything pasted, `TEST_PATHS` the paths the author writes:

```
CONTRACT: |
  <the contract text, pasted verbatim from the files on X — the same bytes
   CONTRACT_HASH stamps. Never a staged path: the author cannot open it.
   Each file opens with `# path: <repo-relative path>` and, for Python under
   a package, `# import: from <dotted.module> import <names>` —
   compose_payloads.py writes both, so the author imports the module right>
PROMISE_CHECKLIST: |
  flush — return meaning: number of items written → equals 3 [whole-value]
  flush — order: oldest first → store received exactly [A, B, C] [whole-value]
  flush — empty case: returns 0
  flush — invalid case: raises ValueError when batch_size < 1
  flush — concurrency: concurrent calls coalesce; each item reaches the
          store exactly one time
  flush — order: any queue drains in queue order [property: model]
          domain: 0..20 distinct items, queued in generated order
BASE_LINES: |
  <only for a dossier that moves code and promises no behaviour change: under
   each `KEPT:` checklist line, the base body it cites, pasted verbatim —
   `src/old.rs:38-44` and its lines. The author reads the line next to the
   cited base, never the planner's paraphrase alone. Omit for any other
   dossier. A `KEPT:` line with no citation is not a promise: do not send it.>
TEST_PATHS: /abs/path/repo-W-014/tests/unit/test_flush_queue.py
TEST_FRAMEWORK: pytest; plain `assert`; run with `pytest tests/unit -q`
MAX_SINGLE_EDIT: 350 lines — the cap for one Write or Edit; a larger
                deliverable is split into more TEST_PATHS at spawn, never
                improvised
CITATION: |
   // promise: flush/return-meaning
   One comment per test, the line above the test, in exactly this shape —
   `promise: <checklist id>/<category>`. One citation vocabulary per build;
   authors inventing their own shape diverge per file.
COMMENT_RULE: |
   <only when a knowledge area file says `prose_comments: refused`: the repository's lint
   refuses prose comments. compose_payloads.py writes it and then sets CITATION to `none: ...`;
   the checklist id goes in the test's title. check_payload.py warns when CITATION still asks
   for a comment beside it>
CONVENTIONS: |
   Derive Debug on every constructed type. The spelling checker accepts
   "coalesce", "backfill". Checklist ids are <member>/<category>, lowercase,
   hyphen-free.
STYLE_SAMPLE: |
  <one existing test from this repository, verbatim>
SUPPORT: |
  <the signature surface of every NON-contract type a checklist line's
   assertion constructs or calls — a repo grant, an id type, a port
   helper — pasted verbatim from the file staged at fan-out
   (work-on.md Phase 3, diff 5). Omit when the checklist names contract
   members only; check_payload.py warns otherwise.>
NAMING: Subject_StateUnderTest_ExpectedBehavior — Subject is the public member
        under test, e.g. Flush_EmptyQueue_ReturnsZero
VOCABULARY: "drain", "coalesce", "batch" — the project's terms for these ideas
          # with the profile's `glossary`, the composer fills it with the
          # staged glossary copy, else with `none`; --set still wins
STANDARDS: /abs/path/repo-W-014/.agent-staging/standards-unit-test-author.md
          # written by compose_payloads.py: the core's test rules and the packs
          # that apply to this change (skills/standards/packs/README.md)
REPO_STANDARDS: /abs/path/repo-W-014/.agent-staging/repo-standards-unit-test-author.md
          # only when the profile's `standards` names files for this role
REPO_KNOWLEDGE: /abs/path/repo-W-014/.agent-staging/repo-knowledge-unit-test-author.md
          # only when the profile's `knowledge` has area files for this role and change
TEST_FORM_RULES: |
  env!("CARGO_MANIFEST_DIR") -> testsupport::repo_root()
          # the repository's refused test-code forms, `refused form -> use
          # instead` per line, from `.agent-pipeline/test-forms.txt`; the
          # sentence `none declared (...)` when the repository has no such
          # file. The composer fills it; check_payload.py refuses a payload
          # that omits it for a repository that declares forms.
PROPERTY_LIBRARY: hypothesis (declared in pyproject.toml)
          # the composer reads the repository's manifests; `none declared
          # (...)` when none declares a property library, and then no
          # checklist line carries [property: ...] (work-on.md Phase 3,
          # diff 8). The author never adds a dependency.
FIXTURES: |
  FlushQueue(store=FakeStore(), clock=FakeClock())
  FakeStore exposes .written -> list[Item] and .write_count -> int
  Build an Item with make_item(id: str) from tests/support/factories.py
  PARSED-FORMS: ItemId parses "itm-" + 8 hex digits ("itm-0a1b2c3d"); a literal the
    type's parser rejects panics in the fixture, before the code under test runs
    (#523). Paste the accepted string form of every parsed value type the fixtures build.
  REGISTERED: <only when a guard idiom is prescribed above: the runner-config
    group, pin or spec list the orchestrator already registered for this test
    file in the contract commit (phase-2-conditional.md, #464); the author never edits the
    runner config>
SHARED_IDIOM: |
  <only when a test must construct or invoke a concept two or more agents
   write — the same bytes as every other payload that carries it, test
   authors included. Omit when no concept is shared.>
SEAM_FACTS: |
  <optional. Existing code the tests must use whose doc comments say NOTHING about
   what it refuses or requires: one short line each, `<function> refuses|requires <X>
   (path:line)`, e.g. `Queue::flush refuses an empty batch with Err(Empty)
   (src/flush.rs:41)`; plus at most one `EXAMPLE_TEST: /abs/path/to/an_existing_test`
   to copy the setup from (a path, never its text). A rule, never a body: no code
   block, no statement; check_payload.py refuses either. At most 8 fact lines. Fill
   it only when the docs are silent: when they state it, the author finds it
   with code_item in contract mode. Omit when there is nothing to say.>
FAILURES: |
  <a corrective round only: the failing run's output, verbatim>
BASELINE_COUNTS_FROM: <with FAILURES: the sha the counts were taken at, or
  `pre-change tree re-run`>
CORRECTION: |
  <a corrective round only; required when TEST_PATHS names a file that
   exists. 1. the first edit, exact and ordered; 2. the next. Read the whole
   file, then Write it back with exactly these changes, nothing else — never
   a partial Edit, never a new test. CONVENTIONS and the rest stay as they
   were.>
CONTRACT_HASH: 3f2611f0a91c4d8e
```

**A defect proof after the strip.** Under the profile's
`contract_docs: strip_before_push` the stubs hold no contract doc lines. Quote
the dossier's `## Contract` in the `doc: "..."` of the checklist line, and lint
with `--worktree <X>`: `check_payload.py` accepts a quote that it finds in that
section. Without that setting the quote must be in `CONTRACT`. A quote found in
neither place is refused.

**A "leaves state unchanged" line is a before/after equality.** When a
`PROMISE_CHECKLIST` line says a call or `source` leaves the caller's state as it
was (traps, shell options, umask, working directory, environment), the test
captures that state before and after in one process, through the same capture
form (the same command, and the same `$(...)` or none, since a `$(...)` strips
trailing newlines), and asserts the two are equal. It never compares against a
literal or an empty value: CI runners start with state a local shell lacks.

A pasted payload grows — a support block of ~1,000 lines is recorded — and
the temptation is to condense while transcribing. Never: the final under
`.agent-staging/payloads/` is the artifact that ships (`work-on.md` Phase
4), so paste each block into the final from the file it came from (`cat
>>`, never a retyping), lint the final, and spawn from a re-read of it — a
byte the lint saw is a byte the agent sees. Where the pasted world would
exceed what one payload carries well, split the surface across more
authors, or route it to the `Read` + `Write` shape (`work-on.md` Phase 4).

**Shell suites — four `CONVENTIONS` lines a blind author cannot discover**
(the recorded build paid two rounds per surface before adding them):

1. Capture output and exit status in two steps — `out=$(cmd)` on one line,
   `status=$?` on the next — never `|| true` inside the capture, which
   zeroes every status it was meant to record.
2. Pass values to an embedded program through argv, never by shell
   expansion inside a quoted heredoc (which never expands) and never a
   heredoc plus a here-string.
3. One check function shared by a case and its negative control, so the
   control cannot invert what the case asserts.
4. A refusal helper compares the SUBJECT's exit status, never the test
   helper's own 0/1.

`CONTRACT` carries the module path of every pasted file: a `# path:` line, and
for a `.py` file under a package root a `# import:` line, ahead of the file's
bytes. `compose_payloads.py --contract-paths` writes them; `check_payload.py`
warns when a pasted `CONTRACT` has no `# path:` line.

**A corrective round on an existing test file** carries `FAILURES` and
`CORRECTION`, the same rules as the integration author's: the author reads the
whole file, then changes it in place with scoped `Edit`s, exactly the changes
`CORRECTION` names and never a whole-file `Write` over it, and `CONVENTIONS` and
the other fields stay as they were.
`check_payload.py` requires `CORRECTION` or `CENSUS` when `TEST_PATHS` names a
file that exists.

**A census round on existing test files** (issue #392) carries `CENSUS` instead of
`CORRECTION`: the Phase 3 `CENSUS:` rows whose owner is this package, one per line,
```
CENSUS: |
  tests/unit/test_migrations.py:41 — the migration count (1..=17) becomes (1..=18)
  tests/unit/test_tables.py:12 — EXPECTED_TABLES gains `audit_log`
```
and `TEST_PATHS` lists exactly those files (each must be named by a row;
`check_payload.py` refuses a path no row names and a CENSUS with no row). The
author reads each file and changes the pinned lines with `Edit`, in place; the
rows are its whole edit list. The confinement is the author's usual one: the
`Read` and `Edit` hook boundary, and on return
`verify_return.py --census-paths <the TEST_PATHS>` flags an edit off the census
paths (`TOUCHED_BEYOND`) and a whole-file rewrite (`whole-file-rewrite`). Compose
it with `compose_payloads.py --set CENSUS=...`; `prepare_wave.py` passes it without
`CORRECTION`. `FAILURES` / `CORRECTION` may ride beside it for a failing run's
output. The integration author takes the same field for the existing shell
checks of its package.

`CONTRACT_HASH` is the orchestrator's stamp of the contract the author saw —
hash the staged files (or the pasted text) at spawn time and paste the hash
bare, never explained. When the author returns, re-hash the same bytes: a
different hash means the contract changed while the author was writing, its
world is stale, and the re-spawn is unconditional (its `GAP:` analysis, if
any, is still input to the contract fix).

A `TEST_PATHS` entry that ends in `/` marks a directory the author owns and may
create files under (#419); `compose_payloads.py` carries the slash through.

**Size gate (#433).** A `PROMISE_CHECKLIST` of more than 20 lines is split
before the spawn: the harness file first, then one author per further
`TEST_PATHS` file, run concurrently once they share no file. `check_payload.py`
refuses the payload and `prepare_wave.py` surfaces the refusal, naming the split.

`TEST_PATHS` is validated before the spawn, never after an empty return.
`scripts/check_permission_maps.py --agent <the file the host loads> --host
claude --root <X> --test-paths ... [--read-paths ...]` reads the
frontmatter tool list first: it refuses a `--read-paths` entry outside the hook's
read scope (`.agent-staging/` and the test families). The fix is the split,
the staging or the paste, never the map or the tool list.

A `TEST_PATHS` file in a test family that already exists is read
first and changed with scoped `Edit`s (`Write` refuses a file the author has not
read, and a whole-file `Write` over it is what `Edit` replaced, #392);
one outside the test families is the staged-copy case: stage its current
content under `.agent-staging/` and have the author rewrite the whole file.

Absolute `TEST_PATHS` inside the base worktree. The orchestrator commits its
output — it has no `Bash`. `.agent-staging/` lives in the base worktree too:
delete it when the author returns, before the commit-time scope diff, so the
staged contract can never leak into a commit.

## Field rules that matter

- **Write assertion lines that pass the usual lint rules (#859).** A blind author
  cannot run the linter; the rules that most often fail on assertion lines are
  string coercion of a non-string (`no-base-to-string`: format the value
  yourself or compare the field), `.sort()` with no comparator
  (`require-array-sort-compare`: pass `(a, b) => a.localeCompare(b)` or a numeric
  comparator), a one-line `if` or arrow body with no braces (`curly`: write the
  braces), and a long assertion the formatter wraps (write it wrapped). A
  repository whose profile lists other rules in `REPO_KNOWLEDGE` outranks this
  list. The orchestrator runs the repository's autofix on the file after the
  return, so only a finding the autofix cannot fix comes back as a correction.
- **A negative test's input passes every other documented guard.** A line
  whose outcome is refused, `None`, `Ok(None)` or no event is tested with its
  `input:` — one that every other guard on that path admits — so the test
  fails when that guard alone is deleted or weakened.
- **`CITATION` names its exact shape, and one vocabulary serves the whole
  build.** A test's citation comment is the evidence Phase 5 diffs against
  `PROMISE_CHECKLIST`; authors left to invent the shape invent a different one
  per file, and the diff dies at the first mismatch.
- **`CONVENTIONS` carries the repo facts a blind author cannot discover.**
  Derives to add, spelling-checker tokens, id shapes — each one verified
  against the repository itself, never from memory. A wrong convention here
  costs a re-spawn of the whole file.
- **`MAX_SINGLE_EDIT` caps one write from a blind author.** Around 300–400
  lines per single `Write` or `Edit`; above that, the payload names the split
  — more files, or one file in staged sections — instead of hoping the stream
  holds. Pass `--expected-lines N` to the pre-spawn check and it warns when
  the expected deliverable exceeds the cap.
- **`SUPPORT` carries what the checklist names and the
  contract does not.** Every non-contract type a `PROMISE_CHECKLIST` line's
  assertion must construct or call — repo grants, id types, port helpers, a
  credential constructor — has its signature surface staged under
  `.agent-staging/contract-support/` in `X` before the fan-out and pasted
  verbatim under `SUPPORT`. A
  docstring that names `RepoGrant::mint` gives a blind author the name and
  nothing else; the recorded run paid three `GAP:` round trips before the
  surface was staged. `check_payload.py` refuses a checklist line whose type
  is in neither `CONTRACT` nor `SUPPORT` (nor
  `STYLE_SAMPLE`, `FIXTURES`, `SHARED_IDIOM`) as a defect, naming which line
  names it — reading a `SUPPORT_PATHS` file whole, resolved against
  `--worktree` when it is not absolute. The same rule applies to
  `integration-test-author` whenever it carries a routed `PROMISE_CHECKLIST`
  (`references/payloads/integration-test-author.md`).
- **`SUPPORT` is the transitive closure of the signatures (#534).** Every repo
  type a staged signature reaches — a record parameter, a property type, a
  generic argument (`IReadOnlyDictionary<string, WorkOutputRevision>`) — is
  declared in `CONTRACT`, `SUPPORT` or a `SUPPORT_PATHS` file, not only the
  types the signature names. `check_payload.py` refuses a type the repo
  declares and no staged text does, naming it. Fixture files a seeding recipe
  names are staged the same way.
- **The closure is bounded per symbol (#825).** It starts at the types the
  `CONTRACT` and `SUPPORT` signatures name. It follows a type only through
  its own declaration, a type-alias chain included. It never follows an
  import line, an unused export, or the other declarations of a staged file.
  So a surface that uses one type from a large shared file needs that type's
  declaration chain, not the file's import tree. A `SUPPORT_PATHS` file is a
  pool to look declarations up in, never a source of required names. Stage a
  slice, not a whole file: `stage_surface.py stage --root X --ref <sha>
  --name <n> PATH#Type[,Type2]` writes only those declarations and the
  same-file declarations they reach, with their doc comments.
- **A `PATH#Type` part holds no member body.** `stage_surface.py` replaces
  each body in a staged declaration, also in one that you name. It also
  replaces each value that is not a literal. In TypeScript and JavaScript,
  this rule applies to class fields only. A `const` stays whole, and a
  function type in an annotation stays. The header of the part then says `bodies elided`, and
  `check` accepts it. If the script cannot read the file, it stages nothing. A `PATH:A-B` part is always verbatim, so do not
  stage a range that holds a body.
- **`SUPPORT` stages a module-private declaration that a staged type reaches
  (#929).** In TypeScript and JavaScript, `export type X = z.infer<typeof
  privateShape>` gives no shape, and no import can name `privateShape`.
  `compose_payloads.py` adds a `# type-source <name>` block for that
  declaration and for each name it uses in turn, through relative imports,
  re-exports, namespace imports and default imports too. It follows the
  `paths` and `baseUrl` of the `tsconfig.json` or `jsconfig.json` that covers
  the file, a referenced project of a solution config included, so an
  import through a path alias works as a relative one does. The block of a
  private one says `module-private: read-only reference, cannot be imported`.
  No block holds a function body: each body shows as `{ ... }`. A name that
  the composer cannot follow (an alias with no file, a `typeof` with no declaration)
  gives an `# UNRESOLVED: <name> — <why>` line. `stage_surface.py stage ...
  PATH#X` stages the private declarations of that one file and marks their
  headers the same way. It elides the bodies there too.
- **`SUPPORT` stages the signature of every collaborator the unit must mock
  (#857).** `compose_payloads.py` reads the imports of each contract file at the
  contract commit (TS/JS named imports and re-exports, Python from-imports), and for each
  imported function, const or class that lives in another repository file and
  is not a contract member it appends a `# collaborator <name> (existing, <file>;
  signature only, ...)` block to `SUPPORT`: the signature, never the body. A
  package import is skipped. `check_payload.py` flags an imported function or
  const whose signature no staged text carries, naming it: the spawn would
  return `GAP: cannot mock <name>`. Stage the result and error shapes a
  signature names too (the type closure above).
- **A `const` contract member is staged with its whole initializer (#871).** A
  zod schema (`export const X = z.strictObject({...})`) or an `as const` table
  is its own contract: `stage_surface.py stage ... PATH#X` writes the
  declaration with its initializer (up to 200 lines), beside the derived type.
- **A measured pin is never guessed, and is not a `GAP:` (#774).** A size,
  token, byte or query budget that a test pins is set by measuring the merged
  code, by the package that changes the measured artifact. A payload that
  carries a number for it is a guess: write `measure at merge` and have the
  author assert against the budget spec's own constant, not a literal.
  `check_payload.py` warns on a numeric budget beside a `*budget*` spec.
- **A staged surface is the source file's bytes, never navigation output
  (#519).** `scripts/stage_surface.py stage --root X --ref <contract sha>
  --name <n> PATH[:A-B]` writes `contract-support/surface-<n>.md` from
  `git show`; `stage_surface.py check --root X <file>` fails a surface that
  differs from its source or ends mid-item. code_item / code_outline cut long
  items, and an author then returns `GAP:` for the shape past the cut.
