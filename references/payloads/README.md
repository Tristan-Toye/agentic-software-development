# Spawn payloads — one skeleton per agent

Three build agents write code. Three support agents —
`stub-materialiser`, `blast-radius-scout`, `document-drafter` — carry
mechanical work off the orchestrator's context. One independent checker,
`contract-reviewer`, reviews the materialised contract before the fan-out
and derives its own checklist from the stubs alone. Copy the skeleton, fill
every line, delete nothing.

**Load only the file the phase you are in spawns.** Phase 2 needs
`payloads/stub-materialiser.md`; Phase 3 needs
`payloads/contract-reviewer.md`; Phase 4 needs `payloads/unit-test-author.md`,
`payloads/integration-test-author.md` and `payloads/implementer.md`; Phase 7
needs `payloads/reviewer.md`, `payloads/blast-radius-scout.md` and
`payloads/implementer.md` (`MODE: fix`); Phase 8 and 9 need
`payloads/document-drafter.md`. Reading every file every run costs the
orchestrator's context for skeletons it will never fill.

| File | Agent | Phase |
|---|---|---|
| `unit-test-author.md` | `unit-test-author` | 4 |
| `integration-test-author.md` | `integration-test-author` | 4 |
| `implementer.md` | `implementer` | 4 (`MODE: build`), 7 (`MODE: fix`) |
| `contract-reviewer.md` | `contract-reviewer` | 3 |
| `reviewer.md` | `reviewer` | 7 |
| `stub-materialiser.md` | `stub-materialiser` | 2 |
| `blast-radius-scout.md` | `blast-radius-scout` | 7 |
| `document-drafter.md` | `document-drafter` | 8, 9 |

A malformed payload is the likeliest silent failure in this pipeline: an agent
halts on a **missing** field, but a **misnamed** field is simply ignored. A
misnamed `OWNED_PATHS` is the worst case — the agent writes wherever it likes
and corrupts a concurrent agent's work. Run
`python3 ${PLUGIN_ROOT}/scripts/check_payload.py <file> --kind <agent>
--host claude` over every payload before it ships: it refuses a
misnamed or missing field, an absolute path that does not exist, an
unexpanded `${PLUGIN_ROOT}` or `@@TOKEN@@` template placeholder, a
credential literal, any path handed to an agent whose tool list under that
host grants no `Read` — in a field or in a sentence — a path the agent may
only partly read, and (with `--live-dossier`) an integration excerpt that
differs from the live dossier. A field left out is otherwise silent — the
recorded miss shipped a unit author with no style sample and paid a `GAP:`
for it.

There is no `BAND`, no `TIER`, and no `RETURN_CEILING`. Every agent returns a
short structured report because its own prompt says so.

**The spawn prompt IS the payload.** Compose and lint the final on disk, then paste it as the
prompt (`compose_payloads.py --emit-prompt <final>` prints the text with its
`PAYLOAD_SHA256:` line). It is the only form: auto mode judges a spawn
from its prompt alone, so a prompt that only points at a payload file reads as
handing authority to unseen content, and the plugin's spawn guard refuses it.

**Paste what an agent cannot open; name only what its tools can reach.**
`unit-test-author` has `Write` and a `Read` the plugin's hook confines to the
staging area, the test families and every test project of the target
repository (a csproj referencing a test framework, whatever its directory is
called) (`shared/blind-read.ts`), so a path outside them is
a dead letter — in a field or in a sentence. Its skeleton pastes `CONTRACT`
inline, `STYLE_SAMPLE` and `SUPPORT`, and its payload
reaches it pasted or, from a workflow, as a `PAYLOAD_FILE` under
`.agent-staging/`.
`check_payload.py --host claude` refuses a path the agent cannot reach. And
the dossier rule is unchanged: an
agent that reads the contract out of the dossier could read the rest of the
dossier too — the contract never comes from the dossier.

**Never describe the blindness machinery to the agent it constrains.** An agent's
payload and prompt carry the rules that bind it, and nothing about how the
pipeline keeps it blind. Do not tell an implementer that tests exist, where they
are, or that they are uncommitted; do not tell it "do not look for them." Three
reasons, and the third is the one that matters:

1. It does not need the information to do its job.
2. It is noise in a payload whose quality is the run's quality.
3. **A description of the mechanism is a map to the thing the agent must not
   find.** "The tests are not on your branch" tells a capable agent that they are
   somewhere, and that a branch is where to look.

State the rule (`never write a test`, `never change a signature`) and stop. The
mechanism lives in `primary-agents/work-on.md`, which only the orchestrator reads.
Blindness that has to be explained to stay intact is not blindness.

---

## Support agents

Three flash agents carry mechanical work off the orchestrator's context. Each
returns a **guidance doc** — pointers, verbatim quotes, neutral flags — never a
ruling; the orchestrator investigates and decides. Spawn one only past its size
gate (the gate table in `primary-agents/work-on.md` names every gate and its
threshold); below the gate the orchestrator does the work itself and logs the
decision either way.

Their skeletons are `stub-materialiser.md`, `blast-radius-scout.md` and
`document-drafter.md`.

## Field rules that matter

Rules that govern a field belonging to exactly one agent kind live in that
agent's own file (`payloads/<agent>.md`, its own "Field rules that matter"
section). The rules below govern a field shared by two or more agent kinds,
or no specific field at all.

- **`${PLUGIN_ROOT}` is expanded before a payload ships.** It names this
  plugin's checkout (the directory holding `primary-agents/` and
  `references/`). The skeletons below write it for brevity; what reaches an
  agent is the expanded absolute path, because an agent cannot resolve a
  variable it was never given.
- **A template placeholder never ships.** A payload assembled from a template
  — `@@CONTRACT@@`, `@@STYLE_SAMPLE@@` substituted into a src file to make the
  final under `.agent-staging/payloads/` — is pasted from the final, re-read
  in the turn that composes the spawn message, never from the src directory.
  `check_payload.py` refuses any `@@TOKEN@@` left in a final; a token that
  reaches an agent is a transmission defect whether or not the agent recovers
  (`/work-on` Phase 4).
- **Every path in a payload is absolute.** A relative path resolves against
  the subagent's cwd, which is the HOST SESSION's working directory, never
  the `WORKTREE_DIR` the payload names; a canary test author once resolved
  its relative paths against the main checkout instead of the build
  worktree and wrote its test file there. In local mode `.discovery/` is
  untracked and exists only in the main checkout; in committed mode the live
  dossier is the copy inside the run's worktree, and the main checkout's copy
  is stale by design. Either way a relative dossier path read from the wrong
  directory resolves to a file that does not exist or to the wrong version,
  and the agent halts or guesses. The same rule keeps `TEST_PATHS`,
  `STYLE_PATHS`, `SUPPORT_PATHS`, `WORKTREE_DIR`, `DOSSIER`, `STANDARDS`,
  `PACKS`, `REPO_STANDARDS`, `REPO_KNOWLEDGE`, `CONTEXT_DOCS`, `TARGET_PATHS`, and `CONTRACT` (when it names a path
  rather than pasting text) unambiguous whatever the agent's working
  directory is — `check_payload.py` refuses a relative value in any of
  them. `OWNED_PATHS` and `CONTRACT_PATHS` are the deliberate exception:
  relative to `WORKTREE_DIR` by design, for the agent that already works
  there.
- **The standards arrive in three layers, filled by the composer.** `STANDARDS`
  is the plugin core; `PACKS` the technology packs whose `detect:` matches a
  manifest and whose `diff:` matches the change's scope; `REPO_STANDARDS` the
  files the profile's `standards` names for the role (`reviewer` reaches every
  lens, `reviewer:<lens>` one). A test author reads only `.agent-staging/`, so
  its `STANDARDS` and `REPO_STANDARDS` are staged copies: the core's test rules
  and its packs. With no profile and no pack in scope, only `STANDARDS` ships,
  as before. The order and the pack format: `skills/standards/packs/README.md`;
  the list for a hand-written payload (a document drafter, `/plan`):
  `compose_payloads.py --standards-for ROLE --root X`.
- **Repository knowledge is a fourth field, apart from the standards.**
  `REPO_KNOWLEDGE` holds the area files of the profile's `knowledge` directory
  whose `roles:` take the role and whose `paths:` match the change: facts
  about the repository, not instructions (`references/formats/repo-knowledge.md`).
  The field carries the `# Repository knowledge for the <role>` section with the
  text of each file inlined (lint-rules files first), so the facts are in the
  payload itself; an area file past the inline byte share
  (`KNOWLEDGE_INLINE_BYTES`) is listed by path in the section, and the section
  says so. A test author gets one staged copy of the same section; absent with no
  `knowledge` or no file in scope. A fix-mode implementer payload and every
  reviewer lens carry it too: the change's scope there is the package rows plus
  the paths the CRs name (`CRS`), the files of a given `SCOPE` and, with
  `--review-base`, the files the build changed. An implementer and a reviewer
  that skip the section can break a rule the repository states (a lint rule, a
  naming rule) or ask for what the lint forbids.
- **`COMMENT_RULE` says the lint refuses prose comments.** When a knowledge area file
  carries `prose_comments: refused`, `compose_payloads.py` adds `COMMENT_RULE` to the
  unit-test-author, integration-test-author and `MODE: fix` implementer payloads and sets a
  test author's `CITATION` to `none: ...` (the checklist id goes in the test title). A
  `CITATION` that still asks for a comment beside a `COMMENT_RULE` is a `check_payload.py` warning.
- **`OWNED_PATHS` is assigned by the orchestrator from `## Work packages`**,
  never negotiated by the agent, and disjoint across every concurrent spawn.
  `scripts/validate_pipeline.py` checks the disjointness before the fan-out.
- **`CONTRACT` is identical, byte for byte, in every payload of a fan-out.** All
  three agent kinds build against the same text; a divergence between two copies
  produces test failures with no diagnosable cause.
- **`STYLE_PATHS` / `STYLE_SAMPLE` and `HARNESS` are the difference between
  a usable test and a rewritten one.** Name real test files from this
  repository — verify each path exists and sits inside the author's read
  map before the spawn — or, for an author with no `Read`, paste one
  verbatim as `STYLE_SAMPLE`; never a description of them.
- **A path never ships to an agent that cannot read it — in a field or in
  prose.** The target agent's frontmatter tool list under the host is what
  loads; a payload path it cannot reach is a dead letter whether it sits in
  `CONTRACT:`, in `STYLE_PATHS:`, or in a sentence in `FIXTURES` saying
  "read the sibling test first". Three times in one recorded run an
  orchestrator handed an agent a path instead of content, knowing the rule;
  `check_payload.py --host claude` refuses every such token, quoting it, and
  warns on a read-verb sentence. The pasted fields (`CONTRACT: |`,
  `STYLE_SAMPLE`, `SUPPORT`) carry what the path was meant to carry — with
  one exception: a payload over the read guard's 20 KB whole-read limit
  cannot be read whole to be pasted at all, so `compose_payloads.py` stages
  its large fields under `<worktree>/.agent-staging/contract-support/` and
  the field names that path with a read-it-whole note. That staged form is
  the accepted shape for an over-limit payload; the small fields stay pasted.
- **`TEST_PATHS` and `SUPPORT_PATHS` ship absolute.** A relative entry
  resolves against the composer's cwd when composed and the subagent's cwd
  when read; `compose_payloads.py` joins every relative entry under `--root`
  before writing the payload and the manifest line, so both admit unchanged.
- **A path an agent may only partly read is not bounded by an instruction.**
  An agent with `Read` reaches every byte of a file it is told to read
  three sections of; the recorded read returned a paged view carrying the
  forbidden section anyway. Extract the permitted part to its own file
  under `.agent-staging/` and name that — the integration author's excerpt
  is this rule applied to the dossier. `check_payload.py` refuses a path
  beside a partial-read phrase.
- **`PROMISE_CHECKLIST` lines carry their assertion form.** A line tagged
  `[whole-value]` is asserted as one equality over the whole value; a line
  tagged `[member]` as membership of the whole element. Every line whose
  text states the whole result carries the tag (`/work-on` Phase 3, diff
  7; `references/formats/dossier.md` § "The observability checklist"), and the
  lint warns on an "exactly" line without one. A line that expects an input
  to pass one stage and reach the behaviour behind it carries an input that
  satisfies every earlier stage, with the reason (`intent` because the schema
  stage refuses a call without it): the author copies the literal, and a
  literal an earlier stage refuses tests the refusal instead.
- **One citation vocabulary per build, and a prefix no file already cites.**
  Decide one identifier scheme before the fan-out and have every payload cite
  it; where an author must cite another, write that identifier beside the
  line's owner on the checklist, or the coverage diff reports the second
  author's promises as gaps. Mint a checklist prefix no test file in the
  repository already cites (the checker matches the pattern anywhere, so an
  earlier build's prefix reports a promise covered by a test written for
  something else) and read the checker's COVERED lines before the fan-out.
- **An existing `TEST_PATHS` file is read, then rewritten whole.** `Write`
  refuses to overwrite a file the agent has not read, so the unit author
  reads it first; under Claude Code its hook-confined `Read` reaches the test
  families for that. A file outside them is staged under `.agent-staging/`
  first; the lint refuses an existing `TEST_PATHS` file the author cannot read.
  When an author returns an existing test script as one whole-file write,
  check the delta byte-wise against the staged copy first (additions and the
  sanctioned edits, nothing else), before any behaviour run: a green suite
  cannot see preserved bytes the re-emission corrupted, such as heredoc
  fixtures the suite parses.
- **A convention, fixture or precedent you hand a blind author is proven
  under the target's whole shape first.** `NAMING`, `STYLE_PATHS`, `FIXTURES`
  and `HARNESS` are executable instructions, not prose. Write the idiom into a
  scratch file that carries the **target** file's harness flavour (its test
  attribute and runtime), its dependency surface (what it reaches — a
  database, a store) and its concurrency (as many concurrent consumers as
  the target has), run it there, and only then put it in a payload: an idiom
  proven under a sibling's `#[tokio::test]` panicked all ten tests under the
  target's plain `#[test]`. Before hand-writing a helper, read the crate's
  own test harness for one that already exists — the recorded hand-written
  accessor cost a full blind re-spawn of a 427-line file. Name a precedent
  by what it **exercises**, never by which file it sits in. Drive a fixture
  or double through every consumer shape its users will use (a reader that
  clears its buffer between reads and one that does not) and assert the
  values, not only the count. An author with
  no compiler cannot discover that your convention fights the language, and
  it will fight it once per test.
- **`SHARED_IDIOM` is identical, byte for byte, in every payload that shares
  the concept — test authors included.** Two implementers inventing the same
  helper produce two helpers; an integration author whose payload lacked the
  idiom every implementer had picked the other variant and did not compile.
- **`SEAM_FACTS` is a rule, never a body.** Optional on both test authors: the
  facts of existing code the tests must use that its doc comment says nothing
  about (`<function> refuses|requires <X> (path:line)`, at most 8, plus at most
  one `EXAMPLE_TEST: <path>`). Both authors can look a documented contract up
  with `code_item` in contract mode, so a fact the docs state is not repeated
  here. The hook refuses every other nav mode, so a body never reaches them.
- **Every fact you read from a tool, you read whole.** Never a verdict or a
  count through `tail`, `head` or `grep` — the exit status is then the
  filter's and the window reads like the whole answer; output to a file,
  `$?` on the next line, counts summed from the file; a fail-fast runner in
  its no-fail-fast form. Seven recorded runs paid a re-spawn for a fact read
  from a truncated window.
- **A setup claim is re-checked in the turn that spawns**, by the cheapest
  command that shows it (`git worktree list`, `test -f`, the command itself);
  a claim you cannot check that cheaply is written as an instruction
  (`work-on.md` Phase 4).
- **A blind author's files are formatted in the commit that lands them.** The
  test author cannot run the formatter; `gate_commit.py --autofix <gates
  file>` runs it over exactly the committed files.
- **Exact-path ownership is checked at commit time, mechanically.** The
  author's edit map admits the whole test family; its commitment is narrower.
  After `.agent-staging/` is deleted, diff the worktree's changes against the
  named `TEST_PATHS` — every path outside them is reverted, not negotiated.
  The check sees what happened, which is stronger than what was permitted.
- **`TEST_PATHS` is checked against the host's boundary at spawn time,
  mechanically.** `scripts/check_permission_maps.py --agent ... --host
  claude --root <X> --test-paths ... [--read-paths ...]` reads
  the frontmatter tool list first, then the maps: it refuses the spawn when
  a named path is edit-denied, a read path is read-denied, or a read path
  is named at all for a tool list with no `Read`. A read-allowed family that
  is edit-refused bricks the spawn silently; a map validated for a host
  where it does not load reads as evidence and is not; the pre-spawn check
  turns both into a one-line refusal.
- **A resume payload is a payload.** The complete field set for the agent's
  kind binds it, and `check_payload.py` lints it as a file like any other; a
  corrective-only resume fails on a dozen missing fields, and an agent
  resumed with half a payload works from half a world. When the resume
  changes how the deliverable lands, it says so in a `DELIVERY_CHANGE`
  block — staged sections: one `Write` plus several `Edit`s, each far under
  `MAX_SINGLE_EDIT` — beside, never instead of, the full field set
  (`work-on.md` Phase 4, the escalation ladder).
  Payload surgery on a resume (splicing in a correction, swapping a block)
  ends with `check_payload.py` on the result: it refuses any field that
  appears twice, and a stale second `DELIVERY_CHANGE` block makes the agent
  return an empty file it believes it delivered.
- **List fields take commas, whitespace, or both.** `TEST_PATHS`,
  `STYLE_PATHS`, `SUPPORT_PATHS` and `TARGET_PATHS` entries are separated by
  `,` or whitespace (`/a.rs,/b.rs` is two entries). Every entry is an
  absolute path. A path inside the remote command of a `limactl shell`,
  `ssh` or `docker exec` line is a VM path: the lint does not look for it
  on the host.
- **Verbatim fields are not linted as instructions.** In `CRITERIA`,
  `CONTRACT`, `DOSSIER-EXCERPTS`, `STYLE_SAMPLE`, `SUPPORT`, `FAILURES`,
  `CRS`, `PRIOR_CRS`, `RUN_EVIDENCE`, `CHECKLIST_RULES` and `FORMAT`,
  `${VAR}` spellings and quoted `token: a` test text pass; key-shaped
  secrets still do not. An intended literal `${VAR}` elsewhere takes
  `--allow-token '${VAR}'`, which, like `--allow-path`, is itself a defect
  when it matches nothing.
- **A support agent's report is a guidance doc, not a verdict.** Pointers,
  verbatim quotes, neutral flags (`WEAK?`, `no-test-found`, `NOT-FOUND`) —
  pasted into `## Build log` and investigated by you before anything acts on
  it. A support agent that starts ruling has stopped being auditable.
- **`FAILURE_LOG` is pasted verbatim, never summarised.** The clerk's value is
  exact quotes at `path:line`; a pre-digested log would pre-digest the
  ruling too.
- **`CONTRACT_HASH` stamps which contract an author saw.** Hash the contract
  files at spawn time, paste the hash bare — never explained — into every
  test-author payload, and re-hash when the author returns. A mismatch means
  the author's world went stale mid-flight: the re-spawn against the current
  contract is unconditional, whatever the author's report says. The hash
  exists for the orchestrator's comparison, not for the agent's use.
- **A payload that names a call carries its signature, not its name.** In
  `FIXTURES`, `HARNESS`, `STYLE_SAMPLE`, `SHARED_IDIOM` and `CONTRACT`: give
  the signature verbatim — **parameter types and return type** — never a
  parenthesised list of parameter *names*. For a helper the payload itself
  defines, paste the definition, not a description. An agent with no
  compiler cannot discover that `bytes` means `&[u8]` rather than `Vec<u8>`,
  and it will guess plausibly and wrongly, once per test.
- **A contract VIEW carries everything the test must NAME, not only what it
  calls.** Where a build changes existing code, generate a view per file the
  author needs: module docs, public types, public signatures, doc comments —
  with **every body and every private item removed** (a private helper's name
  and doc hand over the design as surely as its body would). The view must
  still carry every constant, every enum's exact variants, and every import
  path the test has to write, because a name the author cannot see is a name
  it invents.
- **A contract that changes a shared type is checked across the whole
  workspace before it ships.** A single-crate check proves the contract
  compiles where it is defined and says nothing about the callers that will
  break; run the workspace-wide, all-targets form of the repo's check
  command before the contract commit, because every downstream implementer
  forks from it.
- **A payload fact is verified only when the artifact that SHIPS is the one
  that ran.** Verifying a command in one shell and pasting a retyped,
  reformatted or path-adjusted variant into the payload verifies nothing —
  the difference is where the failure lives. Copy the invocation that
  actually ran, byte for byte. A literal the payload hands over (expected
  value, boundary datum, column count) is copied from a read at compose time,
  never reconstructed or paraphrased: the coverage gate matches citations, not
  observations, and the author cannot see the canonical file to notice drift.
  Where a claim selects between implementations that both typecheck (a
  feature flag, a platform arm, async against blocking), only the produced
  effect discriminates. A claim must also be runnable by the receiving agent's
  tools: the test authors and the reviewer run nothing, so say that, tell them
  to verify by reading, and run the check yourself when they return. A fact
  the agent cannot check is verified against what defines it: a path by
  listing it, a lint level, feature list, derive or dependency by reading the
  manifest or source that sets it, a literal by a tool that computes it, a
  timing bound by running it under the load it will be judged on.
- **A count a payload cites comes from a run on the receiving worktree's
  tree at the commit the payload targets**, never from an earlier phase's log
  (a merge or sync since makes it stale by construction); a repository-wide
  count is re-derived in the base worktree after the test authors' files land,
  because a package worktree forks from the contract commit and cannot see
  them. An implementer handed counts it cannot reproduce proves them on the
  pre-change tree.
- **A prose sentence naming what an env var or fixture mechanism DOES is
  verified, not asserted from memory.** Which database a URL targets, what a
  helper returns, which user a pool connects as — a blind agent cannot check
  the claim, so it builds against it as given. Run the check yourself, in a
  shell, against the real environment, and put the command beside the claim
  as `verified: <command run>`, on the same line or the next. Recorded
  failure: a payload claimed an env var targeted "the same database the
  fixture pools use" — false, and a blind agent built the delete-refusal
  assertion on it and hit a missing table. When you have not verified the
  fact yet, write the sentence as a discovery instruction instead
  (`discover which database X targets before...`) rather than as a claim.
  `check_payload.py` warns on an upper-snake env-var-shaped name (one
  carrying `URL`, `DATABASE`, `DB`, `HOST`, `DSN`, `PATH`, `DIR`, `USER` or
  `POOL`) next to a behaviour verb (`targets`, `points`, `connects`, `is the
  same`, `uses`, `returns`) with no `verified:` note nearby and no
  discovery phrasing.
- **`NOTICED:` is harvested into `## Build log`.** Every support report ends
  with one, `none` allowed; a `phase4-wave` call whose `args` name the dossier
  writes them there, and you log them unless its result says they were written or already there. The Phase 9
  deferred-issues capture draws on your own reads plus this harvest.
