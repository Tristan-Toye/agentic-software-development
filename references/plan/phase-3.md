<!-- /plan, Phase 3. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: none -->

## Phase 3 — The decision register, and one batched CONFIRM card

Every choice the plan makes is a row in the dossier's `## Decisions` section
(`formats/dossier.md` § "## Decisions"), written before the contract, so the
owner sees each one-way door before anything is built on it. Write the
register into `${RUN_ROOT}/.agent-staging/plan-<key>/register.md` now; Phase 4
copies it into the dossier.

```
| ID | Kind | Choice | Why | Trigger or where | Ruling |
|---|---|---|---|---|---|
| R-PINS | DECIDE | postgres 16 stays, no ADR yet | the schema uses no 17 feature | — | |
| DR-1 | CONFIRM | the export stream is keyed by issue id | one key per edition | once readers store the key, a change is a migration | |
```

### The kinds

- **CONFIRM** — a one-way door. The row MUST name its one-way trigger in
  `Trigger or where`: the event after which undoing it costs a migration, a
  breaking change for another dossier or user, money, or an owner-visible
  behaviour change. No nameable trigger → it is DECIDE. Typical CONFIRMs: a
  public contract or schema shape, a data migration, a cross-dossier
  dependency, an external cost, owner-visible product behaviour, a pin that
  turns one-way once data lands.
  **NOT CONFIRM (use DECIDE):** additive columns or fields with a default,
  internal names, test-only choices, sizing that is a template value,
  anything reverted by a one-file change.
  CONFIRM is only for a genuine owner choice between acceptable options. A
  defect with one right fix is not CONFIRM: fix it in the plan (a FIX row).
  An alternative that defeats the purpose of the change is not an option:
  drop it. One acceptable option left → DECIDE.
  **Before launch, compatibility is not a trigger.** The product model's
  header says where the product stands: `launch: pre-launch` or `launch:
  live` (`formats/product-model.md`). While it says `pre-launch`, nothing
  stored and no caller has to keep working, so "once rows exist a change is a
  migration", "stored templates keep today's behaviour" and "old readers"
  are not one-way triggers. Such a row is DECIDE, and it takes the simpler
  shape: a required field instead of an optional one, no version bump, no
  migration step, no fallback for old data. It stays CONFIRM only when it has
  a trigger that holds before launch too (owner-visible behaviour, money,
  security, another dossier). `plan_flow.py register` refuses the row
  otherwise. The day the owner changes the line to `live`, the old rule is
  back with no other change.
- **DECIDE** — a two-way door: you pick and record why; it stands unless the
  owner overturns it. A deferral is a valid DECIDE row only when it names who
  decides and when.
- **FIX** — a defect the plan fixes. `Trigger or where` names, in backticks,
  the contract member or work-package path that carries the fix; Phase 5
  checks the token is there.
- **FYI** — recorded only.

Any default taken from existing code, any "for now", any deferral is a row.

### The seven mandatory rows

Always present; `n/a, because …` is a valid Choice.

- **R-PINS** — every pin from the Phase 2 scan with `adr: none`. A pin that
  turns one-way once data lands names that trigger and is CONFIRM. Every
  checksum manifest line, mirror copy and byte-identity test the scan lists
  for a file the change edits is named here too, and the contract states for
  each whether it changes. A copy that changes is owned by the same work
  package as the file, with its checksum line, and its path sits in that
  package's owned paths: `validate_pipeline.py` refuses a `planned` or `ready`
  dossier whose package changes a file while a checksum manifest, a mirror copy
  or a byte-identity test of it has no owner (#736). A pin that stays valid is
  logged `PIN-OK: <pin path> — <why>` in `## Build log`.
- **R-BOUNDS** — every bound states its unit and how many units exist; a
  claimed ceiling writes `total = units x per-unit`. Units unknown → CONFIRM.
- **R-STAGES** — for every worker, stage or task, list EVERY distinct product
  decision it makes (choosing inputs or sources, ordering, generating,
  formatting …), not only its stored outputs. Then walk each change and retry
  case of the product model and name which decision must redo. Two decisions
  in one stage that different cases redo separately → split or CONFIRM.
  "Splits adequate" without this table is not an answer. When a case redoes a
  stage whole, name the decisions in it that did NOT need to change; each is a
  split candidate and gets its own row. The table goes in a `### R-STAGES`
  subsection.
- **R-NAMES** — each contract name maps to a product-model term or is listed
  as `new:`; a name taken from demo or example vocabulary is CONFIRM.
- **R-WRITERS** — for every stored datum, file or stream the plan guards,
  validates or makes consistent, list EVERY writer that exists at the baseline
  (grep the repository, not just the plan) and say how each is forced through
  the guard. A writer that bypasses it → FIX or CONFIRM. Also name the
  ENFORCEMENT that forces a FUTURE writer through the guard (private module,
  type, database constraint or grant, lint, test). "By convention" →
  CONFIRM. The list goes in a `### R-WRITERS` subsection.
- **R-TRUST** — who runs as which uid, identity or account; which untrusted or
  agent-written content (files, hooks, configs, commands) is read or executed
  with more privilege than its author; what the isolation unit is and whether
  it is a structural boundary (separate account, tenant, uid, namespace) or
  only a grant list on a shared one. Two mechanisms that assume different
  ownership of the same path are a conflict → FIX or CONFIRM. State the uid or
  identity each writer of a shared path runs as. Name the account or tenant
  that holds every principal: several principals in ONE account isolated only
  by grants → CONFIRM, with the structural alternative named. The answer goes
  in a `### R-TRUST` subsection.
  For each resource the change creates or newly exposes (a table or row kind, a
  file, a report, a conversation), the row is not `n/a`, and the subsection
  lists every route that reaches it, because a route that skips the page's
  permission leaks the resource (page, API route, server action, chat or agent
  tool, file or download route, export or report copy, CLI, background job), as
  a table `| resource | route | read or write | permission |`. Phase 4 writes
  one criterion for each row.
- **R-FAILS** — for every guard, policy, allow-list or classifier: what
  happens on input it does not recognise (it must fail closed, or say why
  not), and is it keyed on syntax (names, first word, patterns) or on effect
  (what the action can change)? A syntax-keyed security policy → CONFIRM with
  the bypass named.

A contradiction between the code and the product model found in Phase 2 is a
CONFIRM row too.

### What you recommend

A recommendation is not the smallest change. The owner's standing design
principles are in `design-principles.md` (`ref_section design-principles
--list`; read it once, it is one page). Every DECIDE choice and every CONFIRM
recommendation follows them, and the reviewer's plan lens checks it against
the same file.

A row whose choice goes against one of them says so in its Why, with the
number: `against 3: the long-term shape needs the IAM model, which does not
exist`. For principle 7, use the `STANDARD:` lines of the findings file: `fits`
→ recommend it over a mechanism of your own; `awkward` → do not recommend it,
and the row's Why names it and says what does not fit.

### Design it twice (optional)

Use this step for a module whose interface is the main risk of the plan. It is
not a gate. Sketch two radically different interfaces for the module, or give
the same brief to two sub-agents with different constraints (for example,
"at most three entry points" and "make the most common call trivial"). Each
sketch states the interface, one caller's use of it, and what it hides.
Compare the two on depth (behaviour per unit of interface) and on how simple
the callers become. Pick one, or merge the best parts. Record the result as a
decision row: the Choice is the interface, and the Why names the other sketch
and the one reason it lost.

### Premises: check before you ask

The owner must never have to find out, in the discussion, that a row rested
on something that is not so. Before the card, every CONFIRM row gets one line
in a `### Premises` subsection of the register:

```
### Premises

- DR-1: FACT crates/store/src/instance.rs:88 — both tables key on the instance id, so two graphs cannot share one; latent
- DR-2: FACT https://docs.rs/governor/latest/governor/ — keyed limiter, no background task; FACT src/webhook.rs:41 — the handler runs before any lookup; live
- DR-3: nothing stores a check yet; new
```

- **Open it now.** The anchor is a `path:line` (or the URL of a primary
  source, for a fact outside the repository) that you opened in this
  session, in this phase: a Phase 2 finding is re-opened, not trusted. Read
  what the code does, including what already prevents the case (a
  constraint, a row rule, a type, a permission): that is what was missed
  before.
- **Say whether the problem is real today:** `live` (it happens, or can
  happen, on the current code), `latent` (the code is wrong but something
  else prevents the case today; name it), or `new` (the row is about
  something that does not exist yet; no anchor needed).
- **Each alternative on the card is possible.** Check that the code and the
  services allow what the alternative says, the same way. An alternative you
  could not verify is not offered.
- **A premise that fails changes the row before the card**, not after: the
  row is rewritten, demoted, or becomes a FIX.

**A register whose card was already answered and that has no `### Premises`**
(written before this rule, or returned by the plan review for it): write the
lines now, the same way, without a new card. The owner's rulings stand. Only a
row whose premise turns out not to hold goes back to the owner, as one
question on that row that states the corrected fact first; a premise that
holds needs no question.

### A state layered over separately stored states

When the findings hold `## State sources` and the plan derives a new state over
two or more stored states (`derived-new` beside two `stored` rows), or the
inventory ends `Guards: disagree`, the register has a DECIDE row for it:
either **remodel first** (the model becomes one state source, in a separate
dossier that this one `blocked_by`), or **layer on top**, with the reason the
states cannot be reconciled now. The row's Choice names `remodel` or `layer`;
`validate_pipeline.py` refuses a `touches_state: true` dossier without it.
Without a row, the plan patches over a model that contradicts itself.

### The cap and the self-check

**At most 6 CONFIRM rows.** Before you finish: for each CONFIRM, write its
trigger in one line and re-read the NOT CONFIRM list; demote every row that
matches it. Still over the cap → split the dossier (the R-STAGES table shows
where), by the rule below.

Then run the check on the staged register. It must print `register: ok`
before the card is asked:

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_flow.py register --root ${RUN_ROOT} --card \
  --dossier ${RUN_ROOT}/.agent-staging/plan-<key>/register.md
```

It refuses a CONFIRM row with no premise line, a `live` or `latent` premise
with no anchor, and, before launch, a CONFIRM row whose trigger is
compatibility or migration.

### Scope: one dossier by default

**Your job is to produce one dossier.** One dossier is one branch is one PR, so
the test for a split is narrow:

> Split **only** when part B cannot start until part A has merged, or when the
> change is above the size limit below.

A hard merge-ordering dependency is the one thing a single dossier cannot
express, because a dossier has one branch. Besides that and size, nothing forces
a split:

- **Several decisions?** One dossier. A feature makes a dozen small decisions
  and still ships as one PR.
- **Many files, or parallel workstreams?** One dossier. That is what
  `## Work packages` is for — the fan-out runs them concurrently inside this
  one dossier.
- **A large change?** Estimate the production lines of each package from the
  contract and the files it owns (tests and docs do not count). Then run
  `python3 ${PLUGIN_ROOT}/scripts/plan_gates.py size --root ${RUN_ROOT}
  --dossier <ID> --estimate <n>`: it multiplies the estimate by what the
  finished changes of this repository came to against their own estimates.
  Write both numbers in the `Size:` line of `## Approach` (Phase 4).
  When `<n>` is above the profile's `plan.split_lines` (`repo_profile.py get
  plan.split_lines`; `null`: no limit), add a `CONFIRM` row whose Choice starts
  `SPLIT:`, because a review misses more in a change that large. It names slices
  along user journeys, each shippable on top of the one before, with what each
  delivers; its trigger is the PR the build opens, its premise is `new`, and you
  recommend the split. To keep one dossier the owner rules `keep whole —
  <reason>`; ask for the reason if none came. On a split this dossier is the
  first slice (`Size:`, contract and criteria cover it alone), and each later
  slice is a `FOLLOW-UP-DOSSIER:` line in `## Build log` whose seed names the
  slice it is `blocked_by`. The row counts toward the cap of 6, so with six
  other `CONFIRM` rows the change is split.
- **Paths that cannot be made disjoint?** One dossier. Sequence the packages
  with `Depends on` instead.

When the dependency is a pull request of this repository that has no dossier and no ticket (a colleague's open PR your
change needs), write it `PR-<n>` in `blocked_by` (`blocked_by: [W-014, PR-4165]`): it is met once merged into the base, and
under `delivery.flows.branched_work` an open one is stacked on (`stub_target.py --contract-base` gives the branch this plan
reads and cuts its contract from). A closed, unmerged one is never met.

When a split really is forced, make the prerequisite its own dossier and put its
ID in the dependent's `blocked_by`. The blockers Phase 1 read from the ticket's
tracker relations are in `blocked_by` already (a dossier ID, or a ticket key
while that ticket has no dossier, or `PR-<n>` for an external pull request of this repository); keep them (a blocker the tracker shows finished was never written: it is
history), and when this plan creates the
dossier for such a key, replace the key by the new ID in the dependents you can
see. State the split and the merge-ordering
dependency that forced it, and get the user's agreement — a split doubles the
Jira tickets, the branches, the reviews, and the PRs, so it needs a reason
better than tidiness.

**A blocker stays in `blocked_by` after it is done.** It no longer gates
anything, but it records what this dossier builds on, and the open-work
report draws its dependency graph from those links: a recorded plan dropped
a done blocker and left that dossier in a box of its own. Remove a blocker
only when the dependency itself was wrong. The guard decides from facts: a
blocker whose dossier is `done` may leave unasked; any other leaves only on
the same call that carries the reason, `dossier_edit.py remove|set ...
--reason '<why>'`, which records it (`.discovery/blocker-removals/`) and
writes the one build-log line itself. `validate_pipeline.py --dossier` reads
that record, not a log line.

## Phase 4 — Write the dossier
### The CONFIRM card — one batched question

When the register holds at least one CONFIRM row, put all of them to the owner
as **one** card at the end of this phase:

```bash
python3 ${PLUGIN_ROOT}/scripts/ask_owner.py ask --root ${RUN_ROOT} --dossier <ID> \
  --kind product --topic plan-confirm --blocks "the contract and the packages" \
  --build-log <live dossier, once it exists> \
  --question "$(printf '%s\n' 'Confirm these <N> one-way choices as recommended?' \
      '**Recommendation:** A — <why, in one line>' \
      'Q1 (DR-1): <choice, trigger, why>; a) keep (recommended) b) <alternative> …' 'Q2 (R-PINS): …')" --recommend A \
  --context "<product term a part names>|<what it is and what it does for the user, one or two sentences>" \
  --context "<the next term>|<…>" \
  --option "A|All as recommended|<one line>" --option "B|Change some|answer per Q in the reply"
```

Each part `Qn`, on a line of its own under the decision and the recommendation
(`owner-questions.md`, "The card layout"), names its row ID, the choice, the one-way trigger, your
recommendation and every acceptable alternative with its consequence. What a
product thing **is** does not go into a part: every feature, resource or user
a part names gets a `--context` entry (the product model's term and meaning
when it has one), which the dashboard opens from the card
(`owner-questions.md`, "Product context"); the card is refused without one. Run
`ask_owner.py wait <id>` as a background command and end the turn. Write each
answer into the row's `Ruling` column (`owner <date>: <answer>`). No CONFIRM
row → no card; log `CONFIRM-CARD: none`.

**The batched frame.** When Phase 1 logged `FRAME-CARD: batched into Phase 3`,
the card is always asked, even with no CONFIRM row, and its first question is
`Q0 (FRAME)`: `Plan <intent> as framed?` with the frame's Intent, Scope and
Overlap as its bullets (the rest under `**Details**`), `a) go (recommended)
b) change <what the owner may correct> c) no-go <reason>`. It is not a CONFIRM
row and does not count toward the cap of 6. Re-read the frame against what Phase 2
found before you ask: if the findings now make it a no-go, or change its
approach, say so in Q0 and recommend that. Then:

- **Go** (including "A — All as recommended") → claim the dossier ID
  (`claim_id.py`, as Phase 1 says), copy the frame into the findings file's
  `## Frame` as approved, continue.
- **Change** → apply it to the frame, redo the Phase 2 findings it touches and
  this register, and ask again only when it changes the recommendation.
- **No-go** → as the Phase 1 no-go: needs the owner's approval, write no
  dossier, report the reason, remove the plan worktree (committed mode).

**A DECIDE row can be overturned until `/work-on` starts.** When the owner
overturns one (on a later card, or by a message), change the row and redo
Phases 4–7 for what that row touches.
