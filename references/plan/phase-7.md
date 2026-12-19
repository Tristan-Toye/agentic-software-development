<!-- /plan, Phase 7. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/plan.md. -->
<!-- Reads: Problem, Approach, Decisions, Build log -->

## Phase 7 — The product-coherence review

### 0. Lint first

Before the reviewer is spawned, run the Phase 5 mechanical check again on the
dossier as it stands now (`validate_pipeline.py` and `plan_flow.py register`,
`references/plan/phase-5.md` §1), plus `python3 ${PLUGIN_ROOT}/scripts/lint_criteria.py`
on the dossier when it has acceptance criteria. Fix every DEFECT and WARNING
they report, then spawn. A review round never pays for a defect a script finds.
The three-round limit and `MECHANICAL-FAIL` of Phase 5 §1 apply here too.

Spawn `reviewer` with `LENS: plan` (`references/payloads/reviewer.md`). It
reads the product model, the register, the dossier, the ADR index and the
related dossiers, and answers two questions: does this plan fit the product
(concepts, scenarios, shortcuts, coherence), and could a competent implementer
build it and a test prove it, without asking anybody anything? It has no write
tools. Its `DOSSIER` and `WORKTREE_DIR` both point into `${RUN_ROOT}`, so the
anchors it spot-checks are the tree the dossier was written against.

Compose the payload with one call, lint it, and spawn from the file:

```bash
python3 ${PLUGIN_ROOT}/scripts/compose_payloads.py --kind reviewer --dossier <live dossier> \
  --root ${RUN_ROOT} --host claude --stage-blocks --set LENS=plan \
  --set 'CONTEXT_DOCS=<ADR paths, one per line, or none>' \
  --out ${RUN_ROOT}/.agent-staging/plan-W-NNN/reviewer-payload.md
python3 ${PLUGIN_ROOT}/scripts/check_payload.py <that file> --kind reviewer --host claude --worktree ${RUN_ROOT}
```

The call writes the payload fields the tree decides: `DOSSIER` (a copy
without `## Build log`), `CRITERIA`, the standards, `PRODUCT_MODEL`
(`${RUN_ROOT}/docs/product/model.md`, or the profile's path), `ADR_INDEX`
(`index.md` in the profile's `adr.dir`, by default `${RUN_ROOT}/docs/adr`), `RELATED_DOSSIERS` (every dossier that
`plan_flow.py overlap --dossier W-NNN` lists, or `none`) and `READER: first`.
The two things you add are `CONTEXT_DOCS` (the ADRs this plan must be checked
against, or `none`) and, for the second reader, `--set READER=second` and
another `--out`. `--stage-blocks` keeps the long verbatim blocks as files the
reviewer reads whole, so the prompt you paste stays short. Spawn with a
one-line task statement and the file's fields verbatim
(`primary-agents/plan.md`, the spawn rule).

### The second reader

```bash
python3 ${PLUGIN_ROOT}/scripts/plan_flow.py second-reader --root ${RUN_ROOT} --dossier W-NNN
```

`second-reader: yes — <reasons>` (the plan adds or redefines a concept, two or
more packages cross a module boundary, or R-STAGES or R-WRITERS is CONFIRM) →
spawn a second, independent `reviewer` with the same payload and
`READER: second`, in the same message as the first, so they run concurrently
and neither sees the other. `second-reader: no` → one reader; you may still
add the second when you judge the plan needs it, recorded as a DECIDE row
(`DR-n | DECIDE | second reader | <why>`). Merge the two outputs; a finding
both readers raise counts once.

### The typed output

The reviewer returns typed findings (`references/reviewer-lenses/plan.md`):

- **BLOCKING** — a product or architecture defect that makes the plan wrong,
  and every register row that says "fix in plan" but is missing from the
  contract or the packages. Fix it in the fix pass (sorted as above).
- **OWNER-QUESTION** — at most 3; only what the owner alone can decide. Add
  each to `final-card.md` as its own `### OWNER-QUESTION <subject>` block
  (the heading, then the question with its options and recommendation).
- **PROMOTE** — a DECIDE row that is really a one-way door the owner would
  notice. Change it to CONFIRM; it goes on the final card as its own `### PROMOTE <row id>` block
  (the CONFIRM card is past). The CONFIRM cap still holds.
- **P5** — a mechanical issue (criterion against contract, a missing contract
  block, front matter, the ADR list, an unreachable criterion). Batch it to
  the scribe and re-run the Phase 5 check; never send it to the owner.
- **NOTE** — everything else. Log it.

**Owner load** = the CONFIRM rows + the OWNER-QUESTIONs + the PROMOTEs. Aim for
8 or fewer; above that, look again for rows to demote and questions you can
answer from the code or an ADR.

### One fix pass: sort, batch, check

Append the findings to `## Build log` verbatim (you write that append; it is
one block). Then sort every change request. You still hold the pen on the
decisions; the scribe holds it on the typing.

- **(a) Clear and uncontested** — the finding names the section and the fix,
  you agree, and the edit is prose in the dossier (a criterion reworded, a row
  added to a table, an anchor corrected, a missing line). Send all of them to
  the `scribe` as ONE payload, one spawn per round, never one per finding.
- **(b) Yours** — a finding you disagree with, one with two readings, one that
  needs a ruling, and every edit to `## Contract` or the stub files (the
  scribe never writes contracts). Decide it yourself and apply it yourself. On
  a session that does not rule alone (the rule in your system prompt), send
  each such ruling to the referee first and log it as
  `CR-RULING: <finding ID> — <ruling>`. A contract change goes through Phase 5 ("When the contract changes later") and
  gets a contract pre-check of the changed members only (`plan_flow.py hashes
  --diff`, then `--write` after the review). Only a product-impact decision
  goes to the owner, by the rules below and the question rules in
  `primary-agents/plan.md`; never a format or wording one.

The scribe payload (`references/payloads/README.md` names no linted scribe
payload; `/work-on` Phase 2 gives the same four fields):

- `TARGETS` — the dossier path, and each section heading an edit goes under.
- `EDITS` — numbered, exact: target, section, and the text to write or the
  line to replace, quoted whole. Each carries the reviewer's finding ID.
  Write the new text yourself where wording matters; the scribe decides
  nothing.
- `FACTS` — the verbatim inputs (anchors, row labels, rulings).
- `STYLE` — ASD-STE100, the section format, and any line format a checker
  parses.

Apply your own (b) edits before you spawn the scribe, or after it returns, but
never to the same lines in the same round. The scribe's `NOTICED:` line and any
`refused` edit come back to you; resolve them as (b).

**Check what came back; do not re-read the dossier.** After the scribe
returns, run the Phase 5 check (`validate_pipeline.py`, `plan_flow.py
register`) and `lint_criteria.py`, then `git diff --stat` and `git diff -U0`
on the dossier (committed mode) or a diff against the pre-scribe copy (local
mode) to see that only the named sections changed and each edit matches its
`EDITS` line. `verify_return.py` is built for a git branch return and does not
apply to a dossier edit; do not run it here. Read a section only when a diff
line contradicts its edit.

**Round 2 reviews only what changed.** Re-spawn the reader(s) only when a
BLOCKING finding was fixed or a contract member changed, composed again with
`--set ROUND=2` and `PRIOR_CRS` (`--excerpt <dossier>:A-B --excerpt-field
PRIOR_CRS` pastes the findings from `## Build log`), so they answer only whether each finding is resolved and must not
open new subjects. Give them just the changed sections: the diff hunks and
the headings they sit under, as the round-2 copy. When only (a) prose edits
of NOTE or P5 findings were made and the check is green, no second round runs.
**In round 2, `DOSSIER` names a copy of the dossier without `## Build log`,
written outside `.discovery/`** — the reviewer's `Read` has no limit, so on a
long dossier the log arrives whole and the reviewer reads its own prior verdict
and your rulings; the recorded case voided two rounds. An instruction not to
read a section of a file the agent can open is not blindness.

**A BLOCKING finding still open after the fix pass goes on the final card** as
its own `### BLOCKING <subject>` block: a question with options (the fixes you see, and their consequences); the plan
waits for that answer. Never mark a plan ready by exhaustion. In committed
mode the dossier stays `planned` and uncommitted in the plan worktree until
the answer — name its path; `/plan W-NNN` resumes there.

**A finding you disagree with is not yours to overrule.** When a recommended
reading exists and the impact is low (no behaviour the dossier promises, no
public contract another dossier depends on), take it and log
`PROVISIONAL-RULING: <what>, <why>, <how to reverse>` in `## Build log`; the
dossier lists it for the owner's review. A design or product disagreement goes
on the final card as its own `### <subject>` block: present both positions, then record the ruling.

Post a note when the review is done (`ask_owner.py note`): the verdict, the
owner load, and what goes on the final card.
