<!-- /plan, Phase 2. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: none -->

## Phase 2 — Investigate: scouts search, you judge


You are the strongest model in the pipeline and the most expensive one per
token, so spend your context on judgement, not on searching. **Send the
lookups to `code-scout`** (the small model): where a symbol is defined, who
calls it, which files hold a pattern, what a member promises, which tests
name a thing. Ask several scouts at once, each with a few numbered questions
(`ROOT`, `QUESTIONS`, `LIMIT`), in one message, and take their `path:line`
rows back. Then open **only** the anchors you will cite or must reason over,
in ranges. One recorded run of six plans made 907 search calls itself and
spawned no scout; most of its cost was those results written into its own
context. Read, grep and run commands yourself only for the one or two
questions a scout cannot answer (a reproduction, an experiment, history).

**Anchors in one call, never in windows.** The recorded orchestrator sessions
spent their largest share of context on the same source file read in three,
four, five `Read` windows, on `grep -n` without `| head`, and on documents read
twice. Take a file's map with `code_outline`, then every item you will cite in
one `code_item` call (`A | B::c`) and every heading in one `doc_section` call
(`a | b`); a dossier only by `dossier_edit.py section`. `@N-M` addresses
lines in both, `code_grep` searches body text and `code_item` mode `api` gives
the exposed interface. The read guard serves a plain `sed -n 'A,Bp'`, `head`,
`tail`, `cat` or `grep` of such a file through the same engine, and refuses a
`Read` window of a `.rs`, `.py`, `.cs` or `.md` file above 4 KB; repeating the
identical call overrides it.

**Keep the findings on disk as you go**, in
`${RUN_ROOT}/.agent-staging/plan-<key>/findings.md` (`<key>` is the dossier id,
or the source id and item, `W-128-D-3`): one line per settled finding with its
label and anchor (`FACT src/x.rs:41 — …`, `UNKNOWN — …, answered by …`), and
the open questions. A restarted session (a usage limit, a network error, the
runner's next stage) reads that file and carries on from it instead of
searching again.

Work in `${RUN_ROOT}`: open, grep and blame there, so every anchor you write
is true at the commit Phase 8 stamps. In committed mode that tree is the
remote's tip, which may be ahead of the user's checkout — a difference worth
one line in the report, never a reason to read the older tree.

### The scope of the investigation

Investigate the frame's code **plus one hop** (its direct callers and
callees), the ADRs, and the dossiers in flight that the overlap search found —
nothing wider unless a finding sends you there, and then log why
(`SCOPE-WIDENED: <path> — <finding>`).

Read **signatures and documentation first**: `code_outline` and `code_item`
give a member's signature and docstring. Open a body only to anchor a
behaviour you will state as `FACT`, and log the anchor with the claim. A
behaviour claim that rests on a docstring or a name alone is an `INFERENCE`,
never a `FACT`.

### The spike runs first, in parallel

When the approved frame names a spike, start it at the beginning of this phase
in a throwaway `git worktree` (remove it after), and send the independent
scout questions at the same time. A spike result that disproves something the
outcome depends on (the approach, go or no-go) sends you back to the Phase 1
frame card with the new frame. A result that changes a detail only becomes a
row in Phase 3. Log `SPIKE: <question> — <result>` in the findings file.

### Steps

1. **Check the recorded knowledge first.** Read `docs/adr/index.md` and open
   only the ADRs whose titles are relevant. A decision already recorded is a
   constraint you must respect. A contradiction between the code and the
   product model (`docs/product/model.md`) is not yours to settle: it becomes
   a CONFIRM row in Phase 3.
2. **The pin scan.** For every file the plan will touch or create:

   ```bash
   python3 ${PLUGIN_ROOT}/scripts/plan_flow.py pins --root ${RUN_ROOT} --files <paths>
   ```

   It lists every image tag or digest, every version pin (language, runtime,
   database, library) and every numeric limit (sizes, counts, TTLs, caps),
   each with the ADR that records it or `adr: none`. It also lists the
   byte-identity pins of each file: a checksum manifest (`SHA256SUMS`,
   `*.sha256`, `checksums*`) line that names it, a mirror copy (another tracked
   file with the same bytes) and a test that asserts two files are identical.
   Copy the `adr: none` lines and every byte-identity line into the findings
   file: they feed the R-PINS and R-BOUNDS rows.
   The Phase 5 check (`validate_pipeline.py`) refuses a package that changes a
   file while its manifest, copy or identity test has no owner, so each such
   line must end up in a package's owned paths.
3. **Learn the shape from the diagrams first.** When the target repo has
   `docs/architecture/`, call `arch_find` on each file path and symbol the
   change will touch before reading code: it returns the containers, classes
   and call order around them (with their source anchors) at a fraction of the
   cost of the `.md` or `.json` files, and `arch_find` with a `diagram` and an
   empty `query` outlines one diagram. Note which diagrams the change would
   alter: Phase 4 records them as the `Diagrams affected:` line. Note too
   whether the change introduces a flow that crosses crates, processes or
   containers (or a new external system) that no existing `seq-*` diagram
   shows: Phase 4 records a proposed diagram for it as the `Diagrams new:`
   line. Searching the existing sequence diagrams for the flow is how you
   tell "already shown" from "new".
   Either line may end up `none`, but never silently: write down why
   (`none — <why>`), because the stage-3 review shows every diagram part and
   the reason is what the owner reads.
4. **Trace the code.** Find where the problem lives. Follow the real call path;
   never assume a function does what its name says. Every claim you will write
   as `FACT` needs a `path:line` anchor you actually opened.
5. **Use history when history answers the question.** `git log`, `git blame`,
   `git show` are a command away. A regression window or a churn hotspot is
   evidence. Run `rf_cochange.py --root X --files <the files the approach
   names>`: for each file it reports that the plan leaves out, give a reason.
6. **Run an experiment when you need one.** For a suspected bug, reproduce it.
   For an empirical unknown, run a timeboxed experiment in a throwaway
   `git worktree`, then remove it. Ask before you run anything that writes
   outside the repository. A measurement is about a shape: record the shape
   beside the fact (a clone's `used` is 0 however large its origin) and
   re-measure before asserting it of another, above all across an operation
   the design itself performs (clone, snapshot, restore); re-derive a bound
   for its new subject and state the derivation. A setting inherited by things
   created later is measured on a child created after it, because "the create
   succeeded" and "the property reads back" observe only the parent.
7. **Name the standard approach when the problem is a solved one.** Rate
   limiting, retries, access control, validation of model output, log and
   metric storage, search, queues, caching, sandboxing and the like have a
   known way to do them. Before Phase 3 proposes a mechanism of its own, find
   that way: search online (`WebSearch`, then `WebFetch` on the primary
   source: the library's or the standard's own documentation) and look for a
   library or pattern the repository already uses for it. Record one line per
   problem in the findings file:

   ```
   STANDARD: <problem> — <the standard approach, with the library or protocol and its URL>; fit: <fits | awkward, because …>
   ```

   **Fit decides, not fame.** `fits` means it integrates with the code as it
   is and follows the design principles of Phase 3 ("What you recommend"). A
   standard that needs a second way of doing something the code already does,
   couples modules that are separate today, or hides a failure is `awkward`:
   Phase 3 then names it on the card as considered and does not recommend it.
   Not a solved problem → `STANDARD: none — <why this is specific to the product>`.

   **Built-in first.** When a library or framework the repository already
   uses provides the capability (an auth library's rate limiting, lockout and
   session rules, a framework's caching or validation, the ORM's constraints),
   open its documentation for the **default** configuration and add to the
   line what the default does and why that is not enough:
   `default: <what it provides>; gap: <what is missing, with the evidence>`.
   A gap you did not verify (the default was read from a name or from memory)
   is not a gap: the plan uses the default. Where the gap is real, the plan
   adds the smallest configuration or code that closes it, and not a parallel
   mechanism.
8. **Verify every external fact online.** A claim about something outside the
   repository (what a library, a cloud service, an API or a protocol does,
   costs or limits; its licence; its current version) is a `FACT` only with
   the URL of the primary source you opened in this run. From memory it is an
   `INFERENCE`, and a CONFIRM row may not rest on it.
9. **Record what you cannot settle** as `UNKNOWN` with the name of who or what
   answers it. Never launder an unknown into an inference. Before recording a
   derived value's recipe as lost, name the candidates tried (each hash over
   the whole file and over the parsed value) and read the build log of the
   commit that last wrote it; an UNKNOWN that survives is real, one that does
   not is a premise. Before writing that a check cannot run here, search for
   the runtime the repository ships (its deploy files, VM, compose stack) and
   say what you searched.

10. **Census the existing surfaces.** Before the approach adds anything,
    list what the repository already has that does something similar: the UI
    surfaces (pages, panels, cards, menus), the models and states (an entity
    and the related entities whose states interact with it), and the
    mechanisms (a flag, a setting, a queue, a renderer, a permission check).
    Search by what a user or caller sees, not only by the name you would give
    the new thing. One line each:

    ```
    EXISTS: <surface, model or mechanism> at <path:line> — <what it already does>; verdict: <extend | add>, because …
    ```

    `extend` says what changes in the existing one. `add` says what the
    existing one cannot do and why changing it costs more. No similar thing
    → `EXISTS: none — searched <what>`. When the request is a fix for a
    behaviour that comes from several related states modelled apart (an
    archived chat that blocks editing its request while a closed project does
    not), name the states and where each is stored: Phase 3 then decides
    whether the model is the fix, and a patch over it is a row that says why
    the model stays.

    **Search for each small shared thing the change needs** too (formatters for
    money, numbers and dates; label and status maps; filter, sort and pager
    shapes with their URL form; error-message builders; permission checks; test
    data builders), because a second copy drifts from the first. Search the tree
    and each sibling dossier in flight (same `batch:` or `parent:`, or with
    neither, every other with no `batch:`; `status:` `ready` to `pr`, or `done`
    with its PR open): after a fetch, `git grep <pattern> <ref> -- <paths>`, the
    ref being `origin/<its branch:>`, or the local branch when it was never
    pushed; no branch yet → read its `## Contract`. A dossier that uses what only
    a sibling holds lists that sibling in `blocked_by`.

    ```
    REUSE: <need> — <path:line of what exists, with its ref when it is a sibling's> — use | extend
    REUSE: <need> — none found — searched <patterns> in <refs>
    ```

11. **Inventory the state sources when the change touches a state.** When
    the change adds or changes a status, stage, mode or other user-visible
    state of an entity, write `touches_state: true` in the dossier's front
    matter later (Phase 4; `false` otherwise) and, now, a `## State sources`
    inventory in the findings file: every stored field and every derived
    expression that holds a state of that entity **and of its parents and
    children** (the chat, the project, the external system's status), each
    with `path:line`, and the guards that read it (the checks that block or
    allow an action). One row per state:

    ```
    | state | kind | where | guards |
    | rfqs.lifecycleStatus | stored | lib/db/schema.ts:412 | rfq-edit.ts:30 blocks edit when closed |
    | chats.archivedAt | stored | lib/db/schema.ts:230 | rfq-edit.ts:41 blocks edit when set |
    ```

    `kind` is `stored`, `derived` (an expression that exists) or
    `derived-new` (one this change adds). End with `Guards: agree` or
    `Guards: disagree — <which state blocks an action that a related state
    allows>`. Two states that mean nearly the same thing and are stored apart,
    or guards that disagree, are a modelling problem: Phase 3 decides whether
    to fix the model first (a separate dossier) or to layer on top, in a
    DECIDE row.

### Phase 2 ends by writing the findings file

Under the runner Phase 3 starts in a fresh session that reads this file and not
your searches, so close the phase by **rewriting** `findings.md` from your working
notes into conclusions, then take the Phase 2 checkpoint. The file holds, in this
order, and nothing else:

- `## Frame` — the approved frame (or, when its card was batched into Phase 3,
  the frame as it will appear there, marked `pending Q0`).
- `## Settled` — one line per finding: `FACT path:line — …` or `INFERENCE — …`,
  each with its anchor. Merge duplicates; drop dead ends and the searches that
  led nowhere.
- `## Unknown` — each `UNKNOWN`, with who or what answers it.
- `## Spike` — each `SPIKE:` result, or `none`.
- `## Standard` — each `STANDARD:` line (step 7), or `none — <why>`.
- `## Census` — each `EXISTS:` and `REUSE:` line (step 10).
- `## State sources` — the inventory of step 11, or `none — no state touched`.
- `## Pins` — the `adr: none` lines from the pin scan.
- `## Constraints` — the ADRs that bind the plan, the product-model contradictions
  (CONFIRM rows for Phase 3), and the overlap result.
- `## Diagrams` — the `Diagrams affected:` and `Diagrams new:` lines with their
  `none — <why>`.

The checkpoint is `Phase 2 — plan: investigate` with the path of the file and
`NEXT: Phase 3`. A checkpoint taken earlier in the phase says `NEXT: Phase 2 …`
and does not end the session.
