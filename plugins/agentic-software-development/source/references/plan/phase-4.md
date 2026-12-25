<!-- /plan, Phase 4. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: none -->

## Phase 4 — Write the dossier

Write `${RUN_ROOT}/.discovery/dossiers/W-NNN-<slug>.md` with the ID claimed at the
frame's go (Phase 1, or Phase 3 for a batched frame), the front matter, `flow: 2`, and the seven sections in order:
`## Problem`, `## Approach`, `## Decisions`, `## Contract`, `## Work packages`,
`## Acceptance criteria`, `## Build log`, with `## Proof scenario` before the
log when a screen shows a criterion (below). **All seven are mandatory for
every plan**, whatever its size (a kanban dossier omits `## Decisions` when it has no choice to record). A provisional number is settled at Phase 8,
which re-checks it against the base tip before the push.

With `delivery.flows.branched_work: true`, when the batch's stub PR is already open (`stub_target.py --root <repo> --dossier <ID>
--dry-run` prints its branch and no `cut`), say in the plan's note that the dossier "joins the open stub" (its PR goes into the
feature branch and the integration PR grows).
When the request names a feature batch (a product parent whose issues ship
together), write `batch: <name>` in the front matter (lowercase words joined by
dashes; `references/formats/dossier.md`). Write no `batch:` when it names none (a profile with
`delivery.stub.unbatched: "own"` then gives the dossier its own batch, `feature/<slug of its file name>`).
When the owner rules the dossier is stacked on another one (its own branch, cut from that dossier's
branch while it is open), write `stack_on: <that dossier's ID>` too, beside `blocked_by:`: the branch
cut reads it (`scripts/stub_target.py`), so the branch starts from that dossier's code, not from the target.

Kanban: when `python3 ${PLUGIN_ROOT}/scripts/delivery_flows.py --root ${RUN_ROOT}`
prints `"kanban": true`, read `${PLUGIN_ROOT}/references/plan/kanban.md`
("Phase 4") first: a small change gets a dossier sized to it.

`## Decisions` is the Phase 3 register, copied with its rulings. **Apply every
FIX row** before you write the contract: the fix lands in `## Contract` or
`## Work packages`, and the row's `Trigger or where` names it in backticks.

`## Approach` states the census result (`## Census` of the findings file) in
one `Existing surfaces:` line before the rejected options: what the change
extends, and what it adds beside something that exists, each with its
reason; `Existing surfaces: none — <what was searched>` otherwise. An added
surface that sits beside a similar one is a rejected option's twin: the
alternative "extend the existing one" is written down and loses on a stated
cost.

Under that line, copy the findings file's `REUSE:` lines. A new helper in
`## Contract` of a kind Phase 2 searches for has its `none found` line there.

Say what the built-in option is in one `Built-in:` line, from the `STANDARD:`
lines of the findings file: `Built-in: <capability> — default: <what the
library or framework provides>; gap: <what is missing, with the evidence>`, or
`Built-in: none — <why no library in use covers it>`. A line that is not
`none` makes the PR open with `## Why not the built-in / simplest option`
(`/work-on` Phase 9).

State the size next to the census: `Size: ~<n> production lines (<per
package>); expect ~<m>`. `<n>` is your estimate. `<m>` is the number that
`plan_gates.py size --estimate <n>` prints for it (Phase 3, "Scope"). The line
is a record for the reader and for later plans; `<n>` above `plan.split_lines`
needs the Phase 3 `SPLIT:` row.

Write `touches_state: true|false` in the front matter. When `true`, copy the
findings file's `## State sources` into `## Approach` as `### State sources`
(its table and the `Guards:` line); `validate_pipeline.py` refuses a `true`
dossier without it, and without the Phase 3 DECIDE row when the plan layers a
new state over two or more stored ones.

End `## Approach` with one line, `Diagrams affected: <file stems>` (the
`docs/architecture/` files, stem without extension, that this change makes
stale: `c4-classes-ports, seq-boot`) or `Diagrams affected: none — <why>`
(the reason is mandatory: the stage-3 diagram review shows every part, so a
`none` says what makes it none, e.g. `none — a helper no diagram shows`); a repo
without `docs/architecture/` gets `none — no docs/architecture in this repo`. Then one more line,
`Diagrams new: <proposed stem> — <one line: the flow>` (several
comma-separated: `seq-x — flow a, c1-ext — the new system`) or
`Diagrams new: none — <why>` (same rule). It lists a diagram the change must **add**: a flow that
crosses crates, processes or containers and that no existing `seq-*` diagram
shows (stem `seq-<flow>`), or a new external system (stem `c1-<name>`, an
addition to the c1 context). A change inside one component, or a flow an
existing diagram already shows (that one goes on `Diagrams affected:`), gets
`none — <why>`; so does a repo without `docs/architecture/`. A dossier written
before this rule, with a bare `none`, is still accepted: the stage-3 diagram author then
supplies the reason. The plan reviewer checks
both lines against the change, and `/work-on` Phase 9 creates every listed
diagram and gates on both (`validate_pipeline.py --diagram-gate`).

All seven matter. Two of them get extra care because **their errors are invisible
until they are expensive** — the fan-out consumes them mechanically, so a defect
there does not read as a defect, it reads as an unexplainable test failure:

| Section | Read by | If you get it wrong |
|---|---|---|
| `## Contract` | 3 agents, concurrently | **silent** — all three build against a broken spec, and the failure has no discoverable cause |
| `## Work packages` | the fan-out and the merge | **silent** — two agents write one path, one merge wins, the other's work is lost |
| `## Acceptance criteria` | the integration author, and the final gate | loud — a `GAP:` return, or a criterion no test can observe |
| `## Problem`, `## Approach`, `## Decisions` | a human, the owner, and you at arbitration time | recoverable — somebody notices and asks |
| `## Build log` | nobody yet; `/work-on` writes it | leave it empty |

### `## Contract` — the most important thing you write today

**Read the contract-craft rules before you write a docstring** — every run:

1. `${PLUGIN_ROOT}/references/formats/dossier.md` § "The observability checklist"
   — return meaning, named errors, order, the empty case, the invalid case,
   concurrency semantics, and the unmeasurable words that are never promises.
2. **This repo's own rules file** — the rules earlier runs paid for, each one
   there because an ambiguity in a contract cost a double re-spawn (`/work-on`
   Phase 8b). Look where the repo keeps them (`docs/adr/RULES.md`, a rules
   section in `CLAUDE.md`, a conventions doc); there may be none yet. Reading
   them is the whole return on that cost, and a repo rule outranks
   `skills/standards/engineering-standards.md`. The repository's standards
   for `plan` and the packs that apply are listed by
   `python3 ${PLUGIN_ROOT}/scripts/compose_payloads.py --standards-for plan --root <repo>`.

Then write the signatures and the documentation comments, **with no bodies**.
Three agents will build against this text concurrently and blind: a unit test
author that can read nothing else, an integration test author, and an implementer
that will never see the tests. The contract is the only thing they share.
- **Define every term the signatures lean on** ("the track's rows", "the
  window start") in a `### Definitions` list under `## Contract`, one
  `- **term** — meaning` per term. `/work-on` copies each into the stubs'
  documentation; prose defined anywhere else never reaches them.
- **Never name the dossier's own id in `## Contract`.** `/work-on` copies the
  contract into source files, so the id would land in the contract commit;
  validation reports it as a DEFECT. Describe the behaviour, or cite the Jira
  key.
- **Never cite a comment that starts with `(inferred)` as the contract.** It is
  a guess about the code. A member the contract relies on needs an authored
  comment: you write it, and it replaces the marker.
- **A new event or typed-payload variant states, in its own documentation,
  every member it carries and every member it leaves empty.**
- Use the language's own documentation form — XML doc comments for C#, rustdoc
  for Rust, docstrings for Python, TSDoc for TypeScript, javadoc for Java.
- State each promise so a test can observe it: the return value, the error
  raised, the ordering guaranteed, the behaviour for empty input, the
  behaviour for invalid input. Write the concrete expected values where you
  can.
- **State the visibility of every member a test must reach** — `pub`,
  `public`, exported. A blind test author compiles against this text alone:
  a seam named in a promise but never made reachable is a compile error, and
  the arbitration will rule it your ambiguity.
- **Error and edge behaviour is mandatory for every public member and every
  member another package calls**: the error it raises or returns, the empty
  case, the invalid case. A private member may leave it out — and a private
  member that later becomes public meets the same standard, through a
  contract update.
- **A member that writes a committed, drift-checked generated file lists
  every input outside the source.** The contract names (1) the repository
  name the output prints and where it comes from (a flag, a remote URL; never
  the checkout folder name), (2) each tool the member finds on `PATH` and the
  order of the search (the caller's `PATH` first; a home-directory toolchain
  only after it), and (3) whether a missing toolchain changes the output or
  makes the member refuse. The file carries no commit stamp, checkout path or
  folder name. Without these lines, two worktrees commit different bytes and
  the difference shows in arbitration. The integration author gets a
  renamed-tree-copy case for the member (`references/payloads/integration-test-author.md`).
- **Delete any promise no test can observe.** `Efficiently drains the queue` is
  not a promise. `Drains at most `batchSize` items per call, oldest first` is.
- **Every promise is deliverable from its inputs.** For each documented
  return, named error and side effect, name the input that makes it
  deliverable and check the signature carries it: a promise whose data the
  member never received makes the implementer invent a value (a fabricated
  actor, an empty field), and a non-null column is a reason to change the
  signature, never to make a value up. Change it now, while it costs nothing.
  A member that replaces a call path also carries forward every error promise
  its callers already publish; the old path often kept one by construction.
- **When B's promise holds only because A left shared state a certain way,
  B's contract says so and names A as the dependant.** The test: could a
  reader of B alone delete that step and see nothing wrong?
- **State a guard as what the code requires, never as what it refuses**
  ("a tracked path needs a regular file with exactly one directory entry",
  not "a symlink is removed"), and enumerate the substrate once (file types,
  path encodings, name character sets) so an unlisted mechanism is refused by
  default. A refusal names its subject and the reason, so that a test can tell
  it from an incidental failure. At a trust boundary the trusted side never
  writes into a directory the untrusted side can write, reads only regular
  files from it, and derives what it relies on itself rather than from a
  file's own claims.
- Read it once more with one question: *if I only had this, could I write the
  test?* You are about to hand it to an agent for whom that is literally true.
- **The contract is the referee.** During the build, when a test and an
  implementation disagree, this text decides which one is wrong. An ambiguous
  documentation comment therefore makes you the wrong party — and costs a
  re-spawn of both sides.

**A member that wraps a third-party call states what the library does with the edge values.** For each such member, read the library at the lockfile's version (its source, not its README) and write its behaviour on each documented edge value into the doc comment, cited as `path:line@version` in the build log. Example: a token-lifetime member whose contract says a numeric string is refused is wrong when the OIDC client parses `"3600"` to a number before the member sees it; state the coercion, or promise only what survives it. The contract-reviewer asks the same question, and Phase 6 row 3 needs the same evidence before a rewrite.

**A composed value cites its parser (#902).** When a member produces a value that another component parses (a minted identifier, a cron expression, a decimal text, a slug), its doc comment cites that parser by `path:line` and carries one literal the parser accepts and one it refuses. "Unique", "short" or "a standard cron" are not a form. Unit tests from the same contract agree with a wrong form, so only a real server refuses it. The Phase 6 contract reviewer reports a composed value with no parser citation as a `DEFECT`; it is the check of record. The Phase 6 lint of the stubs finds only some of these members.

**A default flip needs its census named.** When a contract makes an always-on behaviour opt-in (absent = off), mark its `## Decisions` row `DEFAULT-FLIP:` and list in the work packages the owners of every test asserting the codes or messages it emits and every expected-defaults dump; `/work-on` Phase 3 logs the search as `CENSUS-EMITTED:`.

**A call-site list names every registry (`Registries:`).** When the contract adds a member of an enumerated kind (a table, a route or page, a permission, a tool), grep the repository for an existing sibling's identifier (an existing table's schema export, an existing page's path). Each hit that holds the sibling only as one entry of a list or map is a whole-kind registry: a seed policy, a map of shared pages, a permission table. List every one on one `Registries: <path> — <what it lists>` line of `## Contract`, and give each to a work package or make it a contract-commit item: a registry in no package's `OWNED_PATHS` is a call site the build finds only after the merge. Write `Registries: none — <what was grepped>` when there is none.

**Fixtures and coverage specs are registries too (#860).** Run the sibling grep with no file-type filter: a JSON fixture directory, a snapshot, a seed file that holds one entry per member of the kind is a registry, and so is a spec that imports the source registry and iterates it (`for … of`, `Object.keys`, `.each`) to assert that every member has such an entry. Grep the specs that import the registry for those loops as well. Name both on the `Registries:` line and give them to a package. Worked example: the contract adds a chat tool `searchOrders`. `grep -rn "listVendors" .` (an existing sibling tool, no `--include`) hits `src/chat/tools/index.ts` (the source registry) and `tests/fixtures/chat-transcripts/listVendors.json` (a fixture directory with one transcript part per tool), and the grep of specs that import `tools/index.ts` finds `tests/chat/tool-coverage.spec.ts`, which loops over the registry and loads `chat-transcripts/<tool>.json`. The line reads `Registries: src/chat/tools/index.ts — chat tools; tests/fixtures/chat-transcripts/ — one transcript part per tool; tests/chat/tool-coverage.spec.ts — asserts a fixture for each registered tool`, and the fixture directory belongs to the package that adds the tool, so the coverage spec is green at the first test round, not the second. The contract reviewer asks the same question of each new tool or table: are its fixture and coverage registries listed?

**A returned type the contract widens gets a census of whole-value assertions (#858).** When the contract adds a member to an existing returned type (a field on a union variant, a key on a result object), list the pre-existing specs that assert a value of that type whole (`python3 scripts/whole_value_census.py --root . --member <producer>`: one row per `toEqual`, `toStrictEqual`, snapshot or `assert_eq!`) and give each to a work package, so the build does not find them one failing line at a time.

**A store-port member that writes names the schema rules of its tables (#863).** For each writing member, the doc comment carries one `Schema rules:` line that lists each CHECK, foreign key, unique index, generated column or trigger of the written tables that refuses a row or derives a value, with the outcome per adapter. A fact stored in two columns names one source of truth. Say what the store refuses, never only what it does not check: a blind author reads "accepts".

  NO: `/// Inserts the edge. Does not validate the graph id.`

  YES: `/// Inserts the edge. Schema rules: CHECK edge.graph_id = node.graph_id (source of truth: the node's graph id) — Postgres: error naming constraint edge_graph_id_matches; in-memory: the same refusal (error GraphMismatch). UNIQUE (graph_id, from, to) — both adapters: error Duplicate.`

A rule an adapter cannot enforce is a named divergence on that line, never silence. The contract reviewer flags a writing member whose doc names no schema rule while its tables carry constraints.

**A member whose argument switches its path states each boundary case once per value of that argument (#875).** An authority token (`clearance: T | null`), a dry-run flag or a caller kind selects a path: write the boundary cases (empty input, every item already done, nothing chosen) as a table, mode by case, and never once for the member.

  NO: `Returns 0 for an empty award plan.` (what is a plan whose targets were all awarded? what does an empty plan mean with a clearance?)

  YES: a table in the doc comment: `| case | clearance = null (buyer path) | clearance = token (approval path) |` with rows `empty plan`, `all targets already awarded`, `nothing chosen`, each cell the observable outcome.

The contract reviewer reports a member whose boundary cases are stated for one mode only.

**A contract for a behaviour-preserving move cites the base body.** When `## Approach` promises "no behaviour change", each behaviour the contract keeps is one `KEPT: <behaviour> — base <path:line>` line, and every doc comment that states how a moved member behaves (the order of two side effects, which value a loop sees first, the exact text of an error) carries the same base `path:line`. Copy the base doc comment's words, or check your words against the cited lines before the fan-out. A sentence with no base citation is not a promise: do not send it to a test author. The test authors get the cited base lines beside each `KEPT:` line (`BASE_LINES`, `references/payloads/`). `plan_gates.py` warns on a move with no `KEPT:` line or a `KEPT:` line with no citation, and the contract reviewer asks "cited from the base body, or paraphrased?".

**Export a member only when a non-test module imports it.** For each exported member of a stub file, ask: who imports this outside its own file, in production code? Name the importer on an `Importers: <member> — <production path>` line. A member with no such reader is module-local, or `Unused-export ignore: <member> — <why>` names the ignore entry that covers it. A repository's dead-export gate (knip `--production`) fails on an export only its own module or a test reads, and the fix is a contract amendment after the fan-out. `plan_gates.py` warns on an `export` of the contract's code blocks that no such line names (TypeScript and JavaScript; no mechanical check can read another language's visibility or a repository's importers at plan time, so the contract reviewer asks the same question there).

**A promise about a dependency's failure path needs a probe.** When a contract line states which error comes back from a third-party call, its text or class, or when it arrives, a source citation is not enough: a second file (a wrapper type picked by method resolution, an async completion that resolves on enqueue) can override the cited line. Build a probe against the locked version (a test or scratch binary with the workspace lockfile), run it, and write the printed output on a `PROBE: <command> -> <observed output> (<package>@<version>)` line next to the citation. A promise with no probe output is marked `(unproven)`. An `(unproven)` mark is a defect at `ready`, and `check_payload.py` refuses a test-author payload that carries it: probe it or drop the promise.

#### Contract shape rules a mechanical check enforces (#851, #854, #855, #862, #873, #876)

`validate_pipeline.py` refuses each of these before the fan-out (`--pre-fanout`; the first two also at plan time), so write them right the first time.

**Name a repeated object shape once.** An object type literal that two or more members repeat (an args bag, a scope, a query string) is one exported `type` alias in the module that owns it, and every member names it.

```ts
// NO: the literal repeats
export function list(args: { orgId: string; limit?: number }): Promise<Row[]>
export function count(args: { orgId: string; limit?: number }): Promise<number>
// YES: one alias
export type ListArgs = { orgId: string; limit?: number }
export function list(args: ListArgs): Promise<Row[]>
export function count(args: ListArgs): Promise<number>
```

**Declare a table or a framework function by its initializer.** `PgTable` and `InngestFunction` erase the column types and type arguments every importer reads, so the stub cannot be written faithfully.

```ts
// NO
export const orders: PgTable /* columns: id, organizationId */
// YES: the inferred type is the contract
export const orders = pgTable('orders', { id: uuid('id'), organizationId: uuid('organization_id') })
export const sync = inngest.createFunction({ id: 'sync' }, { event: 'orders/sync' }, handler)
```

**Keep a no-reader export alive in the dead-export configuration.** An export whose first production reader is a later dossier gets a line in the repository's dead-export configuration (fallow `ignoreExports`, knip `entry` or ignore), naming the export and its first reader, in the work package that owns that file. Never use an `@internal` or `@public` doc tag when the profile has `contract_docs: strip_before_push`: the strip removes the comment before the gate runs, and the dead-export gate (Phase 6) goes red.

**Write kept tags in the allowed shape.** Under `strip_before_push` the strip keeps `@external-contract` and `@invariant` as one whole line, `// @external-contract <topic>: <text>` with a one-token topic (`ariba`, not `SAP Ariba`). Copy the repository's comment-lint shape into `contract_lint.tag_shape` when it differs.

**Place each new module against the layer rules.** For every new module path in the contract, read the repository knowledge area for lint rules (profile `knowledge`) and cite, in the contract line or work package, the layer rule that path satisfies. Put the repository's import and layer rules in the profile's `contract_lint.layer_rules` so Phase 3 checks them mechanically.

**A contract block names its file in one of two forms:** under a `### <path>` heading, or as a fenced block whose first line is `// <path>` (`# <path>` for Python). `contract_surface.py`, `strip_contract_docs.py --dossier` and `dossier_edit.py sync-contract` read both.

### `## Work packages` — assign disjoint paths

One row per implementer package, plus one row for the unit tests and one for the
integration tests. Owned path sets must be **disjoint across every row**. Use
`Depends on` to sequence anything that cannot be concurrent. Keep a package
small enough that one spawn can finish it; a package that needs the whole change
is not a package. When the packages are derived by searching for the construct
a change replaces, search for the helpers that wrap it and the modules they
live in too: a file that reaches the construct through a shared fixture calls
it zero times and still breaks, owned by nobody. Where a package owns a module
other files declare, list those declarers and either give them to the same
package or sequence them.

**A shape change leaves no source call-site packages.** When the contract
changes a type other code builds or matches on, the type-forced edits at the
non-test call sites are contract-commit items, not rows. Call-site test
packages `Depends on` nothing: the libraries compile at that commit.

### `## Acceptance criteria`

Numbered, and each one names the observation that would prove it false. Write
the concrete numbers. Every criterion must be reachable from the contract — a
criterion the contract cannot express is a gap in the contract, so fix the
contract. Each route row of `### R-TRUST` becomes a criterion that names its
permission; for a route backed by the database it asks for a test that the call
is refused without that permission.

Two shapes help (`formats/dossier.md` § "Criterion shapes"); no
check reads the shape:

- **EARS**, for behaviour — `The <system> shall <response>.` (always),
  `When <trigger>, the <system> shall <response>.` (event), `While <state>, …`
  (state), `If <unwanted condition>, then the <system> shall <response>.`
  (unwanted behaviour), `Where <feature>, …` (optional feature).
- **Quality scenario**, for performance and reliability —
  `Quality scenario: stimulus <what arrives, how much>; response <what the
  system does>; measure <the number that proves it, with its unit>.`

**Fitness functions are check commands.** A structural property the change must
keep (no import from layer A into B, a size budget, a forbidden call) is a
criterion that ends with `Check: \`<command>\`` — a concrete command that exits
non-zero when the property breaks. `/work-on` implements the check where it is
missing and its gate runs it. Phase 8 may propose promoting a check to the
repository's own gates, as a DECIDE row.

contract.

A criterion that names an exception thrown by **existing** code cites the
throw site: a `path:line` of the `throw`/`raise` it relies on, read in the
target branch — never inferred from a class name or a strategy name. An
expected exception without its throw site is a guess about where the code
fails, and the plan reviewer flags it as a change request.

Every criterion ends with an owner and an environment:
`(owner: <test path>; env: <local|vm|container|ci>)`. The owner is a test
path from the `## Work packages` table — you just built it, so take the path
from there, never from memory. The env names where that test runs. (Kanban repos: `vm`/`container` makes the dossier stub, mechanically; see kanban.md.) A
criterion whose env names services this machine cannot provide is a defect to
fix in this pass, not at `/work-on` Phase 3: name the substitute environment,
or mark the criterion `UNVERIFIABLE-LOCALLY` with its substitute in the same
line.

A criterion whose observation needs an environment this machine lacks — a
live host, a provisioned database, a deploy — is marked
`UNVERIFIABLE-LOCALLY` **with its agreed substitute named in the same
criterion**: the documented command that runs it elsewhere (a VM, a
container), or the deploy-check it defers to. An environment-gated criterion with no
substitute is not a criterion; it is a future arbitration that no amount of
code will settle, and the plan reviewer treats it as a defect.

### `## Proof scenario` — what the screenshots show

When a screen shows a criterion (`env: gui`, or a package owns a screen's
file), write this section after the criteria, in the shape and by the rules of
`formats/dossier.md` § "## Proof scenario".

Leave `## Build log` empty. Set `status: planned`.
