<!-- /plan, Phase 1. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: none -->

## Phase 1 — Frame: what is asked, and is it worth building

Phase 1 ends at a stop: the owner sees the frame and approves it, changes it,
or confirms a no-go. Nothing is investigated in depth before that answer — a
wrong reading of the intent is the most expensive mistake available to you,
and a frame costs the owner one click when it is right.

**One exception: a frame with no blocking question skips this stop** and rides
as `Q0` on the Phase 3 CONFIRM card, so the owner answers once (below, "When the
frame card is batched into Phase 3").

### Intake


`$ARGUMENTS` is a description of any kind. Classify it and gather what it
points at:

- **No ticket key in a repository with `tracker.require_issue: true`**
  (profile): ask before going on, never refuse and never continue silently.
  Interactive (`ASD_RUN_KEY` unset): `AskUserQuestion` with **A** create one
  now (draft title, description and team from `$ARGUMENTS`, show the draft with
  `send_to_user`, create it through the tracker only after A: `tracker.py
  create`, the Linear MCP `save_issue`, or the Atlassian MCP), **B** the owner
  gives an existing key (then treat it as the ticket key below), **C**
  continue without a ticket (Build log `TICKET: none — owner waived`). In a
  runner session never create: raise the same three options as an owner
  question card (`scripts/ask_owner.py`, `references/owner-questions.md`).
- **A ticket key** (`PROJ-142`, `ENG-123`, or a lowercase `eng-123`) → fetch
  it from the ticket system the repository profile names (`tracker.kind`).
  `jira` (the default): the Atlassian Rovo tools
  (`getAccessibleAtlassianResources` once for the `cloudId`, then
  `getJiraIssue`); read the description and the comments. `linear`:
  `python3 ${PLUGIN_ROOT}/scripts/tracker.py get --root ${RUN_ROOT} --ticket
  <KEY>`, which prints the title, the state and the description (under
  `tracker.via: mcp`: `mcp__linear-server__get_issue` instead). Record the
  key in upper case in the dossier's `ticket:`. **Read its relations** too:
  the tickets that block it (blocked by), the tickets it blocks, and its
  parent ticket. `linear`: `python3 ${PLUGIN_ROOT}/scripts/tracker.py
  relations --root ${RUN_ROOT} --ticket <KEY>` prints `{key, parent,
  blocked_by, blocks, states, open_blocked_by, open_blocks}` (under `tracker.via: mcp`:
  `mcp__linear-server__get_issue` with `includeRelations: true`). `jira`:
  `getJiraIssue` with `fields` `issuelinks,parent`; an "is blocked by" link
  is a blocker, a "blocks" link a dependent. **A finished blocker is
  history:** one whose tracker state is done, completed or canceled (Linear
  state type `completed`/`canceled`; Jira `statusCategory` `done`) is skipped;
  `relations` lists the open ones in `open_blocked_by` (under MCP or Jira read
  each one's state yourself) and the skip goes only in the Build log
  (`RELATION: ENG-782 blocks this ticket; done in the tracker, not recorded in
  blocked_by`). Write each open blocker into
  `blocked_by` as the ID of the dossier whose `ticket:` (or `jira:`) is that
  key when `.discovery/dossiers/` holds one, else as the ticket key itself
  (`blocked_by: [W-014, ENG-783]`); readers resolve a key later, and the
  open-work graph draws an unplanned one as a "Ticket not planned yet" node.
  Write the parent's key in `parent:`, and the open tickets it blocks
  (`open_blocks`; a finished one is history, as above) in `blocks:` through
  `dossier_edit.py set`: `blocks: [ENG-784, ENG-785]`. `blocks` is display
  only: the report graph draws an edge to each entry and gates nothing on it.
  Nothing to read (no ticket, no
  tracker, no relations): `blocked_by: []` and no `parent:`. Then look for research that
  feeds it: `python3 ${PLUGIN_ROOT}/scripts/research_tools.py find --root
  ${RUN_ROOT} --ticket <KEY>` lists the `/research` documents whose `ticket:`
  or `related:` names the key (a research document is also attached to its
  own ticket). Treat a hit like a research document argument (below).
- **A deferred-issue ID** (`D-3`, from `/deferred`) → find its ledger line:
  the `DEFERRED:` ledger in the `## Build log` of the dossier that captured
  it, or `.discovery/deferred-ledger.md` when no dossier covers it. The line
  is the problem statement — its `path:line` is your first anchor, its risk
  and proposed fix seed `## Problem` and `## Approach`. Show the user the
  restatement as usual, quoting the ledger line. With the source given
  (`<source ID> D-3`, as `/fix-deferred` and the dashboard's Plan it start
  it), read that dossier's ledger. Once the new dossier has its ID, log
  `DEFERRED-SOURCE: <source ID> D-3` in **the new dossier's own** `## Build
  log` (`dossier_edit.py log`): the dashboard links the item to it from
  there, and no other run's copy of the source is touched. Log
  `DEFERRED-DOSSIER: D-3 → <new ID>` in the source dossier's `## Build log`
  too when its copy is yours to edit (no live run on it).
- **A follow-up seed from the runner** (the description came from a
  `FOLLOW-UP-DOSSIER: <key> — <summary>; seed: <description>` line of a parent
  dossier; the run key is `seed-fu-<parent>-<key>`): the brief names the parent
  and the key. First check that no dossier already covers it (`grep` the
  dossiers' `## Problem`); if one does, log `FOLLOW-UP-COVERED: <key> → <ID>` in
  the parent's `## Build log` and stop. Otherwise plan it as any seed, and once
  the new dossier has its ID log `FOLLOW-UP-SOURCE: <parent ID> <key>` in the
  new dossier's own `## Build log` (the dashboard and the runner link the item
  from there) and `FOLLOW-UP-PLANNED: <key> → <new ID>` in the parent's when its
  copy is yours to edit (no live run on it). The same link closes the item
  whichever side is logged. A seed that lists several keys (a grouped run
  `seed-fu-group-<hash>`) is ONE dossier: log `FOLLOW-UP-SOURCE` and
  `FOLLOW-UP-PLANNED` for every key it lists, each in its own parent (the
  parents may differ), and `FOLLOW-UP-COVERED` for a key an existing dossier
  already covers. A grouped run may also list deferred items (`<source ID> D-n`): for each, log
  `DEFERRED-SOURCE: <source ID> D-n` in the new dossier's own `## Build log` and
  `DEFERRED-DOSSIER: D-n → <new ID>` in the source's, as for a lone D-item above.
- **A dossier ID** (`W-014`) → a `planned` dossier that needs this command
  again: `/work-on` returned it with a `RETURNED-TO-PLAN:` line, or an
  earlier `/plan` run stopped at its review budget. Read the last lines of
  its `## Build log` first — the note or the unresolved change requests are
  your brief. Re-enter at Phase 2 with what the note questions (the frame card is skipped while the frame stands, below); the existing
  sections are yours to fix, not to rewrite. In committed mode find the live
  copy before you read it: an existing plan worktree for this ID (re-plan
  there, on its branch), else a build worktree `../<repo>-<ID>` — the copy
  `/work-on` returned lives there; copy that one file into a fresh plan
  worktree made as below and leave the build worktree for the user to
  remove. Never plan on a build branch.
- **A brief file** (`the description in <path>`, as the runner's `--seed`
  passes it) → read the file: it is the free-form description, classified
  like any other. It is not code to trace.
- **A research document** (`.discovery/research/R-<n>-<slug>/research.md`,
  from `/research`) → its `## Recommendation` is the intent and its
  `## Question` constraints bind the frame. Its findings are evidence with
  sources, not code anchors: cite them as `[R-<n> S<k>]` in `## Problem` and
  `## Approach`, and open the code they touch yourself before a `FACT`.
  A recommendation that is not `final`, or whose confidence is `low`, is an
  `ASSUMPTION` until the owner confirms it at the frame card. Log
  `RESEARCH-SOURCE: R-<n>` in `## Build log`.
- **A stack trace or a log excerpt** → the frames are your first anchors.
- **A file path or a symbol** → your starting point for the trace.
- **A free-form description** → an intent. Restate it in one sentence and show
  the user your restatement before you invest in investigation. A wrong reading
  of the intent is the most expensive mistake available to you here.

**Committed mode: make the plan worktree now**, once the ticket or the slug
is known and before any investigation — the anchors you write in Phase 2 must
be true in the tree the PR is made from. `<base>` is the branch checked out in
the checkout `/plan` was started from (`git rev-parse --abbrev-ref HEAD`;
detached → ask). Fork from its up-to-date remote tip, so the plan starts
current without touching the user's checkout:

```bash
git fetch origin <base>
git worktree add ../<repo>-plan-<KEY> -b plan/<KEY> origin/<base>
```

`<KEY>` is the ticket key when one exists, else the slug — never a dossier ID,
which is not minted yet. A `<base>` with no remote forks from the local
branch instead; say so. This worktree is `${RUN_ROOT}` from here. In local
mode this step does not exist.

### The product model

The plan is checked against the repository's product model,
`${RUN_ROOT}/docs/product/model.md` (`formats/product-model.md` has the
shape). It holds the product's **concepts** (`- **term** — meaning`), its
**scenarios** — each with the change and retry cases that redo work ("the
editor changes X", "re-run after an edit") — and its **product rules**. Read
the concepts and the scenarios the request names; open the rest only when a
later phase needs it.

**When the file does not exist, bootstrap it once for the repository.** Write
a draft from what the repository already records: the ADRs
(`docs/adr/index.md`), `README` and `docs/`, the research notes under
`.discovery/analysis/`, and the owner's earlier rulings (`OWNER-RULING` lines
in the dossiers' `## Build log`). Every concept and rule cites its source and
carries no more than the code does not already say (`formats/product-model.md`,
"Short"); mark the file `status: draft` on its first line. The draft goes on this
phase's frame step as a card of its own (below). After the owner approves it,
change the first line to `status: confirmed`. Later plans do not rewrite it:
Phase 8 proposes each new product rule on the final card and adds it only
after the owner approves it there. In committed mode the file goes in the plan
PR; in local mode it is a change in the checkout, which the report names.

### The overlap search

Before you frame, look for work that already covers the request:

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_flow.py overlap --root ${RUN_ROOT} \
  --files <paths the request names> --terms <product-model concepts it touches>
```

It lists every dossier (in flight, done and deferred items too) that touches
the same files (`file …`) or the same concepts (`concept …`). Then list the
open pull requests whose title names a dossier
(`gh pr list --state open --search "W- in:title"`) and the open `plan/*`
branches. When a dossier that is not `done`, or an open pull request, already
addresses the same problem — even by another approach — the frame recommends
**no-go: covered by W-NNN (<status or PR>)**: extend that dossier through its
own flow instead of minting a second one, and name any part it leaves out. A
`done` dossier on the same problem is not a no-go when the defect is still in
the tree: cite it in `## Problem` later as the change that did not hold. An
existing ADR that already settles the question is a no-go too (amend the ADR
instead of planning duplicate work).

### The frame

Write `${RUN_ROOT}/.agent-staging/plan-<key>/frame.md` (`<key>` as in
Phase 2): at most one page, for a person reading on a phone.

- **Intent** — the request in one sentence, in product terms.
- **Concepts** — the product-model concepts it touches, and any concept it
  adds or redefines (a new or redefined concept is a CONFIRM row later).
- **Scenarios** — the product-model scenarios it changes, with their change
  and retry cases.
- **Scope** — in and out, one line each.
- **Overlap** — what the overlap search found, or `none`.
- **Unknowns** — what could change the outcome, and how each is answered. An
  unknown that could turn the plan into a no-go or change its approach gets a
  **spike**: a timeboxed experiment that runs inside this run, at the start of
  Phase 2 (no new dossier). Name it, its question and its timebox.
- **Recommendation** — go, or no-go with the reason.

### When the frame card is batched into Phase 3

The frame card is a stop, and an owner wait costs a session start. Skip it, and
put the frame on the Phase 3 CONFIRM card as its first question, when **every**
one of these holds (judge each from the frame you just wrote, not from hope):

1. The recommendation is **go**, and the overlap search found nothing that
   covers the request (`Overlap: none`, or a dossier that only touches it and
   is named for context). A no-go or a covered-by recommendation always gets its
   own card now.
2. The intent has **one** reading. A free-form description whose restatement
   could mean two different products, or a Jira ticket whose comments
   disagree, is a blocking question.
3. **No spike** is named and no unknown could turn the plan into a no-go or
   change its approach (the frame's **Unknowns** hold only things a scout or
   the code answers).
4. The frame adds or redefines **no product-model concept**, and Phase 1 did
   not bootstrap `docs/product/model.md` (that draft keeps its own card here).
5. It is not a re-plan of a dossier whose frame stands (that skips the card
   already).

All five hold → write `frame.md` as below, log `FRAME-CARD: batched into
Phase 3 — no blocking question`, skip claiming the dossier ID (it is claimed in
Phase 3 once the owner has answered), and finish Phase 1 with its checkpoint
(`NEXT: Phase 2`). Any one fails → the card below, as before. When in doubt, ask
now: the batch saves an owner wait, never a wrong reading, and the
product-impact-only question rule is unchanged (a batched frame asks only what
this card would have asked).

If the owner later answers Q0 with **change** or **no-go**, Phase 3 applies it
as the cases below say; Phase 2 may then be redone for what the change touches.

### The frame card — the owner approves before you continue

Put the frame to the owner as one card, in the card layout
(`owner-questions.md`, "The card layout"): the decision first, the
recommendation and its reason under it, the frame's strongest points as at
most six bullets, and the rest of the frame under `**Details**`, which the
dashboard folds. The dashboard and an interactive run show the same card;
only where the owner clicks differs:

```bash
python3 ${PLUGIN_ROOT}/scripts/ask_owner.py ask --root ${RUN_ROOT} --dossier <key> \
  --kind product --topic plan-frame --blocks "the whole plan" \
  --question "$(cat <<'CARD'
Plan <the intent, in a few words> as framed?
**Recommendation:** A — <why go, or C — why no-go, in one line>
- **Intent:** <one sentence>
- **Scope:** in <…>; out <…>
- **Overlap:** <W-NNN and how it relates, or none>
- **Spike:** <name, question, timebox, or none>
**Details**
**Concepts.** <…>
**Scenarios.** <…>
**Unknowns.** <…>
CARD
)" \
  --option "A|Go|plan it as framed" --option "B|Change|<what the owner may correct>" \
  --option "C|No-go|<the no-go and its reason>" --recommend A
```

When Phase 1 bootstrapped the product-model draft, ask its approval as a
second `plan-frame` card of its own (one decision per card), with the same
layout: "Adopt this product model as the repository's draft?", the
recommendation, the concepts and rules it adds as bullets, the full draft
under `**Details**`. Then run `ask_owner.py wait <id>` for each card as a
background command and end the turn; nothing in this run is unblocked before
the answers.

- **Go** → claim the dossier ID now (Phase 4 writes it; a batched frame claims
  it in Phase 3 after the answer):
  `python3 ${PLUGIN_ROOT}/scripts/claim_id.py --repo <repo> --kind W --for plan/<KEY>`
  (`formats/evidence-and-ids.md` §4: final, and no open sibling plan PR holds
  it; only when the claim exits 1 — no remote, no push access — mint
  provisionally as §4 says). Copy the frame into the findings file.
- **Change** → apply the owner's correction to the frame and continue; ask
  again only when the correction changes the recommendation.
- **No-go** → a no-go needs the owner's approval: it is never your call
  alone. On approval, write no dossier; report the reason and the dossier or
  ADR that covers the request, then remove the plan worktree (committed mode).

**A re-plan of an existing dossier does not stop again** while its frame
stands: log `FRAME: unchanged since <date of the earlier frame approval>` and
continue. It stops at the frame card when the note that sent it back changes
the intent, the concepts or the scope.
