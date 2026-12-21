# 2. The ADR — `docs/adr/NNNN-<slug>.md`

`/work-on` extracts ADRs after the build, from what the build actually decided:
the contract choices, the rejected alternatives, the test-versus-implementation
arbitrations, the `CONTRACT-CHANGE:` rulings, the answered objections, and
the trade-offs the review passes surfaced.

**Extract selectively.** One ADR per decision that would change how a future
agent writes code in this repository. A build may produce zero ADRs, one, or
several. A dossier is not entitled to an ADR, and an ADR per dossier is a sign
the extraction step was skipped and a template was filled instead.

Write an ADR only when the decision passes all three gates:

1. **Hard to reverse** — a later change of mind costs real work: a migration,
   a broken caller, a contract change.
2. **Surprising without context** — a future reader of the code asks "why is
   it like this?" and the code does not answer.
3. **The result of a real trade-off** — there was a rejected alternative that
   a reader might pick, and a specific reason it lost.

One gate missing → no ADR. Easy to reverse: the next change reverses it. Not
surprising: nobody asks. No real alternative: there is nothing to record. Put
the reason in a code comment or a commit message, or record nothing. Typical
passes: a boundary moved, a technology with lock-in, a deliberate deviation
from the obvious path, a constraint the code does not show. A decision already
recorded in an existing ADR gets no new one — amend that ADR's
`## Consequences` instead.

## The index contract — why titles are what they are

An agent that needs recorded knowledge reads `docs/adr/index.md` and nothing
else, then opens only the ADRs it selected. It never globs `adr/*.md`, and it never
opens an ADR to find out whether the ADR is relevant. That puts one hard rule
on titles:

> **A title states the subject AND the decision, in that order.** A reader must
> be able to skip the ADR from the title alone.

- Correct: `Coalesce concurrent flush calls behind a single drain`
- Correct: `Reject Redis for the session store; use Postgres`
- Wrong: `Flush queue` — subject only, so it forces an open.
- Wrong: `Concurrency improvements` — states neither.

`index.md` is a derived view. Regenerate it with
`scripts/validate_pipeline.py --write-index`; never hand-edit a row.

Because every branch appends rows at the table tail, a committed index
collides on every concurrent merge. So branches **never commit `index.md`**:
regenerate it locally to validate (`--write-index`, then run the validators),
then `git restore docs/adr/index.md` before committing. CI regenerates and
commits it on the target branch after each merge. The index a future agent
scans is always the one on the target branch, always current, and never a
merge-conflict surface.

```markdown
# ADR index

<!-- generated from adr/*.md front matter — regenerate, never hand-edit -->

| ID | Status | Title |
|---|---|---|
| ADR-0007 | accepted | Coalesce concurrent flush calls behind a single drain |
| ADR-0003 | superseded | Reject Redis for the session store; use Postgres |
```

## Front matter

```yaml
---
id: ADR-0007
title: Coalesce concurrent flush calls behind a single drain
status: accepted          # accepted | superseded | rejected
date: 2026-08-10
jira: PROJ-142            # the ticket of the build that produced this
                          #   decision. Never a dossier ID: the ADR is
                          #   committed and the dossier is local.
anchors:                  # where the decision lives in the code
  - src/flush.py:41
supersedes: []
superseded_by: null
relates_to: [ADR-0003]
tags: [concurrency, api]
---
```

## Body — four sections, fixed order

| # | Heading | Content |
|---|---|---|
| 1 | `## Context` | The forces that made a decision necessary. Every claim carries an evidence label. |
| 2 | `## Decision` | **One sentence**, active voice, present tense. Then the reasons. |
| 3 | `## Consequences` | What becomes easy. What becomes hard. What a future change must respect. |
| 4 | `## Alternatives` | Each rejected option and the one reason it lost. |

`## Consequences` is the section future agents actually read, so write it for
them: state the constraint a future change must respect, not a summary of the
work. `Any new caller must go through Drain(); direct writes to the store
bypass the coalescing` is useful. `This improves performance` is not.

## The repository's own ADR tool — profile `adr.format: envoy-bin-adr`

Some repositories keep ADRs with their own tool. The repository profile
(`references/formats/repo-profile.md`) names it: `adr.format:
envoy-bin-adr`, and `adr.dir` (for example `docs/adrs`). Then the tool's
format replaces the format above. The selection rules above stay: extract
selectively, one ADR per decision, and a title that states the subject and
the decision.

| | The plugin's format (`asd`) | The repository's tool (`envoy-bin-adr`) |
|---|---|---|
| File | `docs/adr/NNNN-<slug>.md` | `<adr.dir>/<YYYYMMDDHHMM>-<slug>.md` |
| Id | `ADR-NNNN`, claimed with `claim_id.py` | the timestamp, from `bin/adr new` |
| Header | YAML front matter | an H1 `# <timestamp> — <title>`, then `- **Status:** Proposed` and `- **Date:** YYYY-MM-DD` lines; no front matter |
| Sections | Context, Decision, Consequences, Alternatives | Context, Decision, Consequences; each rejected option goes inside `## Decision` |
| A change to a decision | amend `## Consequences` | a new record: `bin/adr supersede <id> "<title>"`, or `bin/adr link <id-a> <id-b> "<relation>"` |
| Index | `index.md`, never committed; CI owns it | `INDEX.md`, written by `bin/adr index`; the branch commits it |

The file `bin/adr new "<title>"` writes:

```markdown
# 202612061200 — Keep the ticket layer behind one tracker script

- **Status:** Proposed
- **Date:** 2026-12-06

## Context

<!-- Situation, problem, forces at play. -->

## Decision

<!-- What we decided and why over the alternatives. -->

## Consequences

<!-- Trade-offs, follow-ups, what this makes easier/harder. -->
```

Rules for this format:

- **Create with the tool, never by hand.** The tool sets the timestamp, the
  slug and the date. `bin/adr supersede` and `bin/adr link` write the links
  in both records.
- **A published ADR is never rewritten.** A decision that changes one gets a
  new record that supersedes it. Only an ADR this branch created and has not
  published may still be edited.
- **Replace every scaffold comment.** The validator rejects a file that still
  holds one.
- **The ticket key goes in the body, never a dossier ID**, the same as for
  the plugin's format.

`validate_pipeline.py` checks the ADRs a branch added under `adr.dir`: the
file name, no front matter, the H1, the Status and Date lines, the three
sections in order, no `## Alternatives`, no scaffold comment. The older
records are not checked. `--write-index` and the ADR part of
`--finalize-ids` are `skipped — disabled by repo profile (adr.format)`.

---
