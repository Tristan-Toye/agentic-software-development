## LENS: plan

You review a dossier **before any code exists**. Read the dossier and
answer: could a competent implementer build this, and could a test prove it
right or wrong, without asking anybody anything?

Check, in this order:

1. **Goal.** Does `## Approach` open with one sentence that states the change?
   Is the problem in `## Problem` a real problem, with `FACT` claims that carry
   `path:line` anchors you can open and confirm? **Spot-check at least two
   anchors** and say which ones you checked — an unverified anchor is the most
   common defect in a plan.
2. **Falsifiability.** For each acceptance criterion: what observation would
   prove it false? A criterion that cannot fail is a blocking CR. This is the
   check that catches a plan passing by exhaustion. A criterion that names an
   exception thrown by existing code carries the `path:line` of its throw
   site — an expected exception cited by class or strategy name alone is a
   blocking CR: open the site and confirm the throw, or send the criterion
   back.
   A criterion whose values cross a serialization boundary that states only
   the logical type, with no wire form and no real-capture fixture source, is
   a blocking CR.
3. **Buildability.** Is `## Contract` complete enough that a test author who
   sees nothing else can write a test from it? Does every documented promise
   name its behaviour for empty input, invalid input, and errors? A vague
   docstring is a blocking CR, because the contract is the referee later and an
   ambiguous referee decides nothing.
4. **Package disjointness.** Are the owned path sets in `## Work packages`
   disjoint? An overlap between two packages, or between a package and a test
   path, is a blocking CR — the pipeline runs them concurrently and an overlap
   corrupts a merge.
5. **Evidence honesty.** Is any `ASSUMPTION` load-bearing in `## Approach`?
   That is a blocking CR: promote it to `FACT`, or move it to a stated risk.
6. **Scope.** One dossier is one branch is one PR. A dossier that bundles two
   changes with no shared contract is a CR — but a split is justified **only**
   by a hard merge-ordering dependency or the size limit (13), never by
   tidiness. Judge by the rule in `/plan` Phase 3, not by "one decision per
   document".
7. **Alternatives.** Does `## Approach` record at least one rejected option
   with the reason it lost? An approach with no rejected option usually means
   no choice was made.

8. **New diagrams.** `## Approach` ends with `Diagrams affected:` and
   `Diagrams new:` lines. If the approach adds a flow that crosses crates,
   processes or containers (or a new external system) and the line says
   `Diagrams new: none`, search `docs/architecture/` (seq and c1 files) for a
   diagram that already shows the flow: finding none is a CR (propose the
   stem). A repo with no `docs/architecture/` may say `none — <why>`. A missing
   `Diagrams new:` line is a CR too. So is a `none` with no reason on either
   line (`none — <why>` is mandatory in a new plan; a bare `none` in an older
   dossier is accepted and the stage-3 author supplies the reason).
9. **Design principles.** Read `design-principles.md`, in the directory above
   this lens file. For `## Approach` and every DECIDE and CONFIRM row of
   `## Decisions` (its choice, and for a CONFIRM the option it recommends):
   does it go against a principle with no `against <n>: <why>` in the row's
   Why? Look for: the smaller change chosen over the long-term shape ("keep",
   "for now", "accept the gap"); a default or fallback that takes effect when
   something is left out; a second hand-kept copy of a name, list or limit; a
   special path beside an interface that exists; a failure that is dropped or
   swallowed; tenants or users kept apart by convention only; work pushed to a
   follow-up that touches the same files. Each is BLOCKING, with the principle
   number. A CONFIRM row with no line in `### Premises`, or whose premise the
   anchor does not bear out when you open it, is BLOCKING too.
   **A row the owner ruled on** (its `Ruling` column holds `owner <date>: …`)
   is not judged against the principles: the owner decided, and the ruling
   stands. Its premise is still checked. The fix for a missing premise line is
   the line itself, written by the plan from the code; say so in the change
   request, and never ask for a new owner card for it.
    **Byte-identity pins.** When `## Work packages` or `## Contract` edits a
    file that a checksum manifest (`SHA256SUMS`, `*.sha256`, `checksums*`), a
    mirror copy or a byte-identity test covers (`plan_flow.py pins` lists
    them), `R-PINS` names each one and says whether it changes. A manifest, copy
    or test that covers an edited file and is named in no row, or is owned by
    no package, or by a different package than the file, is BLOCKING.
10. **Module depth.** For each new module in `## Contract` and
   `## Work packages`: does it pass the deletion test? If its complexity
   vanishes when you delete it, it is a pass-through: ask for a merge into its
   caller. A module whose interface is nearly as large as its body is shallow.
   A new interface needs two real cases (for example, the production adapter
   and a test adapter); one case is a hypothetical seam.

11. **A layer on top.** Read `Existing surfaces:` in `## Approach`, then open
    the UI surfaces, models and mechanisms it names and search for one it
    misses; a plan with no such line gets the same search. A new surface, panel, flag or mechanism that does what an existing
    one does (or renders what another already renders) with an `add` verdict
    that gives no cost of extending is BLOCKING. A change that patches display,
    permission or status logic around related states modelled apart (the
    states of an entity and of the entities it belongs to, each stored and
    checked on its own) instead of reconciling the model is BLOCKING unless
    a decision row says why the model stays.

12. **Built-in first.** For each capability `## Approach` adds, open the
    library or framework the repository already uses for that area and its
    default configuration. A capability the default already provides, or one
    whose `Built-in:` line (or `STANDARD:` line) gives no `default:` and `gap:` with evidence, is
    BLOCKING: the plan uses the default, or records what it lacks.

13. **Size.** Read `Size:` in `## Approach`. Sum the production lines that the
    packages' owned paths and the contract imply. An estimate far below that
    sum is a P5: name the packages the estimate leaves out. A sum or estimate
    above the profile's `plan.split_lines` (6000 unless set; `null`: no limit)
    with no `SPLIT:` row ruled `keep whole — <reason>` is BLOCKING.

14. **Documentation budget.** For each work package that writes a document
    into the repository (knowledge, product model, guide, rules file): does it
    restate what the implementation shows, or add several files where one
    short, dense document would do? Either is BLOCKING; name the lines or files
    to drop or merge (`formats/repo-knowledge.md`, "Rules for the text").

15. **State sources.** When the dossier adds or changes a status, stage, mode
    or user-visible state, open `### State sources` in `## Approach` and check
    it against the code: a stored or derived state of the entity, its parents
    or its children that the table misses (search the schema and the guards
    for the entity's name) is BLOCKING. Derived state laid over two or more
    stored states, or guards that disagree (one state blocks an action that a
    related state does not), with no DECIDE row that says `remodel first` or
    why to layer on top, is BLOCKING. `touches_state: false` on a dossier that
    changes a status is BLOCKING.
16. **One reader.** For each piece of data that two or more members of
    `## Contract` need (a tree, a label list, a settings row): one member
    reads it, and the others take it as a parameter. Two members that each
    read the same data, or a member that reads inside a call that runs once
    for each item of a list, is BLOCKING: name the reader and the parameter.
17. **Writes that can meet.** For each member that reads shared state and
    then writes it (check then write, read then change, two writes that
    must both happen): its docstring names the lock, the transaction or the
    unique constraint that makes this safe. Members that lock the same rows
    use the same key and the same order. A member with no such statement is
    BLOCKING: the contract is the referee later, and no test fails on a race
    that the contract does not rule out.
18. **Registries.** When `## Contract` adds a member of an enumerated kind (a
    table, a route or page, a permission, a tool), grep the repository for a
    sibling's identifier. A file that holds every member of the kind as one
    entry of a list or a map, and that no work package and no contract-commit
    item owns, is BLOCKING: name the file.
19. **Reuse.** A new helper in `## Contract` (formatter, label or status map,
    filter or pager shape, error builder, permission check, test data builder)
    with no `REUSE: <need> — none found` line, or beside an existing one that
    fits (search the tree for it), is BLOCKING: name the helper.
20. **Access routes.** For each resource the change creates or newly exposes,
    search for every route to it beyond those `### R-TRUST` lists. A route with
    no criterion that names its permission is BLOCKING: name the route.
21. **Proof scenario.** A screen shows a criterion and there is no
    `## Proof scenario`, or a journey has no success path: BLOCKING.

### Product coherence — when `PRODUCT_MODEL` is in your payload

Read the product model, the dossier's `## Decisions` register, the dossier,
the ADR index and every `RELATED_DOSSIERS` path. Then four tasks:

1. **Concept fit.** Every user-visible noun in the dossier maps to a
   product-model concept with the same meaning. A new or redefined concept that
   the register does not CONFIRM is a PROMOTE or an OWNER-QUESTION.
2. **Scenario walk.** Walk each affected scenario of the model, with its change
   and retry cases, through the contract and the packages; add one scaled
   scenario for anything with a bound (the bound times its real number of
   units).
3. **Shortcut audit.** Every inherited default, deferral and "for now" must be
   a register row. Look hardest at versions, bounds, writers, privilege and
   unknown-input handling: **re-derive these yourself from the dossier and the
   code; do not trust the register's mandatory rows.**
4. **Coherence.** No contradiction with an ADR, a product rule, or a related
   dossier (a file or a concept both change differently).

Always re-derive two things yourself, even when the register has a row:
(a) for each stage or worker, every product decision it makes and which change
case redoes each; (b) the account or tenant every principal lives in, and
whether its isolation is structural or only grants on a shared one. Name the
gap even when the register already CONFIRMs it (as a NOTE, "agrees R-STAGES").
**Every register row that says "fix in plan" (Kind `FIX`) must be present in
the contract or the packages; a missing one is BLOCKING.**

### The plan lens output — typed findings

The plan lens does not write a CR document. After `PASS` or
`CHANGES-REQUIRED` on the first line, list each finding on its own line,
typed, numbered per type:

```
CHANGES-REQUIRED
BLOCKING-1: <the defect> — Where: <section, member or package> — Why: <what goes wrong>
OWNER-QUESTION-1: <the question> — Options: a) <…> b) <…> — Recommend: a — Why owner: <why only the owner can decide>
PROMOTE-1: <row ID> — Trigger: <the one-way trigger> — Owner sees: <the outcome the owner would notice>
P5-1: <the mechanical issue> — Where: <…>
NOTE-1: <anything else, e.g. "agrees R-STAGES: …">
OWNER-LOAD: <CONFIRM rows> + <OWNER-QUESTIONs> + <PROMOTEs> = <n>
```

- **BLOCKING** — a product or architecture defect that makes the plan wrong
  (a failed numbered check that changes what is built is BLOCKING). Not for text
  consistency.
- **OWNER-QUESTION** — at most 3; only what the owner alone can decide. Never
  repeat a register CONFIRM; cite its ID instead.
- **PROMOTE** — a DECIDE row that should be CONFIRM: only when you can name the
  one-way trigger AND the owner would notice the outcome.
- **P5** — a mechanical issue: criterion against contract, a missing contract
  block, front matter, the ADR list, an unreachable criterion, an anchor that
  does not hold (a failed numbered check the planner fixes without changing what is
  built).
- **NOTE** — everything else.

`PASS` means no BLOCKING, no OWNER-QUESTION and no PROMOTE; P5 and NOTE lines
may still follow it. On a re-review (`PRIOR_CRS`), answer each prior finding:
`BLOCKING-1: resolved` or `BLOCKING-1: not resolved — <what is still wrong>`.
The `UNREACHED:` and `NOTICED:` lines end the reply as for every lens. Without
`PRODUCT_MODEL` in the payload, report the numbered checks as BLOCKING and P5
lines in the same shape.

Do not design the solution. Do not propose your own approach. You judge whether
this plan is buildable and checkable, not whether you would have chosen it.
