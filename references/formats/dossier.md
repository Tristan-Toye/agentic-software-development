# 1. The dossier — `.discovery/dossiers/<ID>-<slug>.md`

`<ID>` is `W-NNN`. `<slug>` is kebab-case, 6 words maximum, never renamed.

## Front matter — the machine state, first bytes of the file

`/overview-dossiers` reads **only** this block. Keep it parseable and keep it current;
every field is a fact, so a command may rewrite it without touching the prose.

```yaml
---
id: W-014
title: Coalesce concurrent flush calls in FlushQueue
status: ready          # planned | ready | building | review | pr | done | dropped
created: 2026-08-10
updated: 2026-08-10
anchors:               # path:line evidence the plan depends on
  - src/flush.py:41
baseline_commit: 3f2611f   # HEAD when the anchors were last checked
ticket: PROJ-142       # the Jira or Linear key (profile tracker.kind); null when no
                       # ticket exists. A dossier written before the rename has
                       # `jira:`; every reader takes it the same way
branch: fix/PROJ-142-flush-coalescing
worktree: ../repo-W-014
pr: null               # null until a PR exists, then a list of full PR URLs, bottom of a stack
                       # first: [https://github.com/o/r/pull/83]; readers match by the number in the URL
tests_pr: null         # optional; only under the profile's `delivery.tests_pr: stacked`: the tests PR,
                       # stacked on the functional PR (`pr:`), as a list of full PR URLs like `pr:`.
                       # Written by `/work-on` Phase 9 once the tests PR exists (`dossier_edit.py set <dossier> tests_pr=<url>`)
blocked_by: []         # dossier IDs that must reach `done` first; a done
                       # blocker stays (removal: blocker done, or `--reason`).
                       # An entry is a dossier ID (`W-014`) or, while no dossier
                       # exists for it, a tracker ticket key (`ENG-783`) read from
                       # the ticket's blocked-by relations. A key means the dossier
                       # whose `ticket:` (or `jira:`) is that key; readers resolve
                       # it, and a key nobody carries is not done, so it blocks.
                       # /plan writes the dossier ID when a dossier for the ticket
                       # exists, the key otherwise. A blocker ticket the tracker
                       # shows finished (done, completed, canceled) is never
                       # written: `RELATION:` in the Build log only.
                       # A third kind, `PR-<n>` (`PR-4165`): a pull request of this
                       # repository that has no dossier or ticket (a colleague's
                       # work). It is read before the ticket-key rule. Met when the PR
                       # is merged into the build's base line; an open PR (or one
                       # merged into a branch not merged yet) is built, not merged,
                       # a stack candidate like a done dossier with an open PR
                       # (`delivery.flows.branched_work`: base on the one branch that
                       # holds them all, else wait); a PR closed without merging is
                       # never met and is reported on the run as `closed, not merged`
adrs: []               # ADR IDs this build produced; /work-on fills it
flow: 2                # the /plan v9 flow wrote it: `## Decisions` present, criterion
                       # shapes enforced; absent on older dossiers
contract_commit: 9c1e0d4   # the stubs commit on `branch:`; /plan Phase 5 sets it,
                       # /work-on Phase 2 cherry-picks it; null when there is none
parent: ENG-700        # optional: the key of the ticket's parent ticket (tracker relation),
                       # null/absent when it has none. The open-work graph groups dossiers
                       # by `batch:`, else by `parent:`
blocks: [ENG-784]      # optional, display-only: the open tickets (or dossier IDs) that wait on
                       # this one, read from the ticket's tracker `blocks` relations. The open-work
                       # graph draws an edge to each (an unplanned ticket as a "Ticket not planned
                       # yet" node); nothing is gated on it
batch: product-a       # optional: lowercase words joined by dashes. Names the dossier's feature batch.
                       # With a profile pattern `delivery.stub.branch: "feature/<name>"` the dossier
                       # builds on, merges into and plans from `feature/product-a` (never another
                       # batch's branch); the batch PR into the target is never merged by the
                       # pipeline. Absent: the one accepting branch, as before, unless the profile sets
                       # `delivery.stub.unbatched: "own"`: then the dossier is a batch of its own, named
                       # after its file (`W-001-some-slug.md` is `feature/some-slug`).
stack_on: W-001        # optional: the dossier ID this one is stacked on (an owner ruling: its own branch,
                       # cut from the other dossier's open batch branch, reviewed against it). Its batch
                       # branch is then cut from that branch, and /plan forks from it, instead of the
                       # target; once that branch is merged, the target holds its code and is used again.
frame_review: required # optional; needed on `ready` only when the profile's `review.frame_reviewers` is not
                       # empty: `required` (a build-log line `FRAME-REVIEW (<date>): <handle> — approved`
                       # or `waived by owner` must exist) or `not-needed`, which needs
                       # `frame_review_reason: <why>`. `validate_pipeline.py --ready`
touches_state: false   # `true` | `false`, written by /plan Phase 2 on a dossier created on or after
                       # 2026-12-13 (`plan_gates.SINCE`): `true` when the change adds or changes a status,
                       # stage, mode or other user-visible state; it then needs `### State sources` in
                       # `## Approach` (below). Older dossiers are exempt from every plan_gates.py check
delivery: kanban       # optional, stub (absent) | kanban; classify_delivery.py sets it. A kanban
                       # dossier may omit `## Decisions` and has one implementer package
delivery_gates:        # optional block list, `G2|G3|G4 pass|fail: <evidence>`, the planner's
  - G2 pass: no member used outside src/flush.py   # lines for classify_delivery.py
---
```

Status transitions, and the only writer of each:

| Status | Meaning | Written by |
|---|---|---|
| `planned` | The plan exists. The plan review has not passed. | `/plan`; `/work-on`, when it returns a dossier mid-build |
| `ready` | The plan review passed. Buildable. Committed mode: lands when the plan PR merges. | `/plan` |
| `building` | Agents are working in worktrees. | `/work-on` |
| `review` | Tests are green. The review cycle is running. | `/work-on` |
| `pr` | The branch is pushed. The run waits for the PR URL from the user. | `/work-on` |
| `done` | The PR URL is recorded and the worktree is removed. Terminal. | `/work-on` |
| `dropped` | Abandoned. The reason is in `## Build log`. | either |

`done` means **this build is finished**, not that the PR merged. Whether the PR
merges, and when, is the user's business and the pipeline does not track it.
Review comments on the PR are new work: they get their own worktree, through a
new `/work-on` run on the same dossier or a new dossier, never by reopening the
one that produced the PR.

## Body — fixed headings, fixed order

An agent seeks to a heading instead of reading the file. Emit the headings
verbatim. Do not add sections. A `## ` inside a code fence is quoted text, not
a section — the validator reads it that way — but the rule above still holds:
whole documents never land in the dossier, only their outcomes as lines.

| # | Heading | Content | Writer |
|---|---|---|---|
| 1 | `## Problem` | What is wrong or missing, with evidence labels. | `/plan` |
| 2 | `## Approach` | One sentence, then the reasons. Then an `Existing surfaces:` line (what the change extends and what it adds beside something similar, each with its reason, or `none — <what was searched>`), the `REUSE:` lines (`plan/phase-2.md` step 10), then a `Size: ~<n> production lines (<per package>); expect ~<m>` line (the planner's estimate, and what `plan_gates.py size` says an estimate of that size comes to in this repository; `<n>` above the profile's `plan.split_lines` needs the `SPLIT:` decision row), a `Built-in: <capability> — default: <what it provides>; gap: <what is missing>` line (or `Built-in: none — <reason>`), then the rejected options (a line that starts `Rejected` or `Alternatives`). No script asks for the `Existing surfaces:`, `REUSE:`, `Built-in:` and rejected-options lines: the plan reviewer reads them and opens the code (`reviewer-lenses/plan.md`). Last lines: `Diagrams affected: <file stems of docs/architecture/, comma-separated>` or `Diagrams affected: none — <why>`. Then `Diagrams new: <proposed stem> — <one line: the flow>` (comma-separated for several) or `Diagrams new: none — <why>` (the reason is mandatory; an older dossier's bare `none` is still accepted and the stage-3 author supplies it): a diagram the change must add (a flow across crates, processes or containers that no existing sequence diagram shows, or a new external system). | `/plan` |
| 3 | `## Decisions` | The decision register: one row per choice the plan makes (`flow: 2` only). | `/plan`; the owner's rulings land in its `Ruling` column |
| 4 | `## Contract` | Signatures and documentation comments. No bodies. | `/plan`, then `/work-on` until the fan-out |
| 5 | `## Work packages` | Table: package, owned paths, depends on. | `/plan`, then `/work-on` until the fan-out |
| 6 | `## Acceptance criteria` | Numbered. Each one falsifiable. | `/plan` |
| 7 | `## Proof scenario` | Only when a screen shows a criterion: the data, figures and journeys the screenshots show (below). | `/plan` |
| 8 | `## Build log` | Append-only: spawns, merges, arbitrations, rounds, SHAs. | `/work-on` |

A dossier without `flow: 2` (planned before the v9 flow) has no `## Decisions`
section; the validator accepts both layouts and keys the check on `flow`.

### `## Decisions` — the decision register

Every choice the plan makes is a row, written before the contract
(`/plan` Phase 3), so each one-way door is visible before anything is built on
it:

```markdown
| ID | Kind | Choice | Why | Trigger or where | Ruling |
|---|---|---|---|---|---|
| R-PINS | DECIDE | postgres:16.4 pinned in compose | matches ADR-0007 | ADR-0007 | — |
| R-BOUNDS | CONFIRM | max 64 queued items per tenant; total = tenants x 64 | the flush buffer is in memory | one-way once tenants rely on the cap | approved 2026-11-21 |
| D-03 | FIX | the reload path bypassed the guard; routed through it | one right fix | WP P2 | — |
| D-04 | FYI | the old helper stays for the CLI | — | — | — |
```

- **Kind** is one of `CONFIRM` (a one-way door: the owner rules on it on the
  plan's CONFIRM card), `DECIDE` (a two-way door the planner picks and records;
  the owner may overturn it until `/work-on` starts), `FIX` (a defect with one
  right fix: the dossier applies it) or `FYI` (recorded only).
- **Trigger or where**: a `CONFIRM` names its one-way trigger (the event after
  which undoing it costs a migration, a breaking change, money, or an
  owner-visible behaviour change); a `FIX` names where the dossier applies it
  (a contract member or a work package); a `DECIDE` deferral names who decides
  and when.
- **Ruling** is the owner's answer to a `CONFIRM` (or an overturned `DECIDE`),
  copied from the card; `—` until then.
- Seven rows are mandatory, `n/a, because …` being a valid choice: `R-PINS`,
  `R-BOUNDS`, `R-STAGES`, `R-NAMES`, `R-WRITERS`, `R-TRUST`, `R-FAILS`. At most
  six rows are `CONFIRM`. `plan_flow.py register` checks the shape; with
  `--ready` it also requires a ruling on every `CONFIRM`.
- A row whose choice turns an always-on behaviour into one a config must turn on (absent = off) carries the marker `DEFAULT-FLIP:` at the start of its `Choice`. `validate_pipeline.py --pre-fanout` then requires a `CENSUS-EMITTED:` line in the build log.
- Every `CONFIRM` row has one line in a `### Premises` subsection:
  `- <ID>: FACT path:line — <what the code does today>; live|latent|new`
  (`/plan` Phase 3, "Premises: check before you ask"). The anchor was opened
  before the owner was asked; `new` (nothing exists yet) needs none.
- While the product model says `launch: pre-launch`, no `CONFIRM` row rests on
  a compatibility or migration trigger; such a choice is `DECIDE`.
- `### R-TRUST` also holds the access routes of each new or newly exposed
  resource (`/plan` Phase 3).
- A row whose `Choice` starts `SPLIT:` answers the size limit
  (`plan.split_lines`); its `Ruling` records `keep whole — <reason>` when the
  owner keeps one dossier.

### Who owns the contract and the work packages, and when

`## Contract` and `## Work packages` are the fan-out's two inputs, so they share
one lifecycle:

1. **`/plan` writes both.** The plan reviewer checks the contract for
   buildability and the packages for path disjointness, so both must exist
   before the review.
2. **`/work-on` may revise both in Phase 2**, while it materialises the contract
   as real files. Writing the contract as code exposes what prose hides — a
   missing type, an unstated error, a path that turns out to belong to another
   package. Fix it in the files and in the dossier, and note the change in
   `## Build log`.
3. **Both freeze at the fan-out.** After Phase 4 spawns anything, a change to
   either costs a re-spawn of every agent that read it. From that point a
   contract change arrives only as a `CONTRACT-CHANGE:` ruling or a `GAP:` fix,
   and a package change only as a merge-conflict post-mortem.

No agent ever writes either section. An implementer that cannot satisfy a
signature returns `CONTRACT-CHANGE:` and stops.

### `## Contract` — the load-bearing section

The contract is the reason this pipeline runs three agents concurrently and
blind. The unit test author, the integration test author, and the implementer
all build against these signatures and these documentation comments, so none of
them needs to see the others.

- Signatures and documentation comments only. **No bodies** — a body is the
  implementer's work.
- What the dossier is about, not whole files: what it adds or changes, and what
  it names. Unchanged neighbours a builder only reads go in `SUPPORT`.
- Terms the signatures lean on are defined in a `### Definitions` list under
  `## Contract`, one `- **term** — meaning` each. Phase 2 copies every one into
  the stubs' documentation; `validate_pipeline.py --pre-fanout` refuses a term
  that reached no stub unless it is logged `DOSSIER-ONLY-TERMS:`.
- A file's code block sits under `### <path>` or `### New: `<path>``;
  `dossier_edit.py sync-contract` takes `<path>` (the backticked one when the
  heading has a `New:`/`Changed:` prefix) and rebuilds the block. A
  `### Changed: `<path>`` section with prose and no code block is allowed and
  `sync-contract` leaves it as written.
  A fenced block under `## Contract` whose first line is `// <path>` (`# <path>`)
  names its file as well, with or without a heading (#876); `sync-contract` keeps
  that line and rebuilds the rest.
- Documentation uses the language's own form: XML doc comments for C#, rustdoc
  for Rust, docstrings for Python, TSDoc for TypeScript, javadoc for Java.
  Never a bare `//` where the language has a documentation form.
- Each documented member states its promise in observable terms: what it
  returns, what it raises, what it guarantees about order, and what it does with
  empty or invalid input. **A promise no test can observe is not a promise** —
  delete it or make it observable.
- **The contract is the referee.** When a test and an implementation disagree,
  the contract decides which one is wrong (`primary-agents/work-on.md`, the
  arbitration rule). So an ambiguous documentation comment makes the
  orchestrator the wrong party, not the agent that read it.
- Only the orchestrator writes this section. An implementer that cannot satisfy
  a signature returns `CONTRACT-CHANGE:` and stops.

#### Lines the plan checks in `## Contract`

Each line below is one plain line of `## Contract`, written beside the signatures.
`plan_gates.py` checks them, `Registries:` excepted (`validate_pipeline.py`, `plan_mechanics.py check`);
they bind a dossier created on or after its `SINCE` date.

- **`Registries:`** — the call-site list's registry line. A new member of an
  enumerated kind (a table, a route or page, a permission, a tool) is also an
  entry in every file that lists all members of that kind (a seed policy, a map of
  shared pages, a permission table). Find them: grep the repository for an
  existing sibling's identifier; each hit that holds the sibling only as one entry
  of a list or a map is a registry. Write `Registries: <path> — <what it lists>;
  <path> — <what it lists>`, or `Registries: none — <what was grepped>`. No
  script asks for this line: the plan reviewer greps for the registries.
  No package owns a registry by default: give each one to a work package, or make
  it a contract-commit item.
  The sibling grep has no file-type filter: a data fixture directory or snapshot
  that holds one entry per member, and a spec that iterates a source registry to
  assert each member has such an entry, are registries too (`plan/phase-4.md`,
  "Fixtures and coverage specs are registries").
- **`Importers:`** — one line per exported member: `Importers: <member> — <non-test
  production path>`. A member with no importer outside its own file and the tests
  is not exported: it stays module-local, or `Unused-export ignore: <member> — <why>`
  names the ignore entry that covers it. The repository's dead-export gate (knip
  `--production`, `ts-prune`) fails on an export that only tests read, so the
  amendment would cost an arbitration round after the fan-out. The check is a
  warning (`[unused-export]`): it reads `export` declarations of the contract's
  code blocks, so it covers TypeScript and JavaScript only; for other languages the
  contract reviewer asks the same question.
- **`KEPT:`** — a behaviour-preserving move. Each behaviour the move keeps is one
  line: `KEPT: <behaviour> — base <path:line>`. The citation is the base body's
  line. Copy the base doc comment's words, or check your words against the cited
  lines before the fan-out. A sentence with no base citation is not a promise. The
  check is a warning (`[move-citation]`) for a dossier whose approach says
  "no behaviour change".
- **`PROBE:`** — a dependency's failure path. A promise about what a third-party
  library returns, raises or delays on a failure path (which error, its text or
  class, when it arrives) carries, next to its source citation, one line `PROBE:
  <command or test> -> <observed output> (<crate or package>@<locked version>)`.
  The probe is a test or scratch binary built with the repository's lockfile. A
  promise with no probe output is marked `(unproven)`. An `(unproven)` mark is a
  defect at `ready`, and `check_payload.py` refuses a test-author payload that
  carries it.

#### The observability checklist

`validate_pipeline.py` checks two rows mechanically for a dossier that is not yet `done`: a member that can fail or
takes a key, id or path states its failure or absent case (`[contract-failure-doc]`, a warning), and every file the
contract names in a header comment is owned by a work package (`[contract-covers-paths]`, a defect); a changed file's existing sibling test (`x_test.rs`, `test_x.py`, `x.test.ts`) is owned by a package too (`[package-guard]`, a defect).

Every failure this pipeline can suffer that has no diagnosable cause starts with
a promise a test could not observe. Run each documented member past these before
the fan-out:

| Ask | A failure looks like |
|---|---|
| Does the return value say what it **means**? | `"drains the queue"` with a return type and no stated meaning — two test authors guess differently |
| Is every error named, with its trigger? | `"raises on bad input"` — which error, and what is bad? |
| Is order stated when order exists? | `"returns the items"` — in what order? |
| Is the empty case stated? | zero items: empty collection, null, or an error? |
| Is the invalid case stated? | negative size, absent key, closed handle |
| Does a member that takes an expected value for a stored key state the **absent-key** case? | `set_if(key, expected)` with no word on a key that does not exist — created, rejected, or treated as a mismatch? |
| Does a **composed existing member** get inputs that meet its preconditions, and is its failure case stated? | a new member calls `parse(x)` with a value `parse` rejects, and the docstring says nothing about what the new member does then |
| Are concurrency words defined? | `"coalesces"` — what does the second caller receive? |
| Is the member's **visibility** stated? | `header_of` named as the read seam with no `pub` — the blind author cannot even compile against the contract |
| Are the words in the docstring measurable? | `"efficiently"`, `"properly"`, `"safely"` are never promises — delete them |
| Does a new event or typed-payload variant name **every member it carries and every member it leaves empty**? | `EventKind::Resumed` leaning on `track`'s general docstring ("the track, when the event is about one") — the implementer reads it narrow, the test author wide |
| Does a member that **normalises** a value to find, key or deduplicate it (strip, rstrip, case fold, path cleanup) say, in the same sentence, which form the later comparison or output uses — normalised or as written? | `"the first line equal to it after rstrip"` beside a block compared "line by line" — the blind test pins the normalised reading, the implementation compares the line as written |
| Are the trait bounds an assertion needs **derived**? | `expect_err` on a type without `Debug`, `assert_eq!` without `PartialEq`, a second move without `Clone` — the stub compiles, the test does not, and a blind author cannot see the derive set |
| When two refusals can both apply, is the **precedence ladder** stated? | `"rejects an empty name and an unknown kind"` with both true in one call — which error comes back first? |
| When the result passes through a **pre-existing seam** that reorders, dedupes, refuses or clamps, does the doc state the post-seam form and **name the seam**? | `"returns the ids"` where the store's `save` sorts and dedupes — the blind author asserts insertion order |
| Does a **composed member** name the precondition its callee enforces, and what happens when the callee refuses? | `register` calls `Registry.add`, which refuses a duplicate name, and the docstring says nothing about the duplicate case |
| Does a clause that **names a set, fixes a string comparison or skips a check** give one input it accepts and one it refuses? | `"matches the allowed kinds"` — which scope, which comparison; a skip clause names the input it lets through and the one it still refuses |
| Does a message a test matches state the **token** it must hold? | a pinned sentence breaks on every prose improvement; an unpinned message is invented by the blind author and checked by nobody — `threads == 1` says which refusal fired and survives any rewording |
| Does a sentence that **derives rows or counts from source text** state the line-anchored pattern it means? | `"the count of const NAME: Duration items"` — which indent, do digits belong in a name, does a comment count |
| Does a contract that states an end state for an object **wider than the thing that creates it** (a cluster-wide role, a shared queue) say the attributes hold at creation only? | a guarded create runs once per cluster, every later run swallows the duplicate and its attributes; check what correctness needs at the point of use |
| Does every documentation link resolve **with the stub scaffolding gone and again after the implementer's own imports**? | a bare link fails at the contract commit, an explicit path becomes a redundant-link lint once the body imports the type: decide per link by whether the finished file imports the type, and run the docs gate at both commits |
| Does a promise about a **dependency's failure path** carry a `PROBE:` line with the observed output, or an `(unproven)` mark? | the contract cites the library's source line and promises the typed error survives; a second file (a wrapper, an async completion) replaces it, and the test author's test cannot pass |
| Does each behaviour a **move** keeps carry a base `path:line`: **cited from the base body, or paraphrased?** | "register the new instance, then retire the old one" where the base retires first — the test author asserts the paraphrase |
| Does every **exported** member have a named non-test importer outside its own file, or is it module-local? | a domain constant only tests read: the dead-export gate fails after the fan-out and the contract is amended |

A promise that survives this list is one a blind test author can turn into an
assertion. A promise that does not is a row-3 arbitration waiting to happen
(`work-on.md` Phase 6), and a recurring one becomes a ratified rule in
a rule in this repo's own rules file (Phase 8b).

**Keep this pass's output — it does not end at a checked box.** One line per
member per category that survives becomes `PROMISE_CHECKLIST` (`work-on.md`
Phase 3): the list `unit-test-author` covers, and the list Phase 5 diffs its
report against. Running the checklist and discarding the result means the
unit author re-derives it by hand from the docstrings, and Phase 5 re-derives
it again to check — two more freehand passes over the same six categories,
each free to land on a different answer than this one.

**Each line carries its strong form — the concrete assertion shape, not the
promise's topic.** A checklist line that names a category without naming the
assertion still leaves the author free to write a weak oracle: `returns the
count of items written` invites `assert result.is_some()` as easily as it
invites the real check. So every line states the assertion a test makes of
it, with the concrete value stated wherever the docstring states a value:

```
flush — return meaning: returns the count written → with 3 items queued and
        batch_size=10, assert the return value equals 3 (never is_some)
flush — order: oldest first → queue items A, B, C; assert the store received
        them in exactly [A, B, C]
flush — empty case: returns 0 → assert the return value equals 0 and the
        store received nothing
flush — derives: Result<Written, FlushError> → expect_err needs Written:
        Debug, assert_eq on Written needs PartialEq — the stub derives both
```

**A line quotes its doc comment.** Each `PROMISE_CHECKLIST` line carries
`doc: "<verbatim phrase>"` copied from the stub's documentation comment, so the
line is the contract's promise and not the orchestrator's reading of it. A
line whose strong form names a value or type that neither the quote nor a
criterion names (a "no span" or a "half-up" the comment never said) is a
defect of the checklist: fix the comment first, then re-derive the line.
`check_payload.py` fails a quote that is not a substring of the stub.

**Derive-sets are part of the checklist.** For every line whose strong form
asserts through `expect_err`/`unwrap_err` (`Debug` on the Ok type),
`assert_eq!` or any equality (`PartialEq`, often `Eq`), or moves a value
twice (`Clone`), the line names the bound the assertion requires, and
`/work-on` Phase 3 checks the stub's derive set satisfies it — or the
payload's `FIXTURES` names the house idiom to use instead (`match` on
`Err(e)` where an `Arc<dyn Tool>` field blocks `Debug`). The recorded
`Validated` derived only `Clone`; the integration tests called `expect_err`,
and the file failed to compile at the Phase 5 commit — one corrective resume
after two blind authors had done nothing wrong.

**A line the integration author owns carries `[IT]`; one the unit author owns
carries `[UT]`.** `compose_payloads.py --kind integration-test-author` copies
every `[IT]` line of `.discovery/checklists/<ID>.md` into that payload's
`PROMISE_CHECKLIST` (every line for a test-only change), and
`validate_pipeline.py --pre-fanout` refuses an `[IT]` line carried by no
integration payload of the wave (#533).

**A line that states the whole result carries its assertion form as a
tag.** `[whole-value]` on a line that states the whole result — "gives
exactly", "gives `[A, B]`", "gives `Ok(vec![])`", a full list — means ONE
equality over the whole value; a length check, a membership test (`any`,
`contains`, `find`) or a per-field check on such a line is a weak oracle
that passes against the correct body and survives the mutant. `[member]` on
a line that states membership only ("holds …") means membership of the
WHOLE element, never of one field of it. The tag rides the line into
`PROMISE_CHECKLIST`, where the unit author asserts by it; `check_payload.py`
warns on an "exactly" line with no tag, and `/work-on` Phase 3's seventh
diff checks every whole-result line carries one. Six recorded mutation
survivors from three blind authors sat on untagged "gives exactly" lines:
three delete-first rewrite rounds and six mutants re-run.

```
flush — order: oldest first → queue A, B, C; assert the store received
        exactly [A, B, C] [whole-value]
flush — return meaning: returns the written ids → assert the result equals
        exactly [id_a, id_b] [whole-value] — never len() == 2 plus any(...)
index — membership: holds every seen id → assert the whole element
        (id, seen_at) is in the index [member] — never the id alone
```

**A line that holds for every input of a domain carries `[property: <kind>]`
and the `domain:` its generator builds.** An example test checks a promise at
the one point the author picked; a property checks it across generated
inputs, and kills the mutants that the one point misses (a wrong branch for
two-element lists, a swap that only shows with duplicates). Tag a line only
when its promise is stated for a whole domain, and only with a kind the
contract line itself justifies:

| Kind | The contract states | The test asserts |
|---|---|---|
| `invariant` | a bound, shape, order or membership of every result | the stated fact, for every generated input |
| `round-trip` | both directions (`decode(encode(x)) == x`, a parse of a render) | the round trip, never one direction recomputed |
| `metamorphic` | how the result moves when the input moves (permuting the input leaves the set unchanged, a bigger limit never returns less) | the relation between two calls |
| `model` | behaviour a tiny model reproduces (a dict for a store, a list for a queue) | the subject equals the model after the same generated operations |
| `error-domain` | a named error for a whole class of invalid input | that error, for every generated input of that class, and nothing else asserted |

Never tag a line whose only test would compute the expected value with the
algorithm the contract describes: that property passes against any body that
makes the same mistake as the test. Idempotence, commutativity and the like
are properties only when the docstring states them. `domain:` names the
inputs the generator builds **by construction**, boundaries included (empty,
one element, duplicates, the extremes the docstring names): a generator that
filters a broad domain runs most cases on trivial inputs, and QuickCheck's own
worked example of an ordered-list property had only 19 of 100 cases with more
than one element. The line keeps its concrete example, and its other tags:

```
flush — order: oldest first → queue A, B, C; the store received exactly
        [A, B, C] [whole-value] [property: model]
        domain: 0..20 distinct items, queued in generated order
parse — invalid case: raises ParseError on a line with no `=` →
        [property: error-domain] domain: any printable string without `=`
```

The unit author writes a property only when `PROPERTY_LIBRARY` names a
library the repository already declares (`compose_payloads.py` reads the
manifests; the author cannot add a dependency). Otherwise the tag is dropped
and the line stays an example test. A property counts as covering its line
only when it kills that line's mutant in the Phase 6 mutation check.

A line whose strong form cannot be written is a promise no test can observe,
and the observability checklist should have deleted it one step earlier.

### `## Work packages` — path ownership is assigned, never discovered

```markdown
| Package | Owned paths | Depends on |
|---|---|---|
| P1 flush coalescing | src/flush.py | — |
| P2 reload guard | src/reload.py | P1 |
| UT unit tests | tests/unit/test_flush.py | — |
| IT integration tests | tests/integration/test_flush_flow.py | — |
```

Every script reads this table through one parser (`driver_common.parse_package_rows`), which
finds the columns by header name, so the order is free and `| package | ID | depends on | Owned |`
reads the same: `Package` / `Name`, `ID`, `Owned paths` / `Owned` / `Paths`, `Depends on` /
`Depends`; a table with no such header is read by position.

Owned path sets are **disjoint across every row**, including the test rows.
Concurrency is safe only because of that disjointness. Two rows that want the
same file are one row, or they are sequenced with `Depends on`.
`scripts/validate_pipeline.py` checks this mechanically before any fan-out.

### `## Acceptance criteria` — falsifiable or absent

Each criterion names the observation that would prove it false. `The flush is
efficient` is not a criterion. `With 3 parallel FlushAsync calls and 5 queued
items, the store receives each item one time` is a criterion.

#### Criterion shapes

Two shapes help a criterion name its observation. No check reads the shape of
the sentence: the plan reviewer asks what observation proves the criterion false.

- **EARS**, for behaviour: it starts with `When`, `While`, `If`, `Where` or
  `The`, and says `shall`; an `If` criterion (unwanted behaviour) also says
  `then`. `When two flush calls overlap, the queue shall send each item to the
  store one time.`
- **Quality scenario**, for performance and reliability: it starts with
  `Quality scenario:` and names the stimulus, the response and the measure.
  `Quality scenario: stimulus 1 000 queued items; response one flush; measure
  under 200 ms at p95 on the CI runner.`

A fitness function is written as a concrete check command on a `Check:` line
with a non-empty backticked command (`` Check: `cargo test -p flush --
coalesce` ``): `/work-on` implements it and the gate runs it.

**Every criterion ends with an owner and an environment**, in this shape:

```
1. With 3 parallel `flush(batch_size=10)` calls and 5 queued items, the store
   receives each item one time. (owner: tests/integration/test_flush_flow.py;
   env: local)
```

`owner` is the test file that will prove the criterion — a `## Work packages`
test row — and `env` is where that test runs: `local`, a VM or container
name, or `ci`. The validator rejects a criterion with no annotation, so a
criterion nobody owns cannot reach the fan-out. `/plan` writes the annotation
from its own package table; `/work-on` Phase 3 re-checks it against the real
split, and a criterion whose `env` names services the machine cannot provide
is a `/plan`-shaped defect — fix it before anything spawns, not after a red
suite that cannot even run.

A criterion whose values cross a serialization boundary (span attribute to
collector export, struct to JSON, message to wire) pins the wire form of every
field: the exact encoded shape, not the logical type. `intValue` as a
digit-string is a promise; `an integer` is not. Test fixtures come from a real
capture across the boundary, never from hand-written samples, because a
hand-written fixture repeats the author's wrong reading of the format. The plan
review checks for this.

A criterion this machine cannot observe carries `UNVERIFIABLE-LOCALLY` plus
the agreed substitute in the same line — the command that observes it
elsewhere, or the deploy-check it defers to. The validator rejects the marker
without a substitute; search the repository's own runtime (deploy files, VM,
compose stack) before using it, and name what you searched.

A criterion that cannot be observed is unobservable, not merely flaky. Before
you keep one, check it for these:

- **Contention:** it names the mechanism (two tasks on a multi-thread
  runtime, not futures joined on one), a margin (the window the winner holds
  the resource against the time the loser needs to reach it, measured) and a
  sample large enough to see the flake rate (a 1-in-20 flake passes twelve
  runs about half the time). A race against a process names the poll cadence
  and the run's whole duration, or the race is replaced by a deterministic
  hook.
- **Counts over a run** name the window (the first call, one scenario), never
  the whole run, unless the run reaches the subject exactly once and nothing
  else emits the observable: a number equal before and after the change never
  goes red.
- **Numeric windows** state the arithmetic: the estimator the contract
  defines, the counter the fixture reports, and the unit if they differ.
- **Chunked input or output** includes a length that is not a whole multiple
  of the chunk size.
- **The oracle is not the subject's own report** (a self-reported counter, an
  attempt header, a status endpoint), however well the contract documents it:
  assert on a channel the subject does not author. Where that is the only
  channel, say so and add a bound a dead or constant value fails.

### `## Proof scenario`

```markdown
Data: <the demo data set the captures run on>
| Entity | What every screen that shows it must show |
|---|---|
| Invoice INV-001 | Total: €1,200.00; Status: Paid |
Journeys:
- J1 pay an invoice: invoice list → invoice page → paid receipt
States: invoice list: empty
Phone width: invoice page; J1
```

One entity row for each thing the screens show, so that two screens cannot show
different figures for it. Each journey is its success path. `States:` names only
the empty, error and loading states a criterion names. `Phone width:` names the
screens whose layout the change alters, and J1.

### `## Build log`

Append-only. One line per event, newest last. Record: each spawn and its
outcome, each worktree merge, each test-versus-implementation arbitration and
its ruling, each `CONTRACT-CHANGE:` decision, each review round and its change
requests, each blocker head the build took (`BLOCKER-HEAD: <id> <branch>@<sha>`),
the one-line summary of each structured record below, and anything
that surprised the orchestrator. This section replaces the changelog, the
review files, and the anomaly log. It is a human view: no gate or tool depends
on a line in it that a record below also holds.

`scripts/validate_pipeline.py --pre-fanout` reads the pre-fan-out facts from
front matter and the log: the `hooks:` and `contract_review:` front matter
fields (the contract commit SHA the review read, or `skipped — <reason>`; a SHA
that is no longer the current contract commit is refused as stale), and the
log lines `PAYLOAD-LINT:`, `SUITE-RUNNER:`, `CENSUS:` (a pin the
contract shifts, with its owner, or `CENSUS: none — <what was grepped>`), and
`CENSUS-EMITTED:` (the emitted-output search a `DEFAULT-FLIP:` decision requires: `CENSUS-EMITTED: <codes, messages, defaults dumps> — <hits and owner | none>`), `CHECKLIST-IDS:` (the repo's promise-coverage script's parse count against the
draft `PROMISE_CHECKLIST`, or `CHECKLIST-IDS: none — no coverage script`; a
`parsed 0/` line is refused).

Phase 4 (a file passed on after two returns) and Phase 6 add `TEST-FAULT: <test file> — <first error line>` for a fault of the test file itself, at most one line per file and never an `ARBITRATION:` line.

A fix wave adds the composer's lines as printed: `GROUPED: <packages> — <path>` where packages became one, and `SEQUENTIAL: <why>` where a wave of several packages, or one package of it, ran in the build worktree.

Phase 6 adds `CENSUS-SYNC: <files> — <literal> — <hits and owner | none>` after a mid-build sync that merged a moved base, and a row-3 `ARBITRATION:` line on a member that delegates to a library carries `lib=<path>:<line>@<version>`.

**Structured build records.** Facts a gate or a tool reads live in files next
to the dossier, written by `scripts/build_records.py` and
`scripts/dossier_edit.py`, never scraped from the log (the `.yaml` files hold
JSON, a YAML subset):

- `.discovery/checklists/<ID>.md` — the `PROMISE_CHECKLIST`, one
  `member — category: promise` line each; the gate checks it exists and names
  the contract's members.
- `.discovery/deferred/<ID>.yaml` — `items` (`id` D-n, `evidence`, `fix`,
  `boundary`, `blast_radius`, `state` open|fixing|fixed|wontfix|dossier) and
  `sources`; "nothing deferred" is `items: []` plus sources.
- `.discovery/decisions/<ID>.yaml` — `decision`, `alternatives`, `why`,
  `evidence`, `phase`, the source of the Phase 8 ADRs.
- `.discovery/blocker-removals/<ID>.yaml` — a blocker removed while its
  dossier was not done, with the `--reason` given.
- A row-3 lesson is a `Lesson:` git trailer on the commit that fixes the
  contract, not a log line.

**One line per event means no embedded documents.** A reviewer reply lands as
a ledger — one line per change request:

```
- r1 style: CR-style-1 <one-line requirement> — <path:line> — accepted
- r1 perf: CR-perf-1 <one-line requirement> — <path:line> — demoted (no input scale stated)
- r2 style: CR-style-1 resolved
```

The full reviewer document travels only in the fix implementer's spawn
payload. A short quoted excerpt, when one is needed, goes inside a code fence
— fenced content is never a section.

---
